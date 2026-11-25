from datetime import datetime, timezone
import hashlib
from sqlalchemy import select
from .db import State, Position, Order, Decision, Observation, Event, transaction
from .data import synthetic_candle, history, SESSION_BARS
from .domain import Signal, RiskConfig, StrategyConfig
from .strategies import make_strategy
from .risk import approve, NY
from .brokers import SimulationBroker
from .portfolio import account, ACTIVE


def event(session, kind, message):
    session.add(Event(timestamp=datetime.now(timezone.utc).isoformat(), kind=kind, message=message))


def process_signal(session, signal, candle, now):
    from .runtime import runtime
    from .db import RemoteOrder
    namespace = runtime(session).get("namespace", "")
    key = hashlib.sha256(f"{namespace}{signal.strategy}:{signal.symbol}:{signal.timestamp.isoformat()}".encode()).hexdigest()[:40]
    if session.get(Decision, key):
        return "duplicate"
    approval = approve(session, signal, candle, now)
    result = approval.reason
    if approval.qty:
        order = SimulationBroker(session).submit(signal, approval, key)
        if runtime(session).get("execution_mode") in ("market_simulation", "alpaca_paper"):
            order.created_at = now.isoformat()
        if runtime(session).get("execution_mode") == "alpaca_paper":
            session.add(RemoteOrder(id=key))
    session.add(Decision(id=key, timestamp=signal.timestamp.isoformat(), symbol=signal.symbol,
                         side=signal.side, reason=signal.reason, result=result))
    session.flush()
    return result


def control(engine, action):
    with transaction(engine) as session:
        state = session.get(State, 1)
        if action == "start":
            if state.killed:
                raise ValueError("Clear kill switch explicitly before starting")
            from .runtime import runtime
            if runtime(session).get("execution_mode", "simulation") == "simulation" and state.cursor >= SESSION_BARS:
                raise ValueError("Replay complete; use a new database for a new session")
            state.mode, state.error = "running", None
        elif action == "pause":
            state.mode = "paused"
        elif action in ("stop", "kill"):
            state.mode = "stopped" if action == "stop" else "paused"
            if action == "kill":
                state.killed = 1
        elif action == "clear-kill":
            state.killed = 0
        elif action == "flatten":
            state.mode = "flattening"
        elif action != "cancel":
            raise ValueError("Unknown control")
        if action in ("pause", "stop", "kill", "cancel", "flatten"):
            broker = SimulationBroker(session)
            for order in session.scalars(select(Order).where(Order.status.in_(ACTIVE))):
                if action != "pause" or order.side == "buy":
                    from .runtime import cancel_order
                    cancel_order(session, order)
        event(session, "control", action)


def step(engine):
    with transaction(engine) as session:
        state = session.get(State, 1)
        state.heartbeat = datetime.now(timezone.utc).isoformat()
        if state.mode == "stopped" or state.cursor >= SESSION_BARS:
            return False
        index = state.cursor
        cfg = RiskConfig(**state.risk)
        strategy_cfg = StrategyConfig(**state.strategy)
        broker = SimulationBroker(session)
        symbols = sorted(set(state.watchlist) | {p.symbol for p in broker.positions()})
        prices = {}
        for symbol in symbols:
            bar = synthetic_candle(symbol, index)
            broker.advance(bar)
            pos = session.get(Position, symbol)
            if pos:
                pos.price = bar.close
            prices[symbol] = bar.close
            local = bar.timestamp.astimezone(NY)
            minute = local.hour * 60 + local.minute
            exit_reason = None
            if pos:
                if state.mode == "flattening" or minute >= cfg.flatten_at:
                    exit_reason = "Flatten positions"
                elif bar.close <= pos.stop:
                    exit_reason = "Stop-loss threshold"
                elif bar.close >= pos.target:
                    exit_reason = "Take-profit threshold"
            if exit_reason:
                for order in session.scalars(select(Order).where(Order.symbol == symbol, Order.status.in_(ACTIVE), Order.side == "buy")):
                    broker.cancel(order.id)
                signal = Signal(symbol=symbol, timestamp=bar.timestamp, side="sell", reason=exit_reason, strategy="risk-exit-v1")
                process_signal(session, signal, bar, bar.timestamp)
            elif strategy_cfg.enabled and state.mode == "running":
                signal = make_strategy(strategy_cfg).evaluate(history(symbol, index))
                process_signal(session, signal, bar, bar.timestamp)
        session.flush()
        session.add(Observation(timestamp=bar.timestamp.isoformat(), equity=account(session)["equity"], prices=prices))
        state.cursor += 1
        if state.cursor == SESSION_BARS:
            for order in session.scalars(select(Order).where(Order.status.in_(ACTIVE))):
                broker.cancel(order.id)
            state.mode = "stopped"
            event(session, "replay", "Synthetic session complete")
        elif state.mode == "flattening" and not broker.positions():
            state.mode = "paused"
        return True
