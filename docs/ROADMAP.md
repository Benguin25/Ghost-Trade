# Development roadmap

## Implemented

- Three isolated modes: synthetic local, actual IEX/local execution, actual IEX/Alpaca paper. No live-money mode.
- IEX minute polling, bounded retry/timeouts, local finalized-history cache, exchange calendar/holidays/early closes, session-aligned 1m/5m/15m/1h/1d aggregation, completed-bar delay, gaps/staleness checks and indicator warmup.
- Durable paper intents/client IDs, partial-fill accounting, cancellation confirmation, startup/periodic reconciliation, restart recovery for known/uncertain outcomes, OS worker ownership and mode/account isolation.
- Calendar-aware intraday risk, daily baselines/trade counters, close-triggered exits, early-close flattening and next-session residual liquidation attempts.
- Eight configurable baseline strategies and shared causal indicators through worker and replay risk approval.
- Actual-history multi-day/multi-symbol replay, configurable capital/costs, next-eligible-open fills, daily replay with overnight holdings, persisted results/fills/equity/drawdown, daily risk-adjusted ratios and aligned benchmark.
- Bounded candidate selection with chronological train/validation/final-test separation, validation expectancy/trade/drawdown gates and disjoint walk-forward evaluation.
- Local NumPy logistic classifier, training-only scaling/horizon labels, versioned JSON artifacts and later-data comparison against all eight baselines when using 1m.
- Dashboard candle/EMA/fill markers, strategy controls, historical research forms, saved experiments and execution-mode diagnostics. Windows launcher, read-only connectivity CLI and research CLI.

## Verification boundary

Offline tests cover transactional accounting, remote lifecycle failure injection and causal/research boundaries. Actual credentials authenticated. Real IEX history, ML comparison and historical selection/walk-forward checks ran. Initial supplied paper account had four unmanaged positions, so bootstrap correctly blocked. User requested a fresh paper account; creating it and updating local keys is a dashboard step, not an API action performed here. No broker orders were submitted. Markets were closed at the later pipeline check.

Browser host was unavailable; native Chrome access also stopped because the tool could not verify its URL. Production build and HTTP checks do not replace visual QA.

## Remaining work, in priority order

1. Finish the user's fresh Alpaca paper account setup, update local keys, run the read-only verifier, then observe an actual risk-approved paper entry/partial-fill/cancel/exit during an open session. Mock coverage is not vendor certification.
2. Broker-native protective brackets with independent approval for every child order; conservative recovery tooling for unresolved submissions, external activity and corporate actions. Current unknown outcomes deliberately fail closed.
3. Expand vendor fault tests: asynchronous cancel/fill races, broker corrections, regulatory fees, extended outages and multi-day remote supervision. Current cash/position mismatch handling blocks rather than guessing.
4. Optional WebSocket transport, richer late-revision tracking and corporate-action-adjusted history. Current live ingestion uses REST polling; complete-minute aggregation excludes sparse intervals.
5. Research improvements: durable background jobs/progress/cancellation, sensitivity visualizations, configurable historical ranking objectives, richer benchmark/corporate-action models and statistical multiple-testing controls. Candidate grids are bounded and selection defaults to expectancy.
6. ML walk-forward retraining, model registry/activation UI, drift monitoring, artifact compatibility policy and prospective validation. ML currently executes only in isolated historical research.
7. Desktop/mobile browser visual QA, richer chart navigation/timeframes, model diagnostics and portfolio performance breakdowns. Existing charts and research controls compile but are not visually certified.
8. General migrations, decimal accounting, retention/export, supervised Windows service, disaster recovery, remote authentication/TLS and signed replay-protected webhooks. External execution webhooks remain unavailable.

Legacy sources remain preserved. Do not claim strategies are profitable based on development samples. See VERIFICATION.md for measured checks and README.md for exact startup modes.
