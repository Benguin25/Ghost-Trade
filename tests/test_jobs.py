from datetime import timedelta
import json
import pytest
from ghosttrade.jobs import JobStore, ResearchRequest, Cancelled
from ghosttrade.historical import HistoricalRequest
from ghosttrade.data import START, history
from ghosttrade.market import MarketSession
from ghosttrade.search import generate


def request():
    return ResearchRequest(backtest=HistoricalRequest(symbols=['AAPL'],start=START,end=START+timedelta(minutes=390),interval='1m'),operation='backtest')


class Feed:
    last_gaps=[]
    calls=0
    def sessions(self,*args): return [MarketSession(str(START.date()),START,START+timedelta(minutes=390))]
    def fetch(self,*args,**kwargs):
        self.calls+=1
        return history('AAPL',60),self.sessions()


def test_job_completed_snapshot_and_no_execution_ledger(tmp_path,monkeypatch):
    store=JobStore(tmp_path/'research.db'); feed=Feed()
    job=store.submit(request())
    assert store.run_next(lambda:feed)
    result=store.get(job['id'])
    assert result['status']=='completed'
    assert result['result']['coverage']['bars']==61
    assert len(result['result']['coverage']['dataset_sha256'])==64
    assert result['progress']['completed_units']==1
    assert not store.run_next(lambda:feed)
    assert 'result' not in store.list()[0]
    assert [p.name for p in tmp_path.iterdir()]==['research.db']


def test_cancel_resume_and_checkpoint_reuse(tmp_path,monkeypatch):
    store=JobStore(tmp_path/'jobs.db'); feed=Feed()
    job=store.submit(request()); identity=job['id']
    store.action(identity,'cancel')
    assert not store.run_next(lambda:feed)
    store.action(identity,'resume')
    store.run_next(lambda:feed)
    # Simulate process death after committing replay but before job completion.
    with store.connect() as db: db.execute("UPDATE jobs SET status='running',result=NULL WHERE id=?",(identity,))
    store.recover()
    assert store.get(identity)['status']=='interrupted'
    store.action(identity,'resume')
    monkeypatch.setattr('ghosttrade.jobs.replay',lambda *a,**kw:pytest.fail('Completed replay repeated'))
    store.run_next(lambda:pytest.fail('Frozen dataset downloaded again'))
    assert store.get(identity)['status']=='completed'
    assert feed.calls==1
    with pytest.raises(ValueError): store.action(identity,'resume')


def test_inflight_cancel_discards_partial_result(tmp_path,monkeypatch):
    store=JobStore(tmp_path/'jobs.db'); identity=store.submit(request())['id']
    def replay(*args,check,**kwargs):
        store.action(identity,'cancel')
        check(True)
        pytest.fail('Cancellation ignored')
    monkeypatch.setattr('ghosttrade.jobs.replay',replay)
    store.run_next(Feed)
    assert store.get(identity)['status']=='cancelled'
    assert store.get(identity)['result'] is None


def test_budget_bounds_and_sanitized_errors(tmp_path):
    store=JobStore(tmp_path/'jobs.db')
    cfg=request();cfg.max_bars=2
    identity=store.submit(cfg)['id'];store.run_next(Feed)
    assert store.get(identity)['status']=='budget_exceeded'
    other=store.submit(request())['id']
    def fail(): raise RuntimeError('secret credential material')
    store.run_next(fail)
    assert store.get(other)['error']=='RuntimeError'
    assert 'secret' not in json.dumps(store.list())


def test_seeded_search_bounds_and_validity():
    cfg={'parameters':{'fast':[3,5,9],'slow':[4,8,21]},'method':'random','limit':5,'seed':3}
    a=generate(cfg)
    assert a==generate(cfg) and len(a)==5
    assert all(c.fast<c.slow for c in a)
    with pytest.raises(ValueError):generate({'parameters':{'unknown':[3]}})
    with pytest.raises(ValueError):generate({'parameters':{'fast':[10],'slow':[4]}})


def test_job_api_auth_and_lifecycle(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from ghosttrade.api import create_app
    from ghosttrade.db import database
    monkeypatch.setenv('GHOSTTRADE_RESEARCH_DB',str(tmp_path/'jobs.db'))
    monkeypatch.setenv('GHOSTTRADE_MODE','simulation')
    engine=database('sqlite:///'+str(tmp_path/'ledger.db'))
    try:
        with TestClient(create_app(engine,'token')) as client:
            payload=request().model_dump(mode='json'); headers={'Authorization':'Bearer token'}
            assert client.post('/api/research/jobs',json=payload).status_code==401
            response=client.post('/api/research/jobs',json=payload,headers=headers)
            assert response.status_code==200
            identity=response.json()['id']
            assert client.post(f'/api/research/jobs/{identity}/cancel',headers=headers).json()['status']=='cancelled'
            assert client.post(f'/api/research/jobs/{identity}/resume',headers=headers).json()['status']=='queued'
            assert client.get('/api/research/jobs/missing').status_code==404
            assert client.get('/api/research/jobs').json()[0]['id']==identity
    finally:engine.dispose()


@pytest.mark.parametrize('name',['random_forest','gradient_boosting'])
def test_tree_models_reproducible_safe_and_later_only(name):
    from ghosttrade.learning import train_tree_model,TreeStrategy
    bars=history('AAPL',300)
    a=train_tree_model(bars[:220],name)
    assert a==train_tree_model(bars[:220],name)
    model=TreeStrategy(json.loads(json.dumps(a)))
    with pytest.raises(ValueError):model.evaluate(bars[:220])
    assert 0<=model.evaluate(bars[:250]).confidence<=1
    assert 'target_return' not in a['features']
    bad=json.loads(json.dumps(a));bad['trees'][0]['left'][0]=0
    with pytest.raises(ValueError):TreeStrategy(bad)


def test_logistic_versions_include_training_configuration():
    from ghosttrade.learning import train_model,LogisticStrategy
    bars=history('AAPL',250)
    a=train_model(bars,horizon=3);b=train_model(bars,horizon=5)
    assert a['version']!=b['version']
    a['threshold']=2
    with pytest.raises(ValueError):LogisticStrategy(a)



def test_negative_candidates_never_reach_final_test(monkeypatch):
    from ghosttrade.optimization import optimize
    days=[MarketSession(str((START+timedelta(days=i)).date()),START+timedelta(days=i),START+timedelta(days=i,minutes=390)) for i in range(10)]
    cfg=HistoricalRequest(start=START,end=days[-1].close)
    calls=[]
    def replay(request,*args):
        calls.append(request.end)
        return {'trade_count':50,'max_drawdown':.01,'expectancy':-1,'net_return':-.01}
    result=optimize(cfg,[{'name':'ema'}],[],days,replay_fn=replay)
    assert result['selected'] is None and result['test'] is None
    assert cfg.end not in calls


def test_changed_implementation_cannot_mix_checkpoints(tmp_path,monkeypatch):
    store=JobStore(tmp_path/'jobs.db');identity=store.submit(request())['id']
    store.run_next(Feed)
    with store.connect() as db:db.execute("UPDATE jobs SET status='interrupted' WHERE id=?",(identity,))
    store.action(identity,'resume')
    monkeypatch.setattr('ghosttrade.jobs.implementation_digest',lambda:'changed')
    store.run_next(Feed)
    assert store.get(identity)['status']=='failed'
    assert 'implementation changed' in store.get(identity)['error']


@pytest.mark.parametrize('name',['random_forest','gradient_boosting'])
def test_exported_tree_predictions_match_training_library(name):
    import numpy as np
    from sklearn.ensemble import RandomForestClassifier,GradientBoostingClassifier
    from ghosttrade.learning import train_tree_model,TreeStrategy,FEATURES
    from ghosttrade.ml import feature_dataset
    bars=history('AAPL',250);frame=feature_dataset(bars,5)
    x=frame[FEATURES].to_numpy(dtype=float);y=(frame.target_return.to_numpy()>0).astype(int)
    if name=='random_forest':
        fitted=RandomForestClassifier(n_estimators=32,max_depth=4,min_samples_leaf=10,random_state=17,n_jobs=1).fit(x,y)
    else:
        fitted=GradientBoostingClassifier(n_estimators=32,max_depth=2,min_samples_leaf=10,learning_rate=.05,random_state=17).fit(x,y)
    model=TreeStrategy(train_tree_model(bars,name))
    assert np.allclose(model.probabilities(x),fitted.predict_proba(x)[:,1],atol=1e-12)
