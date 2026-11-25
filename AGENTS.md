# GhostTrade 2.0

Read docs/ARCHITECTURE.md, docs/AUDIT.md and docs/ROADMAP.md first. This repository is a trading application, not the unrelated Home Run Simulator described in the ancestor Downloads/AGENTS.md.

- Paper trading only. Never add live brokerage execution or configurable brokerage base URLs.
- Strategies and ML emit signals only. Risk approval is mandatory for all orders, including exits.
- SQLite transactions own cash, reservations, positions, fills, checkpoints and decisions together.
- Preserve legacy sources; do not run their trading entrypoints as part of v2.
- All timestamps are aware UTC; market windows use America/New_York. Synthetic replay time is explicitly separate from wall time.
- Fail closed on missing, stale, invalid or unverified state. Never fabricate dashboard performance.
- No secrets in source or logs. Local API mutations require a token; no external webhook execution until authenticated replay protection is implemented.
- Run python -m pytest and the frontend production build for relevant changes. Tests must run offline without credentials.
- Keep the roadmap honest about unimplemented features. Do not connect an unfinished adapter to the worker.
- Do not commit or push unless requested.

- Select strategies through StrategyConfig and make_strategy; keep the strategy library broker-independent and all exits risk-approved.
- Synthetic comparison rankings are integration diagnostics, never historical or out-of-sample evidence. Preserve this label in API and UI.
- Feature datasets contain target_return labels; exclude labels from model inputs and embargo at least the prediction horizon in chronological splits.
- HistoryCache is the legacy snapshot utility. MarketData is the calendar-aware polling/aggregation path; never substitute synthetic data on failure.

- Bind each execution mode and broker account to its own ledger. Preserve OS worker ownership and durable remote intent transitions.
- Never retry an uncertain broker submission blindly. Reconcile the original client ID; unknown outcomes and external activity fail closed.
- Paper bootstrap requires a flat dedicated account. Never silently import existing holdings or reset a broker account.
- All broker network calls stay outside SQLite transactions; confirmed fill deltas and ledger state commit together.
- Daily-research window exceptions apply only to isolated local replay, never to autonomous paper execution.
- Review the bounded SDK transport hook when upgrading alpaca-py. Tests must not require credentials or network access.

- Research jobs own a separate database and OS-locked process. Resume only against the frozen dataset and matching implementation fingerprint; never mix checkpoint versions or repeat completed final evaluations.
- Tree models serialize numerical JSON only. Keep all ML research-only until explicit activation, artifact validation and independent execution-risk integration are implemented.
