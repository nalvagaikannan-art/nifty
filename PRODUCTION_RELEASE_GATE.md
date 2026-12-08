# OCI Production Release Gate — AI NIFTY Option Analyzer Pro

Status: **NOT APPROVED FOR DEPLOYMENT**. This file is a release checklist, not deployment authorization.

## Current release candidate (2026-12-08)
- Consolidated integration PR: #29 — **merged** into `qa/integration-merge-candidate-20261204`
- Candidate branch: `qa/integration-merge-candidate-20261204`
- Merge commit / current candidate SHA: `3428d859bb9f752e7cd037ce8b5b48b9e8d85ede`
- PR #29 source head before merge: `4cea529ed5ef1c3e7f66ab7776cd848c5f4907d3`
- Merge time: 2026-12-08 11:56:56 UTC
- Merge-commit GitHub Actions run: `48054693177` — **completed successfully**; Python test suite job completed successfully and all 17 workflow steps passed.
- CI run: https://github.com/nalvagaikannan-art/nifty/actions/runs/48054693177
- This is the QA integration candidate branch, **not Production/main**.
- Earlier 2026-12-05 candidate `76072ca35bb36b0d3cf3b01b8ac705bd6bc0de23` and PR #27 are historical audit references only.
- Current production host: OCI Mumbai Ubuntu 24.04 ARM
- Production repository: `/home/ubuntu/nifty`
- Production service: `nifty`, port 8000
- Production branch at last recorded audit: `v2-institutional-upgrade`
- Production HEAD at last recorded audit: `6aef2b548b8be267dce4bd66aac7fb9a664ffa23`
- Existing SQLite DB: `data/analyzer.db`

Do not substitute the separate Render `nifty-pro-qa` Blueprint path in `DEPLOYMENT.md`. This release candidate targets the existing OCI production application, not a new Render service/database.

## Current verified evidence (2026-12-08)
- PR #29 is merged into the QA integration candidate branch; it has **not** been deployed to OCI Production.
- The merge commit `3428d859bb9f752e7cd037ce8b5b48b9e8d85ede` passed GitHub Actions run `48054693177` (Python test suite job: success; all 17 workflow steps: success).
- The earlier 2026-12-05 CI runs and PR #27 details below are retained as historical evidence, not the current candidate status.
- CI success proves the automated test suite for this commit; it does not replace production-database rehearsal, live-provider validation, authenticated host smoke tests, or rollback rehearsal.
- The documentation-only commit `602018cb` updates this release gate; it does not change application code.
- The ORM diff in PR #27 adds four new tables (`shadow_paper_outcomes`, `daily_closing_reports`, `futures_candles`, `opportunity_ledger`) and does not modify columns on existing ORM tables. Startup `metadata.create_all` can create missing tables and their indexes, but it does not migrate changed columns on an existing table. Therefore no column migration is currently evidenced by the PR model diff; still rehearse creation of these new tables against a copy of the actual production DB before release.
- PostgreSQL CI tests cover fresh schema creation, persistence across engine restart, backup/restore, and concurrency. They do not prove SQLite-specific behavior on the existing OCI database.
- Angel One SDK call spacing, shared cooldown, auth-call throttling, and foreground-over-background priority have automated tests.
- Multiple browser tabs in one app process share the app-level DataFetcher and Angel One singleton.
- Cross-process Angel One rate limiting and distributed single-flight are not implemented/verified. Keep production at one application worker/instance unless a shared distributed broker limiter is implemented and tested.

## Mandatory blockers before production deployment
1. **SQLite production-copy rehearsal:** take a consistent copy of the current DB, run the candidate startup schema initializer against the copy, confirm the four new tables and indexes are created, run `PRAGMA quick_check`, and compare all existing ledger/outcome/history row counts and key uniqueness before/after. Stop if any existing table/column differs unexpectedly.
2. **Data-preservation backup:** at the approved maintenance window, quiesce writers, take a consistent SQLite backup, record SHA-256, run `PRAGMA quick_check`, and retain the existing OCI boot-volume backup. Do not overwrite or discard the original DB.
3. **Four-symbol live-data validation:** NIFTY, BANKNIFTY, FINNIFTY, and SENSEX each require real-provider checks for exchange/token mapping, expiry, lot size, spot, option chain, quote freshness, and WebSocket timestamp. Fixtures alone are insufficient. Any symbol failure blocks release.
4. **MCX/BSE scope validation:** MCX futures routes are read-only analysis and opportunity logging; MCX OPTFUT is only a read-only quote probe, not a full options analysis engine. There is no BSE-specific analysis router in the audited app route registration, so BSE individual F&O analysis must be shown as unavailable/not validated (never as a working call engine). Validate actual MCX contracts and candles against live provider data before advertising MCX coverage.
5. **Dashboard/auth smoke test:** the current auth layer is HTTP Basic Auth, not a custom login form. Verify browser credential challenge, valid/invalid credentials, protected routes, dashboard navigation, Tamil UI, Call Tracker, and responsive layout on the actual OCI host.
6. **Paper-only safety:** verify `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`; confirm `order_executor._is_live()` rejects live configuration and `_angel_place()` fails closed before any broker SDK call. The audited settings/code do not define an `ALLOW_CRED_WRITE` control, so do not rely on that variable. Do not place real orders.
7. **Rollback rehearsal:** confirm the pre-deploy OCI boot-volume backup and SQLite backup are available, record service restart/rollback commands, and define rollback triggers. Roll back if any core symbol, auth, DB, or dashboard check fails.

## Deployment sequence — only after separate explicit approval
1. Freeze candidate SHA and confirm latest CI is green for that exact SHA.
2. Read-only inspect production service state, process count, env names (never print secret values), disk/RAM, DB schema, and DB row counts.
3. Stop or quiesce writers only under the approved maintenance window; take and hash a consistent backup.
4. Rehearse candidate startup schema initialization on a copy of production SQLite; verify integrity and row-count preservation.
5. Deploy the approved candidate to OCI after NSE close on a weekday, after 15:30 IST.
6. Run authenticated dashboard and four-symbol market-data smoke checks; confirm paper-only mode and no broker order API call.
7. If any release gate fails, restore the prior code and database/volume backup using the rehearsed rollback procedure.

**No merge, deploy, restart, database schema initialization on production, or production write is authorized by this document.** Each requires explicit user approval.

## Dashboard authentication and four-index code audit (2026-12-05)
- Added automated middleware coverage in `tests/test_health_check_qa.py` for public `/healthz`, production fail-closed behavior when credentials are absent, missing Basic Auth challenge, valid credentials, and malformed/wrong credentials.
- Latest test commit: `84b20d2211eeceaad59b9b45047790f5b97d779d`. GitHub Actions push run `47525592916` and PR run `47525596456` were both **in progress** at audit time; do not mark this commit green until both complete successfully.
- Dashboard UI uses Tamil document language, viewport metadata, skip link, and responsive styles. The global navigation is intentionally hidden on the light dashboard root; the dashboard provides its own header. Browser/real-host rendering, protected-route navigation, and actual credential challenge remain unverified until an OCI smoke test is explicitly authorized.
- Code-level index map: NIFTY/BANKNIFTY/FINNIFTY use NSE spot and NFO derivatives; SENSEX uses BSE spot and BFO derivatives. These are configured constants, not proof of live token availability.
- Angel One option-chain lot size is derived from the selected expiry's instrument-master rows; it is exposed only when all selected CE/PE rows agree on one positive `lotsize`, otherwise zero. This avoids a hardcoded/guessed lot size.
- Expiry selection normalizes date formats, filters expired contracts, selects the nearest valid expiry by default, and falls back to nearest valid expiry if a requested expiry is unavailable. That fallback is logged; the UI must make the actually selected expiry visible to avoid a silent mismatch.
- No live-provider verification has been performed for the four indices in this audit. NIFTY, BANKNIFTY, FINNIFTY, and especially SENSEX BFO remain mandatory live validation gates. Do not treat code mapping or fixtures as provider validation.


## SQLite startup schema rehearsal and latest CI (2026-12-05)
- Candidate HEAD: `76072ca35bb36b0d3cf3b01b8ac705bd6bc0de23`.
- Added `test_real_sqlite_schema_initialization_preserves_existing_rows_and_is_idempotent` using a disposable temporary SQLite file and the real application SQLAlchemy metadata/startup initializer.
- The test verifies an existing `daily_signal_ledger` row remains present, existing table columns remain unchanged, the four newly introduced tables are created, `PRAGMA quick_check` returns `ok`, and a second initialization remains idempotent.
- GitHub Actions push run #427 (`47526040229`) and PR run #428 (`47526044072`) both completed successfully for application code HEAD `76072ca35bb36b0d3cf3b01b8ac705bd6bc0de23`; both full Python test-suite steps passed **869 tests, 0 failed, 1 upstream warning** (Google API Core Python 3.11 support notice). Both workflow jobs completed successfully. The subsequent release-gate documentation-only commit does not change application code.
- **Scope limitation:** this is a synthetic disposable SQLite-file rehearsal. The actual 3.35-GB production database backup has not been opened or tested by this candidate. Mandatory blocker #1 remains open until an offline rehearsal is completed against a verified copy of the actual production backup. No production database or service was accessed or changed.


## Offline SQLite production-copy rehearsal tool (2026-12-05)
- Added `scripts/verify_sqlite_release_copy.py` to the consolidated PR branch. It opens the supplied backup in SQLite read-only mode, checks source integrity and SHA-256, makes a separate temporary clone with SQLite's backup API, and runs the actual candidate startup schema initializer only against that clone.
- It compares critical ledger/outcome/history row counts before and after, checks daily ledger-key uniqueness, confirms existing schema objects and existing table column definitions are preserved, and verifies the four candidate tables and their declared indexes.
- The script requires at least 1.25x the backup size plus 512 MiB free in the selected workspace and refuses a non-empty WAL sidecar. It deletes its temporary clone when finished. The original backup is never used as the initializer target.
- **Not yet executed against the actual current Production database backup.** The older 2026-12-04 local backup is stale and cannot satisfy the current data-preservation release gate. This does not change the release gate status.
- The script is included in the consolidated candidate and the merged candidate's full CI run `48054693177` passed. That CI result does not constitute a rehearsal against the live 3.6-GB Production database.


## Latest merge and release-gate reconciliation (2026-12-08)
- PR #29, “Release: institutional NIFTY analyzer integration”, was merged into the QA candidate branch `qa/integration-merge-candidate-20261204`; merge commit `3428d859bb9f752e7cd037ce8b5b48b9e8d85ede`.
- Merge commit CI run `48054693177` completed successfully on 2026-12-08 11:58:47 UTC. The Python test suite job and all 17 workflow steps reported success.
- This updates the candidate identity and CI evidence only. It does not mean the candidate is approved for Production.
- Production remains the existing OCI application at `/home/ubuntu/nifty`, service `nifty`; Production branch/worktree and SQLite database have not been modified by this merge or this documentation update.
- The current Production database is approximately 3.6 GB. The available Windows C: and E: free space and Production root free space are insufficient for the release script's required 1.25x-plus-512-MiB workspace. The 2026-12-04 local SQLite backup and OCI boot-volume backup are historical only; neither is a current 2026-12-08 database backup.
- Do not create a full temporary SQLite clone on the Production root disk or `/dev/shm`; do not delete existing backups or application data to make room. A safe current consistent backup and offline rehearsal path remains to be established.
- Outstanding mandatory gates remain: current consistent DB backup and SQLite copy rehearsal; real-provider validation for NIFTY/BANKNIFTY/FINNIFTY/SENSEX; live MCX contract/candle validation and explicit BSE scope; actual OCI Basic Auth/dashboard/Tamil UI/Call Tracker smoke; paper-only fail-closed verification on the candidate; and rollback rehearsal.
- **Release status remains NOT APPROVED FOR DEPLOYMENT.** No OCI deployment, service restart, Production schema initialization, or Production write is authorized by this update.


## Exact merge-commit test result (2026-12-08)
- Retrieved the completed job log for workflow run `48054693177`, job `147437057799` (“Python test suite”).
- Exact pytest result on merge commit `3428d859bb9f752e7cd037ce8b5b48b9e8d85ede`: **882 passed, 1 warning in 30.98 seconds**.
- The pytest warning is the unset `asyncio_default_fixture_loop_scope` configuration in `pytest-asyncio`; the log also reports Google's Python 3.11 support lifecycle notice for `google.api_core`. GitHub runner actions emitted Node.js 20 deprecation notices.
- These are maintenance warnings, not test failures. Track explicit pytest-asyncio fixture-loop configuration, supported Python runtime planning, and GitHub Actions Node 24-compatible action upgrades separately. Do not silently count warnings as failures or treat them as production validation.
