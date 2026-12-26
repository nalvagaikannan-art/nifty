# NIFTY PRO — Copilot Instructions

AI NIFTY Option Analyzer PRO is a Python/FastAPI application for market analysis and options decision support. Broker market-data integrations must remain read-only. The application may write paper-only simulated trades, paper fills, and internal analysis ledgers; these are not live broker orders or real-money execution.
The supported operating mode is paper-only; do not add or enable broker order execution or live trading.

## Build, test, and lint

- Install dependencies: `python -m pip install -r requirements.txt -r requirements-dev.txt`.
- Run tests: `python -m pytest -q` (use focused test files first, then the full suite).
- Browser tests use Playwright/Chromium; follow the existing GitHub Actions workflow.
- Run `ruff check` only if Ruff is installed and configured for the changed code; do not introduce a new lint dependency without a focused reason.

## Safety invariants — never weaken

- Preserve the application's paper-mode settings: `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`. These are application configuration keys; verify runtime status through the existing authenticated status endpoint when production state matters. Do not infer actual production environment values from repository defaults or documentation.
- `ALLOW_CRED_WRITE` is a separate gate for the credential-settings write endpoint. Keep it disabled in production (expected value `0`); it is not a trading-mode control and must never be treated as proof that broker order execution is disabled.
- Never add broker order placement, live-trading paths, or automatic credential writes. Market-data integrations must remain read-only.
- Never disable, bypass, or silently reset the KILL switch or other execution safeguards.
- Do not fabricate prices, candles, Greeks, volume, or indicators. Missing/stale provider data must remain explicitly unavailable and must not be presented as a valid neutral/zero reading.
- Do not log, commit, print, or expose API keys, passwords, TOTP seeds, session tokens, database URLs, or customer data. Use environment variables and existing secret-management patterns.

## Database and concurrency

- Keep database sessions short and transactions bounded. Avoid holding SQLite write transactions across network calls or slow processing.
- Use the existing batching, locking, retry, and async patterns. Add regression tests for database-locking and concurrent-worker changes.
- Additive schema changes may be proposed when needed, with compatibility tests and a reviewed migration plan and rollback steps where applicable. Do not make destructive schema changes or run production migrations without explicit human approval.

## Engineering workflow

- Follow existing module boundaries, naming, formatting, and test conventions; prefer small, isolated changes.
- Add focused regression tests for every bug fix. Do not remove or weaken tests merely to make CI pass.
- Treat market-data and broker responses as untrusted external input; validate symbols, expiries, timestamps, numeric values, and response completeness.
- Keep UI labels honest: distinguish analysis candidates from approved fresh entries; HOLD is not a new entry.
- Do not claim a signal is a probability unless it is calibrated and validated as one.

## Production boundary

- Do not deploy, restart production services, edit production configuration, or connect to, read from, or write to production databases from Copilot tasks.
- Do not establish live broker sessions from Copilot tasks. Use mocked broker responses, isolated test databases, and explicitly approved non-production provider sessions only.
- Any proposed production-impacting change must include a dry-run or read-only validation path, backup/rollback steps, and an explicit human approval gate.
- Default to a pull request and CI validation. Never merge a PR or change branch protection, secrets, IAM, or cloud resources without explicit approval.

## OCI / cloud access

- Use least-privilege IAM; never grant tenancy-wide or compartment-wide `manage all-resources` when a narrower permission works.
- Prefer short-lived workload identity federation over long-lived API keys where supported. Never place OCI credentials in source files or workflow logs.
- Keep CI and review tooling isolated from production data and production credentials.
