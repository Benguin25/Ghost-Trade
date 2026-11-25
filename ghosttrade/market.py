"""IEX-only historical data and recoverable REST polling with exchange sessions."""
from .errors import SafetyError
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
import json
import os
import sqlite3
from .data import AlpacaHistory
from .domain import Candle

UTC = timezone.utc
NY = ZoneInfo('America/New_York')
FRAMES = {'1m':1, '5m':5, '15m':15, '1h':60, '1d':390}


def credentials():
    from dotenv import load_dotenv
    load_dotenv()
    key, secret = os.getenv('APCA_API_KEY_ID'), os.getenv('APCA_API_SECRET_KEY')
    if not key or not secret:
        raise SafetyError('Set APCA_API_KEY_ID and APCA_API_SECRET_KEY locally')
    return key, secret


@dataclass(frozen=True)
class MarketSession:
    date: str
    open: datetime
    close: datetime

    def __post_init__(self):
        if self.open.tzinfo is None or self.close.tzinfo is None or self.open >= self.close:
            raise SafetyError('Invalid exchange session')

    def dump(self):
        return {'date':self.date, 'open':self.open.isoformat(), 'close':self.close.isoformat()}


class MarketData:
    def __init__(self, history, calendar_client, path='data/market.db'):
        from .transport import configure_transport
        self.history, self.calendar_client = history, configure_transport(calendar_client)
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS snapshots (key TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.last_gaps = []

    @classmethod
    def configured(cls):
        from alpaca.trading.client import TradingClient
        key, secret = credentials()
        return cls(AlpacaHistory(key,secret), TradingClient(key,secret,paper=True), os.getenv('GHOSTTRADE_MARKET_DB','data/market.db'))

    def _get(self, key):
        with sqlite3.connect(self.path) as db:
            row=db.execute('SELECT payload FROM snapshots WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None

    def _put(self, key, value):
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?)',(key,json.dumps(value)))

    def sessions(self, start, end, *, refresh=False):
        from alpaca.trading.requests import GetCalendarRequest
        if start > end:
            raise SafetyError('Invalid calendar range')
        key=f'calendar:{start}:{end}'
        records=None if refresh else self._get(key)
        if records is None:
            records=[]
            for s in self.calendar_client.get_calendar(GetCalendarRequest(start=start,end=end)):
                # Alpaca Calendar explicitly returns local exchange times without timezone.
                opened=s.open.replace(tzinfo=NY) if s.open.tzinfo is None else s.open
                closed=s.close.replace(tzinfo=NY) if s.close.tzinfo is None else s.close
                records.append(MarketSession(str(s.date),opened.astimezone(UTC),closed.astimezone(UTC)).dump())
            self._put(key,records)
        return [MarketSession(s['date'],datetime.fromisoformat(s['open']),datetime.fromisoformat(s['close'])) for s in records]

    def fetch(self, symbols, interval, start, end, *, now=None, refresh=False, check=None):
        now=now or datetime.now(UTC)
        if interval not in FRAMES or any(t.tzinfo is None for t in (start,end,now)) or not start < end <= now:
            raise SafetyError('Require aware past range and supported timeframe')
        if not symbols or len(symbols)!=len(set(symbols)):
            raise SafetyError('Require unique nonempty symbols')
        self.last_gaps=[]
        sessions=self.sessions(start.astimezone(NY).date(),end.astimezone(NY).date())
        result=[]
        for session in sessions:
            if check: check()
            if session.open >= end or session.close < start:
                continue
            key='iex:minute:v1:'+session.date+':'+','.join(sorted(symbols))
            cached=None if refresh else self._get(key)
            if cached is None:
                until=min(session.close,end)
                if until <= session.open:
                    continue
                response=self.history.fetch(symbols,'1m',session.open,until)
                records=[]
                seen={}
                for symbol, items in response.data.items():
                    if symbol not in symbols:
                        raise SafetyError('Unexpected market symbol')
                    for b in items:
                        if b.timestamp.tzinfo is None:
                            raise SafetyError('Naive provider timestamp')
                        opened=b.timestamp.astimezone(UTC)
                        closed=opened+timedelta(minutes=1)
                        if opened < session.open or closed > min(until,now-timedelta(seconds=35)):
                            continue
                        if opened.second or opened.microsecond or b.volume!=int(b.volume):
                            raise SafetyError('Invalid minute bar')
                        bar=Candle(symbol=symbol,timestamp=closed,open=b.open,high=b.high,low=b.low,close=b.close,volume=int(b.volume))
                        identity=(symbol,closed)
                        if identity in seen and seen[identity]!=bar:
                            raise SafetyError('Conflicting provider duplicate')
                        seen[identity]=bar
                records=[c.model_dump(mode='json') for c in seen.values()]
                # Cache only closed complete-day requests, not a partial day's view.
                if end >= session.close and now >= session.close+timedelta(minutes=10):
                    self._put(key,records)
            else:
                records=cached
            minutes=[Candle.model_validate(c) for c in records]
            for symbol in symbols:
                source={c.timestamp:c for c in minutes if c.symbol==symbol}
                opened=session.open
                width=FRAMES[interval] if interval!='1d' else int((session.close-session.open).total_seconds()/60)
                while opened < session.close:
                    closed=min(opened+timedelta(minutes=width),session.close)
                    if closed > min(end,now-timedelta(seconds=35)):
                        break
                    if closed <= start:
                        opened=closed
                        continue
                    expected=[opened+timedelta(minutes=i) for i in range(1,int((closed-opened).total_seconds()/60)+1)]
                    if not all(t in source for t in expected):
                        self.last_gaps.append({'symbol':symbol,'timestamp':closed.isoformat()})
                    else:
                        group=[source[t] for t in expected]
                        result.append(Candle(symbol=symbol,timestamp=closed,open=group[0].open,close=group[-1].close,
                            high=max(c.high for c in group),low=min(c.low for c in group),volume=sum(c.volume for c in group)))
                    opened=closed
        return sorted(result,key=lambda c:(c.timestamp,c.symbol)), sessions

    def poll(self, symbols, interval='1m', *, now=None):
        now=now or datetime.now(UTC)
        # Re-fetch current session on every poll; prior finalized sessions use the cache.
        return self.fetch(symbols,interval,now-timedelta(days=10),now,now=now)
