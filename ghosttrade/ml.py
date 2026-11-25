from typing import Protocol
import pandas as pd


class OpportunityModel(Protocol):
    version: str
    def predict(self, features: pd.DataFrame) -> list[float]: ...


def chronological_split(frame: pd.DataFrame, train=.6, validation=.2, gap=1):
    """Embargo rows between chronological partitions; caller must fit on train only."""
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError("Unique chronological index required")
    if not 0 < train < 1 or not 0 < validation < 1 - train or gap < 0:
        raise ValueError("Invalid split")
    a, b = int(len(frame) * train), int(len(frame) * (train + validation))
    parts = (frame.iloc[:a], frame.iloc[a + gap:b], frame.iloc[b + gap:])
    if any(p.empty for p in parts):
        raise ValueError("Not enough rows for nonempty chronological partitions")
    return parts


def feature_dataset(candles, horizon=5):
    """Single-symbol historical dataset; labels are separate from causal features."""
    from .features import indicators
    if not isinstance(horizon, int) or horizon < 1:
        raise ValueError('Positive integer horizon required')
    f = indicators(candles)
    features = f[['rsi', 'atr', 'relative_volume', 'momentum']].copy()
    features['ema_distance'] = f.fast/f.slow-1
    features['vwap_distance'] = f.close/f.vwap-1
    features['target_return'] = f.close.shift(-horizon)/f.close-1
    features.index = pd.DatetimeIndex([c.timestamp for c in candles])
    return features.replace([float('inf'), -float('inf')], float('nan')).dropna()


def dataset_split(frame, horizon=5, train=.6, validation=.2):
    """Purge at least the prediction horizon before validation and test."""
    if not isinstance(horizon, int) or horizon < 1:
        raise ValueError('Positive integer horizon required')
    return chronological_split(frame, train, validation, gap=horizon)


from .domain import StrictModel
from pydantic import Field, model_validator
from datetime import datetime


class ModelMetadata(StrictModel):
    name: str
    version: str
    horizon: int = Field(ge=1)
    features: list[str] = Field(min_length=1)
    training_end: datetime
    dataset_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode='after')
    def aware_training_end(self):
        if self.training_end.tzinfo is None:
            raise ValueError('Aware training timestamp required')
        if 'target_return' in self.features:
            raise ValueError('Labels cannot be model inputs')
        return self
