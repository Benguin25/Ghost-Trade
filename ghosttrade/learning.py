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


def train_model(candles, horizon=5, iterations=500):
    if iterations<1 or iterations>5000: raise ValueError('Invalid training iteration count')
    frame=feature_dataset(candles,horizon)
    if len(frame)<100: raise ValueError('Require at least 100 labeled training rows')
    x=frame[FEATURES].to_numpy(dtype=float)
    y=(frame.target_return.to_numpy()>0).astype(float)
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
    return {'schema':1,'name':'logistic','version':hashlib.sha256(payload.encode()).hexdigest()[:16],
        'dataset_sha256':hashlib.sha256(payload.encode()).hexdigest(),'features':FEATURES,'horizon':horizon,
        'training_end':candles[-1].timestamp.isoformat(),'training_rows':len(frame),'symbol':candles[0].symbol,
        'mean':mean.tolist(),'scale':scale.tolist(),'weights':weights.tolist(),'bias':bias,
        'threshold':.55,'regularization':.01}


class LogisticStrategy:
    def __init__(self, artifact):
        from datetime import datetime
        if artifact.get('schema')!=1 or artifact.get('features')!=FEATURES:
            raise ValueError('Unsupported model schema')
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
            if probability>=.55: side='buy'
            elif probability<=.45: side='sell'
        return Signal(symbol=last.symbol,timestamp=last.timestamp,side=side,
            reason='Local logistic probability '+('warming up' if probability is None else f'{probability:.3f}'),
            strategy='logistic-'+self.artifact['version'],confidence=probability)


def save_model(artifact,directory='data/models'):
    path=Path(directory)/('logistic-'+artifact['version']+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(artifact,indent=2),encoding='utf-8')
    return str(path)
