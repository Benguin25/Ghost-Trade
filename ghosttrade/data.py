from datetime import datetime, timedelta, timezone
import math
from .domain import Candle

FEED_LABEL = "Synthetic deterministic replay - not live market data"
START = datetime(2026, 11, 23, 14, 30, tzinfo=timezone.utc)
SESSION_BARS = 390


def synthetic_candle(symbol: str, index: int) -> Candle:
    if not 0 <= index < SESSION_BARS:
        raise ValueError("Replay session exhausted")
    seed = sum(map(ord, symbol))
    base = 80 + seed % 160
    def price(i):
        return round(base * (1 + .025 * math.cos((i + seed % 7) / 12) + .00003 * i), 4)
    opening, close = price(index - 1), price(index)
    return Candle(symbol=symbol, timestamp=START + timedelta(minutes=index + 1),
                  open=opening, close=close, high=max(opening, close) * 1.001,
                  low=min(opening, close) * .999, volume=10000)


def history(symbol, end):
    return [synthetic_candle(symbol, i) for i in range(end + 1)]


class AlpacaHistory:
    """Read-only IEX utility; not wired to the autonomous worker yet."""
    def __init__(self, key, secret, *, client=None, sleep=None):
        from alpaca.data.historical import StockHistoricalDataClient
        import time
        self.client = client if client is not None else StockHistoricalDataClient(key, secret)
        self.sleep = sleep or time.sleep
        from .transport import configure_transport
        configure_transport(self.client)

    def fetch(self, symbols, interval, start, end):
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
        frames = {"1m": TimeFrame.Minute, "5m": TimeFrame(5, TimeFrameUnit.Minute),
                  "15m": TimeFrame(15, TimeFrameUnit.Minute), "1h": TimeFrame.Hour, "1d": TimeFrame.Day}
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("Provide an ordered aware UTC date range")
        if interval not in frames:
            raise ValueError("Supported intervals: 1m, 5m, 15m, 1h, 1d")
        request = StockBarsRequest(symbol_or_symbols=symbols, timeframe=frames[interval],
                                   start=start, end=end, feed=DataFeed.IEX)
        from requests.exceptions import ConnectionError, Timeout
        for attempt in range(4):
            try:
                return self.client.get_stock_bars(request)
            except Exception as exc:
                status = getattr(exc, 'status_code', None)
                transient = isinstance(exc, (ConnectionError, Timeout)) or status == 429 or (isinstance(status, int) and 500 <= status < 600)
                if not transient or attempt == 3:
                    raise
                self.sleep(2 ** attempt)
