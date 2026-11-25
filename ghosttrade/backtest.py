import tempfile
from pathlib import Path
import numpy as np
from sqlalchemy import select
from .db import database, transaction, State, Fill, Observation
from .engine import control, step
from .data import SESSION_BARS, FEED_LABEL


def run_backtest(risk=None, strategy=None, watchlist=None):
    """Isolated deterministic integration replay. Never changes the paper portfolio."""
    with tempfile.TemporaryDirectory() as directory:
        engine = database("sqlite:///" + str(Path(directory) / "replay.db"))
        try:
            with transaction(engine) as session:
                state = session.get(State, 1)
                if risk is not None:
                    state.risk = risk
                if strategy is not None:
                    state.strategy = strategy
                if watchlist is not None:
                    state.watchlist = watchlist
            control(engine, "start")
            for _ in range(SESSION_BARS):
                step(engine)
            with transaction(engine) as session:
                observations = list(session.scalars(select(Observation).order_by(Observation.id)))
                fills = list(session.scalars(select(Fill).order_by(Fill.id)))
                # Aggregate exit fills by order; partial fills are not separate trades.
                closed = {}
                for fill in fills:
                    if fill.pnl is not None:
                        closed[fill.order_id] = closed.get(fill.order_id, 0) + fill.pnl
                pnl = list(closed.values())
                equity = np.array([100000] + [o.equity for o in observations])
                peaks = np.maximum.accumulate(equity)
                gains = sum(x for x in pnl if x > 0)
                losses = -sum(x for x in pnl if x < 0)
                first, last = observations[0].prices, observations[-1].prices
                benchmark = sum(last[s] / first[s] - 1 for s in first) / len(first)
                return {"feed": FEED_LABEL, "net_return": float(equity[-1] / equity[0] - 1),
                        "win_rate": sum(x > 0 for x in pnl) / len(pnl) if pnl else None,
                        "profit_factor": gains / losses if losses else None,
                        "max_drawdown": float(np.max((peaks - equity) / peaks)),
                        "sharpe": None, "sharpe_note": "Insufficient daily observations: one synthetic session",
                        "expectancy": float(np.mean(pnl)) if pnl else None,
                        "net_profit": float(equity[-1]-equity[0]),
                        "average_win": float(np.mean([x for x in pnl if x>0])) if gains else None,
                        "average_loss": float(np.mean([x for x in pnl if x<0])) if losses else None,
                        "sortino": None,
                        "trades": [{"order_id": key, "pnl": value} for key,value in closed.items()],
                        "trade_count": len(pnl), "fees": sum(f.fee for f in fills),
                        "benchmark_return": benchmark, "benchmark": "Equal-weight synthetic watchlist, gross buy-and-hold",
                        "equity_curve": [{"timestamp": o.timestamp, "equity": o.equity} for o in observations],
                        "limitations": "Synthetic integration replay; no out-of-sample evidence. Close-triggered exits, next-bar fills, 3bps impact, $0.005/share fee. Benchmark excludes costs."}
        finally:
            engine.dispose()
