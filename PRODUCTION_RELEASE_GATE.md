# OCI Production Release Gate — AI NIFTY Option Analyzer Pro

Status: **NOT APPROVED FOR DEPLOYMENT**. This file is a release checklist, not deployment authorization.

## Current V2 status — 2026-12-28

- Integration branch: `v2-institutional-upgrade`.
- Current V2 HEAD at this review: `4f0e88650c445b3617e37cc15a9a2133f2df5e7f` (PR #104 squash merge).
- PRs #89–#97 and #99–#104 are merged into V2. PR #97 adds encrypted local Angel One credential storage, authenticated Settings updates without writing `.env`, SmartAPI SDK log redaction, broker-error classification, and safe MCX quote diagnostics. PR #99 ports the distinct bounded MCX retry after successful invalid/expired-session recovery; it retries the exact verified MCX quote once only after successful recovery and through the shared throttle.
- PR #103, “feat: add unified ALL INDEX views (#102)”, is merged. It adds a unified NIFTY/BANKNIFTY/FINNIFTY/SENSEX overview across Dashboard, Call Tracker, and Accuracy while retaining each single-index deep dive. Accuracy comparison reads persisted Daily Closing Reports without expensive recomputation. Its exact merge-commit push CI run [#714](https://github.com/nalvagaikannan-art/nifty/actions/runs/52257498842) passed on SHA `7b55d02cc17957da3f863924597b6d5dab62fede`: **1,126 passed, 0 failed, 1 warning**.
- PR #104, “fix: enforce ALL INDEX scope in Call Tracker opportunities”, is merged. The opportunity-history database query now restricts ALL INDEX mode to NIFTY, BANKNIFTY, FINNIFTY, and SENSEX; single-index filters and default unrestricted API callers retain their previous behavior. Stock and MCX rows are excluded from the ALL INDEX opportunity list. The PR-head run [#716](https://github.com/nalvagaikannan-art/nifty/actions/runs/52260575604) passed on SHA `f9754b478db070427cacf71d1402a487d2658055`. Exact merge-commit push CI run [#717](https://github.com/nalvagaikannan-art/nifty/actions/runs/52263529132) passed on current V2 HEAD `4f0e88650c445b3617e37cc15a9a2133f2df5e7f`: **1,127 passed, 0 failed, 1 warning** in 51.85 seconds. The pytest warning is the Google API Core Python 3.11 support FutureWarning; workflow output also reports non-blocking Node.js 20/punycode deprecation warnings.
- PR #96 is **closed unmerged**. Its unique bounded MCX retry behavior was integrated through PR #99; its overlapping SmartAPI redaction/error-classification work is covered by PR #97. Do not reopen or merge the old branch as-is.
- PR #98 is **closed unmerged**. Its stale release-gate documentation was superseded by later documentation reconciliation.
- PR #105 is the current documentation-only release-gate reconciliation. Recheck the live PR list and branch HEAD before future release decisions.
- PR #92 and #94 CI results and older snapshots below remain historical evidence, not current-HEAD evidence.
- PR states and commit references in the historical sections below are point-in-time audit records; use the current GitHub PR list and branch HEAD for present status.
- This document's older snapshots below are retained as historical evidence; they are not current runtime or release authorization.

### Production runtime identity — latest recorded context, not a live host check

- OCI production service: `nifty.service`, port **8001**.
- systemd ExecStart recorded as `/home/ubuntu/nifty/venv/bin/python3 /home/ubuntu/nifty-release-4b59e99/run.py`; WorkingDirectory recorded as `/home/ubuntu/nifty`.
- Production SQLite database: `/home/ubuntu/nifty/data/analyzer.db`.
- The production repository/worktree is separate from the release runtime directory and has previously been reported dirty. Do not run git pull/reset/checkout/clean/stash there.
- These are the latest recorded details available for this review, **not a fresh SSH verification**. Recheck host/service/runtime identity read-only during a separately approved release review. Do not infer the currently running code from a Git branch name.
- Earlier historical entries in this file refer to port 8000 and other runtime directories. Those are stale snapshots, not current instructions.

### Current release gates

1. **Exact merge-commit CI: PASS.** Current V2 HEAD `4f0e88650c445b3617e37cc15a9a2133f2df5e7f` is covered by exact merge-commit push run [#717](https://github.com/nalvagaikannan-art/nifty/actions/runs/52263529132): **1,127 passed, 0 failed, 1 warning**; the Python test-suite job and workflow completed successfully. This proves automated tests for this Git SHA only; it does not prove production runtime identity or live-provider behavior.
2. **Production identity and code freeze:** pending a fresh, read-only OCI inspection and immutable identification of the currently running code and approved candidate SHA.
3. **Four-index live-provider validation:** NIFTY, BANKNIFTY, FINNIFTY, and SENSEX must each pass real-provider checks for instrument mapping, expiry, lot size, spot, option chain, quote freshness, and WebSocket timestamp. Historical fixture/code audits do not satisfy this.
4. **MCX/BSE scope:** MCX remains analysis-only; OPTFUT is a read-only quote probe, not a full options engine. BSE individual-stock F&O remains outside the validated release scope.
5. **Authenticated UI smoke:** authenticated OCI checks for Basic Auth, protected routes, Dashboard, Tamil UI, Calls/Call Tracker, responsive layout, and visible fresh-call status remain to be freshly evidenced for the candidate. Do not repeat prior browser QA unless the candidate or runtime changed; reuse evidence only when exact code identity matches.
6. **Paper-only safety:** verify runtime paper mode, live trading disabled, KILL switch ON, and fail-closed broker order paths. Never place a real order. No change may weaken the paper-only safeguards.
7. **Database safety:** preserve the verified backup/restore evidence, but revalidate backup freshness and available disk before any maintenance. Rehearse candidate schema compatibility on an isolated copy of the current production backup; never initialize or modify production DB as part of QA.
8. **Rollback:** full production service-and-database rollback readiness remains pending. Prior isolated lifecycle and byte-for-byte backup restore tests are useful evidence but are not a complete production rollback rehearsal.
9. **Release approval:** freeze candidate SHA, obtain green exact-SHA CI, complete all applicable gates, and obtain separate explicit user approval before any merge/deploy/restart/production DB action.

### Non-negotiable boundaries

- This checklist does not authorize merge, deployment, restart, production schema initialization, production database writes, production configuration changes, or live trading.
- Keep broker integrations read-only and application execution paper-only. Preserve KILL_SWITCH protection.
- No production work is authorized by a GitHub PR approval or CI success alone.
---

## Historical release candidate snapshot (2026-12-08)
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

## Historical verified evidence snapshot (2026-12-08)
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

## Mandatory blockers before production deployment (current status updated 2026-12-10)
1. **SQLite production-copy rehearsal — SATISFIED for the verified 2026-12-10 backup and current candidate patch.** See the 2026-12-10 validation update below. Repeat if the production DB changes before the approved maintenance window.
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


## Current release candidate (2026-12-11)

- Latest integration baseline: PR #31 merged into `v2-institutional-upgrade`, merge SHA `5bb762252b92be50ea8dd6ba4bcbc51f26224a98`.
- Release candidate branch: `release/candidate-20261210`.
- Candidate base SHA: `35f8584f15833279873c27331f9f80ac66eb078d`.
- Candidate working HEAD before commit: `0331dcc3ad1329299dcf70409473a9e1d1fab64a`.
- The staged candidate patch contains 20 files (470 insertions, 133 deletions). It is not yet an immutable candidate commit.
- Exact-SHA GitHub Actions CI is pending for this patch.
- Current observed OCI service: `nifty`, port 8001. This does not mean the candidate is deployed.
- Production access remains private. No live trading is authorized.

## Current verified evidence (2026-12-11)

- Candidate staged diff check: passed.
- Candidate full test suite: **882 passed, 5 skipped, 1 warning** in 37.40 seconds.
- The revised PostgreSQL row-lock integration test checks that both scheduler connections reach PostgreSQL lock waits before the holder transaction is released. The full-suite result alone does not prove this test ran against a real PostgreSQL database; confirm the `POSTGRES_TEST_URL` execution/skip status.
- Actual-production-backup SQLite rehearsal remains satisfied for the verified 2026-12-10 backup and candidate schema initializer, as recorded below.
- Live-provider, MCX/BSE scope, authenticated OCI browser, paper-only fail-closed, and rollback gates remain outstanding.
- The user has authorized candidate commit and CI work only. Merge, deployment, service restart, production schema initialization, and production writes remain separately unauthorized.
- **Release status remains NOT APPROVED FOR DEPLOYMENT.**

## Historical SQLite startup schema rehearsal and CI (audit snapshot: 2026-12-05)
- Candidate HEAD: `76072ca35bb36b0d3cf3b01b8ac705bd6bc0de23`.
- Added `test_real_sqlite_schema_initialization_preserves_existing_rows_and_is_idempotent` using a disposable temporary SQLite file and the real application SQLAlchemy metadata/startup initializer.
- The test verifies an existing `daily_signal_ledger` row remains present, existing table columns remain unchanged, the four newly introduced tables are created, `PRAGMA quick_check` returns `ok`, and a second initialization remains idempotent.
- GitHub Actions push run #427 (`47526040229`) and PR run #428 (`47526044072`) both completed successfully for application code HEAD `76072ca35bb36b0d3cf3b01b8ac705bd6bc0de23`; both full Python test-suite steps passed **869 tests, 0 failed, 1 upstream warning** (Google API Core Python 3.11 support notice). Both workflow jobs completed successfully. The subsequent release-gate documentation-only commit does not change application code.
- **Scope limitation:** this is a synthetic disposable SQLite-file rehearsal. The actual 3.35-GB production database backup has not been opened or tested by this candidate. Mandatory blocker #1 remains open until an offline rehearsal is completed against a verified copy of the actual production backup. No production database or service was accessed or changed.


## Historical offline SQLite production-copy rehearsal tool status (audit snapshot: 2026-12-05)
- Added `scripts/verify_sqlite_release_copy.py` to the consolidated PR branch. It opens the supplied backup in SQLite read-only mode, checks source integrity and SHA-256, makes a separate temporary clone with SQLite's backup API, and runs the actual candidate startup schema initializer only against that clone.
- It compares critical ledger/outcome/history row counts before and after, checks daily ledger-key uniqueness, confirms existing schema objects and existing table column definitions are preserved, and verifies the four candidate tables and their declared indexes.
- The script requires at least 1.25x the backup size plus 512 MiB free in the selected workspace and refuses a non-empty WAL sidecar. It deletes its temporary clone when finished. The original backup is never used as the initializer target.
- **Historical status as of 2026-12-05:** rehearsal had not yet been executed against the then-current Production database backup. This was superseded by the successful actual-backup rehearsal recorded on 2026-12-10.
- The script is included in the consolidated candidate and the merged candidate's full CI run `48054693177` passed. That CI result does not constitute a rehearsal against the live 3.6-GB Production database.


## Historical merge and release-gate reconciliation (audit snapshot: 2026-12-08)
- PR #29, “Release: institutional NIFTY analyzer integration”, was merged into the QA candidate branch `qa/integration-merge-candidate-20261204`; merge commit `3428d859bb9f752e7cd037ce8b5b48b9e8d85ede`.
- Merge commit CI run `48054693177` completed successfully on 2026-12-08 11:58:47 UTC. The Python test suite job and all 17 workflow steps reported success.
- This updates the candidate identity and CI evidence only. It does not mean the candidate is approved for Production.
- Production remains the existing OCI application at `/home/ubuntu/nifty`, service `nifty`; Production branch/worktree and SQLite database have not been modified by this merge or this documentation update.
- The current Production database is approximately 3.6 GB. The available Windows C: and E: free space and Production root free space are insufficient for the release script's required 1.25x-plus-512-MiB workspace. The 2026-12-04 local SQLite backup and OCI boot-volume backup are historical only; neither is a current 2026-12-08 database backup.
- Do not create a full temporary SQLite clone on the Production root disk or `/dev/shm`; do not delete existing backups or application data to make room. A safe current consistent backup and offline rehearsal path remains to be established.
- **Historical status as of 2026-12-08:** the current consistent DB backup and SQLite copy rehearsal were still outstanding. The DB backup/rehearsal gate was subsequently satisfied on 2026-12-10; the other gates are tracked in the current validation update below.
- **Release status remains NOT APPROVED FOR DEPLOYMENT.** No OCI deployment, service restart, Production schema initialization, or Production write is authorized by this update.


## Exact merge-commit test result (2026-12-08)
- Retrieved the completed job log for workflow run `48054693177`, job `147437057799` (“Python test suite”).
- Exact pytest result on merge commit `3428d859bb9f752e7cd037ce8b5b48b9e8d85ede`: **882 passed, 1 warning in 30.98 seconds**.
- The pytest warning is the unset `asyncio_default_fixture_loop_scope` configuration in `pytest-asyncio`; the log also reports Google's Python 3.11 support lifecycle notice for `google.api_core`. GitHub runner actions emitted Node.js 20 deprecation notices.
- These are maintenance warnings, not test failures. Track explicit pytest-asyncio fixture-loop configuration, supported Python runtime planning, and GitHub Actions Node 24-compatible action upgrades separately. Do not silently count warnings as failures or treat them as production validation.

## Release candidate validation update (2026-12-10)

- Current working candidate branch: `release/candidate-20261210`.
- Candidate base commit: `35f8584f15833279873c27331f9f80ac66eb078d` (`release: integrate NIFTY Pro application and CAS 2.0`).
- Candidate changes are currently an uncommitted working-tree patch. No immutable candidate commit SHA exists yet. Do not describe the base commit alone as the fully validated candidate.
- `git diff --check`: passed.
- Full non-browser test suite on the candidate: 864 passed, 5 skipped. Browser test files were excluded because the OCI QA host lacks the required browser test dependencies.
- Focused release tests: 70 passed, 5 skipped. The skipped tests are reported by pytest; they are not counted as passes.
- Actual production SQLite backup offline rehearsal: PASS.
  - Backup: `/mnt/nifty-release-rehearsal/production-maintenance-20261210/analyzer.db`
  - SHA-256 before and after rehearsal: `ee0daab9b8fb70bf13b7f917ecd46e816d1627eafbd1ccbbd11ceea663d6d03a`
  - `PRAGMA quick_check`: passed.
  - Critical row counts preserved: daily_signal_ledger 1963; forward_paper_outcomes 595; shadow_paper_outcomes 70; signal_history 80; intraday_ohlc 19817.
  - Four new tables and their declared indexes verified on the isolated clone.
  - 47 existing schema objects and 12 existing table column definitions preserved.
  - Source backup was not modified. Production host/service was not accessed by the rehearsal.
- The SQLite production-copy rehearsal gate is satisfied for this verified backup and candidate schema initializer. This does not authorize production schema initialization.

### Remaining mandatory release gates

1. Real-provider validation for NIFTY, BANKNIFTY, FINNIFTY, and SENSEX remains outstanding.
2. Live MCX contract/candle validation and explicit BSE scope validation remain outstanding.
3. Authenticated OCI dashboard, protected-route, Tamil UI, Call Tracker, and responsive-browser smoke tests remain outstanding.
4. Candidate paper-only fail-closed behavior must be verified before deployment; no real order may be placed.
5. Rollback rehearsal and approved maintenance-window procedure remain outstanding.
6. Freeze and record an immutable candidate commit SHA, then obtain green CI for that exact SHA before any deployment decision.

### Production runtime identity caution

- The observed running service working directory is `/home/ubuntu/nifty-release-11420a2`, as configured by the systemd override.
- That runtime directory has no Git repository metadata and contains modified files. Its exact running state is therefore not represented by an immutable Git commit.
- Do not overwrite, restart, or deploy over this runtime until its code identity and rollback target are explicitly established.

**Release status remains NOT APPROVED FOR DEPLOYMENT.** Candidate commit and CI work is authorized. Merge, deployment, service restart, production schema initialization, and production writes remain unauthorized unless separately approved by the user.

## Final evidence reconciliation — 2026-12-16

Application candidate commit: `91c13f140acfb36cbcd2d9b5ff6c1562eeb8eb43`
Release-gate documentation history: evidence reconciliation `36053022d7aeeed9837981001d2393b30b630a0e`; rollback startup/task-leak evidence `535870c5b5fe7d7c08680b8c3e6b568ed82317a9`.
CI PASS (909 tests) applies to the application candidate commit above.

### Verified evidence
- Exact candidate SHA GitHub Actions run `49789985177`: SUCCESS.
- Python test suite: 909 passed, 1 warning.
- Paper-only fail-closed protections: code paths and broker-call blocking tests verified.
- Four-index instrument metadata: NIFTY, BANKNIFTY, FINNIFTY and SENSEX validated.
- SENSEX expiry-specific lot-size handling included in candidate.
- Authenticated dashboard, Tamil UI and Call Tracker browser QA: previously completed; do not repeat.
- SQLite backup integrity: Dec 11 backup quick-check and foreign-key validation passed.
- Runtime KILL_SWITCH path resolved to `/home/ubuntu/nifty-release-11420a2/data/KILL_SWITCH`; previously verified ON.
- Rollback source anchor identified: `b5628c726a21496aa6f4bda750f0073d8e87d332`.

### Remaining release limitation
- Full production rollback rehearsal has not been established. The identified source anchor is not, by itself, a complete rollback package or proof of database compatibility.
- MCX options remain catalogue/read-only scope; BSE individual-stock F&O is not validated.

### Release decision
- Candidate CI and the recorded QA evidence are PASS.
- Full production rollback readiness remains PENDING.
- Production release status remains NOT APPROVED FOR DEPLOYMENT.
- No production merge, deployment, restart, schema initialization, database write, or live-trading enablement is authorized by this checklist update.
- Paper-only mode and KILL_SWITCH protection must remain in force.

## Rollback Startup and Task-Leak Rehearsal — 2026-12-16

Scope: isolated rehearsal only. No production database, service, or configuration was modified.

Evidence:
- Disposable rehearsal database pre-start integrity: PASS.
- Isolated network namespace: PASS.
- Application lifespan startup: PASS.
- Application lifespan shutdown: PASS.
- Pending asyncio tasks after shutdown: 0.
- Task leak test: PASS.
- Post-start SQLite integrity: `quick_check=ok`.
- Foreign-key violations: 0.
- Database tables retained: 18.

Network isolation prevented external DNS resolution for `api.ipify.org`; this was expected and no external connectivity was required for the rehearsal.

Limitation:
- This validates isolated startup, shutdown, and pending-task state.
- It does not constitute a complete end-to-end production rollback rehearsal.

Production release remains NOT APPROVED. No production merge, deployment, restart, schema initialization, database write, or live-trading enablement is authorized.

## Verified Production Backup and Restore Rehearsal — 2026-12-17

Scope: consistent SQLite backup and isolated restore rehearsal on the separate OCI Block Volume. Production service remained running; no production database or application files were modified.

Evidence:
- Source backup: `/mnt/nifty-release-rehearsal/production-live-backup-20261217-v2.db`
- Restored copy: `/mnt/nifty-release-rehearsal/restore-rehearsal-20261217/analyzer-restored.db`
- Both files: 4,201,656,320 bytes.
- Source backup SHA-256: `fc31332c9f7bffdd1eb27136d29ca90dab49ab4c4a4c1c6531227743383a2796`
- Restored copy SHA-256: `fc31332c9f7bffdd1eb27136d29ca90dab49ab4c4a4c1c6531227743383a2796`
- SHA-256 comparison: exact match.
- Restored database `PRAGMA quick_check`: `ok`.
- Restored database foreign-key violations: 0.
- Page size: 4096 bytes; page count: 1,025,795.
- Tables: 18; indexes: 67.
- Restore rehearsal was performed on `/mnt/nifty-release-rehearsal` (`/dev/sdb`), not on the Production root volume.
- Source backup and restored copy were retained after verification.

Result:
- **Verified backup integrity: PASS.**
- **Isolated restore and byte-for-byte SHA-256 verification: PASS.**
- **No-downtime backup/restore evidence: PASS.**

Limitation:
- This proves the backup can be restored byte-for-byte and passes SQLite integrity checks.
- It does not by itself prove a complete application rollback, service recovery, or candidate-to-production database compatibility.
- Full production rollback readiness therefore remains PENDING. This evidence does not authorize merge, deployment, service restart, production writes, or live trading.

## Candidate Application Lifecycle Rehearsal — 2026-12-18

Scope: isolated candidate QA clone and candidate schema rehearsal database.
No production service, database, broker session, or external network was touched.

Evidence:
- Candidate SHA: 1781c0408dbf7f18498cb947262fc2e4dc2744ab.
- Application lifespan startup: PASS.
- Seven background collector tasks created and running: 7/7.
- Angel One warmup task: not started (credentials disabled in isolated test).
- Application lifespan shutdown: PASS.
- Background collector tasks cancelled and completed: 7/7.
- Pending asyncio task leaks after shutdown: 0.
- DataFetcher, global-market, economic-calendar cleanup and Angel feed stop were mocked to prevent external effects.

Result:
- **Isolated candidate lifecycle startup/shutdown: PASS.**
- **Background task cancellation: PASS.**
- **Pending task leak check: PASS.**

Limitation:
- Collector implementations and external service cleanup were mocked.
- This does not prove real-provider connectivity, full production service recovery,
  or a complete end-to-end rollback.
- Full production rollback readiness remains PENDING.
- Production release remains NOT APPROVED FOR DEPLOYMENT.

## Rollback Source Compatibility and Isolated Lifecycle Rehearsal — 2026-12-18

Scope: detached rollback worktree at the exact historical rollback source
commit, using only the isolated restored database copy and a separate schema
test copy. No Production service, Production database, broker session, or
external network was touched.

Rollback source identity:
- Worktree: `/home/ubuntu/nifty-rollback-qa-b5628c7`
- Exact source commit: `b5628c726a21496aa6f4bda750f0073d8e87d332`
- Commit subject: `fix: retry Gemini once on invalid JSON response`
- Rollback and candidate `requirements.txt` files were identical.

Database compatibility evidence:
- Read-only reference DB:
  `/mnt/nifty-release-rehearsal/restore-rehearsal-20261217/analyzer-restored.db`
- Separate schema initialization target:
  `/mnt/nifty-release-rehearsal/rollback-b5628c7-schema-test.db`
- Reference DB and test copy initially had the same SHA-256:
  `fc31332c9f7bffdd1eb27136d29ca90dab49ab4c4c1c6531227743383a2796`
- Rollback ORM metadata tables: 18; restored DB tables: 18.
- Missing tables: none; extra tables: none.
- Column mismatches: none.
- Unique-constraint mismatches: none.
- Foreign-key definition mismatches: none.
- SQLite `quick_check`: `ok`; foreign-key violations: 0.
- Rollback schema initialization against the separate test copy: PASS.
- After initialization, both the reference DB and test copy retained the
  same SHA-256 shown above; the reference DB was not modified.

Rollback HTTP/auth smoke:
- `app.main` import succeeded; 91 routes registered.
- ASGI transport checks (without entering application lifespan):
  `/healthz` returned 200; unauthenticated `/dashboard` and
  `/api/pro/status` returned 401; authenticated `/dashboard` returned 200.
- HTTP/auth smoke: PASS.

Rollback application lifecycle rehearsal:
- Exact rollback source lifespan was entered and exited using the isolated
  schema test DB.
- Seven collector tasks were replaced with blocking test coroutines:
  7 started; 7 cancelled/completed during shutdown.
- Angel One configuration was disabled for this rehearsal; warmup task
  was not started.
- DataFetcher, global-market, economic-calendar cleanup and Angel feed
  stop were mocked to prevent external effects.
- Pending asyncio tasks after shutdown: 0.
- Isolated rollback lifecycle rehearsal: PASS.
- Broker and external network: NOT TOUCHED.

Limitations:
- Collector implementations and external cleanup operations were mocked.
- HTTP/auth checks used ASGI transport without the application lifespan.
- This does not validate real provider connectivity, real broker feed
  recovery, production service recovery, or a complete end-to-end
  production rollback under a maintenance window.
- The rehearsal is evidence of rollback-source schema compatibility and
  isolated application lifecycle behavior only; it is not proof that the
  entire production rollback procedure is ready.

Decision:
- Rollback-source schema compatibility rehearsal: PASS.
- Isolated rollback HTTP/auth smoke: PASS.
- Isolated mocked rollback lifecycle and task-leak check: PASS.
- Full production rollback readiness: PENDING.
- Production release remains NOT APPROVED FOR DEPLOYMENT.
- No merge, deployment, restart, Production schema initialization,
  Production database write, or live-trading enablement is authorized.
- Paper-only mode and KILL_SWITCH protection must remain in force.


## Validated Release Scope Decision — 2026-12-18

The release scope is intentionally limited as follows:

- **Validated index scope:** NIFTY, BANKNIFTY, FINNIFTY, and SENSEX only, subject to the outstanding real-provider validation gate for all four indices. Instrument-master metadata and code mapping do not substitute for live quote/candle validation.
- **BSE individual-stock F&O:** explicitly excluded from this release's validated scope. Do not advertise or present BSE individual-stock F&O analysis as supported or validated.
- **MCX:** analysis-only scope. MCX futures analysis/opportunity logging may be described as read-only; MCX OPTFUT remains a read-only quote probe, not a full options analysis engine. Do not advertise full MCX options coverage.
- This scope decision closes the question of whether BSE individual-stock F&O must be validated for this release; it does **not** waive the four-index real-provider checks, any other mandatory release gate, or production rollback readiness.
- Production release remains **NOT APPROVED FOR DEPLOYMENT**. PR #41 remains Draft. No merge, deployment, restart, production database/schema write, or live-trading enablement is authorized by this scope decision.
- Paper-only mode and KILL_SWITCH protection must remain in force.
