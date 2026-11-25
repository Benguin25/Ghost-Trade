from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
import pytest
from sqlalchemy import select
from ghosttrade.db import database, transaction, State, Order, Fill, RemoteOrder, Position
from ghosttrade.runtime import bind_mode, runtime, save_runtime, process_bars
from ghosttrade.market import MarketData, MarketSession
from ghosttrade.data import START, synthetic_candle, history
from ghosttrade.domain import Signal, StrategyConfig
from ghosttrade.engine import process_signal, control
from ghosttrade.paper import PaperExecution


@pytest.fixture
def db(tmp_path):
    engine=database('sqlite:///'+str(tmp_path/'ledger.db'))
    yield engine
    engine.dispose()


class FakeBroker:
    def __init__(self):
        self.client=self
        self.orders={}
        self.positions_list=[]
        self.cash=100000
        self.submissions=0
        self.timeout=False
    def account(self):
        return NS(id='paper-account',cash=str(self.cash),buying_power=str(self.cash),status='ACTIVE',currency='USD',trading_blocked=False)
    def positions(self): return self.positions_list
    def get_orders(self,request): return [o for o in self.orders.values() if o.status not in ('filled','canceled','rejected')]
    def get_order_by_client_id(self,client_id): return self.orders[client_id]
    def submit(self,signal,approval,client_id):
        self.submissions+=1
        order=NS(id='remote-'+client_id,client_order_id=client_id,symbol=signal.symbol,side=signal.side,qty=str(approval.qty),filled_qty='0',filled_avg_price=None,status='new',filled_at=None,updated_at=datetime.now(timezone.utc))
        self.orders[client_id]=order
        if self.timeout: raise TimeoutError('simulated uncertain outcome')
        return order
    def cancel(self,remote_id):
        for o in self.orders.values():
            if o.id==remote_id: o.status='canceled'
    def fill(self,client_id,qty,price=100):
        o=self.orders[client_id]
        delta=qty-int(o.filled_qty)
        self.cash-=delta*price
        o.filled_qty=str(qty);o.filled_avg_price=str(price);o.filled_at=datetime.now(timezone.utc)
        o.status='filled' if qty==int(o.qty) else 'partially_filled'
        self.positions_list=[NS(symbol=o.symbol,side='long',qty=str(qty),avg_entry_price=str(price),current_price=str(price))]


def prepare(db):
    bind_mode(db,'alpaca_paper')
    broker=FakeBroker(); execution=PaperExecution(db,broker)
    execution.reconcile()
    bar=synthetic_candle('AAPL',30)
    now=datetime.now(timezone.utc)
    # Risk evaluation uses an explicit verified replay instant; dispatch tests refresh intent wall time.
    control(db,'start')
    with transaction(db) as s:
        assert process_signal(s,Signal(symbol='AAPL',timestamp=bar.timestamp,side='buy',reason='test'),bar,bar.timestamp)=='approved entry'
        order=s.scalar(select(Order)); order.created_at=now.isoformat()
        oid=order.id
    return broker,execution,oid


def test_remote_partial_fill_restart_and_idempotency(db):
    broker,execution,oid=prepare(db)
    execution.dispatch()
    assert broker.submissions==1
    broker.fill(oid,1)
    execution.reconcile();execution.reconcile()
    with transaction(db) as s:
        assert s.get(Order,oid).filled==1
        assert len(list(s.scalars(select(Fill))))==1
        assert s.get(State,1).cash==99900
        assert s.get(Order,oid).reserved>0
    restarted=PaperExecution(db,broker)
    restarted.dispatch();restarted.reconcile()
    assert broker.submissions==1
    control(db,'kill')
    with transaction(db) as s:
        assert s.get(Order,oid).reserved>0
        assert s.get(RemoteOrder,oid).cancel_requested
    restarted.dispatch();restarted.reconcile()
    with transaction(db) as s:
        assert s.get(Order,oid).status=='cancelled'
        assert s.get(Order,oid).reserved==0
        assert s.get(Position,'AAPL').qty==1


def test_timeout_after_acceptance_does_not_resubmit(db):
    broker,execution,oid=prepare(db)
    broker.timeout=True
    with pytest.raises(TimeoutError): execution.dispatch()
    with transaction(db) as s: assert s.get(RemoteOrder,oid).stage=='submitting'
    execution.reconcile();execution.dispatch()
    assert broker.submissions==1


def test_unmanaged_position_and_cash_fail_closed(db):
    broker,execution,oid=prepare(db)
    broker.cash-=100
    with pytest.raises(ValueError): execution.reconcile()
    with transaction(db) as s: assert not runtime(s)['reconciled']
    with pytest.raises(ValueError): execution.dispatch()


def test_kill_before_dispatch_never_submits(db):
    broker,execution,oid=prepare(db)
    control(db,'kill');execution.dispatch()
    assert broker.submissions==0


def test_execution_mode_isolation(db):
    bind_mode(db,'simulation')
    with pytest.raises(ValueError): bind_mode(db,'alpaca_paper')
    with pytest.raises(ValueError): bind_mode(db,'live')


def test_calendar_early_close_and_completed_aggregation(tmp_path):
    day=START.date()
    opened=START
    closed=START+timedelta(minutes=5)
    class Calendar:
        def get_calendar(self,request):return [NS(date=day,open=opened,close=closed)]
    class History:
        def fetch(self,*args):
            return NS(data={'SPY':[NS(timestamp=opened+timedelta(minutes=i),open=100,high=101,low=99,close=100+i*.1,volume=100) for i in range(5)]})
    market=MarketData(History(),Calendar(),tmp_path/'market.db')
    bars,sessions=market.fetch(['SPY'],'5m',opened,closed,now=closed+timedelta(minutes=1))
    assert len(bars)==1 and bars[0].timestamp==closed and bars[0].volume==500
    partial,_=market.fetch(['SPY'],'5m',opened,closed,now=closed+timedelta(seconds=10))
    assert partial==[]
    assert sessions[0].close==closed


def test_shared_replay_calendar_and_daily_baseline(db):
    bind_mode(db,'market_simulation');control(db,'start')
    with transaction(db) as s:
        s.get(State,1).watchlist=['AAPL']
    bars=history('AAPL',35)
    session=MarketSession(str(START.date()),START,START+timedelta(minutes=60))
    assert process_bars(db,[bars[-1]],{'AAPL':bars},session,now=bars[-1].timestamp)
    assert not process_bars(db,[bars[-1]],{'AAPL':bars},session,now=bars[-1].timestamp)
    with transaction(db) as s:
        assert runtime(s)['day_start_equity']==100000
        assert s.get(State,1).cursor==1


def test_historical_replay_and_local_model():
    from ghosttrade.historical import HistoricalRequest,replay
    from ghosttrade.learning import train_model,LogisticStrategy
    bars=history('AAPL',389)
    session=MarketSession(str(START.date()),START,START+timedelta(minutes=390))
    request=HistoricalRequest(symbols=['AAPL'],start=START,end=session.close,interval='1m')
    result=replay(request,bars,[session])
    assert result['trade_count']>0 and result['fees']>0
    assert result['net_return']==pytest.approx(result['equity_curve'][-1]['equity']/100000-1)
    artifact=train_model(bars[:220],horizon=5)
    model=LogisticStrategy(artifact)
    with pytest.raises(ValueError):model.evaluate(bars[:220])
    signal=model.evaluate(bars[:250])
    assert 0<=signal.confidence<=1
    assert model.evaluate(bars[:250])==signal


def test_rejected_order_and_full_fill_release_reservations(db):
    broker,execution,oid=prepare(db)
    execution.dispatch()
    broker.orders[oid].status='rejected'
    execution.reconcile()
    with transaction(db) as s:
        assert s.get(Order,oid).status=='rejected'
        assert s.get(Order,oid).reserved==0


def test_unknown_remote_outcome_blocks_without_duplicate(db):
    broker,execution,oid=prepare(db)
    class NotFound(Exception): status_code=404
    with transaction(db) as s: s.get(RemoteOrder,oid).stage='submitting'
    def missing(client_id): raise NotFound()
    broker.get_order_by_client_id=missing
    with pytest.raises(ValueError): execution.reconcile()
    assert broker.submissions==0
    with pytest.raises(ValueError): execution.dispatch()


def test_unmanaged_remote_order_blocks_bootstrap(db):
    bind_mode(db,'alpaca_paper')
    broker=FakeBroker()
    broker.orders['other']=NS(client_order_id='other',status='new')
    with pytest.raises(ValueError): PaperExecution(db,broker).reconcile()


def test_market_holiday_missing_minute_and_calendar_cache(tmp_path):
    class Calendar:
        calls=0
        def get_calendar(self,request):
            self.calls+=1
            return []
    calendar=Calendar()
    market=MarketData(None,calendar,tmp_path/'holiday.db')
    assert market.sessions(START.date(),START.date())==[]
    assert market.sessions(START.date(),START.date())==[]
    assert calendar.calls==1
    class TradingCalendar:
        def get_calendar(self,request):return [NS(date=START.date(),open=START,close=START+timedelta(minutes=5))]
    class MissingHistory:
        def fetch(self,*args):return NS(data={'SPY':[NS(timestamp=START,open=100,high=100,low=100,close=100,volume=10)]})
    market=MarketData(MissingHistory(),TradingCalendar(),tmp_path/'missing.db')
    bars,_=market.fetch(['SPY'],'5m',START,START+timedelta(minutes=5),now=START+timedelta(minutes=10))
    assert not bars and len(market.last_gaps)==1


def test_validation_selection_never_runs_losing_candidates_on_test(monkeypatch):
    from ghosttrade.optimization import optimize, walk_forward
    from ghosttrade.historical import HistoricalRequest
    calls=[]
    days=[MarketSession(str((START+timedelta(days=i)).date()),START+timedelta(days=i),START+timedelta(days=i,minutes=390)) for i in range(20)]
    request=HistoricalRequest(start=START,end=days[-1].close)
    def fake(request,*args,**kwargs):
        calls.append((request.start,request.end,request.strategy.name))
        return {'net_return':.01,'trade_count':20,'max_drawdown':.01,'expectancy':2 if request.strategy.name=='rsi' else 1}
    monkeypatch.setattr('ghosttrade.optimization.replay',fake)
    result=optimize(request,[{'name':'ema'},{'name':'rsi'}],[],days)
    assert result['selected']['name']=='rsi'
    assert len([call for call in calls if call[1]==request.end])==1
    assert calls[-1][2]=='rsi'
    calls.clear()
    folds=walk_forward(request,[{'name':'rsi'}],[],days)
    assert len(folds['folds'])==1
    assert calls[-1][0]==days[14].close and calls[-1][1]==days[19].close


def test_risk_session_rollover_resets_loss_baseline(db):
    from ghosttrade.risk import approve
    bind_mode(db,'market_simulation');control(db,'start')
    with transaction(db) as s:
        state=s.get(State,1);state.cash=99000
        bar=synthetic_candle('AAPL',30)
        data=runtime(s);data['day_start_equity']=99000;save_runtime(s,data)
        assert approve(s,Signal(symbol='AAPL',timestamp=bar.timestamp,side='buy',reason='test'),bar,bar.timestamp).qty>0
        data['session_open']=START.isoformat();data['session_close']=(START+timedelta(minutes=60)).isoformat();save_runtime(s,data)
        assert approve(s,Signal(symbol='AAPL',timestamp=bar.timestamp,side='buy',reason='test'),bar,bar.timestamp).reason=='calendar entry cutoff'


def test_process_gap_does_not_fill_missing_open(db):
    from ghosttrade.historical import HistoricalRequest,replay
    bars=history('AAPL',100)
    session=MarketSession(str(START.date()),START,START+timedelta(minutes=390))
    request=HistoricalRequest(symbols=['AAPL'],start=START,end=session.close,interval='1m')
    result=replay(request,bars[:50]+bars[55:],[session])
    assert result['skipped_batches']==1


def test_daily_replay_fills_next_session_open_and_holds_overnight():
    from ghosttrade.historical import HistoricalRequest,replay
    from ghosttrade.domain import Candle
    from zoneinfo import ZoneInfo
    from datetime import time
    class Once:
        def evaluate(self,bars):
            last=bars[-1]
            return Signal(symbol=last.symbol,timestamp=last.timestamp,side='buy' if len(bars)==1 else 'hold',reason='daily test',strategy='daily-test')
    sessions=[];bars=[]
    for offset in range(3):
        day=START+timedelta(days=offset)
        session=MarketSession(day.date().isoformat(),day,day+timedelta(minutes=390))
        sessions.append(session)
        bars.append(Candle(symbol='SPY',timestamp=session.close,open=100+offset*.1,high=101,low=99,close=100+offset*.1,volume=10000))
    request=HistoricalRequest(symbols=['SPY'],start=START,end=sessions[-1].close,interval='1d')
    result=replay(request,bars,sessions,strategy_override=Once())
    assert len(result['trades'])==1 and result['trades'][0]['side']=='buy'
    assert result['trades'][0]['timestamp']==sessions[1].close.isoformat()
    assert result['open_positions']


def test_live_simulator_cannot_fill_at_open_before_decision(db):
    from ghosttrade.brokers import SimulationBroker
    bind_mode(db,'market_simulation');control(db,'start')
    bar=synthetic_candle('AAPL',30)
    with transaction(db) as s:
        data=runtime(s);data.update(session_open=START.isoformat(),session_close=(START+timedelta(minutes=390)).isoformat(),bar_minutes=1);save_runtime(s,data)
        signal=Signal(symbol=bar.symbol,timestamp=bar.timestamp,side='buy',reason='latency test')
        process_signal(s,signal,bar,bar.timestamp+timedelta(seconds=35))
        broker=SimulationBroker(s)
        broker.advance(synthetic_candle('AAPL',31))
        assert s.scalar(select(Order)).filled==0
        broker.advance(synthetic_candle('AAPL',32))
        assert s.scalar(select(Order)).filled>0


def test_worker_lock_excludes_second_owner(tmp_path):
    from ghosttrade.live import WorkerLock
    path=str(tmp_path/'lock')
    with WorkerLock(path):
        with pytest.raises(RuntimeError):
            with WorkerLock(path): pass
    with WorkerLock(path): pass


def test_sdk_transport_has_timeout_and_no_hidden_retries(monkeypatch):
    from ghosttrade.transport import TimeoutAdapter,configure_transport
    from requests.adapters import HTTPAdapter
    from alpaca.trading.client import TradingClient
    captured={}
    monkeypatch.setattr(HTTPAdapter,'send',lambda self,request,**kwargs:captured.update(kwargs))
    adapter=TimeoutAdapter()
    adapter.send(object(),timeout=None)
    assert captured['timeout']==(5,15) and adapter.max_retries.total==0
    client=configure_transport(TradingClient('fake','fake',paper=True))
    assert client._retry==0 and isinstance(client._session.get_adapter('https://paper-api.alpaca.markets'),TimeoutAdapter)


def test_market_worker_processes_fresh_bars_once_and_blocks_missing(db):
    from ghosttrade.live import MarketWorker
    bind_mode(db,'market_simulation');control(db,'start')
    with transaction(db) as s:s.get(State,1).watchlist=['AAPL']
    bars=history('AAPL',60)
    now=bars[-1].timestamp+timedelta(seconds=40)
    session=MarketSession(str(START.date()),START,START+timedelta(minutes=390))
    class Feed:
        last_gaps=[]
        calendar_client=NS(get_clock=lambda:NS(timestamp=now,is_open=True))
        data=bars
        def poll(self,symbols,now):return self.data,[session]
    feed=Feed();worker=MarketWorker(db,feed)
    assert worker.tick(now)
    assert not worker.tick(now)
    feed.data=bars[:-1]
    with pytest.raises(ValueError):worker.tick(now)
    with transaction(db) as s:assert s.get(State,1).cursor==1


def test_api_remote_unverified_account_is_explicit(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from ghosttrade.api import create_app
    monkeypatch.setenv('GHOSTTRADE_MODE','alpaca_paper')
    engine=database('sqlite:///'+str(tmp_path/'api-paper.db'))
    try:
        with TestClient(create_app(engine,'token')) as c:
            state=c.get('/api/state').json()
            assert state['execution_mode']=='alpaca_paper'
            assert state['account_verified'] is False
            assert state['session_bars']==0
            assert 'broker_account' not in state['runtime']
    finally:engine.dispose()


def test_historical_api_auth_persistence_and_candles(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from ghosttrade.api import create_app
    from ghosttrade.market import MarketData
    monkeypatch.setenv('GHOSTTRADE_MODE','simulation')
    monkeypatch.setattr(MarketData,'configured',lambda:object())
    monkeypatch.setattr('ghosttrade.historical.run_historical',lambda *args:{'net_return':0,'trade_count':0,'equity_curve':[]})
    engine=database('sqlite:///'+str(tmp_path/'api-research.db'))
    try:
        with TestClient(create_app(engine,'token')) as c:
            payload={'start':START.isoformat(),'end':(START+timedelta(days=1)).isoformat()}
            assert c.post('/api/historical-backtest',json=payload).status_code==401
            response=c.post('/api/historical-backtest',json=payload,headers={'Authorization':'Bearer token'})
            assert response.status_code==200
            eid=response.json()['experiment_id']
            assert c.get(f'/api/experiments/{eid}').json()['result']['trade_count']==0
            assert 'result' not in c.get('/api/experiments?summary=true').json()[0]
            assert c.get('/api/candles').json()==[]
            assert c.get('/').status_code==200
    finally:engine.dispose()


def test_remote_risk_approved_exit_accounts_once(db):
    broker,execution,oid=prepare(db)
    execution.dispatch();broker.fill(oid,1);execution.reconcile()
    control(db,'pause');execution.dispatch();execution.reconcile()
    bar=synthetic_candle('AAPL',32)
    with transaction(db) as s:
        signal=Signal(symbol='AAPL',timestamp=bar.timestamp,side='sell',reason='verified exit',strategy='risk-exit-test')
        assert process_signal(s,signal,bar,bar.timestamp)=='approved exit'
        sell=s.scalar(select(Order).where(Order.side=='sell'))
        sell.created_at=datetime.now(timezone.utc).isoformat()
        sell_id=sell.id
    execution.dispatch()
    order=broker.orders[sell_id]
    order.filled_qty='1';order.filled_avg_price='101';order.status='filled';order.filled_at=datetime.now(timezone.utc)
    broker.cash+=101;broker.positions_list=[]
    execution.reconcile();execution.reconcile()
    with transaction(db) as s:
        assert s.get(Position,'AAPL') is None
        assert s.get(State,1).cash==100001
        fills=list(s.scalars(select(Fill)))
        assert len(fills)==2 and fills[-1].pnl==1



def test_stale_reconciliation_blocks_dispatch(db):
    broker,execution,oid=prepare(db)
    with transaction(db) as s:
        data=runtime(s);data['reconciled_at']=(datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat();save_runtime(s,data)
    with pytest.raises(ValueError,match='stale'):execution.dispatch()
    assert broker.submissions==0


def test_cancel_fill_race_commits_final_fill_once(db):
    broker,execution,oid=prepare(db)
    execution.dispatch()
    control(db,'pause')
    execution.dispatch()
    broker.fill(oid,1)
    broker.orders[oid].status='canceled'
    execution.reconcile();execution.reconcile()
    with transaction(db) as s:
        assert s.get(Order,oid).status=='cancelled'
        assert s.get(Order,oid).reserved==0
        assert s.get(Position,'AAPL').qty==1
        assert len(list(s.scalars(select(Fill))))==1


def test_inconsistent_broker_snapshot_rolls_back_fill(db):
    broker,execution,oid=prepare(db)
    execution.dispatch();broker.fill(oid,1)
    broker.cash-=100
    with pytest.raises(ValueError):execution.reconcile()
    with transaction(db) as s:
        assert s.get(Order,oid).filled==0
        assert s.get(Position,'AAPL') is None
        assert not list(s.scalars(select(Fill)))
        assert not runtime(s)['reconciled']
    broker.cash+=100
    execution.reconcile()
    with transaction(db) as s:assert s.get(Order,oid).filled==1
