# Verification - 2026-11-24

## Automated checks

Final result: **84 tests passed** in 44.52 seconds, one dependency deprecation warning. Frontend production build, Python compileall, launcher syntax and git diff --check passed.

The full suite uses isolated SQLite databases, fake credentials and an autouse fixture that rejects requests-based network calls. It requires no Alpaca credentials or network access. Commands:

```powershell
.\.venv\Scripts\python -m pytest -q
cd frontend
npm run build
```

The production frontend passed TypeScript checking and Vite compilation (1,581 modules). Tests include HTTP serving of the built dashboard, authenticated controls/research, saved experiment retrieval and explicit unverified paper-account state. PowerShell parsed the mode-aware launcher successfully. Interactive launcher cleanup and browser visual behavior are not certified.

Coverage includes the original synthetic ledger/restart/risk tests plus all eight strategy contracts/examples, shared indicators, causal prefixes, model training cutoffs, horizon labels, chronological selection boundaries, calendar aggregation/early-close/holiday behavior, gaps, completion delay, bounded transport, daily research fills, decision-to-fill latency, mode isolation, worker locking and fresh-data deduplication.

Paper tests use a mocked broker to verify partial fills, cumulative fill deduplication, restart, cancellation reservations, kill-before-submit, rejection, approved sell accounting, unknown submission outcomes, timeout-after-acceptance without resend, external-order rejection and cash mismatch blocking. Real broker fault behavior still needs prospective validation.

Known warning: installed Starlette deprecates the httpx TestClient transport in favor of httpx2. No test warning is suppressed.

## Actual Alpaca read-only and research checks

- Paper credentials authenticated; trading_blocked was false. No key, secret or account identifier was printed.
- Historical SPY check retrieved all 390 completed IEX minutes for 2026-11-23 with zero missing minutes.
- ML comparison used six real SPY sessions, 2,339 minute bars and excluded one missing minute. Training used 1,150 labeled rows ending 2026-11-18 21:00 UTC. The local logistic model and all eight baselines were evaluated on later data with the same replay/risk interface. These are small development samples, not profitability evidence.
- Optimization/walk-forward check used 20 SPY sessions and 516 complete 15-minute bars, excluding four incomplete intervals. Validation selected EMA from two candidates; only the selected candidate ran on final test. One walk-forward fold completed.
- Safe runtime summaries are stored locally under data/real-data-verification.json and data/optimization-verification.json; model artifacts and saved research results remain Git-ignored.
- Fresh paper reconciliation correctly blocked on four pre-existing positions. No holdings were adopted and no broker order was submitted. The user chose a fresh paper account instead; dashboard creation/new keys remain a user-side step.
- A later actual-data worker check was outside market hours. It ingested data and correctly processed no trading observation or order. This does not verify an open-session order round trip.

## Browser QA boundary

The in-app browser host was unavailable. Native Chrome control then stopped because the tool could not determine its URL sufficiently to enforce policy. No visual QA approval is claimed. Desktop/mobile layout, chart interactions, historical job flows and launcher cleanup need manual review.

## Before autonomous paper use

Create a fresh paper account, update the two Alpaca values in local .env, run the read-only verifier, and start with a new isolated ledger. Observe an actual risk-approved paper lifecycle during an open regular session. Do not treat mocked recovery tests as vendor certification. Native protective brackets, corporate-action handling, unresolved-order recovery tools, migrations and supervised deployment remain on the roadmap.
