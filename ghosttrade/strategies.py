from typing import Protocol
from .domain import Candle, Signal, StrategyConfig
from .features import ema_features


class Strategy(Protocol):
    def evaluate(self, candles: list[Candle]) -> Signal: ...


class EMACrossover:
    def __init__(self, config: StrategyConfig):
        self.config = config

    def evaluate(self, candles):
        last = candles[-1]
        side, reason = "hold", "Waiting for EMA warmup"
        if len(candles) >= self.config.slow + 1:
            f = ema_features([c.close for c in candles], self.config.fast, self.config.slow)
            before, now = f.iloc[-2], f.iloc[-1]
            side, reason = "hold", "No EMA crossover"
            if before.fast <= before.slow and now.fast > now.slow:
                side, reason = "buy", "Fast EMA crossed above slow EMA"
            elif before.fast >= before.slow and now.fast < now.slow:
                side, reason = "sell", "Fast EMA crossed below slow EMA"
        return Signal(symbol=last.symbol, timestamp=last.timestamp, side=side, reason=reason)


REGISTRY = {
    'ema': 'EMA crossover', 'rsi': 'RSI mean reversion',
    'vwap': 'Session VWAP trend continuation', 'orb': 'Opening range breakout',
    'momentum': 'Momentum with volume confirmation',
    'bollinger': 'Bollinger Band mean reversion', 'macd': 'MACD trend following',
    'combined': 'EMA, RSI and relative-volume confirmation',
}


def make_strategy(config):
    return LibraryStrategy(config)


class LibraryStrategy:
    def __init__(self, config):
        self.config = config

    def evaluate(self, candles):
        from .features import indicators
        from zoneinfo import ZoneInfo
        cfg = self.config
        if cfg.name == "ema":
            if not candles or any(not c.complete for c in candles) or len({c.symbol for c in candles}) != 1 or any(a.timestamp >= b.timestamp for a,b in zip(candles,candles[1:])):
                raise ValueError("Require completed chronological single-symbol candles")
            return EMACrossover(cfg).evaluate(candles)
        f = indicators(candles, cfg.period, cfg.fast, cfg.slow, cfg.deviations)
        last = candles[-1]
        side, reason = 'hold', 'Waiting for indicator warmup'
        if len(candles) >= max(cfg.slow, cfg.period)+1:
            a, b = f.iloc[-2], f.iloc[-1]
            side, reason = 'hold', 'No qualifying signal'
            buy = sell = False
            if cfg.name == 'ema':
                return EMACrossover(cfg).evaluate(candles)
            if cfg.name == 'rsi':
                buy, sell = b.rsi < cfg.oversold, b.rsi > cfg.overbought
            elif cfg.name == 'vwap':
                buy = a.close <= a.vwap and b.close > b.vwap and b.fast > b.slow
                sell = b.close < b.vwap
            elif cfg.name == 'bollinger':
                buy, sell = b.close < b.lower, b.close > b.sma
            elif cfg.name == 'macd':
                buy = a.macd <= a.macd_signal and b.macd > b.macd_signal
                sell = a.macd >= a.macd_signal and b.macd < b.macd_signal
            elif cfg.name == 'momentum':
                buy = b.momentum > cfg.momentum_threshold and b.relative_volume >= cfg.volume_ratio
                sell = b.momentum < 0
            elif cfg.name == 'combined':
                buy = b.fast > b.slow and 50 < b.rsi < cfg.overbought and b.relative_volume >= cfg.volume_ratio
                sell = b.fast < b.slow or b.rsi > cfg.overbought
            elif cfg.name == 'orb':
                local = last.timestamp.astimezone(ZoneInfo('America/New_York'))
                session = [c for c in candles if c.timestamp.astimezone(ZoneInfo('America/New_York')).date()==local.date()]
                minutes = [c.timestamp.astimezone(ZoneInfo('America/New_York')).hour*60+c.timestamp.astimezone(ZoneInfo('America/New_York')).minute for c in session]
                opening = [c for c,m in zip(session,minutes) if 570 < m <= 570+cfg.opening_minutes]
                # ORB explicitly requires contiguous one-minute completed bars.
                expected = list(range(571,571+cfg.opening_minutes))
                if [m for m in minutes if 570<m<=570+cfg.opening_minutes] != expected:
                    reason = 'Opening range unavailable: require contiguous one-minute bars'
                elif minutes[-1] > 570+cfg.opening_minutes:
                    buy = b.close > max(c.high for c in opening)
                    sell = b.close < min(c.low for c in opening)
            if buy or sell:
                side = 'buy' if buy else 'sell'
                reason = f'{REGISTRY[cfg.name]}: {side} conditions met'
        return Signal(symbol=last.symbol, timestamp=last.timestamp, side=side,
                      reason=reason, strategy=cfg.name+'-v1')
