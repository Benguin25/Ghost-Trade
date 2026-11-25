"""Chronological real-data portfolio replay using the production strategy/risk ledger."""
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import math
import numpy as np
from sqlalchemy import select
from .db import database, transaction, State, Fill, Observation, Order, Position, row
from .domain import RiskConfig, StrategyConfig, StrictModel
from .runtime import bind_mode, process_bars, runtime, save_runtime
from .portfolio import ACTIVE
from pydantic import Field, model_validator
from typing import Literal


class HistoricalRequest(StrictModel):
    symbols: list[str] = Field(default_factory=lambda:['SPY'],min_length=1,max_length=10)
    start: datetime
    end: datetime
    interval: Literal['1m','5m','15m','1h','1d'] = '5m'
    capital: float = Field(default=100000,gt=0,le=100000000)
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    slippage_bps: float = Field(default=2,ge=0,le=100)
    spread_bps: float = Field(default=2,ge=0,le=100)
    commission_per_share: float = Field(default=.005,ge=0,le=1)

    @model_validator(mode='after')
    def valid(self):
        import re
        if self.start.tzinfo is None or self.end.tzinfo is None or not self.start<self.end:
            raise ValueError('Ordered aware date range required')
        if (self.end-self.start).days>3660 or len(self.symbols)!=len(set(self.symbols)) or any(not re.fullmatch(r'[A-Z][A-Z0-9.]{0,9}',s) for s in self.symbols):
            raise ValueError('Invalid symbols or range exceeds ten years')
        if self.strategy.name=='orb' and self.interval!='1m':
            raise ValueError('Opening range strategy requires 1m data')
        return self


def metrics(observations, fills, capital):
    equity=np.array([capital]+[o['equity'] for o in observations],dtype=float)
    peaks=np.maximum.accumulate(equity)
    closed={}
    for f in fills:
        if f['pnl'] is not None: closed[f['order_id']]=closed.get(f['order_id'],0)+f['pnl']
    pnl=list(closed.values())
    wins=[x for x in pnl if x>0]; losses=[x for x in pnl if x<0]
    daily={}
    from .market import NY
    for o in observations:
        daily[datetime.fromisoformat(o['timestamp']).astimezone(NY).date()]=o['equity']
    daily_equity=np.array([capital]+list(daily.values()))
    returns=np.diff(daily_equity)/daily_equity[:-1]
    sharpe=sortino=None
    if len(returns)>=3:
        std=float(np.std(returns,ddof=1))
        downside=float(np.sqrt(np.mean(np.minimum(returns,0)**2)))
        if std>0: sharpe=float(np.mean(returns)/std*math.sqrt(252))
        if downside>0: sortino=float(np.mean(returns)/downside*math.sqrt(252))
    first=observations[0]['prices'] if observations else {}
    last=observations[-1]['prices'] if observations else {}
    benchmark=sum(last[s]/first[s]-1 for s in first)/len(first) if first else None
    return dict(net_return=float(equity[-1]/capital-1),net_profit=float(equity[-1]-capital),
        max_drawdown=float(np.max((peaks-equity)/peaks)),win_rate=len(wins)/len(pnl) if pnl else None,
        profit_factor=sum(wins)/-sum(losses) if losses else None,expectancy=float(np.mean(pnl)) if pnl else None,
        average_win=float(np.mean(wins)) if wins else None,average_loss=float(np.mean(losses)) if losses else None,
        trade_count=len(pnl),fees=sum(f['fee'] for f in fills),sharpe=sharpe,sortino=sortino,
        sharpe_note='Daily-close returns; ratios require at least three sessions and nonzero variance',
        equity_curve=observations,drawdown_curve=[{'timestamp':o['timestamp'],'drawdown':float((peaks[i+1]-equity[i+1])/peaks[i+1])} for i,o in enumerate(observations)],
        trades=fills,benchmark_return=benchmark,benchmark='Equal-weight aligned watchlist gross buy-and-hold')


def replay(request, bars, sessions, *, strategy_override=None, check=None):
    if not bars:
        raise ValueError('No historical bars available')
    groups=defaultdict(dict)
    for b in bars:
        if not b.complete or b.timestamp.tzinfo is None:
            raise ValueError('Completed aware bars required')
        if b.symbol not in request.symbols: continue
        if b.timestamp in groups and b.symbol in groups[b.timestamp]:
            raise ValueError('Duplicate historical candle')
        groups[b.timestamp][b.symbol]=b
    calendar={s.date:s for s in sessions}
    from .market import NY, FRAMES
    with tempfile.TemporaryDirectory() as directory:
        engine=database('sqlite:///'+str(Path(directory)/'backtest.db'))
        try:
            bind_mode(engine,'market_simulation')
            with transaction(engine) as s:
                data=runtime(s);data['daily_research']=request.interval=='1d';save_runtime(s,data)
            with transaction(engine) as s:
                state=s.get(State,1)
                state.cash=state.initial_cash=request.capital
                state.watchlist=request.symbols
                state.risk=request.risk.model_dump()
                state.strategy=request.strategy.model_dump()
                state.mode='running'
            histories=defaultdict(list)
            skipped=0
            previous=None
            for timestamp,batch in sorted(groups.items()):
                if check: check()
                if timestamp>request.end: break
                day=timestamp.astimezone(NY).date().isoformat()
                session=calendar.get(day)
                if session is None or not session.open<timestamp<=session.close:
                    raise ValueError('Historical candle outside exchange calendar')
                gap=previous is not None and previous.astimezone(NY).date()==timestamp.astimezone(NY).date() and (timestamp-previous).total_seconds()>FRAMES[request.interval]*60
                if set(batch)!=set(request.symbols) or gap:
                    # No fictional fills through missing data; reset warmup and cancel outstanding simulation orders.
                    histories.clear()
                    with transaction(engine) as s:
                        from .brokers import SimulationBroker
                        for order in s.scalars(select(Order).where(Order.status.in_(ACTIVE))): SimulationBroker(s).cancel(order.id)
                    skipped+=1
                    if set(batch)!=set(request.symbols):
                        previous=timestamp
                        continue
                for symbol,bar in batch.items(): histories[symbol].append(bar)
                previous=timestamp
                if timestamp<=request.start: continue
                process_bars(engine,list(batch.values()),{s:v[-250:] for s,v in histories.items()},session,now=timestamp,
                    strategy_override=strategy_override,interval_minutes=FRAMES[request.interval],costs={'slippage_bps':request.slippage_bps,'spread_bps':request.spread_bps,
                    'commission_per_share':request.commission_per_share,'max_fill_qty':1000000})
            with transaction(engine) as s:
                observations=[row(o) for o in s.scalars(select(Observation).order_by(Observation.id))]
                fills=[row(f) for f in s.scalars(select(Fill).order_by(Fill.id))]
                positions=[row(p) for p in s.scalars(select(Position))]
                for order in s.scalars(select(Order).where(Order.status.in_(ACTIVE))):
                    from .brokers import SimulationBroker
                    SimulationBroker(s).cancel(order.id)
            if not observations: raise ValueError('No synchronized portfolio bars in evaluation period')
            result=metrics(observations,fills,request.capital)
            result.update(feed='Alpaca IEX historical - single exchange',open_positions=positions,skipped_batches=skipped,
                limitations='Next observed bar open fills; no fills across detected intraday gaps. Close-triggered stops can gap. Whole shares, no leverage, no dividends or split adjustments. Missing IEX minutes are excluded, not fabricated. Daily replay holds overnight and approves close signals for next-session open; intraday replay attempts end-of-day flattening. Open ending positions remain marked, not forcibly liquidated.')
            return result
        finally: engine.dispose()


def run_historical(request, market):
    from datetime import timedelta
    # Warmup is fetched before the evaluation period and never traded.
    bars,sessions=market.fetch(request.symbols,request.interval,request.start-timedelta(days=warmup_days(request)),request.end)
    return replay(request,bars,sessions)


def warmup_days(request):
    from .market import FRAMES
    period=max(request.strategy.slow,request.strategy.period)+10
    return max(10,math.ceil(period*FRAMES[request.interval]/390*2)+5)
