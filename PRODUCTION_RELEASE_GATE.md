# OCI Production Release Gate — AI NIFTY Option Analyzer Pro

Status: **NOT APPROVED FOR DEPLOYMENT**. This file is a release checklist, not deployment authorization.

## Release candidate
- Consolidated integration PR: #27
- Candidate branch: `qa/cas2-expiry-aware-market-session-20261205`
- Candidate HEAD at this audit: `38cdd1922d5514af6df2145f90fbc35f2990809f`
- Current production host: OCI Mumbai Ubuntu 24.04 ARM
- Production repository: `/home/ubuntu/nifty`
- Production service: `nifty`, port 8000
- Production branch at last recorded audit: `v2-institutional-upgrade`
- Production HEAD at last recorded audit: `6aef2b548b8be267dce4bd66aac7fb9a664ffa23`
- Existing SQLite DB: `data/analyzer.db`

Do not substitute the separate Render `nifty-pro-qa` Blueprint path in `DEPLOYMENT.md`. This release candidate targets the existing OCI production application, not a new Render service/database.

## Current verified evidence
- PR #27 remains open and unmerged.
- Candidate HEAD is mergeable according to GitHub; this is not release approval.
- Both GitHub CI runs for candidate HEAD completed successfully:
  - PR run `47524614733`
  - Push run `47524610594`
- Each run completed the full Python test-suite step successfully.
- The test suite includes PostgreSQL integration coverage for fresh schema creation, paper-ledger persistence across engine restart, backup/restore, and concurrent uniqueness. These tests do not prove compatibility with the existing OCI SQLite database.
- Angel One SDK call spacing, shared cooldown, auth-call throttling, and foreground-over-background priority have automated tests.
- Multiple browser tabs in one app process share the app-level DataFetcher and Angel One singleton.
- Cross-process Angel One rate limiting and distributed single-flight are not implemented/verified. Keep production at one application worker/instance unless a shared distributed broker limiter is implemented and tested.

## Mandatory blockers before production deployment
1. **Existing SQLite schema compatibility:** startup uses SQLAlchemy `metadata.create_all`. It creates missing tables but does not add newly introduced columns to existing tables. No versioned migration framework or `ALTER TABLE` migration path was found in the audited repository. Compare candidate ORM metadata against a read-only schema dump of the production DB; write and test an explicit, idempotent migration for every missing column/index before deployment. Never assume fresh-Postgres CI proves this.
2. **Data-preservation rehearsal:** make a consistent SQLite backup while writes are quiesced, record SHA-256, run `PRAGMA quick_check`, and rehearse migration against a copy of the production DB. Confirm all existing ledger/outcome/history row counts and key uniqueness are preserved.
3. **Four-symbol live-data validation:** NIFTY, BANKNIFTY, FINNIFTY, and SENSEX each require real-provider checks for exchange/token mapping, expiry, lot size, spot, option chain, quote freshness, and WebSocket timestamp. Fixtures alone are insufficient. Any symbol failure blocks release.
4. **MCX/BSE scope validation:** MCX futures route coverage is analysis-only and must be smoke-tested with live provider data. MCX option quote probe is read-only, not a full options analysis engine. BSE individual F&O coverage must not be represented as validated unless a separate live test proves it.
5. **Dashboard/auth smoke test:** verify login, protected routes, dashboard navigation, Tamil UI, call tracker, and mobile/responsive layout on the actual OCI host.
6. **Paper-only safety:** verify `TRADING_MODE=paper`, `LIVE_TRADING_ENABLED=false`, `ALLOW_CRED_WRITE=0`; verify the live broker order path remains blocked. Do not place real orders.
7. **Rollback rehearsal:** confirm the pre-deploy OCI boot-volume backup and SQLite backup are available, record service restart/rollback commands, and define rollback triggers. Roll back if any core symbol, auth, DB, or dashboard check fails.

## Deployment sequence — only after separate explicit approval
1. Freeze candidate SHA and confirm latest CI is green for that exact SHA.
2. Read-only inspect production service state, process count, env names (never print secret values), disk/RAM, DB schema, and DB row counts.
3. Stop or quiesce writers only under the approved maintenance window; take and hash a consistent backup.
4. Apply the tested SQLite migration to a staging copy first; verify integrity and row-count preservation.
5. Deploy the approved candidate to OCI after NSE close on a weekday, after 15:30 IST.
6. Run authenticated dashboard and four-symbol market-data smoke checks; confirm paper-only mode and no broker order API call.
7. If any release gate fails, restore the prior code and database/volume backup using the rehearsed rollback procedure.

**No merge, deploy, restart, database migration, or production write is authorized by this document.** Each requires explicit user approval.