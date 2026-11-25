from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import select, func
from fastapi.testclient import TestClient
from ghosttrade.db import database, transaction, State, Order, Position, Fill, Decision, Observation
from ghosttrade.data import synthetic_candle
from ghosttrade.domain import Signal, RiskConfig
from ghosttrade.engine import control, step, process_signal
from ghosttrade.brokers import SimulationBroker, AlpacaPaperBroker
from ghosttrade.risk import approve
from ghosttrade.portfolio import account
from ghosttrade.api import create_app
from ghosttrade.backtest import run_backtest


@pytest.fixture
def db(tmp_path):
    engine = database('sqlite:///' + str(tmp_path / 'test.db'))
    yield engine
    engine.dispose()


def buy(bar):
    return Signal(symbol=bar.symbol, timestamp=bar.timestamp, side='buy', reason='test')


def test_vertical_slice_and_restart(db):
    control(db, 'start')
    for _ in range(65):
        step(db)
    with transaction(db) as s:
        assert s.scalar(select(func.count()).select_from(Fill)) > 0
        assert s.scalar(select(func.count()).select_from(Position)) > 0
        assert s.get(State, 1).cursor == 65
        before = account(s)
    reopened = database(str(db.url))
    with transaction(reopened) as s:
        assert account(s) == before
    step(reopened)
    with transaction(reopened) as s:
        assert s.get(State, 1).cursor == 66
        assert s.scalar(select(func.count()).select_from(Observation)) == 66
    reopened.dispose()


def test_duplicate_and_partial_reservations(db):
    control(db, 'start')
    bar = synthetic_candle('AAPL', 30)
    with transaction(db) as s:
        assert process_signal(s, buy(bar), bar, bar.timestamp) == 'approved entry'
        assert process_signal(s, buy(bar), bar, bar.timestamp) == 'duplicate'
        order = s.scalar(select(Order))
        reserved = order.reserved
        broker = SimulationBroker(s, max_fill_qty=1)
        broker.advance(bar)
        assert order.filled == 0
        broker.advance(synthetic_candle('AAPL', 31))
        assert order.filled == 1 and order.status == 'partial'
        assert 0 < order.reserved < reserved
        assert account(s)['buying_power'] >= 0
        assert s.get(Position, 'AAPL').qty == 1
        broker.cancel(order.id)
        assert order.reserved == 0 and order.status == 'cancelled'


@pytest.mark.parametrize('change,age,reason', [({'complete':False},0,'stale'),({},1000,'stale'),({},-1,'stale')])
def test_bad_data_fails_closed(db, change, age, reason):
    control(db,'start')
    bar = synthetic_candle('AAPL',30).model_copy(update=change)
    with transaction(db) as s:
        result = approve(s,buy(bar),bar,bar.timestamp+timedelta(seconds=age))
        assert result.qty == 0 and reason in result.reason


@pytest.mark.parametrize('changes,reason', [({'max_allocation':1},'allocation'),({'max_position':1},'allocation'),({'risk_per_trade':.001},'allocation')])
def test_capital_limits(db,changes,reason):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        s.get(State,1).risk=RiskConfig(**changes).model_dump()
        result=approve(s,buy(bar),bar,bar.timestamp)
        assert result.qty==0 and reason in result.reason


def test_kill_and_exit_are_distinct(db):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        process_signal(s,buy(bar),bar,bar.timestamp)
        SimulationBroker(s,max_fill_qty=1).advance(synthetic_candle('AAPL',31))
    control(db,'kill')
    with transaction(db) as s:
        assert s.get(State,1).killed
        assert s.scalar(select(Order)).status=='cancelled'
        assert s.get(Position,'AAPL').qty==1
        fresh=synthetic_candle('MSFT',32)
        assert approve(s,buy(fresh),fresh,fresh.timestamp).reason=='entries blocked'
        bar=synthetic_candle('AAPL',32)
        sell=Signal(symbol='AAPL',timestamp=bar.timestamp,side='sell',reason='exit')
        assert approve(s,sell,bar,bar.timestamp).qty==1
    with pytest.raises(ValueError): control(db,'start')


def test_gap_order_failure_releases_cash(db):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        process_signal(s,buy(bar),bar,bar.timestamp)
        gap=synthetic_candle('AAPL',31).model_copy(update={'open':bar.close*2})
        SimulationBroker(s).advance(gap)
        assert s.scalar(select(Order)).status=='rejected'
        assert account(s)['reserved']==0
        assert account(s)['cash']==100000
        assert not list(s.scalars(select(Position)))


def test_transaction_failure_rolls_back(db,monkeypatch):
    control(db,'start')
    original=SimulationBroker.advance
    def fail(self,bar):
        original(self,bar)
        raise RuntimeError('injected crash')
    monkeypatch.setattr(SimulationBroker,'advance',fail)
    with pytest.raises(RuntimeError):step(db)
    with transaction(db) as s:
        assert s.get(State,1).cursor==0
        assert s.scalar(select(func.count()).select_from(Observation))==0
    monkeypatch.setattr(SimulationBroker,'advance',original)
    assert step(db)


def test_serialized_worker_steps(db):
    control(db,'start')
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _:step(db),range(8)))
    with transaction(db) as s:
        assert s.get(State,1).cursor==8
        assert s.scalar(select(func.count()).select_from(Observation))==8


def test_loss_and_trade_limits(db):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        state=s.get(State,1)
        state.cash=99000
        assert approve(s,buy(bar),bar,bar.timestamp).reason=='daily loss limit'
        state.cash=100000
        state.risk=RiskConfig(max_daily_trades=1).model_dump()
        process_signal(s,buy(bar),bar,bar.timestamp)
        other=synthetic_candle('MSFT',30)
        assert approve(s,buy(other),other,other.timestamp).reason=='daily trade limit'


def test_no_short_and_position_limit(db):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        sell=buy(bar).model_copy(update={'side':'sell'})
        assert approve(s,sell,bar,bar.timestamp).qty==0
        s.get(State,1).risk=RiskConfig(max_positions=1).model_dump()
        process_signal(s,buy(bar),bar,bar.timestamp)
        other=synthetic_candle('MSFT',30)
        assert approve(s,buy(other),other,other.timestamp).reason=='position count limit'


def test_api_auth_validation_and_snapshot(db):
    with TestClient(create_app(db,'test-secret')) as c:
        assert c.get('/api/state').json()['account']['cash']==100000
        assert c.post('/api/control',json={'action':'start'}).status_code==401
        headers={'Authorization':'Bearer test-secret'}
        assert c.put('/api/risk',json={'stop_loss':-1},headers=headers).status_code==422
        assert c.post('/api/control',json={'action':'start'},headers=headers).status_code==200
        step(db)
        snapshot=c.get('/api/state').json()
        assert snapshot['paper'] and snapshot['worker_online'] and len(snapshot['observations'])==1
        assert c.put('/api/risk',json={},headers=headers).status_code==409
        assert c.post('/api/control',json={'action':'live'},headers=headers).status_code==422
        assert c.post('/api/webhook',json={}).status_code==404


def test_backtest_real_computation():
    result=run_backtest()
    assert result['trade_count']>0
    assert result['fees']>0
    assert len(result['equity_curve'])==390
    assert result['net_return']==pytest.approx(result['equity_curve'][-1]['equity']/100000-1)
    assert result['sharpe'] is None


def test_alpaca_hardwired_paper(monkeypatch):
    from alpaca.trading.client import TradingClient
    captured={}
    def init(self,*args,**kwargs):captured.update(kwargs)
    monkeypatch.setattr(TradingClient,'__init__',init)
    AlpacaPaperBroker('fake','fake')
    assert captured=={'paper':True}


def test_finite_values_and_windows():
    for bad in (float('nan'),float('inf'),-1):
        with pytest.raises(ValueError):RiskConfig(max_position=bad)
    with pytest.raises(ValueError):RiskConfig(entry_start=940,entry_end=930)


def test_chronological_split():
    import pandas as pd
    from ghosttrade.ml import chronological_split
    frame=pd.DataFrame({'close':range(100)})
    train,valid,test=chronological_split(frame)
    assert train.index.max()<valid.index.min()<valid.index.max()<test.index.min()


def test_pause_cancels_entries_stop_freezes_and_flatten_exits(db):
    control(db,'start')
    for _ in range(65):step(db)
    control(db,'pause')
    with transaction(db) as s:
        assert all(o.side=='sell' or o.status not in ('pending','partial') for o in s.scalars(select(Order)))
        assert list(s.scalars(select(Position)))
    control(db,'stop')
    assert not step(db)
    control(db,'flatten')
    for _ in range(10):step(db)
    with transaction(db) as s:
        assert not list(s.scalars(select(Position)))
        assert s.get(State,1).mode=='paused'
        assert account(s)['reserved']==0
        assert account(s)['cash']==pytest.approx(100000+sum(f.pnl for f in s.scalars(select(Fill)) if f.pnl is not None))


def test_end_of_day_closes_positions(db):
    control(db,'start')
    for _ in range(390):step(db)
    with transaction(db) as s:
        assert s.get(State,1).mode=='stopped'
        assert not list(s.scalars(select(Position)))
        assert account(s)['reserved']==0
    with pytest.raises(ValueError):control(db,'start')


def test_invalid_state_blocks_exit(db):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        s.get(State,1).cash=-1
        signal=buy(bar).model_copy(update={'side':'sell'})
        assert approve(s,signal,bar,bar.timestamp).reason=='unverified account'


def test_strategy_has_no_future_data():
    from ghosttrade.strategies import EMACrossover
    from ghosttrade.domain import StrategyConfig
    from ghosttrade.data import history
    candles=history('AAPL',60)
    strategy=EMACrossover(StrategyConfig())
    before=strategy.evaluate(candles[:40])
    candles[50]=candles[50].model_copy(update={'close':99999})
    assert strategy.evaluate(candles[:40])==before


def test_standalone_worker_without_browser(db):
    import os
    import subprocess
    import sys
    import time
    control(db,'start')
    env={**os.environ,'GHOSTTRADE_DB':str(db.url),'GHOSTTRADE_MODE':'simulation','GHOSTTRADE_TICK_SECONDS':'0.1'}
    process=subprocess.Popen([sys.executable,'-m','ghosttrade.worker'],env=env,
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    try:
        deadline=time.monotonic()+10
        cursor=0
        while time.monotonic()<deadline:
            with transaction(db) as s:
                cursor=s.get(State,1).cursor
            if cursor>=3:break
            if process.poll() is not None:pytest.fail('Worker exited unexpectedly')
            time.sleep(.1)
        assert cursor>=3
    finally:
        process.terminate()
        process.wait(timeout=5)
    with transaction(db) as s:
        saved_cursor=s.get(State,1).cursor
    step(db)
    with transaction(db) as s:
        assert s.get(State,1).cursor==saved_cursor+1


def test_partial_fill_survives_reopening(db):
    control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        process_signal(s,buy(bar),bar,bar.timestamp)
        SimulationBroker(s,max_fill_qty=1).advance(synthetic_candle('AAPL',31))
        before=account(s)
    reopened=database(str(db.url))
    try:
        with transaction(reopened) as s:
            assert account(s)==before
            order=s.scalar(select(Order))
            assert order.filled==1 and order.status=='partial'
            SimulationBroker(s,max_fill_qty=1).advance(synthetic_candle('AAPL',32))
            assert order.filled==2
            assert s.get(Position,'AAPL').qty==2
    finally:
        reopened.dispose()
