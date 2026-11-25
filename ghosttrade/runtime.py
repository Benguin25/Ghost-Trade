"""Persisted mode isolation and the shared completed-candle execution path."""
from .errors import SafetyError
from datetime import datetime, timezone, timedelta
import uuid
from sqlalchemy import select
from .db import Runtime, State, Position, Order, Observation, transaction
from .domain import RiskConfig, StrategyConfig, Signal
from .strategies import make_strategy
from .brokers import SimulationBroker
from .portfolio import account, ACTIVE

MODES=('simulation','market_simulation','alpaca_paper')


def runtime(session):
    record=session.get(Runtime,1)
    return dict(record.data) if record else {}


def save_runtime(session, data):
    record=session.get(Runtime,1)
    if record is None:
        session.add(Runtime(id=1,data=data))
    else:
        record.data=dict(data)
    session.flush()


def bind_mode(engine, mode):
    if mode not in MODES:
        raise SafetyError('Unsupported execution mode; real-money execution is unavailable')
    with transaction(engine) as session:
        data=runtime(session)
        if data.get('execution_mode',mode)!=mode:
            raise SafetyError('Use a separate database for each execution mode')
        if not data and mode!='simulation' and session.get(State,1).cursor:
            raise SafetyError('Existing synthetic ledger cannot become a market ledger')
        data.update(execution_mode=mode,namespace=data.get('namespace',uuid.uuid4().hex[:16]))
        save_runtime(session,data)


def cancel_order(session, order):
    from .db import RemoteOrder
    if runtime(session).get('execution_mode')=='alpaca_paper':
        remote=session.get(RemoteOrder,order.id)
        if remote is None:
            raise SafetyError('Missing remote order intent')
        remote.cancel_requested=1
    else:
        SimulationBroker(session).cancel(order.id)


def process_bars(engine, bars, histories, market_session, *, now, remote=False, strategy_override=None, costs=None, interval_minutes=1):
    """One complete portfolio timestamp, atomic ledger and checkpoint. No network IO."""
    from .engine import process_signal
    if not bars or len({b.timestamp for b in bars})!=1 or now.tzinfo is None:
        raise SafetyError('Aligned completed portfolio bars required')
    stamp=bars[0].timestamp
    with transaction(engine) as session:
        state=session.get(State,1)
        data=runtime(session)
        state.heartbeat=datetime.now(timezone.utc).isoformat()
        if data.get('checkpoint') and stamp<=datetime.fromisoformat(data['checkpoint']):
            return False
        if state.mode=='stopped':
            return False
        needed=set(state.watchlist)|{p.symbol for p in session.scalars(select(Position))}
        if {b.symbol for b in bars}!=needed or len(bars)!=len(needed):
            raise SafetyError('Missing portfolio candle; refusing partial valuation')
        if not market_session.open < stamp <= market_session.close:
            raise SafetyError('Candle outside verified exchange session')
        if remote and not data.get('reconciled'):
            raise SafetyError('Broker reconciliation required')
        if data.get('session_date')!=market_session.date:
            data['overnight_symbols']=[] if data.get('daily_research') else [p.symbol for p in session.scalars(select(Position))]
            previous_observation=session.scalar(select(Observation).order_by(Observation.id.desc()).limit(1))
            data['day_start_equity']=previous_observation.equity if previous_observation else state.initial_cash
            data['session_date']=market_session.date
            # DAY orders must not fill across sessions in local simulation.
            if not remote and not data.get('daily_research'):
                for order in session.scalars(select(Order).where(Order.status.in_(ACTIVE))):
                    SimulationBroker(session).cancel(order.id)
        data.update(session_open=market_session.open.isoformat(),session_close=market_session.close.isoformat(),bar_minutes=interval_minutes)
        if costs: data['costs']=costs
        save_runtime(session,data)
        broker=SimulationBroker(session,**(costs or {}))
        cfg=RiskConfig(**state.risk)
        strategy=strategy_override or make_strategy(StrategyConfig(**state.strategy))
        for bar in sorted(bars,key=lambda b:b.symbol):
            if not bar.complete or bar.timestamp>now:
                raise SafetyError('Incomplete or future bar')
            if not remote:
                broker.advance(bar)
            pos=session.get(Position,bar.symbol)
            if pos: pos.price=bar.close
        session.flush()
        for bar in sorted(bars,key=lambda b:b.symbol):
            pos=session.get(Position,bar.symbol)
            exit_reason=None
            from .market import NY
            configured=market_session.open.astimezone(NY).replace(hour=cfg.flatten_at//60,minute=cfg.flatten_at%60)
            flatten=min(configured,market_session.close-timedelta(minutes=10))
            if pos:
                if bar.symbol in data.get('overnight_symbols',[]):
                    exit_reason='Overnight residual liquidation'
                elif state.mode=='flattening' or (stamp>=flatten and not data.get('daily_research')):
                    exit_reason='Calendar-aware end-of-day flatten'
                elif bar.close<=pos.stop:
                    exit_reason='Stop-loss threshold'
                elif bar.close>=pos.target:
                    exit_reason='Take-profit threshold'
            if exit_reason:
                for order in session.scalars(select(Order).where(Order.symbol==bar.symbol,Order.side=='buy',Order.status.in_(ACTIVE))):
                    cancel_order(session,order)
                signal=Signal(symbol=bar.symbol,timestamp=stamp,side='sell',reason=exit_reason,strategy='risk-exit-v1')
                process_signal(session,signal,bar,now)
            elif state.mode=='running' and StrategyConfig(**state.strategy).enabled:
                prefix=histories[bar.symbol]
                if not prefix or prefix[-1]!=bar or any(c.timestamp>stamp for c in prefix):
                    raise SafetyError('History contains future or mismatched candle')
                process_signal(session,strategy.evaluate(prefix),bar,now)
        session.flush()
        session.add(Observation(timestamp=stamp.isoformat(),equity=account(session)['equity'],prices={b.symbol:b.close for b in bars}))
        data=runtime(session)
        data['overnight_symbols']=[symbol for symbol in data.get('overnight_symbols',[]) if session.get(Position,symbol) is not None]
        data.update(checkpoint=stamp.isoformat(),data_status='completed IEX candles',last_data_at=stamp.isoformat())
        save_runtime(session,data)
        state.cursor+=1
        if state.mode=='flattening' and not list(session.scalars(select(Position))):
            state.mode='paused'
        return True
