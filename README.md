# GhostTrade 2.0

Local paper trading, historical research and strategy comparison using FastAPI, SQLite and React. Only free IEX data and hardwired Alpaca paper execution are available. Legacy scripts are preserved and excluded from startup.

## Install

Use Python 3.11+ and Node 22.12+. From this repository:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
cd frontend
npm ci
npm run build
cd ..
```

Keep your existing `.env`; copy `.env.example` only if none exists. Set a random `GHOSTTRADE_API_TOKEN` for local dashboard controls. Never put keys in frontend variables or source.

## Start

Choose one:

```powershell
.\start.ps1 -Mode simulation
.\start.ps1 -Mode market_simulation
.\start.ps1 -Mode alpaca_paper
```

Open **http://127.0.0.1:8000**, enter your control token in the footer and click **Start**. The worker is independent of the browser. Ctrl+C stops API and worker. The launcher uses separate `data/<mode>.db` ledgers; an OS lock prevents duplicate dispatchers.

| Mode | Data | Execution |
| --- | --- | --- |
| simulation | Fixed synthetic session | Local simulator; no credentials |
| market_simulation | Actual completed IEX minutes | Local simulator; no broker orders |
| alpaca_paper | Actual completed IEX minutes | Alpaca paper with durable reconciliation |

For a custom ledger, set identical `GHOSTTRADE_MODE` and `GHOSTTRADE_DB` in two terminals. Run `.\.venv\Scripts\python -m uvicorn ghosttrade.api:app --host 127.0.0.1 --port 8000` in one and `.\.venv\Scripts\python -m ghosttrade.worker` in the other. API docs: http://127.0.0.1:8000/docs.

## Alpaca credentials and fresh account

Set `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` locally. Check credentials without submitting orders:

```powershell
.\.venv\Scripts\python -m ghosttrade.cli verify
```

Paper bootstrap requires a flat dedicated account without open orders. The fresh account authenticated and completed a controlled one-share paper entry/exit on November 25, 2026. It reconciled flat afterward; original strategy/risk settings were restored and execution was stopped. This verifies one normal lifecycle, not all vendor fault cases.

A ledger bound to another account needs a new database path. Never reset the ledger to hide unresolved orders or existing holdings.

| Environment variable | Purpose |
| --- | --- |
| GHOSTTRADE_API_TOKEN | Required for API mutations |
| APCA_API_KEY_ID / APCA_API_SECRET_KEY | Actual IEX data and paper execution |
| GHOSTTRADE_MODE | Default simulation; three supported modes above |
| GHOSTTRADE_DB | Manual default sqlite:///data/ghosttrade.db |
| GHOSTTRADE_RESEARCH_DB | Separate durable research queue; default data/research.db |
| GHOSTTRADE_MARKET_DB | Cache; default data/market.db |
| GHOSTTRADE_TICK_SECONDS | Simulation default 1 second; market default 15, minimum 5 |

Bind to loopback only. Secrets, databases, caches, models and runtime artifacts are ignored by Git.

## Trading and recovery

Eight configurable strategies: EMA, RSI, VWAP, opening range breakout, volume-confirmed momentum, Bollinger, MACD and combined indicators. All entries and exits require independent risk approval. Whole-share long positions use cash-backed sizing, reservations and daily limits.

Market modes honor exchange calendars, early closes and the broker clock. Minute completion waits 35 seconds for late updates. Closed markets generate no orders. Missing/stale data fails closed, never falling back to synthetic prices.

Paper intents and deterministic client IDs persist before network calls. Restart reconciles orders, partial fills, positions, costs and cash. Cancellation retains reservations until confirmed. Uncertain missing submissions are never blindly resent. Unmanaged account activity and unsupported states block execution.

Stops/targets are close-triggered marketable limits, not broker-native brackets or guaranteed stops. They require a healthy worker and fresh data. Intraday flattening starts ten minutes before close, or earlier if configured. Overnight residuals receive approved liquidation attempts next session.

Pause cancels buys and permits protective exits. Stop cancels orders and freezes decisions, leaving holdings. Kill blocks entries and requests cancellation while allowing reductions. Close positions requires a worker and an open market.

## Historical research and local ML

Backtesting and Strategy Lab support symbols, dates, capital, strategies and execution costs. Isolated replay uses the same risk/strategy interfaces. Configurations, fills, equity, drawdown and results persist. Timeframes: **1m, 5m, 15m, 1h, 1d**. Incomplete aggregate intervals are excluded. ORB requires 1m.

Daily replay holds overnight and fills close signals no earlier than next-session open. Intraday replay attempts end-of-day flattening. Stops evaluate closes. Ending holdings remain marked, not fictitiously liquidated. Metrics include returns, win rate, profit factor, drawdown, expectancy, wins/losses, closed orders, daily Sharpe/Sortino, fees and a gross benchmark. Undefined values stay null. Corporate actions, dividends, taxes and exchange queues are not modeled.

Optimization accepts up to 256 candidates. Chronological 60/20/20 session splits select on positive validation expectancy and net return with minimum-trade and drawdown gates. Only the winner runs on final test data; no qualifying candidate means no final-test run. Walk-forward uses disjoint later folds, each with fresh capital. No automatic activation or statistical significance claim is made. Repeated independent experiments on the same final interval can still overfit.

Local logistic regression, Random Forest and gradient boosting use the same six causal inputs, a fixed seed and cost-adjusted future-return labels. Labels end within training; later evaluation never selects models or thresholds. Forests and boosting use 32 shallow trees, trained locally on one CPU. Artifacts contain JSON numerical arrays, never executable pickle. Exported tree probabilities are tested against scikit-learn. Choose one symbol and 1m to compare all eight baselines; other intervals omit ORB. These models remain historical research only: activation, calibration, drift monitoring and ML walk-forward retraining are not implemented.

### Automated research jobs

Restart the application after upgrading (Ctrl+C in its original launcher, then run the chosen `start.ps1` command). The launcher starts a separate research process at below-normal priority. In **Strategy Lab**, configure symbols, dates, timeframe, capital and costs; enter candidate JSON or generate a seeded EMA search; choose **Select on validation**, **Walk-forward**, or **Train local ML & compare**. The queue displays progress and supports Cancel, Resume and View results. The ten-stock preset includes SPY, QQQ, AAPL, MSFT, NVDA, TSLA, AMD, AMZN, META and GOOGL. Runs accept up to ten years subject to actual availability and the bar/time budgets.

Jobs persist in a separate SQLite database. They snapshot the actual dataset and checkpoint completed replay units. Interrupted jobs require explicit Resume; already completed units, including final evaluation, are reused. Code/dependency changes refuse checkpoint mixing: create a new job. Cancellation is cooperative between downloads and during replay; an in-flight request or bounded model fit must finish first. Each resumed attempt has a fresh compute-time budget. Defaults are one hour and 500,000 aggregate bars, configurable through the job API or JSON. There is no synthetic fallback.

CLI alternative (no dashboard token needed for local CLI):

```powershell
.\.venv\Scripts\python -m ghosttrade.cli research docs/research-example.json
.\.venv\Scripts\python -m ghosttrade.cli jobs
.\.venv\Scripts\python -m ghosttrade.cli job JOB_ID
.\.venv\Scripts\python -m ghosttrade.cli job JOB_ID --action cancel
.\.venv\Scripts\python -m ghosttrade.cli job JOB_ID --action resume
```

When not using the launcher, start the queue consumer in its own terminal:

```powershell
.\.venv\Scripts\python -m ghosttrade.jobs
```

To activate **traditional-strategy paper execution**, choose `alpaca_paper`, verify the connection, configure risk and strategy while paused/stopped, enter the local control token, then click Start. Historical results never activate execution automatically. To stop safely with a flat account, request Close positions during market hours, wait for confirmed fills and zero pending orders, then Stop and Ctrl+C. Stop alone leaves holdings. Never delete a ledger to recover an uncertain order.

Single synchronous historical replay remains available:

```powershell
.\.venv\Scripts\python -m ghosttrade.cli backtest --symbols SPY --start 2026-11-02T00:00:00Z --end 2026-11-24T00:00:00Z --interval 15m --strategy ema
```

Research APIs: `/api/research/jobs`, `/api/research/jobs/{id}`, `/api/research/jobs/{id}/cancel`, `/api/research/jobs/{id}/resume`, `/api/research/candidates`. Legacy synchronous `/api/historical-backtest`, `/api/research`, `/api/experiments` remain available. Synthetic tools remain explicitly labeled.

## Verification

```powershell
.\.venv\Scripts\python -m pytest -q
cd frontend
npm run build
```

See [verification](docs/VERIFICATION.md), [architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md). Actual IEX downloads, multi-day replay, ML comparison and selection/walk-forward checks ran. A controlled one-share paper round trip completed; fault cases still rely on offline tests. Browser visual QA was blocked by browser-host and native URL-verification failures.
