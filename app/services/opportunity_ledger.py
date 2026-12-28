"""Persistence for analysis opportunities, independent of entry approval.

Rows are observations, not orders, fills, or paper trades. An explicit event_key
identifies a candidate episode; absent one, identical instrument/direction/action
observations deduplicate within a UTC minute.
"""
import hashlib
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import AsyncSessionLocal
from app.models import OpportunityLedger

logger = logging.getLogger(__name__)


def _utc_naive(value):
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return datetime.now(timezone.utc).replace(tzinfo=None)
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(timezone.utc).replace(tzinfo=None)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _json_safe(value):
    try:
        return json.loads(json.dumps(value, default=str))
    except Exception:
        return {"unserializable": str(value)}


def _event_key(payload, timestamp):
    supplied = str(payload.get("event_key") or "").strip()
    if supplied:
        return supplied[:240]
    minute = timestamp.replace(second=0, microsecond=0).isoformat()
    identity = "|".join(str(payload.get(key) or "").strip().upper() for key in (
        "exchange", "segment", "symbol", "instrument_type",
        "instrument_token", "tradingsymbol", "direction", "opportunity_action",
    ))
    return hashlib.sha256(f"{identity}|{minute}".encode("utf-8")).hexdigest()


async def record_opportunity(**payload):
    """Insert one opportunity observation idempotently; never creates a trade."""
    required = ("exchange", "segment", "symbol", "instrument_type", "direction", "opportunity_action")
    if any(not str(payload.get(key) or "").strip() for key in required):
        return None

    timestamp = _utc_naive(payload.get("timestamp"))
    event_key = _event_key(payload, timestamp)
    try:
        quality_score = float(payload.get("quality_score") or 0)
    except (TypeError, ValueError, OverflowError):
        quality_score = 0.0
    try:
        confidence = float(payload.get("confidence") or 0)
    except (TypeError, ValueError, OverflowError):
        confidence = 0.0
    values = {
        "event_key": event_key,
        "timestamp": timestamp,
        "exchange": str(payload["exchange"]).upper().strip(),
        "segment": str(payload["segment"]).upper().strip(),
        "symbol": str(payload["symbol"]).upper().strip(),
        "instrument_type": str(payload.get("instrument_type") or "UNKNOWN").upper(),
        "instrument_token": str(payload["instrument_token"]) if payload.get("instrument_token") is not None else None,
        "tradingsymbol": payload.get("tradingsymbol"),
        "direction": str(payload["direction"]).upper().strip(),
        "opportunity_action": str(payload["opportunity_action"]).upper().strip(),
        "quality_score": quality_score,
        "confidence": confidence,
        "reference_price": payload.get("reference_price"),
        "expiry": payload.get("expiry"),
        "strike": payload.get("strike"),
        "option_type": payload.get("option_type"),
        "lifecycle": str(payload.get("lifecycle") or "WATCH").upper(),
        "risk_status": str(payload.get("risk_status") or "UNASSESSED").upper(),
        "risk_reason": payload.get("risk_reason"),
        "data_source": payload.get("data_source"),
        "data_quality": _json_safe(payload.get("data_quality") or {}),
        "evidence": _json_safe(payload.get("evidence") or {}),
        "invalidation": _json_safe(payload.get("invalidation") or {}),
    }
    try:
        async with AsyncSessionLocal() as db:
            existing = await db.execute(
                select(OpportunityLedger).where(
                    OpportunityLedger.event_key == event_key
                ).limit(1)
            )
            row = existing.scalar_one_or_none()
            if row is not None:
                return {"id": row.id, "event_key": event_key, "duplicate": True}
            row = OpportunityLedger(**values)
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return {"id": row.id, "event_key": event_key, "duplicate": False}
    except IntegrityError:
        try:
            async with AsyncSessionLocal() as db:
                existing = await db.execute(
                    select(OpportunityLedger).where(
                        OpportunityLedger.event_key == event_key
                    ).limit(1)
                )
                row = existing.scalar_one_or_none()
                if row is not None:
                    return {"id": row.id, "event_key": event_key, "duplicate": True}
        except Exception:
            logger.exception("Opportunity duplicate recovery failed")
        return None
    except Exception:
        logger.exception("Opportunity ledger write failed for %s", event_key)
        return None


async def list_opportunities(*, days=15, exchange=None, segment=None, symbol=None,
                             index_only=False, risk_status=None, limit=200):
    """Read-only, newest-first opportunity history; separate from paper outcomes."""
    from datetime import timedelta
    from sqlalchemy import and_
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=int(days))
    filters = [OpportunityLedger.timestamp >= cutoff]
    if index_only:
        filters.append(OpportunityLedger.symbol.in_(("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")))
    for column, value in (
        (OpportunityLedger.exchange, exchange),
        (OpportunityLedger.segment, segment),
        (OpportunityLedger.symbol, symbol),
        (OpportunityLedger.risk_status, risk_status),
    ):
        if value:
            filters.append(column == str(value).strip().upper())
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(OpportunityLedger)
            .where(*filters)
            .order_by(OpportunityLedger.timestamp.desc(), OpportunityLedger.id.desc())
            .limit(max(1, min(int(limit), 500)))
        )
        rows = result.scalars().all()
        return {
            "days": int(days),
            "count": len(rows),
            "opportunities": [
                {
                    "id": row.id,
                    "timestamp": row.timestamp.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z"),
                    "exchange": row.exchange,
                    "segment": row.segment,
                    "symbol": row.symbol,
                    "instrument_type": row.instrument_type,
                    "instrument_token": row.instrument_token,
                    "tradingsymbol": row.tradingsymbol,
                    "direction": row.direction,
                    "action": row.opportunity_action,
                    "quality_score": row.quality_score,
                    "confidence": row.confidence,
                    "reference_price": row.reference_price,
                    "expiry": row.expiry,
                    "strike": row.strike,
                    "option_type": row.option_type,
                    "lifecycle": row.lifecycle,
                    "risk_status": row.risk_status,
                    "risk_reason": row.risk_reason,
                    "data_source": row.data_source,
                    "data_quality": row.data_quality or {},
                    "evidence": row.evidence or {},
                    "invalidation": row.invalidation or {},
                }
                for row in rows
            ],
            "note": "Analysis opportunities only. These rows are not orders, fills, paper trades, or evidence of execution.",
        }
