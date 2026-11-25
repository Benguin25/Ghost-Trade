from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import math
from sqlalchemy import select
from .db import State, Position, Order
from .domain import Signal, Candle, RiskConfig
from .portfolio import account, ACTIVE

NY = ZoneInfo("America/New_York")
FEE_PER_SHARE = .005
PRICE_BUFFER = 1.005


@dataclass(frozen=True)
class Approval:
    qty: int
    price_bound: float
    reason: str


def approve(session, signal: Signal, candle: Candle, now: datetime) -> Approval:
    from .runtime import runtime
    data = runtime(session)
    state = session.get(State, 1)
    cfg = RiskConfig(**state.risk)
    reject = lambda reason: Approval(0, 0, reason)
    if data.get('execution_mode') == 'alpaca_paper' and not data.get('reconciled'):
        return reject('broker reconciliation required')
    if signal.side == "hold":
        return reject("hold")
    if now.tzinfo is None or signal.timestamp.tzinfo is None:
        return reject("unverified timestamp")
    if signal.symbol != candle.symbol or signal.timestamp != candle.timestamp:
        return reject("signal/data mismatch")
    age = (now - candle.timestamp).total_seconds()
    if not candle.complete or not 0 <= age <= cfg.stale_seconds:
        return reject("stale or incomplete data")
    local = now.astimezone(NY)
    minute = local.hour * 60 + local.minute
    daily_research = data.get("daily_research", False) and data.get("execution_mode") == "market_simulation"
    if local.weekday() >= 5 or (not daily_research and not 570 <= minute < cfg.exit_end):
        return reject("outside exit window")
    if data.get('session_open'):
        opened, closed = datetime.fromisoformat(data['session_open']), datetime.fromisoformat(data['session_close'])
        if not (opened <= now < closed or (daily_research and now == closed)):
            return reject('outside exchange session')
        if not daily_research and signal.side == 'buy' and now >= closed - timedelta(minutes=30):
            return reject('calendar entry cutoff')
    pending = list(session.scalars(select(Order).where(Order.status.in_(ACTIVE))))
    if any(o.symbol == signal.symbol for o in pending):
        return reject("pending order already exists")
    pos = session.get(Position, signal.symbol)
    balances = account(session)
    if not all(math.isfinite(v) for v in balances.values()) or balances["cash"] < 0:
        return reject("unverified account")
    positions = list(session.scalars(select(Position)))
    if any(p.qty <= 0 or not all(math.isfinite(v) and v > 0 for v in
           (p.avg_cost, p.price, p.stop, p.target)) for p in positions):
        return reject("unverified positions")
    # Reductions remain possible while entries are blocked or the kill switch is set.
    if signal.side == "sell":
        return Approval(pos.qty, candle.close, "approved exit") if pos else reject("no long position")
    if state.killed or state.mode != "running":
        return reject("entries blocked")
    if not daily_research and not cfg.entry_start <= minute < cfg.entry_end:
        return reject("outside entry window")
    if pos:
        return reject("position already exists")
    if balances["equity"] - data.get("day_start_equity", state.initial_cash) <= -cfg.max_daily_loss:
        return reject("daily loss limit")
    orders = list(session.scalars(select(Order)))
    # Fixture is a single trading session; count entry attempts, including rejected fills.
    if sum(o.side == "buy" and datetime.fromisoformat(o.created_at).astimezone(NY).date() == local.date() for o in orders) >= cfg.max_daily_trades:
        return reject("daily trade limit")
    symbols = {p.symbol for p in session.scalars(select(Position))} | {o.symbol for o in pending if o.side == "buy"}
    if len(symbols) >= cfg.max_positions:
        return reject("position count limit")
    fee = max(FEE_PER_SHARE, data.get("costs", {}).get("commission_per_share", FEE_PER_SHARE))
    bound = candle.close * PRICE_BUFFER
    budget = min(cfg.max_position, balances["buying_power"], data.get("broker_buying_power", balances["buying_power"]),
                 cfg.max_allocation - balances["invested"] - balances["reserved"])
    qty = int(min(budget / (bound + fee),
                  cfg.risk_per_trade / (bound * cfg.stop_loss + 2 * fee)))
    return Approval(max(qty, 0), bound, "approved entry" if qty > 0 else "allocation or buying power limit")
