"""Read-only snapshot API for the standalone Calls page."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import CandidateForwardOutcome, OpportunityLedger

router = APIRouter()
VALID_INDEX_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"}


def _utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value):
    value = _utc(value)
    return value.isoformat().replace("+00:00", "Z") if value else None


def _positive_number(value):
    import math
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _valid_candidate_contract(contract, action, symbol):
    if not isinstance(contract, dict) or not contract:
        return False
    expected_type = "CE" if action == "BUY CE" else "PE"
    if str(contract.get("symbol") or "").strip().upper() != str(symbol or "").strip().upper():
        return False
    if str(contract.get("type") or "").strip().upper() != expected_type:
        return False
    if not str(contract.get("expiry") or "").strip():
        return False

    entry = contract.get("entry_price")
    stop = contract.get("sl")
    t1, t2, t3 = (contract.get(k) for k in ("t1", "t2", "t3"))
    if not all(_positive_number(v) for v in (
        contract.get("strike"), contract.get("lot_size"),
        entry, stop, t1, t2, t3, contract.get("rr")
    )):
        return False
    return stop < entry < t1 < t2 < t3




def _valid_entry_risk_authority(evidence, action, symbol, lifecycle, expiry, strike, option_type):
    """Require the frozen V2 authority to approve this exact opportunity contract."""
    import math

    from app.services.entry_risk_authority import is_entry_risk_approved

    decision = evidence.get("strategy_decision")
    if not isinstance(decision, dict):
        return False
    version = decision.get("metadata_version")
    if type(version) is not int or version != 2:
        return False

    normalized_action = str(action or "").strip().upper()
    if (
        normalized_action not in ("BUY CE", "BUY PE")
        or decision.get("fresh_entry_allowed") is not True
        or str(decision.get("signal_action") or "").strip().upper() != normalized_action
        or str(decision.get("lifecycle") or "").strip().upper()
            != str(lifecycle or "").strip().upper()
        or str(evidence.get("risk_assessed_action") or "").strip().upper()
            != normalized_action
        or evidence.get("fresh_entry_allowed") is not True
    ):
        return False

    authority = decision.get("entry_risk_authority")
    if (
        not is_entry_risk_approved(authority)
        or str(authority.get("action") or "").strip().upper() != normalized_action
    ):
        return False

    candidate = evidence.get("candidate_contract")
    snapshot = authority.get("snapshot")
    selected = snapshot.get("selected_contract") if isinstance(snapshot, dict) else None
    if not isinstance(candidate, dict) or not isinstance(selected, dict):
        return False

    def same_text(left, right):
        return (
            isinstance(left, str)
            and isinstance(right, str)
            and left.strip().upper() == right.strip().upper()
            and bool(left.strip())
        )

    def same_number(left, right, tolerance=0.0):
        if (
            isinstance(left, bool) or isinstance(right, bool)
            or not isinstance(left, (int, float))
            or not isinstance(right, (int, float))
        ):
            return False
        return (
            math.isfinite(float(left))
            and math.isfinite(float(right))
            and math.isclose(float(left), float(right), rel_tol=0.0, abs_tol=tolerance)
        )

    if not (
        same_text(candidate.get("symbol"), selected.get("symbol"))
        and same_text(candidate.get("symbol"), symbol)
        and same_text(candidate.get("type"), selected.get("type"))
        and same_text(candidate.get("expiry"), selected.get("expiry"))
        and same_text(candidate.get("expiry"), expiry)
        and same_text(candidate.get("type"), option_type)
        and same_number(candidate.get("strike"), selected.get("strike"))
        and same_number(candidate.get("strike"), strike)
        and same_number(candidate.get("entry_price"), selected.get("entry_price"), 0.05)
        and same_number(candidate.get("sl"), selected.get("sl"), 0.05)
        and same_number(candidate.get("t1"), selected.get("t1"), 0.05)
        and same_number(candidate.get("t2"), selected.get("t2"), 0.05)
        and same_number(candidate.get("t3"), selected.get("t3"), 0.05)
        and same_number(candidate.get("rr"), selected.get("rr"), 0.01)
        and same_number(candidate.get("lot_size"), snapshot.get("lot_size"))
    ):
        return False

    return True


def _valid_price_levels(levels, action):
    if not isinstance(levels, dict) or not levels:
        return False
    zone = levels.get("entry_zone")
    if not isinstance(zone, dict):
        return False

    low, high = zone.get("low"), zone.get("high")
    target_1, target_2 = levels.get("target_1"), levels.get("target_2")
    stop, invalidation = levels.get("stop_loss"), levels.get("invalidation_level")
    if not all(_positive_number(v) for v in (
        low, high, target_1, target_2, stop, invalidation
    )):
        return False
    if low > high:
        return False

    if action == "BUY CE":
        return stop < low <= high < target_1 < target_2
    if action == "BUY PE":
        return target_2 < target_1 < low <= high < stop
    return False


@router.get("/snapshot")
async def calls_snapshot(
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(500, ge=1, le=500),
    symbol: str = Query("ALL", min_length=1, max_length=16),
):
    """Return the latest stored opportunity observations; never generates signals."""
    selected_symbol = str(symbol or "ALL").strip().upper()
    if selected_symbol != "ALL" and selected_symbol not in VALID_INDEX_SYMBOLS:
        raise HTTPException(status_code=400, detail="Unsupported index symbol")
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        async with AsyncSessionLocal() as session:
            statement = select(OpportunityLedger).where(
                OpportunityLedger.timestamp >= cutoff.replace(tzinfo=None)
            )
            if selected_symbol != "ALL":
                statement = statement.where(OpportunityLedger.symbol == selected_symbol)
            result = await session.execute(
                statement.order_by(OpportunityLedger.timestamp.desc(), OpportunityLedger.id.desc())
                .limit(limit)
            )
            rows = list(result.scalars().all())

            latest_by_symbol = {}
            for row in rows:
                key = (row.exchange, row.segment, row.symbol)
                latest = latest_by_symbol.get(key)
                if latest is None or _utc(row.timestamp) > _utc(latest):
                    latest_by_symbol[key] = row.timestamp

            selected = [
                row for row in rows
                if _utc(row.timestamp) == _utc(
                    latest_by_symbol[(row.exchange, row.segment, row.symbol)]
                )
            ]

            opportunity_ids = [row.id for row in selected]
            outcomes_by_opportunity = {}
            if opportunity_ids:
                outcome_result = await session.execute(
                    select(CandidateForwardOutcome)
                    .where(CandidateForwardOutcome.opportunity_id.in_(opportunity_ids))
                    .order_by(CandidateForwardOutcome.horizon_minutes.asc())
                )
                for outcome in outcome_result.scalars().all():
                    outcomes_by_opportunity.setdefault(
                        outcome.opportunity_id, []
                    ).append({
                        "horizon_minutes": outcome.horizon_minutes,
                        "status": outcome.status,
                        "status_reason": outcome.status_reason,
                        "outcome_kind": outcome.outcome_kind,
                        "execution_aware_return_pct": outcome.execution_aware_return_pct,
                        "execution_aware_pnl_per_lot": outcome.execution_aware_pnl_per_lot,
                    })

        now = datetime.now(timezone.utc)
        opportunities = []
        for row in selected:
            evidence = row.evidence if isinstance(row.evidence, dict) else {}
            data_quality = row.data_quality if isinstance(row.data_quality, dict) else {}
            age_delta_seconds = (now - _utc(row.timestamp)).total_seconds()
            age_seconds = max(0, int(age_delta_seconds))
            fresh_entry_allowed = (
                evidence.get("fresh_entry_allowed") is True
                and evidence.get("candidate_contract_available") is True
                and _valid_entry_risk_authority(
                    evidence,
                    row.opportunity_action,
                    row.symbol,
                    row.lifecycle,
                    row.expiry,
                    row.strike,
                    row.option_type,
                )
                and _valid_candidate_contract(
                    evidence.get("candidate_contract"),
                    row.opportunity_action,
                    row.symbol,
                )
                and _valid_price_levels(
                    evidence.get("price_levels"), row.opportunity_action
                )
                and row.lifecycle == (
                    "CONFIRMED_CALL" if row.opportunity_action == "BUY CE"
                    else "CONFIRMED_PUT"
                )
                and row.risk_status == "APPROVED"
                and 0 <= age_delta_seconds <= 300
                and data_quality.get("market_open") is True
                and data_quality.get("spot_stale") is not True
                and row.opportunity_action in ("BUY CE", "BUY PE")
            )
            opportunities.append({
                "id": row.id,
                "timestamp": _iso(row.timestamp),
                "age_seconds": age_seconds,
                "exchange": row.exchange,
                "segment": row.segment,
                "symbol": row.symbol,
                "instrument_type": row.instrument_type,
                "direction": row.direction,
                "action": row.opportunity_action,
                "quality_score": row.quality_score,
                "confidence": row.confidence,
                "reference_price": row.reference_price,
                "expiry": row.expiry,
                "strike": row.strike,
                "option_type": row.option_type,
                "tradingsymbol": row.tradingsymbol,
                "lifecycle": row.lifecycle,
                "risk_status": row.risk_status,
                "risk_reason": row.risk_reason,
                "data_source": row.data_source,
                "data_quality": data_quality,
                "evidence": evidence,
                "invalidation": row.invalidation if isinstance(row.invalidation, dict) else {},
                "fresh_entry_allowed": fresh_entry_allowed,
                "win_probability": None,
                "outcomes": outcomes_by_opportunity.get(row.id, []),
            })

        return {
            "hours": hours,
            "count": len(opportunities),
            "opportunities": opportunities,
            "note": (
                "Read-only historical analysis. These records are not orders, "
                "fills, paper trades, or evidence of execution. Win probability "
                "is not calibrated."
            ),
        }
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Calls snapshot read failed")
        raise HTTPException(status_code=500, detail="Unable to load calls snapshot")
