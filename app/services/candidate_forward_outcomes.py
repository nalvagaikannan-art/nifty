"""Forward observations for all captured opportunity candidates.

This is a research replay only. It never creates orders, fills, or trades.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError

from app.database import AsyncSessionLocal
from app.models import (
    CandidateForwardOutcome,
    MarketData,
    OpportunityLedger,
    OptionQuoteHistory,
)
from app.services.forward_paper_outcomes import (
    OUTCOME_HORIZONS_MINUTES,
    OPTION_TOLERANCE_MINUTES,
    SPOT_TOLERANCE_MINUTES,
    _execution_metrics,
    _nearest_before_or_after,
    _positive,
    _session_valid,
    _cash_close_utc,
    _valid_bid_ask,
)
from app.utils.expiry import canonical_expiry, expiry_matches

logger = logging.getLogger(__name__)

MAX_CANDIDATES_PER_PASS = 500
# Bound the lifetime of write transactions during historical grading.
MAX_CANDIDATES_PER_TRANSACTION = 10
MAX_QUOTES_PER_CONTRACT = 20000
_FINAL_STATUSES = {
    "matured",
    "matured_partial",
    "matured_no_data",
    "unavailable",
    "session_unavailable",
    "invalid_event_timestamp",
}


def _utc_naive(value):
    if isinstance(value, datetime):
        stamp = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if stamp.tzinfo is not None:
        return stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp


def _dict(value):
    return value if isinstance(value, dict) else {}


def _offset_seconds(stamp, target):
    return round((stamp - target).total_seconds(), 3)


def _spot_direction_factor(action):
    return {
        "BUY CE": 1,
        "SELL PE": 1,
        "BUY PE": -1,
        "SELL CE": -1,
    }.get(action)


async def _create_outcome(db, opportunity, horizon):
    event_ts = _utc_naive(opportunity.timestamp)
    if event_ts is None:
        return None

    valid, target_ts, _close_ts, reason = _session_valid(
        event_ts, horizon, opportunity
    )
    action = str(opportunity.opportunity_action or "WAIT").upper()
    outcome = CandidateForwardOutcome(
        opportunity_id=opportunity.id,
        symbol=opportunity.symbol,
        action=action,
        horizon_minutes=horizon,
        event_timestamp=event_ts,
        target_timestamp=target_ts,
        outcome_kind="SPOT_ONLY" if action == "WAIT" else "OPTION_REPLAY",
        status="pending" if valid else "session_unavailable",
        status_reason=reason,
        spot_entry_price=_positive(opportunity.reference_price),
    )

    evidence = _dict(opportunity.evidence)
    contract = _dict(evidence.get("candidate_contract"))
    if action != "WAIT":
        outcome.contract_symbol = (
            contract.get("tradingsymbol") or opportunity.tradingsymbol
        )
        outcome.expiry = (
            contract.get("expiry") or opportunity.expiry
        )
        outcome.strike = contract.get("strike") or opportunity.strike
        outcome.option_type = (
            contract.get("type") or opportunity.option_type
        )
        outcome.entry_source = contract.get("price_source")
        outcome.option_quote_source = contract.get("price_source")
        outcome.option_entry_ltp = _positive(contract.get("ltp"))
        outcome.option_entry_bid = _positive(contract.get("bid"))
        outcome.option_entry_ask = _positive(contract.get("ask"))
        outcome.details = {
            "lot_size": contract.get("lot_size"),
            "candidate_score": evidence.get("candidate_score"),
            "risk_status": opportunity.risk_status,
            "risk_reason": opportunity.risk_reason,
            "quote_timestamp_semantics": (
                "Entry values are frozen candidate snapshot values; "
                "target recorded_at is database capture time."
            ),
        }
        bid, ask = _valid_bid_ask(
            outcome.option_entry_bid, outcome.option_entry_ask
        )
        if (
            not contract
            or not outcome.expiry
            or _positive(outcome.strike) is None
            or outcome.option_type not in ("CE", "PE")
            or not outcome.entry_source
            or bid is None
            or ask is None
        ):
            outcome.status = "unavailable"
            outcome.status_reason = "candidate_contract_or_entry_quote_unavailable"
    else:
        outcome.details = {
            "note": "WAIT is descriptive spot movement only; no option win/loss."
        }

    try:
        # Isolate a concurrent duplicate without rolling back prior work.
        async with db.begin_nested():
            db.add(outcome)
            await db.flush()
    except IntegrityError:
        return None
    return outcome


async def _load_target_spot(db, outcome):
    target = outcome.target_timestamp
    start = target - timedelta(minutes=SPOT_TOLERANCE_MINUTES)
    end = target + timedelta(minutes=SPOT_TOLERANCE_MINUTES)
    derivative_valid, _target, derivative_close, _reason = _session_valid(
        outcome.event_timestamp,
        outcome.horizon_minutes,
        outcome,
    )
    if not derivative_valid:
        return
    cash_close = _cash_close_utc(outcome.event_timestamp)
    end = min(end, derivative_close, cash_close)
    if end < start:
        return
    result = await db.execute(
        select(MarketData)
        .where(
            MarketData.symbol == outcome.symbol,
            MarketData.timestamp > outcome.event_timestamp,
            MarketData.timestamp >= start,
            MarketData.timestamp <= end,
        )
        .order_by(MarketData.timestamp.asc())
        .limit(5000)
    )
    rows = result.scalars().all()
    item, stamp = _nearest_before_or_after(
        rows, target, outcome.event_timestamp,
        lambda row: row.timestamp,
    )
    if item is None or abs((stamp - target).total_seconds()) > SPOT_TOLERANCE_MINUTES * 60:
        return
    entry = _positive(outcome.spot_entry_price)
    target_price = _positive(item.price)
    if entry is None or target_price is None:
        return
    raw = (target_price - entry) / entry * 100.0
    outcome.spot_target_price = target_price
    outcome.spot_target_observed_at = stamp
    outcome.spot_target_offset_seconds = _offset_seconds(stamp, target)
    outcome.spot_return_pct = raw
    factor = _spot_direction_factor(outcome.action)
    if factor is not None:
        outcome.spot_directional_return_pct = raw * factor


async def _load_target_option(db, outcome):
    expiry_value = canonical_expiry(outcome.expiry)
    derivative_valid, _target, close_utc, _reason = _session_valid(
        outcome.event_timestamp,
        outcome.horizon_minutes,
        outcome,
    )
    if not derivative_valid:
        return
    option_end = min(
        outcome.target_timestamp
        + timedelta(minutes=OPTION_TOLERANCE_MINUTES),
        close_utc,
    )
    option_start = max(
        outcome.target_timestamp
        - timedelta(minutes=OPTION_TOLERANCE_MINUTES),
        outcome.event_timestamp,
    )
    if option_end < option_start:
        return

    result = await db.execute(
        select(OptionQuoteHistory)
        .where(
            OptionQuoteHistory.symbol == outcome.symbol,
            expiry_matches(OptionQuoteHistory.expiry, expiry_value),
            OptionQuoteHistory.strike == float(outcome.strike),
            func.upper(OptionQuoteHistory.option_type) == outcome.option_type.upper(),
            OptionQuoteHistory.quote_source == outcome.entry_source,
            OptionQuoteHistory.recorded_at > outcome.event_timestamp,
            OptionQuoteHistory.recorded_at >= option_start,
            OptionQuoteHistory.recorded_at <= option_end,
        )
        .order_by(OptionQuoteHistory.recorded_at.asc())
        .limit(MAX_QUOTES_PER_CONTRACT)
    )
    rows = result.scalars().all()
    # Execution-aware replay requires a valid, uncrossed bid/ask.
    # Skip invalid nearest snapshots so a valid nearby quote can be selected.
    rows = [
        row for row in rows
        if _valid_bid_ask(row.bid, row.ask)[0] is not None
    ]
    outcome.option_quote_count = len(rows)
    item, stamp = _nearest_before_or_after(
        rows, outcome.target_timestamp, outcome.event_timestamp,
        lambda row: row.recorded_at,
    )
    if item is None:
        return
    if abs((stamp - outcome.target_timestamp).total_seconds()) > OPTION_TOLERANCE_MINUTES * 60:
        return
    bid, ask = _valid_bid_ask(item.bid, item.ask)
    if bid is None or ask is None:
        return

    outcome.option_target_ltp = _positive(item.last_price)
    outcome.option_target_bid = bid
    outcome.option_target_ask = ask
    outcome.option_target_recorded_at = stamp
    outcome.option_target_offset_seconds = _offset_seconds(
        stamp, outcome.target_timestamp
    )
    outcome.option_quote_source = item.quote_source

    entry_bid, entry_ask = _valid_bid_ask(
        outcome.option_entry_bid, outcome.option_entry_ask
    )
    if entry_bid is None or entry_ask is None:
        return

    if outcome.option_entry_ltp and outcome.option_target_ltp:
        outcome.premium_raw_return_pct = (
            (outcome.option_target_ltp - outcome.option_entry_ltp)
            / outcome.option_entry_ltp * 100.0
        )

    factor = 1 if outcome.action.startswith("BUY") else -1
    if outcome.premium_raw_return_pct is not None:
        outcome.premium_action_adjusted_return_pct = (
            outcome.premium_raw_return_pct * factor
        )

    lot = _dict(outcome.details).get("lot_size")
    adjusted, pnl = _execution_metrics(
        outcome.action,
        entry_bid, entry_ask,
        bid, ask,
        lot,
    )
    outcome.execution_aware_return_pct = adjusted
    outcome.execution_aware_pnl_per_lot = pnl


async def _grade_outcome(db, outcome, now):
    if outcome.status in _FINAL_STATUSES:
        return False
    if now < outcome.target_timestamp + timedelta(
        minutes=OPTION_TOLERANCE_MINUTES
    ):
        return False

    outcome.last_evaluated_at = now
    await _load_target_spot(db, outcome)
    if outcome.action == "WAIT":
        outcome.status = (
            "matured" if outcome.spot_target_price is not None
            else "matured_no_data"
        )
        outcome.status_reason = (
            "spot_observation_only_no_win_loss_label"
            if outcome.spot_target_price is not None
            else "no_spot_observation_within_tolerance"
        )
        return True

    await _load_target_option(db, outcome)
    if outcome.execution_aware_return_pct is not None:
        outcome.status = "matured"
        outcome.status_reason = "same_contract_same_source_quote_replay"
    else:
        outcome.status = "matured_no_data"
        outcome.status_reason = "no_valid_same_contract_same_source_target_quote"
    return True

def _locked_pending_outcomes_stmt(limit=MAX_CANDIDATES_PER_TRANSACTION):
    """Select one transaction-sized pending batch without worker overlap."""
    return (
        select(CandidateForwardOutcome)
        .where(CandidateForwardOutcome.status == "pending")
        .order_by(
            CandidateForwardOutcome.target_timestamp.asc(),
            CandidateForwardOutcome.id.asc(),
        )
        .limit(max(1, min(int(limit), MAX_CANDIDATES_PER_TRANSACTION)))
        .with_for_update(skip_locked=True)
    )


async def process_candidate_forward_outcomes(
    *, now=None, limit=MAX_CANDIDATES_PER_PASS
):
    """Create candidate rows first, then grade them in bounded transactions.

    Historical quote reads are deliberately separated from outcome creation.
    Grading uses no_autoflush so quote-history SELECTs do not trigger writes.
    """
    now = _utc_naive(now or datetime.now(timezone.utc))
    stats = {
        "opportunities_seen": 0,
        "outcomes_created": 0,
        "outcomes_graded": 0,
        "errors": 0,
        "transactions_committed": 0,
    }

    async with AsyncSessionLocal() as db:
        batch_limit = max(1, min(int(limit), MAX_CANDIDATES_PER_PASS))
        has_any_outcome = exists(
            select(1).where(
                CandidateForwardOutcome.opportunity_id == OpportunityLedger.id
            )
        )
        has_pending_outcome = exists(
            select(1).where(
                CandidateForwardOutcome.opportunity_id == OpportunityLedger.id,
                CandidateForwardOutcome.status == "pending",
            )
        )

        # Phase 1: create missing horizon rows only. No historical quote
        # reads are performed while these write transactions are open.
        new_result = await db.execute(
            select(OpportunityLedger)
            .where(~has_any_outcome)
            .order_by(OpportunityLedger.timestamp.asc(), OpportunityLedger.id.asc())
            .limit(batch_limit)
        )
        pending_result = await db.execute(
            select(OpportunityLedger)
            .where(has_pending_outcome)
            .order_by(OpportunityLedger.timestamp.asc(), OpportunityLedger.id.asc())
            .limit(batch_limit)
        )
        by_id = {
            row.id: row
            for row in [
                *new_result.scalars().all(),
                *pending_result.scalars().all(),
            ]
        }
        opportunities = list(by_id.values())
        stats["opportunities_seen"] = len(opportunities)

        candidates_in_transaction = 0
        for opportunity in opportunities:
            for horizon in OUTCOME_HORIZONS_MINUTES:
                existing_result = await db.execute(
                    select(CandidateForwardOutcome.id).where(
                        CandidateForwardOutcome.opportunity_id == opportunity.id,
                        CandidateForwardOutcome.horizon_minutes == horizon,
                    ).limit(1)
                )
                if existing_result.scalar_one_or_none() is not None:
                    continue
                outcome = await _create_outcome(db, opportunity, horizon)
                if outcome is not None:
                    stats["outcomes_created"] += 1

            candidates_in_transaction += 1
            if candidates_in_transaction >= MAX_CANDIDATES_PER_TRANSACTION:
                await db.commit()
                stats["transactions_committed"] += 1
                candidates_in_transaction = 0

        if candidates_in_transaction:
            await db.commit()
            stats["transactions_committed"] += 1

        # Phase 2: read pending outcomes and their market observations, then
        # flush graded state only after the quote reads for each small chunk.
        # Fetch and commit one locked transaction-sized batch at a time.
        # Never hold locks for rows that will be processed after a commit.
        while True:
            pending_outcomes_result = await db.execute(
                _locked_pending_outcomes_stmt()
            )
            pending_outcomes = pending_outcomes_result.scalars().all()
            if not pending_outcomes:
                break

            graded_in_batch = 0
            for outcome in pending_outcomes:
                with db.no_autoflush:
                    graded = await _grade_outcome(db, outcome, now)
                if graded:
                    stats["outcomes_graded"] += 1
                    graded_in_batch += 1

            if graded_in_batch:
                await db.commit()
                stats["transactions_committed"] += 1

            # Pending rows are ordered by target time. If this oldest batch
            # contains an immature row, later rows cannot be mature yet.
            if graded_in_batch < len(pending_outcomes):
                break

    return stats
