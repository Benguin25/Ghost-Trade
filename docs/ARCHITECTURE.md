# Architecture

## Modes and ownership

Three isolated ledger modes: synthetic simulation, actual-data local simulation, and hardwired Alpaca paper execution. Runtime records bind mode and namespace; paper ledgers also bind broker account identity. Cross-mode/account reuse fails. OS file locks exclude competing worker dispatchers. No broker URL override or real-money adapter exists.

SQLite BEGIN IMMEDIATE transactions own decisions, reservations, orders, fills, cash, positions, daily baselines and checkpoints. Network calls stay outside transactions. Closing the dashboard does not stop the worker.

## Market data

market.py ingests IEX minutes and caches finalized day snapshots in SQLite. Alpaca calendar times are localized to America/New_York then normalized to UTC. Holidays have no sessions; early closes define aggregation boundaries. Session-aligned 1m/5m/15m/hourly/daily buckets require all minute constituents. Missing prices are never fabricated.

Live transport is REST polling. Current sessions are re-fetched, finalized prior days supply warmup, and bars become available 35 seconds after completion. Reconnection polls again; durable checkpoints deduplicate decisions. Intraday gaps reset indicator warmup. Broker-clock drift, stale data and missing latest portfolio bars fail closed. Historical cache revision is explicit, not an automatic corporate-action service.

transport.py installs bounded connect/read timeouts and disables hidden SDK retries. Historical reads retry with bounded exponential backoff. Broker mutations use outbox reconciliation, never blind HTTP retry. The SDK-private transport hook is contract-tested and must be reviewed on upgrades.

## Shared strategy and risk path

runtime.process_bars serves actual-data simulation, paper decisions and historical replay. It validates aligned portfolio bars, marks holdings, rolls daily equity baselines, evaluates exits, and invokes strategy signals through risk approval. Eight baseline strategies and the local ML models have no brokerage access. ORB requires contiguous one-minute opening bars; VWAP resets by New York date.

Risk enforces valid state, freshness, calendar/time windows, cash/broker buying power, allocation, position/planned-loss/day-loss/trade-count limits, pending-order protection and independently approved exits. Intraday flattening uses the earlier configured cutoff or ten minutes before exchange close. Overnight residuals receive approved liquidation attempts. Daily historical research explicitly permits close-generated next-session intents and overnight positions; this exception is restricted to local research.

## Paper outbox and reconciliation

paper.py persists an Order and RemoteOrder atomically with risk approval. The intent becomes submitting before network transmission. On restart, uncertain results are searched using the same client ID. A missing result after uncertainty blocks execution rather than causing a resend.

Broker statuses, open orders, holdings and cash are read outside SQLite. A transaction applies cumulative-fill deltas and checks resulting quantities, costs and cash against the broker. Inconsistent snapshots roll back for retry. External activity, account changes, fill corrections, fractional/short holdings and unsupported states fail closed. Fresh-ledger bootstrap requires a flat dedicated account; existing positions are not adopted silently.

Partial fills update costs, cash, positions, fills and remaining reservation together. Cancel requests retain reservation until terminal confirmation. Stop/target exits are close-triggered marketable limits, not broker-native bracket orders. Protection depends on worker health, verified data and market availability.

## Research

historical.py replays aligned candles chronologically in an isolated ledger with configurable capital and costs. No same-candle fills occur. In actual-data simulation, a candle opening before the decision wall time cannot fill that order. Intraday gaps cancel outstanding simulated orders and reset warmup. DAY orders cannot cross sessions in intraday replay; daily research deliberately fills next-session opens and holds overnight.

Experiments persist configuration, equity/drawdown, fills and computed metrics. Undefined ratios remain null. Ending holdings are marked; no forced fictional final fill occurs. Corporate actions, dividends and exchange queues remain outside the model.

optimization.py implements chronological train/validation/final-test selection and disjoint walk-forward tests. Candidate selection uses validation expectancy with trade/drawdown gates; only the winner touches final test data. Folds start with fresh capital and are not presented as a continuous portfolio. Legacy research endpoints remain synchronous. The separate jobs.py process consumes a durable SQLite queue with at most 256 candidates, per-attempt time and dataset-bar bounds, cooperative cancellation and explicit interruption resume. Frozen datasets and replay checkpoints are committed outside execution ledgers. Dataset implementation fingerprints prevent mixing results across code/dependency changes. Only completed replay units survive cancellation. A checkpointed final test is reused, never rerun on resume. Search grids and seeded random samples are generated independently of market data.

learning.py fits a regularized NumPy logistic baseline and bounded, seeded scikit-learn Random Forest / gradient-boosting classifiers. All three use cost-adjusted forward labels. Tree inference uses validated numerical JSON arrays; no executable serialization is loaded. Scaling and labels stay inside the training interval. Versioned JSON artifacts hold feature names, weights, cutoff and dataset hash; no executable pickle is loaded. Fixed thresholds produce later-data signals through replay risk approval. Autonomous ML activation is not implemented.

## API, UI and deployment

FastAPI binds to loopback; mutations require a local token. No raw order or external webhook execution endpoint exists. Credentials and broker account identifiers are excluded from runtime API metadata. Unverified paper accounts hide overview metrics. The dashboard exposes OHLC/EMA/fill markers, strategy/risk controls, historical research, saved experiments and diagnostics.

Additive Runtime, RemoteOrder and Experiment tables preserve initial ledger columns. General schema migrations, retention, supervised operation, native protective orders and exhaustive vendor fault certification remain future work. Browser visual QA is unverified because available computer-use access failed.

## November 25 continuation

Paper dispatch additionally requires fresh reconciliation; risk rejects unverified paper state, and intent age uses decision wall time. Cancellation/fill races and inconsistent snapshots are regression-tested. An actual one-share worker-generated entry and risk-approved exit completed and reconciled flat. Vendor-native bracket children are still unsupported.

The launcher checks port 8000 before spawning workers, starts research below normal priority, and cleans up Windows Python-launcher child processes. Existing ledger schemas are preserved; research uses additive tables in a separate file. Backend reload still requires restart; the session's attempted automatic restart was rejected by tool policy.
