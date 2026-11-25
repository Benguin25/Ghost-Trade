"""Explicit, persisted IEX historical snapshots. Never a synthetic fallback.

Intraday bars are conservatively closed at start + interval. Daily bars become
available at start + 24 hours, deliberately later than exchange close. This is
not an exchange calendar, live ingestion loop, or trading freshness guarantee.
"""
import hashlib
import json
import sqlite3
from datetime import timedelta, timezone
from pathlib import Path
from .domain import Candle


class HistoryCache:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS history (key TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, payload TEXT NOT NULL)')

    def fetch(self, provider, symbols, interval, start, end, *, now, refresh=False):
        durations = {'1m':60, '5m':300, '15m':900, '1h':3600, '1d':86400}
        if interval not in durations or any(t.tzinfo is None for t in (start,end,now)) or not start < end <= now:
            raise ValueError('Require supported interval and aware historical range ending no later than now')
        if not symbols or len(set(symbols)) != len(symbols):
            raise ValueError('Require nonempty unique symbols')
        start,end,now = (t.astimezone(timezone.utc) for t in (start,end,now))
        identity = json.dumps(['iex',sorted(symbols),interval,start.isoformat(),end.isoformat()])
        key = hashlib.sha256(identity.encode()).hexdigest()
        with sqlite3.connect(self.path) as db:
            cached = db.execute('SELECT payload FROM history WHERE key=?',(key,)).fetchone()
        if cached and not refresh:
            return [Candle.model_validate(c) for c in json.loads(cached[0])]
        response = provider.fetch(symbols,interval,start,end)
        bars = {}
        for symbol, records in response.data.items():
            if symbol not in symbols:
                raise ValueError('Provider returned unrequested symbol')
            for b in records:
                if b.timestamp.tzinfo is None:
                    raise ValueError('Provider returned naive timestamp')
                opened = b.timestamp.astimezone(timezone.utc)
                closed = opened + timedelta(seconds=durations[interval])
                if not start <= opened < end or closed > end:
                    continue
                if b.volume != int(b.volume):
                    raise ValueError('Fractional stock volume is unsupported')
                c = Candle(symbol=symbol,timestamp=closed,open=b.open,high=b.high,low=b.low,close=b.close,volume=int(b.volume))
                identity = (symbol,closed)
                if identity in bars and bars[identity] != c:
                    raise ValueError('Conflicting duplicate candle')
                bars[identity] = c
        if any(not any(key[0]==symbol for key in bars) for symbol in symbols):
            raise ValueError('Historical data missing for a requested symbol')
        result = sorted(bars.values(),key=lambda c:(c.timestamp,c.symbol))
        payload = json.dumps([c.model_dump(mode='json') for c in result])
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT OR REPLACE INTO history VALUES (?,?,?)',(key,now.isoformat(),payload))
        return result
