# Unified Application Worktree — Source of Truth

**Status:** active integration worktree  
**Canonical branch:** `unified-app-worktree`  
**Repository:** `nalvagaikannan-art/nifty`  
**Base branch snapshot:** `nifty-pro-qa` at `9469c3257afef1f1c8d38a1d5c8934a1823fafdb` (2026-12-04 05:35:24 UTC)  
**Production branch:** `v2-institutional-upgrade` (protected from direct edits)

## Non-negotiable workflow

1. This is the single continuing integration worktree. Do not create per-task/per-day feature branches or parallel product branches.
2. Bring existing work into this tree; do not restart completed work or recreate modules already present.
3. All new application changes, integration fixes, and tests are made here in coherent commits.
4. Keep one FastAPI application and one deployment artifact. NIFTY-family and MCX are modules/workspaces inside that application, not separate apps.
5. Never merge to the production branch, deploy, restart production, or enable broker execution without explicit user approval.
6. Before every change: inspect the existing implementation and tests. After every change: run focused tests, then the full suite when feasible; record actual results.
7. Preserve production data, secrets, and uncommitted production work. No reset, clean, force-push, or destructive database operation.

## Existing integrated baseline

The base snapshot includes the prior QA work (205 commits ahead of the production branch at the time of setup), including:
- NIFTY-family market data, decision/risk analysis, option-chain and dashboard work.
- Historical collection, decision trace, forward/shadow paper outcomes.
- Pro workspace, paper order ledger, risk/kill-switch scaffolding.
- MCX contract catalogue/resolution, MCX quote probing, commodity feed, and MCX futures analysis.
- API/template/browser regression and CI test additions.

This inventory is not a claim that every feature is production-ready. Each area must be verified against implementation, runtime data, and tests.

## Known gaps already evidenced

- MCX analysis exists, but a dedicated MCX broker order-placement flow is not integrated.
- `app/services/order_executor.py` is explicitly paper-only; its Angel One live-order path rejects before broker access.
- The current Pro routes constrain the NSE Pro overview/order flow to NIFTY, BANKNIFTY, FINNIFTY, and SENSEX. MCX is not wired into that order flow.
- MCX futures analysis returns `execution_enabled: false`.
- QA branch has not thereby become Production; deployment is a separate, approval-gated release.

## Integration sequence

### A. Establish one application spine
- Confirm the single FastAPI app startup, route registration, auth, DB lifecycle, configuration, and one UI navigation shell.
- Map every existing page/API/service to its owner and remove duplicate/competing paths only after tests prove safe.

### B. Verify live data contracts
- NIFTY-family: Angel One primary, Zerodha fallback; freshness/source gates; option-chain and MTF correctness.
- MCX: Angel One instrument master, contract/expiry/lot/tick resolution, quote/candle source, exchange session and freshness.
- Never let fixtures/replay data masquerade as live data.

### C. Complete MCX as an integrated module
- Unified MCX workspace, instrument/contract selection, futures and options catalogue where supported, quote/candle health, analysis, risk, preview, paper ledger, and outcomes.
- Add MCX order lifecycle only through a dedicated, tested adapter with exchange/product/quantity/tick/lot/margin/market-hours checks, idempotency, audit trail, and kill switch.
- Default to paper mode. Real broker routing remains disabled unless separately and explicitly approved; do not infer approval from this worktree request.

### D. Unified risk and order lifecycle
- One shared risk policy with instrument-specific contract rules.
- Preview -> validate -> paper order -> status/reconciliation -> outcome tracking.
- No client-trusted prices or contract identifiers; server-side re-resolution required.

### E. Release gate
- Full Python and browser suites pass.
- Live-session evidence exists for every supported instrument family.
- No stale/replay data presented as live.
- DB migration/backup/rollback and health checks are documented.
- One reviewed integration release to production, only after explicit approval.


## Verified integration progress — 2026-12-04

- Added `app/api/routes/mcx.py` and mounted it in the existing FastAPI application at `/api/mcx`.
- Integrated endpoints:
  - `GET /api/mcx/catalog`
  - `GET /api/mcx/futures/{commodity}/contracts`
  - `GET /api/mcx/futures/{commodity}/analysis`
  - `GET /api/mcx/options/{commodity}/quote-probe` (one-pair read-only probe)
- Added `tests/test_mcx_routes.py` for catalog, contracts, futures analysis, read-only option quote probe, and invalid commodity paths.
- Enabled the existing Python and browser CI workflows on this canonical integration branch.
- GitHub Actions on the integration branch: full Python suite **771 passed**; browser regression **7 passed**.
- These are CI fixture/integration tests. They do not prove live MCX account connectivity, live quote freshness, broker order routing, or production readiness.
- No broker order API is called by the new routes. MCX order placement remains unimplemented and paper/live execution remains disabled.
- No production merge, deployment, or restart was performed.

## Current rule

Do not spend time creating more branches or repeatedly auditing already verified work. Continue implementation and integration in this worktree, updating this document only when the verified state changes.
