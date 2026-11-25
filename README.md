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

Paper bootstrap requires a flat dedicated account without open orders. The credentials checked during development authenticated, but their account had four existing positions. No holdings were imported or broker orders submitted.

To start fresh, follow [Alpaca's reset instructions](https://docs.alpaca.markets/us/docs/paper-trading#reset-your-paper-trading-account): click the paper account number at upper left, choose **Open New Paper Account**, generate new keys and replace their values in local `.env`. Restart GhostTrade. Keep the old account for reference; never paste keys in chat. A ledger bound to another account needs a new database path.

| Environment variable | Purpose |
| --- | --- |
| GHOSTTRADE_API_TOKEN | Required for API mutations |
| APCA_API_KEY_ID / APCA_API_SECRET_KEY | Actual IEX data and paper execution |
| GHOSTTRADE_MODE | Default simulation; three supported modes above |
| GHOSTTRADE_DB | Manual default sqlite:///data/ghosttrade.db |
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

Optimization accepts up to 16 candidates. Chronological 60/20/20 session splits select on validation expectancy with trade/drawdown gates, then run only the selected configuration on final test data. Walk-forward uses expanding context and disjoint five-session tests after at least ten training and five validation sessions. Each fold starts with fresh capital. Research jobs are synchronous. Repeated manual test inspection can still overfit.

A local NumPy logistic classifier fits/scales training data only. Forward labels stay inside the training cutoff. JSON artifacts record weights, features, cutoff and dataset hash. Fixed thresholds emit risk-reviewed replay signals. Choose one symbol and 1m to compare all eight baselines; other intervals omit ORB. Classification diagnostics are separate from trading results. Autonomous ML activation remains unimplemented.

```powershell
.\.venv\Scripts\python -m ghosttrade.cli backtest --symbols SPY --start 2026-11-02T00:00:00Z --end 2026-11-24T00:00:00Z --interval 15m --strategy ema
```

Research APIs: `/api/historical-backtest`, `/api/research`, `/api/experiments`. Synthetic tools remain explicitly labeled.

## Verification

```powershell
.\.venv\Scripts\python -m pytest -q
cd frontend
npm run build
```

See [verification](docs/VERIFICATION.md), [architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md). Actual IEX downloads, multi-day replay, ML comparison and selection/walk-forward checks ran. Broker lifecycle failures use mocks; an actual paper order round trip remains unverified. Browser visual QA was blocked by browser-host and native URL-verification failures.
