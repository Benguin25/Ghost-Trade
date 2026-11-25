"""Deterministic local logistic baseline: JSON artifacts, no paid service or pickle."""
import hashlib
import json
from pathlib import Path
import numpy as np
from .ml import feature_dataset
from .features import indicators
from .domain import Signal

FEATURES=['rsi','atr','relative_volume','momentum','ema_distance','vwap_distance']


def feature_frame(candles):
    f=indicators(candles)
    frame=f[['rsi','atr','relative_volume','momentum']].copy()
    frame['ema_distance']=f.fast/f.slow-1
    frame['vwap_distance']=f.close/f.vwap-1
    return frame[FEATURES].replace([np.inf,-np.inf],np.nan)


def train_model(candles, horizon=5, iterations=500, cost_bps=0):
    if iterations<1 or iterations>5000: raise ValueError('Invalid training iteration count')
    if not 0 <= cost_bps <= 1000: raise ValueError("Invalid label costs")
    frame=feature_dataset(candles,horizon)
    if len(frame)<100: raise ValueError('Require at least 100 labeled training rows')
    x=frame[FEATURES].to_numpy(dtype=float)
    y=(frame.target_return.to_numpy()>cost_bps/10000).astype(float)
    if len(np.unique(y))!=2: raise ValueError('Training labels require both classes')
    mean=x.mean(axis=0); scale=x.std(axis=0); scale[scale<1e-12]=1
    x=(x-mean)/scale
    weights=np.zeros(x.shape[1]); bias=0.
    for _ in range(iterations):
        prediction=1/(1+np.exp(-np.clip(x@weights+bias,-30,30)))
        error=prediction-y
        weights-=.05*(x.T@error/len(x)+.01*weights)
        bias-=.05*float(error.mean())
    payload=''.join(c.model_dump_json() for c in candles)
    return {'schema':1,'name':'logistic','version':hashlib.sha256((payload+str((horizon,iterations,cost_bps))).encode()).hexdigest()[:16],
        'dataset_sha256':hashlib.sha256(payload.encode()).hexdigest(),'features':FEATURES,'horizon':horizon,
        'training_end':candles[-1].timestamp.isoformat(),'training_rows':len(frame),'symbol':candles[0].symbol,
        'mean':mean.tolist(),'scale':scale.tolist(),'weights':weights.tolist(),'bias':bias,
        'threshold':.55,'regularization':.01,'cost_bps':cost_bps,'iterations':iterations}


class LogisticStrategy:
    def __init__(self, artifact):
        from datetime import datetime
        if artifact.get('schema')!=1 or artifact.get('features')!=FEATURES:
            raise ValueError('Unsupported model schema')
        if not .5 < artifact.get('threshold',.55) < 1: raise ValueError('Invalid model threshold')
        self.artifact=artifact
        self.training_end=datetime.fromisoformat(artifact['training_end'])
        if self.training_end.tzinfo is None: raise ValueError('Aware training cutoff required')
        for key in ('mean','scale','weights'):
            value=np.array(artifact[key],dtype=float)
            if value.shape!=(len(FEATURES),) or not np.isfinite(value).all(): raise ValueError('Invalid model vector')
        if min(artifact['scale'])<=0 or not np.isfinite(artifact['bias']): raise ValueError('Invalid model scaling')

    def probability(self, candles):
        row=feature_frame(candles).iloc[-1].to_numpy(dtype=float)
        if not np.isfinite(row).all(): return None
        a=self.artifact
        score=((row-np.array(a['mean']))/np.array(a['scale']))@np.array(a['weights'])+a['bias']
        return float(1/(1+np.exp(-np.clip(score,-30,30))))

    def evaluate(self, candles):
        last=candles[-1]
        if last.symbol!=self.artifact['symbol'] or last.timestamp<=self.training_end:
            raise ValueError('Model requires matching symbol and untouched later data')
        probability=self.probability(candles)
        side='hold'
        if probability is not None:
            if probability>=self.artifact.get('threshold',.55): side='buy'
            elif probability<=1-self.artifact.get('threshold',.55): side='sell'
        return Signal(symbol=last.symbol,timestamp=last.timestamp,side=side,
            reason='Local logistic probability '+('warming up' if probability is None else f'{probability:.3f}'),
            strategy=self.artifact['name']+'-'+self.artifact['version'],confidence=probability)


def save_model(artifact,directory='data/models'):
    path=Path(directory)/(artifact['name']+'-'+artifact['version']+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(artifact,indent=2),encoding='utf-8')
    return str(path)



def train_tree_model(candles, name='random_forest', horizon=5, cost_bps=0, seed=17):
    """Fit bounded, single-thread local trees; export data-only JSON for inference."""
    from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
    import sklearn
    if name not in ('random_forest','gradient_boosting') or not 0 <= cost_bps <= 1000:
        raise ValueError('Unsupported model or label costs')
    frame=feature_dataset(candles,horizon)
    if len(frame)<100: raise ValueError('Require at least 100 labeled training rows')
    x=frame[FEATURES].to_numpy(dtype=float)
    y=(frame.target_return.to_numpy()>cost_bps/10000).astype(int)
    if len(np.unique(y))!=2: raise ValueError('Training labels require both classes')
    if name=='random_forest':
        fitted=RandomForestClassifier(n_estimators=32,max_depth=4,min_samples_leaf=10,random_state=seed,n_jobs=1).fit(x,y)
        estimators=fitted.estimators_
        base=0.
    else:
        fitted=GradientBoostingClassifier(n_estimators=32,max_depth=2,min_samples_leaf=10,learning_rate=.05,random_state=seed).fit(x,y)
        estimators=[row[0] for row in fitted.estimators_]
        base=float(np.log(y.mean()/(1-y.mean())))
    trees=[]
    for estimator in estimators:
        t=estimator.tree_
        values=t.value[:,0,:]
        values=values[:,1]/values.sum(axis=1) if name=='random_forest' else values[:,0]
        trees.append({'left':t.children_left.tolist(),'right':t.children_right.tolist(),
            'feature':t.feature.tolist(),'threshold':t.threshold.tolist(),'value':values.tolist()})
    payload=''.join(c.model_dump_json() for c in candles)
    config={'name':name,'horizon':horizon,'cost_bps':cost_bps,'seed':seed,'sklearn':sklearn.__version__}
    return {'schema':2,**config,'version':hashlib.sha256((payload+json.dumps(config,sort_keys=True)).encode()).hexdigest()[:16],
        'dataset_sha256':hashlib.sha256(payload.encode()).hexdigest(),'features':FEATURES,
        'training_end':candles[-1].timestamp.isoformat(),'training_rows':len(frame),'symbol':candles[0].symbol,
        'trees':trees,'base':base,'learning_rate':.05,'threshold':.55,
        'feature_importance':dict(zip(FEATURES,fitted.feature_importances_.tolist()))}


class TreeStrategy(LogisticStrategy):
    def __init__(self, artifact):
        from datetime import datetime
        if artifact.get('schema')!=2 or artifact.get('features')!=FEATURES or artifact.get('name') not in ('random_forest','gradient_boosting'):
            raise ValueError('Unsupported tree artifact')
        self.artifact=artifact
        self.training_end=datetime.fromisoformat(artifact['training_end'])
        if self.training_end.tzinfo is None or not .5<artifact['threshold']<1:
            raise ValueError('Invalid model cutoff or threshold')
        if not np.isfinite(artifact['base']) or not 0<artifact['learning_rate']<=1 or not 1<=len(artifact['trees'])<=256:
            raise ValueError('Invalid tree configuration')
        for tree in artifact['trees']:
            size=len(tree['value'])
            if not 1<=size<=10000 or any(len(tree[key])!=size for key in ('left','right','feature','threshold')):
                raise ValueError('Invalid tree dimensions')
            if not np.isfinite(tree['value']).all() or not np.isfinite(tree['threshold']).all():
                raise ValueError('Nonfinite tree')
            for i,(left,right,feature) in enumerate(zip(tree['left'],tree['right'],tree['feature'])):
                if left==right==-1: continue
                if not all(isinstance(v,int) for v in (left,right,feature)) or not i<left<size or not i<right<size or not 0<=feature<len(FEATURES):
                    raise ValueError('Invalid or cyclic tree')
            if artifact['name']=='random_forest' and not all(0<=v<=1 for v in tree['value']):
                raise ValueError('Invalid probability leaf')

    def probabilities(self, x):
        # sklearn trees compare float32 inputs; preserve their split boundary behavior.
        x=np.asarray(x,dtype=np.float32)
        outputs=[]
        for tree in self.artifact['trees']:
            values=[]
            for row in x:
                node=0
                while tree['left'][node]!=-1:
                    node=tree['left'][node] if float(row[tree['feature'][node]])<=tree['threshold'][node] else tree['right'][node]
                values.append(tree['value'][node])
            outputs.append(values)
        scores=np.array(outputs)
        if self.artifact['name']=='random_forest': return scores.mean(axis=0)
        score=self.artifact['base']+self.artifact['learning_rate']*scores.sum(axis=0)
        return 1/(1+np.exp(-np.clip(score,-30,30)))

    def probability(self, candles):
        row=feature_frame(candles).iloc[-1].to_numpy(dtype=float)
        return float(self.probabilities([row])[0]) if np.isfinite(row).all() else None
