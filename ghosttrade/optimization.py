"""Validation-based selection and expanding chronological walk-forward evaluation."""
from datetime import timedelta
from .historical import replay
from .domain import StrategyConfig


def eligible(result, min_trades=5, max_drawdown=.1):
    return (result['trade_count']>=min_trades and result['max_drawdown']<=max_drawdown
        and result['expectancy'] is not None and result['expectancy']>0 and result['net_return']>0)


def optimize(request, candidates, bars, sessions, *, min_trades=5, max_drawdown=.1, replay_fn=None):
    replay_fn = replay_fn or replay
    if not 1<=len(candidates)<=256: raise ValueError('Require 1 to 256 candidate configurations')
    available=[s for s in sessions if request.start<s.close<=request.end]
    if len(available)<10: raise ValueError('Require at least ten sessions for train/validation/test')
    a,b=int(len(available)*.6),int(len(available)*.8)
    train_end=available[a-1].close
    validation_end=available[b-1].close
    selection=[]
    for candidate in candidates:
        cfg=StrategyConfig(**candidate) if isinstance(candidate,dict) else candidate
        train=replay_fn(request.model_copy(update={'end':train_end,'strategy':cfg}),bars,sessions)
        validation=replay_fn(request.model_copy(update={'start':train_end,'end':validation_end,'strategy':cfg}),bars,sessions)
        selection.append({'configuration':cfg.model_dump(),'train':train,'validation':validation,
            'eligible':eligible(validation,min_trades,max_drawdown)})
    selection.sort(key=lambda r:(not r['eligible'],-(r['validation']['expectancy'] or 0)))
    winner=next((r for r in selection if r['eligible']),None)
    # Only the selected configuration ever touches the final test interval.
    test=None
    if winner:
        test=replay_fn(request.model_copy(update={'start':validation_end,'strategy':StrategyConfig(**winner['configuration'])}),bars,sessions)
    return {'candidates':selection,'selected':winner['configuration'] if winner else None,'test':test,
        'train_end':train_end.isoformat(),'validation_end':validation_end.isoformat(),
        'warnings':['Small samples and multiple comparisons may overfit. Final test is excluded from selection. No eligible configuration means no test run.']}


def walk_forward(request, candidates, bars, sessions, *, train_sessions=10, validation_sessions=5, test_sessions=5, min_trades=5, max_drawdown=.1, replay_fn=None):
    replay_fn = replay_fn or replay
    if min(train_sessions,validation_sessions,test_sessions)<1 or not 1<=len(candidates)<=256:
        raise ValueError('Invalid fold sizes or candidate count')
    days=[s for s in sessions if request.start<s.close<=request.end]
    results=[]
    boundary=train_sessions+validation_sessions
    while boundary+test_sessions<=len(days):
        train_end=days[boundary-validation_sessions-1].close
        validation_end=days[boundary-1].close
        test_end=days[boundary+test_sessions-1].close
        scored=[]
        for cfg in candidates:
            cfg=StrategyConfig(**cfg) if isinstance(cfg,dict) else cfg
            result=replay_fn(request.model_copy(update={'start':train_end,'end':validation_end,'strategy':cfg}),bars,sessions)
            if eligible(result,min_trades,max_drawdown): scored.append((result['expectancy'],cfg))
        selected=max(scored,key=lambda item:item[0])[1] if scored else None
        test=replay_fn(request.model_copy(update={'start':validation_end,'end':test_end,'strategy':selected}),bars,sessions) if selected else None
        results.append({'train_end':train_end.isoformat(),'validation_end':validation_end.isoformat(),'test_end':test_end.isoformat(),
            'selected':selected.model_dump() if selected else None,'test':test})
        boundary+=test_sessions
    if not results: raise ValueError('Insufficient sessions for one full walk-forward fold')
    return {'folds':results,'assumptions':'Expanding chronological training context; selection on validation expectancy with trade/drawdown gates. Each disjoint test fold starts with fresh capital. Fold returns are not presented as a continuous portfolio.'}


def compare_ml(request, bars, sessions, horizon=5, replay_fn=None):
    replay_fn = replay_fn or replay
    from .learning import train_model, LogisticStrategy, save_model
    from .strategies import REGISTRY
    if len(request.symbols)!=1: raise ValueError('Initial ML comparison supports one symbol')
    days=[s for s in sessions if request.start<s.close<=request.end]
    if len(days)<5: raise ValueError('Require at least five sessions')
    cutoff=days[int(len(days)*.6)-1].close
    training=[b for b in bars if request.start<b.timestamp<=cutoff and b.symbol==request.symbols[0]]
    # Conservative round-trip estimated spread/slippage plus commissions at last training price.
    cost_bps=2*request.slippage_bps+request.spread_bps+2*request.commission_per_share/training[-1].close*10000
    artifact=train_model(training,horizon,cost_bps=cost_bps)
    from .learning import train_tree_model, TreeStrategy
    models={'logistic':LogisticStrategy(artifact)}
    for name in ('random_forest','gradient_boosting'):
        models[name]=TreeStrategy(train_tree_model(training,name,horizon,cost_bps))
    evaluation=request.model_copy(update={'start':cutoff})
    results={name:replay_fn(evaluation.model_copy(update={'strategy':StrategyConfig(name=name)}),bars,sessions)
        for name in REGISTRY if name!='orb' or request.interval=='1m'}
    import numpy as np
    from .ml import feature_dataset
    evaluation_frame=feature_dataset([b for b in bars if b.timestamp<=request.end],horizon)
    evaluation_frame=evaluation_frame[evaluation_frame.index>cutoff]
    x=evaluation_frame[artifact['features']].to_numpy(dtype=float)
    labels=(evaluation_frame.target_return.to_numpy()>cost_bps/10000).astype(float)
    diagnostics_by_model={}; paths={}
    for name,model in models.items():
        results[name]=replay_fn(evaluation,bars,sessions,strategy_override=model)
        probabilities=model.probabilities(x) if name!='logistic' else 1/(1+np.exp(-np.clip(((x-np.array(artifact['mean']))/np.array(artifact['scale']))@np.array(artifact['weights'])+artifact['bias'],-30,30)))
        diagnostics_by_model[name]={'samples':len(labels),'accuracy':float(np.mean((probabilities>=.5)==labels)) if len(labels) else None,
            'brier_score':float(np.mean((probabilities-labels)**2)) if len(labels) else None,
            'positive_fraction':float(labels.mean()) if len(labels) else None}
        paths[name]=save_model(model.artifact)
    diagnostics=diagnostics_by_model['logistic']; path=paths['logistic']
    return {'model':artifact,'classification':diagnostics,'models':{name:model.artifact for name,model in models.items()},'classification_by_model':diagnostics_by_model,'artifact_paths':paths,'label_cost_bps':cost_bps,'artifact_path':path,'training_end':cutoff.isoformat(),'results':results,
        'warnings':['Fixed 0.55/0.45 thresholds; no tuning on evaluation data. Baselines and ML share risk, capital and execution assumptions. This is historical research, not evidence of future profitability. ORB requires 1m and is omitted for other intervals.']}
