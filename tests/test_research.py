import pytest
import pandas as pd
from datetime import timedelta
from ghosttrade.data import history, AlpacaHistory, START
from ghosttrade.domain import StrategyConfig
from ghosttrade.features import indicators
from ghosttrade.strategies import make_strategy, REGISTRY
from ghosttrade.ml import feature_dataset, dataset_split, ModelMetadata


@pytest.mark.parametrize('name', REGISTRY)
def test_strategy_contract_and_prefix_invariance(name):
    bars = history('AAPL', 90)
    strategy = make_strategy(StrategyConfig(name=name))
    result = strategy.evaluate(bars[:60])
    assert result.symbol == 'AAPL' and result.timestamp == bars[59].timestamp
    assert result.side in ('buy', 'sell', 'hold') and result.reason
    bars[70] = bars[70].model_copy(update={'close':9999})
    assert strategy.evaluate(bars[:60]) == result
    with pytest.raises(ValueError): strategy.evaluate(bars[:2][::-1])
    with pytest.raises(ValueError): strategy.evaluate([bars[0].model_copy(update={'complete':False})])


def test_indicator_reference_values():
    bars = [c.model_copy(update={'open':100.,'high':100.,'low':100.,'close':100.,'volume':10}) for c in history('AAPL',40)]
    f = indicators(bars)
    assert f.iloc[-1].sma == 100
    assert f.iloc[-1].rsi == 50
    assert f.iloc[-1].atr == 0
    assert f.iloc[-1].vwap == 100
    assert f.iloc[-1].relative_volume == 1
    assert f.iloc[-1].momentum == 0
    assert f.iloc[-1].macd == 0
    assert f.iloc[-1].upper == f.iloc[-1].lower == 100
    rising = [b.model_copy(update={'open':100+i,'high':100+i,'low':100+i,'close':100+i}) for i,b in enumerate(bars)]
    assert indicators(rising).iloc[-1].rsi == 100


def test_feature_labels_and_purged_split():
    bars = history('AAPL',180)
    frame = feature_dataset(bars, horizon=5)
    timestamp = frame.index[0]
    i = next(i for i,b in enumerate(bars) if b.timestamp==timestamp)
    assert frame.iloc[0].target_return == pytest.approx(bars[i+5].close/bars[i].close-1)
    shorter = feature_dataset(bars[:120], horizon=5)
    pd.testing.assert_frame_equal(frame.loc[shorter.index], shorter)
    train, valid, test = dataset_split(frame, 5)
    assert train.index[-1]+timedelta(minutes=5) < valid.index[0]
    assert valid.index[-1]+timedelta(minutes=5) < test.index[0]
    with pytest.raises(ValueError):
        ModelMetadata(name='bad',version='1',horizon=5,features=['target_return'],training_end=START,dataset_sha256='a'*64)


@pytest.mark.parametrize('interval', ['1m','5m','15m','1h','1d'])
def test_history_request_uses_iex(monkeypatch, interval):
    from alpaca.data.historical import StockHistoricalDataClient
    captured = []
    monkeypatch.setattr(StockHistoricalDataClient, 'get_stock_bars', lambda self,request:captured.append(request) or 'bars')
    provider = AlpacaHistory('fake','fake')
    assert provider.fetch(['SPY'],interval,START,START+timedelta(days=1)) == 'bars'
    assert captured[0].feed.value == 'iex'
    assert captured[0].symbol_or_symbols == ['SPY']


def test_registry_api_and_config_persistence(tmp_path):
    from ghosttrade.api import create_app
    from ghosttrade.db import database
    from fastapi.testclient import TestClient
    db = database('sqlite:///'+str(tmp_path/'api.db'))
    try:
        with TestClient(create_app(db,'token')) as client:
            assert len(client.get('/api/strategies').json()['strategies']) == 8
            cfg=StrategyConfig(name='rsi',period=10).model_dump()
            assert client.put('/api/strategy',json=cfg).status_code==401
            assert client.put('/api/strategy',json=cfg,headers={'Authorization':'Bearer token'}).status_code==200
            assert client.get('/api/state').json()['state']['strategy']['name']=='rsi'
            assert client.get('/api/experiments').json()==[]
    finally: db.dispose()

@pytest.mark.parametrize('name', ['rsi', 'bollinger', 'momentum', 'combined', 'orb'])
def test_directional_signal_examples(name):
    bars = [c.model_copy(update={'open':100.,'high':100.,'low':100.,'close':100.,'volume':100}) for c in history('AAPL',50)]
    if name in ('rsi','bollinger'):
        bars[-1] = bars[-1].model_copy(update={'open':80.,'high':80.,'low':80.,'close':80.})
    elif name == 'combined':
        bars = [c.model_copy(update={'open':100+i%3,'high':100+i%3,'low':100+i%3,'close':100+i%3}) for i,c in enumerate(bars)]
        bars[-1]=bars[-1].model_copy(update={'open':103.,'high':103.,'low':103.,'close':103.,'volume':1000})
    else:
        bars[-1] = bars[-1].model_copy(update={'open':120.,'high':120.,'low':120.,'close':120.,'volume':1000})
    signal = make_strategy(StrategyConfig(name=name)).evaluate(bars)
    assert signal.side == 'buy'


@pytest.mark.parametrize('name', ['ema','macd','vwap'])
def test_crossover_signal_examples(name):
    bars = [c.model_copy(update={'open':100.,'high':100.,'low':100.,'close':100.,'volume':100}) for c in history('AAPL',50)]
    bars[-1] = bars[-1].model_copy(update={'open':110.,'high':110.,'low':110.,'close':110.})
    assert make_strategy(StrategyConfig(name=name)).evaluate(bars).side == 'buy'


def test_grid_and_constrained_rankings():
    from ghosttrade.research import parameter_grid, rank_results
    assert len(parameter_grid({'name':'rsi'},{'period':[10,14],'oversold':[20,30]}))==4
    with pytest.raises(ValueError): parameter_grid({}, {'period':list(range(2,30))})
    with pytest.raises(ValueError): parameter_grid({}, {'name':['unknown']})
    rows=[{'id':i,'result':{'expectancy':profit,'trade_count':count,'max_drawdown':.01}}
          for i,profit,count in [(1,100,1),(2,5,20),(3,-1,20)]]
    ranked=rank_results(rows)
    assert [r['id'] for r in ranked]==[2,3,1]
    assert not ranked[-1]['eligible']


def test_comparison_api_persists_results(tmp_path, monkeypatch):
    from ghosttrade.api import create_app
    from ghosttrade.db import database
    from fastapi.testclient import TestClient
    monkeypatch.setattr('ghosttrade.api.run_backtest',lambda *args:{'expectancy':1,'trade_count':20,'max_drawdown':.01})
    db=database('sqlite:///'+str(tmp_path/'comparison.db'))
    try:
        with TestClient(create_app(db,'token')) as c:
            payload={'strategies':[{'name':'ema'},{'name':'rsi'}]}
            assert c.post('/api/compare',json=payload).status_code==401
            response=c.post('/api/compare',json=payload,headers={'Authorization':'Bearer token'})
            assert response.status_code==200
            assert len(response.json())==2
            assert len(c.get('/api/experiments').json())==2
            assert c.get('/api/state').json()['state']['cursor']==0
    finally: db.dispose()


@pytest.mark.parametrize('name', REGISTRY)
def test_strategy_runs_through_worker_risk_and_accounting(tmp_path, name):
    from ghosttrade.db import database, transaction, State, Decision, Fill
    from ghosttrade.engine import control, step
    from ghosttrade.portfolio import account
    from sqlalchemy import select
    db=database('sqlite:///'+str(tmp_path/(name+'.db')))
    try:
        with transaction(db) as s:
            s.get(State,1).strategy=StrategyConfig(name=name).model_dump()
            s.get(State,1).watchlist=['AAPL']
        control(db,'start')
        for _ in range(80): step(db)
        with transaction(db) as s:
            assert len(list(s.scalars(select(Decision)))) == 80
            balance=account(s)
            assert balance['cash']>=0 and balance['buying_power']>=0
            assert balance['equity']==pytest.approx(balance['cash']+balance['invested'])
            fills=list(s.scalars(select(Fill)))
            assert all(f.qty>0 for f in fills)
    finally: db.dispose()


def test_history_cache_completion_duplicates_and_refresh(tmp_path):
    from ghosttrade.history_cache import HistoryCache
    from types import SimpleNamespace
    first=SimpleNamespace(timestamp=START,open=100.,high=101.,low=99.,close=100.,volume=100)
    unfinished=SimpleNamespace(**{**vars(first),'timestamp':START+timedelta(minutes=2)})
    class Provider:
        calls=0
        def fetch(self,*args):
            self.calls+=1
            return SimpleNamespace(data={'SPY':[first,first,unfinished]})
    provider=Provider()
    cache=HistoryCache(tmp_path/'history.db')
    args=(provider,['SPY'],'1m',START,START+timedelta(minutes=2))
    bars=cache.fetch(*args,now=START+timedelta(minutes=3))
    assert len(bars)==1 and bars[0].timestamp==START+timedelta(minutes=1)
    assert cache.fetch(*args,now=START+timedelta(minutes=3))==bars
    assert provider.calls==1
    cache.fetch(*args,now=START+timedelta(minutes=3),refresh=True)
    assert provider.calls==2
    with pytest.raises(ValueError): cache.fetch(provider,['QQQ'],'1m',START,START+timedelta(minutes=2),now=START+timedelta(minutes=3))


def test_provider_retry_and_failure_propagation():
    from requests.exceptions import ConnectionError
    class Client:
        calls=0
        def get_stock_bars(self,request):
            self.calls+=1
            if self.calls<3: raise ConnectionError('offline')
            return 'recovered'
    client=Client()
    waits=[]
    provider=AlpacaHistory('fake','fake',client=client,sleep=waits.append)
    assert provider.fetch(['SPY'],'1m',START,START+timedelta(minutes=5))=='recovered'
    assert waits==[1,2]
    class Broken:
        def get_stock_bars(self,request): raise ConnectionError('offline')
    provider=AlpacaHistory('fake','fake',client=Broken(),sleep=lambda _:None)
    with pytest.raises(ConnectionError): provider.fetch(['SPY'],'1m',START,START+timedelta(minutes=5))
