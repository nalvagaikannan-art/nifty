"""
AIEngine — AI reasons only; Rule-based engine decides first.
google-generativeai (பழைய library) — requirements.txt மாத்தாம
model மட்டும் gemini-2.5-flash-க்கு upgrade.

BUG FIX (2026-08-16):
  GEMINI_MODELS: "gemini-3.5-flash" / "gemini-3.6-flash" / "gemini-3.5-flash-lite"
  என்று இல்லாத model names இருந்தன — comment சரியா "gemini-2.5-flash" சொல்ல,
  code-ல் மட்டும் "3.x" versions-ஆக தவறா type ஆயிருந்தது.
  Fix: gemini-2.5-flash → gemini-2.5-flash-lite → gemini-2.0-flash
"""
import os, json, re, logging, time
from datetime import datetime, timedelta
from typing import Dict
import google.generativeai as genai
from openai import AsyncOpenAI
from pydantic import ValidationError
from app.config import settings
from app.exceptions import AIProviderError
from app.schemas import AIAnalysisResponse
from app.database import AsyncSessionLocal
from app.models import AIProviderEvent

logger = logging.getLogger(__name__)

GEMINI_ENABLED = os.environ.get("GEMINI_ENABLED", "false").lower() == "true"
_env_models = os.environ.get("GEMINI_MODELS", "")
# BUG FIX (2026-08-17): gemini-2.5-flash / gemini-2.5-pro-preview-06-05 now
# return 404 "no longer available to new users" (Google blocking these for
# recently-created API keys ahead of the Oct 16 2026 official shutdown —
# see log: "AI provider gemini failed: Gemini failed: 404 This model
# models/gemini-2.5-flash is no longer available to new users"). Current
# recommended lightweight/fast tier is the 3.x Flash family — falls back
# through 3.5-flash-lite -> 3.1-flash-lite -> 3.6-flash.
GEMINI_MODELS = [m.strip() for m in _env_models.split(",") if m.strip()] if _env_models else [
    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash",
]
OPENAI_MODEL  = "gpt-4o-mini"
DEEPSEEK_MODEL = "deepseek-chat"
DEEPSEEK_URL   = "https://api.deepseek.com/v1"

VALID_BIAS = {"BULLISH", "BEARISH", "SIDEWAYS"}


class AIEngine:
    PRIORITY = ["gemini", "openai", "deepseek"]

    def __init__(self):
        self.keys = {
            "gemini":   settings.gemini_api_key,
            "openai":   settings.openai_api_key,
            "deepseek": settings.deepseek_api_key,
        }
        primary = settings.ai_provider.lower()
        order   = [primary] if self.keys.get(primary) else []
        order  += [p for p in self.PRIORITY if p not in order and self.keys.get(p)]
        if not GEMINI_ENABLED and "gemini" in order:
            order.remove("gemini")
        # BUG FIX (2026-08-17): previously raised AIProviderError right here
        # in __init__ when no key was configured. get_ai_engine() (deps.py)
        # constructs AIEngine() as a FastAPI Depends() — that resolves BEFORE
        # the route function body runs, so this raise happened outside every
        # route's try/except around `ai.analyze_market(...)`, producing an
        # "Unhandled AIProviderError" -> 503 instead of the intended
        # rule-engine-only fallback. Fix: store the empty order and defer the
        # error to analyze_market() (call time), which every caller already
        # wraps in try/except AIProviderError.
        self.order = order

    def readiness_status(self) -> Dict:
        """Safe provider readiness metadata; never exposes API key values."""
        configured = {
            "gemini": bool(self.keys.get("gemini")),
            "openai": bool(self.keys.get("openai")),
            "deepseek": bool(self.keys.get("deepseek")),
        }
        return {
            "configured": configured,
            "gemini_enabled": GEMINI_ENABLED,
            "primary_provider": str(settings.ai_provider or "").lower(),
            "effective_provider_order": list(self.order),
            "ready": bool(self.order),
            "mode": "ai_validator_and_explainer" if self.order else "rule_engine_only",
            "models": {
                "gemini": list(GEMINI_MODELS) if "gemini" in self.order else [],
                "openai": [OPENAI_MODEL] if "openai" in self.order else [],
                "deepseek": [DEEPSEEK_MODEL] if "deepseek" in self.order else [],
            },
            "note": "Readiness only; a successful live provider response is recorded separately when an analysis request invokes AI.",
        }

    @staticmethod
    def _error_category(exc: Exception) -> str:
        """Return a low-cardinality category; never persist exception text."""
        name = type(exc).__name__.lower()
        message = str(exc).lower()
        if "timeout" in name or "timeout" in message:
            return "timeout"
        if any(token in message for token in ("429", "rate limit", "resource exhausted")):
            return "rate_limited"
        if any(token in message for token in ("401", "403", "unauthorized", "api key", "permission")):
            return "authentication"
        if isinstance(exc, (json.JSONDecodeError, ValidationError)):
            return "invalid_response"
        if isinstance(exc, AIProviderError):
            return "provider_error"
        return "provider_error"

    async def _record_provider_event(
        self, provider: str, outcome: str, latency_ms: float,
        error_category: str = None, attempt_number: int = 1,
    ) -> None:
        """Best-effort durable telemetry. A telemetry outage never blocks analysis."""
        try:
            async with AsyncSessionLocal() as session:
                session.add(AIProviderEvent(
                    timestamp=datetime.utcnow(),
                    provider=str(provider)[:24],
                    outcome=outcome,
                    latency_ms=max(0.0, float(latency_ms)),
                    error_category=error_category,
                    attempt_number=max(1, int(attempt_number)),
                ))
                await session.commit()
                # Bound storage to the latest 2,000 events / 30 days.
                from sqlalchemy import delete, select
                cutoff = datetime.utcnow() - timedelta(days=30)
                await session.execute(
                    delete(AIProviderEvent).where(AIProviderEvent.timestamp < cutoff)
                )
                stale_ids = (
                    select(AIProviderEvent.id)
                    .order_by(AIProviderEvent.timestamp.desc(), AIProviderEvent.id.desc())
                    .offset(2000)
                )
                await session.execute(
                    delete(AIProviderEvent).where(AIProviderEvent.id.in_(stale_ids))
                )
                await session.commit()
        except Exception as exc:
            logger.warning("AI provider telemetry persistence failed (%s)", type(exc).__name__)

    async def analyze_market(self, market_data: Dict) -> Dict:
        if not self.order:
            raise AIProviderError("No AI provider API key configured")
        decision = market_data.get("decision", {})
        prompt = self._build_prompt(market_data, decision)

        errors = {}
        for attempt_number, provider in enumerate(self.order, start=1):
            started = time.perf_counter()
            try:
                text = await self._call(provider, prompt)
                try:
                    parsed = self._parse(text)
                except json.JSONDecodeError:
                    if provider != "gemini":
                        raise
                    logger.warning(
                        "Gemini response JSON parsing failed; retrying once"
                    )
                    retry_text = await self._call(provider, prompt)
                    parsed = self._parse(retry_text)
                ai_agrees = parsed.get("market_bias", "") == decision.get("market_bias", "").upper()
                parsed["rule_market_bias"] = decision.get("market_bias")
                parsed["bull_score"] = decision.get("bull_score", 0)
                parsed["bear_score"] = decision.get("bear_score", 0)
                parsed["margin"] = decision.get(
                    "margin",
                    (decision.get("bull_score", 0) or 0)
                    - (decision.get("bear_score", 0) or 0),
                )
                parsed["rule_confidence"] = decision.get("confidence", 0)
                parsed["ai_agrees"] = ai_agrees
                parsed["_provider"] = provider
                parsed["confidence"] = decision.get("confidence", 0)
                parsed["market_bias"] = decision.get("market_bias", parsed.get("market_bias", "Sideways"))
                parsed["bullish_probability"] = decision.get("bullish_probability", 50)
                parsed["bearish_probability"] = decision.get("bearish_probability", 50)
                parsed["preferred_side"] = decision.get("preferred_side", "NONE")
                parsed["forecast"] = decision.get("forecast", "Neutral")
                parsed["disclaimer"] = "Informational analysis only — not investment advice."

                multi_tf = market_data.get("multi_timeframe", {})
                if not isinstance(multi_tf, dict):
                    multi_tf = {}
                parsed["timeframe_trend"] = {
                    label: (
                        multi_tf[label].get("trend") or "unavailable"
                        if isinstance(multi_tf.get(label), dict)
                        and multi_tf[label].get("data_source") in {
                            "angel_one_intraday",
                            "zerodha_intraday",
                        }
                        else "unavailable"
                    )
                    for label in ("5min", "15min", "1hr")
                }
                parsed["risk"] = self._risk_with_timeframe_floor(
                    parsed.get("risk"),
                    decision.get("risk", "Medium"),
                    multi_tf,
                )
                real_tf_sources = ("angel_one_intraday", "zerodha_intraday")
                tf_source = next(
                    (
                        frame.get("data_source")
                        for label in ("5min", "15min", "1hr")
                        for frame in (multi_tf.get(label),)
                        if isinstance(frame, dict)
                        and frame.get("data_source") in real_tf_sources
                    ),
                    None,
                )
                parsed["timeframe_data_source"] = tf_source or "unavailable"

                try:
                    AIAnalysisResponse(
                        market_bias=parsed["market_bias"],
                        bullish_probability=parsed["bullish_probability"],
                        bearish_probability=parsed["bearish_probability"],
                        preferred_side=parsed["preferred_side"],
                        support=parsed.get("support", []),
                        resistance=parsed.get("resistance", []),
                        pcr=parsed.get("pcr", 0),
                        vix=parsed.get("vix", 0),
                        reason=parsed.get("reason", ""),
                        risk=parsed["risk"],
                        confidence=parsed["confidence"],
                    )
                except ValidationError as ve:
                    logger.warning("AI response schema validation warning (%s)", type(ve).__name__)

                latency_ms = (time.perf_counter() - started) * 1000
                await self._record_provider_event(
                    provider, "success", latency_ms, attempt_number=attempt_number
                )
                logger.info("AI provider %s succeeded", provider)
                return parsed
            except Exception as exc:
                latency_ms = (time.perf_counter() - started) * 1000
                category = self._error_category(exc)
                await self._record_provider_event(
                    provider, "failure", latency_ms,
                    error_category=category, attempt_number=attempt_number,
                )
                logger.warning(
                    "AI provider %s failed (category=%s, exception=%s)",
                    provider, category, type(exc).__name__,
                )
                errors[provider] = category

        raise AIProviderError(
            "All configured AI providers failed; see sanitized provider telemetry"
        )

    async def _call(self, provider: str, prompt: str) -> str:
        if provider == "gemini":
            return await self._gemini(prompt)
        elif provider == "openai":
            return await self._openai(prompt)
        elif provider == "deepseek":
            return await self._deepseek(prompt)
        raise AIProviderError(f"Unknown provider: {provider}")

    async def _gemini(self, prompt: str) -> str:
        """
        google-generativeai library use பண்றோம் (requirements.txt மாறாது).
        Model: gemini-2.5-flash (1.5/2.0 shutdown ஆயிடுச்சு).
        """
        genai.configure(api_key=self.keys["gemini"])
        last = None
        for m in GEMINI_MODELS:
            try:
                model = genai.GenerativeModel(m)
                r = await model.generate_content_async(prompt)
                text = r.text
                if text:
                    logger.debug(f"Gemini model {m} succeeded")
                    return text
                raise AIProviderError(f"Empty response from {m}")
            except Exception as e:
                logger.debug("Gemini model %s failed (%s)", m, type(e).__name__)
                last = e
        raise AIProviderError("Gemini provider attempts failed")

    async def _openai(self, prompt: str) -> str:
        c = AsyncOpenAI(api_key=self.keys["openai"])
        r = await c.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
        )
        return r.choices[0].message.content

    async def _deepseek(self, prompt: str) -> str:
        c = AsyncOpenAI(api_key=self.keys["deepseek"], base_url=DEEPSEEK_URL)
        r = await c.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
        )
        return r.choices[0].message.content

    @staticmethod
    def _risk_with_timeframe_floor(ai_risk, rule_risk, multi_timeframe) -> str:
        """Never understate rule risk; missing or conflicting frames force High."""
        risk_rank = {"low": 1, "medium": 2, "high": 3}
        candidates = [
            str(ai_risk or "Medium").strip().lower(),
            str(rule_risk or "Medium").strip().lower(),
        ]
        highest = max(candidates, key=lambda value: risk_rank.get(value, 2))
        trends = []
        frames = multi_timeframe if isinstance(multi_timeframe, dict) else {}
        for label in ("5min", "15min", "1hr"):
            frame = frames.get(label)
            trend = (
                str(frame.get("trend") or "unavailable").strip().lower()
                if isinstance(frame, dict)
                and frame.get("data_source") in {
                    "angel_one_intraday",
                    "zerodha_intraday",
                }
                else "unavailable"
            )
            trends.append(trend)

        valid_trends = {"bullish", "bearish", "sideways"}
        if any(trend not in valid_trends for trend in trends):
            return "High"
        if len(set(trends)) > 1:
            return "High"
        return highest.title() if highest in risk_rank else "Medium"

    def _build_prompt(self, md: Dict, decision: Dict) -> str:
        spot   = md.get("spot", {})
        pcr    = md.get("pcr", 0)
        vix    = md.get("vix", 0)
        sr     = md.get("support_resistance", {})
        tech   = md.get("technicals", {})
        oi_sum = md.get("oi_summary", {})
        chain_valid = bool(md.get("option_chain_valid", False))
        chain_rows = int(md.get("option_chain_rows", 0))
        chain_quality = md.get("option_chain_quality")
        if not isinstance(chain_quality, dict) or not chain_quality:
            pq = md.get("pcr_quality")
            chain_quality = pq.get("chain_quality") if isinstance(pq, dict) else None

        quality_reported = isinstance(chain_quality, dict) and bool(chain_quality)
        quality_available = quality_reported and chain_quality.get("available") is True
        oi_usable = not quality_reported or (
            quality_available and chain_quality.get("oi_usable") is True
        )
        volume_usable = not quality_reported or (
            quality_available and chain_quality.get("volume_usable") is True
        )
        qstatus = (
            (chain_quality.get("status") or "limited")
            if quality_reported else "not reported"
        )

        def _coverage(key):
            value = chain_quality.get(key) if quality_reported else None
            return f"{value:.1f}%" if isinstance(value, (int, float)) else "not reported"

        oi_coverage = _coverage("oi_coverage_pct")
        volume_coverage = _coverage("volume_coverage_pct")
        oi_reason = (
            str(chain_quality.get("reason") or "OI quality insufficient")
            if quality_reported and not oi_usable else "usable or not reported"
        )
        volume_reason = (
            str(chain_quality.get("volume_reason") or "Volume quality insufficient")
            if quality_reported and not volume_usable else "usable or not reported"
        )

        quality_rules = []
        if quality_reported and not oi_usable:
            quality_rules.append(
                "OI quality unusable: do not use PCR, Max Pain, OI changes, "
                "max-OI strikes or writing flags to infer option flow. State "
                "the limitation. Output pcr=0.000 as an unavailable sentinel."
            )
        if quality_reported and not volume_usable:
            quality_rules.append(
                "Volume quality unusable: do not claim confirmed call/put "
                "writing or unusual option activity. Treat writing flags as unavailable."
            )
        chain_quality_rules = "\n".join("- " + rule for rule in quality_rules)

        pcr_display = f"{pcr:.3f}" if oi_usable else "UNAVAILABLE (OI quality insufficient)"
        pcr_for_output = pcr if oi_usable else 0.0
        max_pain_display = (
            f"{md.get('max_pain', 0):,.0f}"
            if oi_usable else "UNAVAILABLE (OI quality insufficient)"
        )
        call_writing_display = (
            oi_sum.get("call_writing_confirmed", False)
            if oi_usable and volume_usable else "UNAVAILABLE (chain quality guard)"
        )
        put_writing_display = (
            oi_sum.get("put_writing_confirmed", False)
            if oi_usable and volume_usable else "UNAVAILABLE (chain quality guard)"
        )
        ce_max_oi_display = (
            f"{oi_sum.get('ce_max_oi_strike', 0):,.0f}"
            if oi_usable else "UNAVAILABLE (OI quality insufficient)"
        )
        pe_max_oi_display = (
            f"{oi_sum.get('pe_max_oi_strike', 0):,.0f}"
            if oi_usable else "UNAVAILABLE (OI quality insufficient)"
        )
        rule_reasons = "\n".join(decision.get("reasons", [])[:10])

        multi_tf = md.get("multi_timeframe", {}) or {}
        _real_tf_sources = ("angel_one_intraday", "zerodha_intraday")

        def _tf_line(label: str) -> str:
            frame = multi_tf.get(label, {})
            if frame.get("data_source") not in _real_tf_sources:
                return f"- {label}: data not available (no broker connected — do NOT guess a value for this)"
            ind = frame.get("indicators", {})
            return (f"- {label}: trend={frame.get('trend','?')}, "
                    f"close={frame.get('last_close',0):,.0f}, ADX={ind.get('adx',0):.1f}, "
                    f"+DI={ind.get('di_plus',0):.1f}, -DI={ind.get('di_minus',0):.1f}, "
                    f"VWAP={ind.get('vwap',0):,.0f}")

        tf_block = "\n".join(_tf_line(l) for l in ("5min", "15min", "1hr"))
        have_real_tf = any(multi_tf.get(l, {}).get("data_source") in _real_tf_sources for l in ("5min", "15min", "1hr"))

        return f"""You are an expert NSE options analyst writing an ANALYSIS ONLY report — never a trade instruction.

CRITICAL DATA RULES:
- If option-chain quality is invalid or incomplete, do NOT invent PCR/OI/Max Pain/option-flow conclusions.
- If the rule engine preferred_side is NONE, preserve NONE and explain why; do not upgrade it to CALL/PUT.
- Max OI alone is not writing. Require OI increase + option-price weakness + volume before calling writing.
{chain_quality_rules}
- Treat VIX as volatility/risk, not as directional evidence.

A rule-based engine already scored {md.get('symbol','NIFTY')} and gave:

RULE ENGINE RESULT:
- Market Bias: {decision.get('market_bias','Sideways')} (Bullish {decision.get('bullish_probability',50)}% / Bearish {decision.get('bearish_probability',50)}%)
- Preferred Side: {decision.get('preferred_side','NONE')}
- Bull Score: {decision.get('bull_score',0)} | Bear Score: {decision.get('bear_score',0)}
- Signal Strength: {decision.get('confidence',50)}/100 (rule-engine score; not a win probability)
- Wording rule: say 'Signal Strength N/100'; do not describe it as 'confidence N%' or as probability of success.
- Forecast: {decision.get('forecast','Neutral')}
- Risk: {decision.get('risk','Medium')}

TOP RULE SIGNALS:
{rule_reasons}

MARKET DATA (DAILY, from historical closes):
- Spot: {spot.get('price',0):,.0f} | Change: {spot.get('change_percent',0):.2f}%
- PCR: {pcr_display} | Max Pain: {max_pain_display}
- India VIX: {vix:.2f} (volatility measure — NOT directional, do not use it to call a side)
- RSI: {md.get('rsi',50):.1f} | MACD: {md.get('macd',{}).get('macd',0):.1f}
- EMA20: {tech.get('ema20',0):,.0f} | EMA50: {tech.get('ema50',0):,.0f}
- ADX: {tech.get('adx',0):.1f} | Supertrend: {tech.get('supertrend','N/A')}
- Option-chain quality: valid={chain_valid}, valid_rows={chain_rows}, status={qstatus}
- OI quality: usable={oi_usable}, positive OI coverage={oi_coverage}; reason={oi_reason}
- Volume quality: usable={volume_usable}, positive volume coverage={volume_coverage}; reason={volume_reason}
- Confirmed Call Writing: {call_writing_display}
- Confirmed Put Writing: {put_writing_display}
- ATM IV: {oi_sum.get('atm_iv',0):.1f}%
- CE Max OI Strike: {ce_max_oi_display}
- PE Max OI Strike: {pe_max_oi_display}
- Support: {sr.get('support',[])} | Resistance: {sr.get('resistance',[])}
- Market Open: {spot.get('market_open',False)}

REAL INTRADAY MULTI-TIMEFRAME DATA (actual candles, not derived from daily close):
{tf_block}

HONESTY AND RISK RULES (these override the word limits below):
- Never state or imply that the market WILL rise or fall. Indicators describe what has ALREADY happened; describe scenarios as conditional, not certain.
- Start the reason with the rule-engine risk level and why; AI risk must never be lower than the rule-engine risk.
- Give two conditional scenarios using only the Support and Resistance values supplied above: what would support the upside case, what would support the downside case, and what would invalidate the current bias. If levels are missing, say so; never invent a level.
- The first 3 key_factors must support the stated bias; the last 2 MUST argue against it or identify missing/uncertain data.
- Set risk to High if timeframes disagree or any timeframe is unavailable.
- Never invent a price, indicator, level, or confirmation.

YOUR TASK (JSON only, no markdown):
1. Agree or disagree with rule engine's market bias based on data
2. EXPLAIN the reason and every key_factors item in natural, complete Tamil using Tamil script. Keep technical terms such as PCR, OI, VWAP, EMA, RSI, MACD, ADX, ATR and VIX in English. Do NOT write Tanglish or Tamil words using English letters. Keep JSON keys, enum values and numeric data unchanged.
3. timeframe_trend: {"report the ACTUAL trend shown in the REAL INTRADAY MULTI-TIMEFRAME DATA above for each frame that has data — do not invent numbers for it" if have_real_tf else 'ALL THREE intraday timeframes are marked "data not available" above — you MUST output "unavailable" for all three in timeframe_trend below. Do NOT guess or infer 5min/15min/1hr values from the daily data; that would be fabricated.'}

Output EXACTLY this JSON:
{{
  "market_bias": "<BULLISH|BEARISH|SIDEWAYS>",
  "market_trend": "<bullish|bearish|sideways>",
  "reason": "<80-120 words: risk first, observed evidence, two conditional scenarios, and invalidation>",
  "key_factors": ["factor1","factor2","factor3","factor4","factor5"],
  "timeframe_trend": {{"5min":"<up|down|sideways|unavailable>","15min":"<up|down|sideways|unavailable>","1hr":"<up|down|sideways|unavailable>"}},
  "support": [<float>,<float>],
  "resistance": [<float>,<float>],
  "risk": "<Low|Medium|High>",
  "vix": {vix:.2f},
  "pcr": {pcr_for_output:.3f}
}}"""

    def _parse(self, text: str) -> Dict:
        if not text:
            raise AIProviderError("Empty AI response")
        clean = re.sub(r"```(?:json)?", "", text).strip()
        start = clean.find("{")
        end   = clean.rfind("}") + 1
        if start < 0 or end <= start:
            raise AIProviderError("No JSON in AI response")
        data = json.loads(clean[start:end])
        data["market_bias"] = data.get("market_bias", "SIDEWAYS").upper().strip()
        if data["market_bias"] not in VALID_BIAS:
            data["market_bias"] = "SIDEWAYS"
        data["market_trend"] = data.get("market_trend", "sideways").lower()
        data["risk"] = data.get("risk", "Medium").strip().title()
        return data