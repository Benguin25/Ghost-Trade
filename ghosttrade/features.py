import pandas as pd


def ema_features(closes: list[float], fast: int, slow: int) -> pd.DataFrame:
    close = pd.Series(closes, dtype=float)
    return pd.DataFrame({"close": close, "fast": close.ewm(span=fast, adjust=False).mean(),
                         "slow": close.ewm(span=slow, adjust=False).mean()})


def indicators(candles, period=14, fast=9, slow=21, deviations=2):
    """Causal indicators. RSI/ATR use Wilder-style exponential smoothing.

    Warmup values stay missing; session VWAP resets on New York dates.
    Relative volume compares with prior bars, excluding the current bar.
    """
    from zoneinfo import ZoneInfo
    if not candles or period < 2 or not 1 < fast < slow:
        raise ValueError("Invalid indicator input")
    if len({c.symbol for c in candles}) != 1 or any(not c.complete for c in candles):
        raise ValueError("Require completed single-symbol candles")
    if any(a.timestamp >= b.timestamp for a,b in zip(candles,candles[1:])):
        raise ValueError("Require unique chronological candles")
    f = pd.DataFrame([c.model_dump() for c in candles])
    c = f.close
    f['sma'] = c.rolling(period).mean()
    f['fast'] = c.ewm(span=fast, adjust=False).mean()
    f['slow'] = c.ewm(span=slow, adjust=False).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    f['rsi'] = 100 - 100/(1 + gain/loss)
    f.loc[(gain==0)&(loss==0), 'rsi'] = 50
    f['macd'] = f.fast-f.slow
    f['macd_signal'] = f.macd.ewm(span=9, adjust=False).mean()
    tr = pd.concat([f.high-f.low, (f.high-c.shift()).abs(), (f.low-c.shift()).abs()], axis=1).max(axis=1)
    f['atr'] = tr.ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    std = c.rolling(period).std(ddof=0)
    f['upper'], f['lower'] = f.sma+deviations*std, f.sma-deviations*std
    dates = f.timestamp.map(lambda t:t.astimezone(ZoneInfo('America/New_York')).date())
    cumulative_volume = f.volume.groupby(dates).cumsum()
    f['vwap'] = (((f.high+f.low+c)/3*f.volume).groupby(dates).cumsum()/cumulative_volume.replace(0,float('nan')))
    f['relative_volume'] = f.volume/f.volume.shift().rolling(period).mean().replace(0,float('nan'))
    f['momentum'] = c.pct_change(period)
    return f
