"""Market worker with fresh IEX polling, calendar validation, and durable checkpoints."""
from .errors import SafetyError
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from sqlalchemy import select
from .db import State, Position, transaction
from .runtime import runtime, save_runtime, process_bars
from .domain import RiskConfig
from .market import NY


class MarketWorker:
    def __init__(self, engine, market, paper=None):
        self.engine,self.market,self.paper=engine,market,paper

    def tick(self, now=None):
        supplied_time=now is not None
        now=now or datetime.now(timezone.utc)
        with transaction(self.engine) as s:
            state=s.get(State,1)
            state.heartbeat=now.isoformat()
            symbols=sorted(set(state.watchlist)|{p.symbol for p in s.scalars(select(Position))})
        if self.paper:
            self.paper.reconcile()
            self.paper.dispatch()
        clock=self.market.calendar_client.get_clock()
        if clock.timestamp.tzinfo is None or abs((now-clock.timestamp).total_seconds())>15:
            raise SafetyError('Unverified clock; synchronize system UTC time')
        bars,sessions=self.market.poll(symbols,now=now)
        active=next((session for session in sessions if session.open<=now<session.close),None) if clock.is_open else None
        histories=defaultdict(list)
        for bar in bars: histories[bar.symbol].append(bar)
        with transaction(self.engine) as s:
            data=runtime(s)
            data.update(market_open=active is not None,feed='Alpaca IEX (single exchange)',
                candles=[c.model_dump(mode='json') for group in histories.values() for c in group[-120:]],
                missing_bars=len(self.market.last_gaps),polled_at=now.isoformat())
            save_runtime(s,data)
            state=s.get(State,1)
            if not active or state.mode=='stopped':
                state.error=None
                data=runtime(s);data['data_status']='market closed' if not active else 'entries stopped';save_runtime(s,data)
                return False
            limit=RiskConfig(**state.risk).stale_seconds
        expected=(now-timedelta(seconds=35)).replace(second=0,microsecond=0)
        if expected<=active.open: return False
        if any(not histories[symbol] or histories[symbol][-1].timestamp!=expected for symbol in symbols):
            raise SafetyError('Missing latest completed portfolio candle')
        if (now-expected).total_seconds()>limit:
            raise SafetyError('Stale market data')
        # A missing minute resets indicator warmup; never bridge an intraday gap.
        for symbol in symbols:
            series=histories[symbol]
            start=0
            for i in range(1,len(series)):
                a,b=series[i-1],series[i]
                if a.timestamp.astimezone(NY).date()==b.timestamp.astimezone(NY).date() and b.timestamp-a.timestamp!=timedelta(minutes=1):
                    start=i
            histories[symbol]=series[start:][-250:]
        decision_time=now if supplied_time else datetime.now(timezone.utc)
        if (decision_time-expected).total_seconds()>limit:
            raise SafetyError('Market request exceeded freshness budget')
        done=process_bars(self.engine,[histories[s][-1] for s in symbols],histories,active,now=decision_time,remote=self.paper is not None)
        if self.paper:
            self.paper.dispatch()
        with transaction(self.engine) as s:
            s.get(State,1).error=None
        return done


class WorkerLock:
    """OS-owned lock released automatically on crash; prevents multiple dispatchers."""
    def __init__(self,path): self.path=path
    def __enter__(self):
        import os
        from pathlib import Path
        Path(self.path).parent.mkdir(parents=True,exist_ok=True)
        self.file=open(self.path,'a+b')
        try:
            self.file.seek(0)
            if not self.file.read(1): self.file.write(b'0'); self.file.flush()
            self.file.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise RuntimeError('Another worker owns this database') from None
        return self
    def __exit__(self,*args): self.file.close()
