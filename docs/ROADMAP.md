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

## November 25 additions

- Verified open-session IEX ingestion and a controlled autonomous one-share paper entry and risk-approved exit; confirmed flat broker state afterward. Configuration restored, execution stopped.
- Fresh reconciliation required at dispatch; unverified paper risk decisions blocked; additional cancellation/fill race and snapshot rollback coverage.
- Durable separate-process research queue, API/UI/CLI controls, cancellation, frozen-data/checkpoint resume, implementation compatibility checks and bounded resources.
- Up to 256 candidates, grid and seeded random candidate generation; validation also requires positive net return and expectancy.
- Local Random Forest and gradient boosting alongside logistic, reproducible JSON artifacts, library-equivalent inference tests and cost-adjusted labels.
- Real SPY comparison across seven timeframe-compatible baselines and three ML models. Small development sample, not profitability evidence.
- Windows launcher occupied-port check, separate low-priority research process and child-process cleanup.

## Remaining work, in priority order

1. Native broker protective brackets with independently approved child orders. Current close-triggered exits require worker health and fresh data.
2. Actual broker cancellation, partial fills, uncertain submission and restart fault certification. Normal entry/exit passed; deterministic tests do not establish vendor fault behavior. Automatic restart attempt was blocked by tool policy.
3. Full discovery pipeline: configurable profitability/profit-factor/stability gates, sensitivity analysis, robust uncertainty and multiple-testing controls, qualified-candidate registry. Current optimization selects on positive validation expectancy with trade/drawdown/net-return gates.
4. ML calibration, richer features/targets, purged model-selection folds, retraining, XGBoost/ensemble evaluation and drift monitoring. All models remain research-only, with no shadow/live model activation UI.
5. Corporate actions, late-history revisions, richer missing-data reporting, larger-universe/long-period performance and crash-durable partial-download snapshots. Finalized day cache is reused; pre-snapshot incomplete downloads can refetch.
6. Cash-reserve/exposure/cooldown/trailing-stop controls and more complete portfolio analytics. Existing hard capital/position/day-loss/order limits remain enforced.
7. Browser visual QA, interactive chart improvements and full dashboard polish. Browser host and URL-verification restrictions again blocked visual inspection.
8. Full schema migrations, decimal accounting, supervised Windows service, durable process health for research, retention/export and disaster recovery. Queue progress exposes update time, not a standalone supervisor heartbeat.

Legacy sources remain preserved. No real-money execution or automatic model activation exists. See VERIFICATION.md for measured checks and README.md for startup/research instructions.
