from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Candle(StrictModel):
    symbol: str = Field(pattern=r"^[A-Z][A-Z0-9.]{0,9}$")
    timestamp: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: int = Field(ge=0)
    complete: bool = True

    @model_validator(mode="after")
    def validate_bar(self):
        if self.timestamp.tzinfo is None:
            raise ValueError("Timezone-aware timestamps required")
        self.timestamp = self.timestamp.astimezone(timezone.utc)
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Invalid OHLC range")
        return self


class Signal(StrictModel):
    symbol: str
    timestamp: datetime
    side: Literal["buy", "sell", "hold"]
    reason: str
    strategy: str = "ema-cross-v1"
    confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def utc_timestamp(self):
        if self.timestamp.tzinfo is None:
            raise ValueError("Timezone-aware signal timestamps required")
        self.timestamp=self.timestamp.astimezone(timezone.utc)
        return self


class RiskConfig(StrictModel):
    max_allocation: float = Field(default=10000, gt=0, le=100000)
    max_position: float = Field(default=2000, gt=0, le=100000)
    risk_per_trade: float = Field(default=100, gt=0, le=10000)
    max_daily_loss: float = Field(default=500, gt=0, le=100000)
    max_daily_trades: int = Field(default=20, ge=1, le=1000)
    max_positions: int = Field(default=5, ge=1, le=50)
    stop_loss: float = Field(default=.02, gt=0, le=.5)
    take_profit: float = Field(default=.04, gt=0, le=1)
    stale_seconds: int = Field(default=90, ge=1, le=86400)
    entry_start: int = Field(default=570, ge=570, le=959)
    entry_end: int = Field(default=930, ge=571, le=959)
    exit_end: int = Field(default=960, ge=572, le=960)
    flatten_at: int = Field(default=950, ge=571, le=959)

    @model_validator(mode="after")
    def windows(self):
        if not self.entry_start < self.entry_end <= self.flatten_at < self.exit_end:
            raise ValueError("Require entry_start < entry_end <= flatten_at < exit_end")
        return self


class StrategyConfig(StrictModel):
    name: Literal["ema", "rsi", "vwap", "orb", "momentum", "bollinger", "macd", "combined"] = "ema"
    period: int = Field(default=14, ge=2, le=200)
    oversold: float = Field(default=30, gt=0, lt=50)
    overbought: float = Field(default=70, gt=50, lt=100)
    deviations: float = Field(default=2, gt=0, le=5)
    volume_ratio: float = Field(default=1.2, gt=0, le=10)
    opening_minutes: int = Field(default=15, ge=1, le=120)
    momentum_threshold: float = Field(default=.01, gt=0, le=.5)
    enabled: bool = True
    fast: int = Field(default=9, ge=2, le=100)
    slow: int = Field(default=21, ge=3, le=200)

    @model_validator(mode="after")
    def periods(self):
        if self.fast >= self.slow:
            raise ValueError("Fast period must be less than slow period")
        return self
