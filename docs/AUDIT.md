# Repository audit — 2026-11-24

Baseline: commit 17a63a0, clean main; implementation on ghosttrade-v2. Existing sources remain unchanged in Git and on disk.

## Inventory and findings

- Root hello.py, indicators.py, strategy.py, trade.py: small synchronous Alpaca paper scripts. Reusable concepts: explicit paper=True, IEX selection, watchlist, EMA parameters. Strategy is a trend-state check rather than a crossover. Orders bypass risk, state is volatile, repeated runs can duplicate pending buys, daily bars can be incomplete, and no durable execution reconciliation exists. pandas-ta adds an unnecessary dependency for initial EMA calculations.
- legacy - OLD/backend: FastAPI routers for discovery, watchlist and manual portfolio trades; Supabase services for auth/persistence; yfinance data. Portfolio cash/holding/trade updates are separate remote writes, race-prone and not atomic. Missing prices cause holdings to disappear from valuation. Prices have no freshness contract. Exceptions are swallowed by market_data.py. Inputs lack finite-value validation. Preserve route/service separation as a concept; do not reuse ledger implementation.
- legacy - OLD/frontend: Vite/React JSX, Supabase authentication, watchlist/discovery/portfolio, reusable dark visual direction and table/chart patterns. Browser-memory charts vanish on reload. HoldingChart calls getStockPrice, which api.js does not implement. Heavy polling and silent failures obscure freshness. No autonomous backend worker or risk UI.
- legacy - OLD/src/app and root package/config/public assets: unrelated default Next.js starter, not the working trading frontend. Keeping both applications as active roots would create ambiguity.
- Three Supabase migrations: watchlist, holdings/trades and portfolio snapshots with user policies. Useful domain vocabulary, but unsuitable for the requested local SQLite transaction boundary without rewriting.
- Both npm lockfiles and manifests, setup/codebase docs, CSS, public starter assets, env templates, Python requirements and tracked logs were inventoried. Generated caches and binary favicon are not application logic. There are no existing tests, background jobs, backtests, ML pipeline or risk engine.

## Decision

Build a separate ghosttrade Python package and frontend TypeScript application. Retain the archive and root scripts for reference, explicitly exclude them from startup and tests. Reuse architectural ideas, not unsafe execution code. Use SQLAlchemy/SQLite, Pandas EMA, a deterministic simulation feed, a transactional simulator and a protected local FastAPI control plane. No subscriptions or external accounts are needed for the initial slice.


## Follow-up implementation audit

Work continued on ghosttrade-v2 with the initial v2 implementation already uncommitted/untracked. Legacy files were preserved. Added eight-strategy integration, shared causal indicators, persistent synthetic research comparisons, feature dataset preparation, historical retry/cache utilities and a Windows launcher. No remote execution path was activated. See ROADMAP.md for phase-by-phase completion boundaries and VERIFICATION.md for the 61-test result and remaining manual checks.


## Actual-data and paper execution extension

Added calendar-aware IEX polling/cache, isolated execution modes, bounded transport, paper outbox/reconciliation, real-history replay, validation/walk-forward research and a local classifier. Existing root/legacy entrypoints remain unchanged. Actual credentials were used only for read-only checks and historical downloads; no credentials were printed. Four pre-existing paper positions prevented fresh-ledger bootstrap as intended. No orders were submitted. The user requested a fresh paper account and later explicitly authorized committing/pushing this branch. See the current roadmap for limits; older audit sections describe earlier milestones.

## November 25 continuation audit

Fresh-account read-only verification and one controlled whole-share autonomous paper round trip completed; holdings and open orders reconciled to zero. Added stale-reconciliation dispatch protection and fault regression tests. Added a separate durable research queue, bounded candidate generation and local tree-model comparison. No native brackets, autonomous ML activation or statistically validated discovery registry is claimed. Existing database records and legacy sources were preserved. Browser QA and automatic restart were blocked by tool policy; see current verification notes.
