# Verification - 2026-11-25

## Automated checks

**100 tests passed** in 72.63 seconds, with the existing Starlette/httpx deprecation warning. The frontend production build passed TypeScript and Vite compilation (1,581 modules). Tests run offline with fake credentials and blocked requests networking.

New coverage: cancellation/fill races, rollback of inconsistent broker snapshots, stale reconciliation blocking, durable job cancellation/resume, frozen-data replay reuse, implementation mismatch refusal, queue API authentication, resource bounds, seeded candidate generation, negative-candidate rejection, reproducible model versions and exact exported-tree/library prediction comparison.

## Actual paper verification

- Read-only verifier authenticated the fresh dedicated account during an open regular session, with no blocked status, holdings or open orders.
- Actual live polling returned 3,045 SPY IEX minute bars including warmup, latest completed candle 2026-11-25 19:46 UTC; one missing minute was explicitly reported.
- Existing independent worker evaluated completed candles with a temporary RSI configuration and tightly capped risk: at most one whole-share entry and one daily entry. It bought one NVDA share, then filled an independently risk-approved flatten exit.
- Broker and local ledger reconciled flat, with two recorded fills and no worker error. Original risk/strategy settings were restored; execution was stopped. Local test journal: data/paper-session-verification.json (ignored by Git). No credentials or account identifiers are included here.
- Actual cancellation/partial-fill/uncertain-submit faults were not induced. Restart reconstruction was covered offline; the attempted automatic app restart was rejected by tool approval policy. Existing processes require manual restart to load this revision.

## Actual historical experiment

SPY, requested November 2 through November 25 exclusive, 2026, 15-minute IEX bars, isolated $5,000 research capital. Frozen dataset: **590 bars across 24 calendar sessions including warmup**, eight missing aggregate intervals excluded. Training used **240 labeled rows per model**, later classification evaluation **176 rows**. Prediction horizon: five aggregate bars. Seven compatible baselines were included; ORB was omitted because it requires one-minute bars.

Costs: 2 bps slippage plus 2 bps spread (half spread per side), $0.005 commission per share. Classification labels require returns exceeding an estimated **6.1326 bps** round-trip cost. Thresholds remained fixed at 0.55/0.45. This compares fixed models; it does not tune or certify a final selected model.

| Strategy/model | Net return | Closed orders | Max drawdown | Fees USD |
| --- | ---: | ---: | ---: | ---: |
| bollinger | -1.4659% | 5 | 1.6561% | 0.10 |
| combined | -0.6711% | 4 | 0.6711% | 0.08 |
| ema | -0.7230% | 3 | 0.7230% | 0.06 |
| gradient_boosting | -0.7153% | 6 | 0.9969% | 0.12 |
| logistic | 0.0672% | 3 | 0.9950% | 0.06 |
| macd | -0.7749% | 6 | 0.8385% | 0.12 |
| momentum | 0.1663% | 1 | 0.2167% | 0.02 |
| random_forest | -0.9869% | 10 | 1.5062% | 0.21 |
| rsi | -1.2824% | 4 | 1.2844% | 0.08 |
| vwap | -0.6865% | 6 | 0.7548% | 0.12 |

| Model | Accuracy | Brier score |
| --- | ---: | ---: |
| gradient_boosting | 0.5227 | 0.2497 |
| logistic | 0.5568 | 0.2548 |
| random_forest | 0.5568 | 0.2459 |

Aligned gross buy-and-hold benchmark: **-4.0724%** (fully invested, unlike constrained strategies). The positive-label fraction was 29.55%; an always-negative classifier would achieve about 70.45% accuracy, exceeding all three models on this sample. Classification accuracy is not trading profitability.

Small development sample only: one symbol, few trades, no statistical significance or multiple-testing correction, no dividends/split adjustments and no proof of future profitability. Ending holdings remain marked; they are not fictitiously liquidated. No strategy was qualified or activated from these results.

The full local experiment and sanitized summary are stored in data/session-research.db and data/session-research-summary.json. This verification-only database is separate from the default dashboard queue, data/research.db.

## Browser and operational limitations

The browser access host was unavailable. Native Chrome control stopped because the tool could not verify its URL. No screenshot/layout/button certification is claimed. The new research API is covered by offline HTTP tests and production compilation, but requires restarting the already-running backend.

Run from the repository:

```powershell
.\.venv\Scripts\python -m pytest -q
cd frontend
npm run build
cd ..
.\start.ps1 -Mode alpaca_paper
```

Stop the original launcher first to free port 8000. See README.md for research queue commands and safe shutdown semantics.
