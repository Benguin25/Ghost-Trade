"""Durable local research queue, isolated from execution ledgers and worker ownership."""
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Literal
from pydantic import Field, model_validator
from .domain import StrictModel, StrategyConfig, Candle
from .historical import HistoricalRequest, warmup_days, replay
from .errors import public_error, SafetyError


class ResearchRequest(StrictModel):
    backtest: HistoricalRequest
    candidates: list[StrategyConfig] = Field(default_factory=lambda:[StrategyConfig()], min_length=1, max_length=256)
    operation: Literal['backtest', 'optimize', 'walk_forward', 'ml_compare'] = 'optimize'
    min_trades: int = Field(default=5, ge=1)
    max_drawdown: float = Field(default=.1, ge=0, le=1)
    max_seconds: int = Field(default=3600, ge=1, le=86400)
    max_bars: int = Field(default=500000, ge=1, le=2000000)

    @model_validator(mode='after')
    def compatible(self):
        if self.backtest.interval != '1m' and self.operation in ('optimize','walk_forward') and any(c.name=='orb' for c in self.candidates):
            raise ValueError('Opening range strategy requires 1m data')
        if self.operation=='ml_compare' and len(self.backtest.symbols)!=1:
            raise ValueError('ML comparison requires one symbol')
        return self


@lru_cache(maxsize=1)
def implementation_digest():
    import platform
    import sklearn
    digest=hashlib.sha256((platform.python_version()+sklearn.__version__).encode())
    for path in sorted(Path(__file__).parent.glob('*.py')):
        digest.update(path.name.encode());digest.update(path.read_bytes())
    return digest.hexdigest()


class Cancelled(Exception): pass
class BudgetExceeded(Exception): pass


def stamp(): return datetime.now(timezone.utc).isoformat()
def encode(value): return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))


class JobStore:
    def __init__(self, path=None):
        self.path=Path(path or os.getenv('GHOSTTRADE_RESEARCH_DB','data/research.db'))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    status TEXT NOT NULL, configuration TEXT NOT NULL, progress TEXT NOT NULL,
                    cancel_requested INTEGER NOT NULL DEFAULT 0, error TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS datasets (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS units (job_id TEXT NOT NULL, key TEXT NOT NULL,
                    result TEXT NOT NULL, PRIMARY KEY(job_id,key));
            """)

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path, timeout=5)
        db.row_factory=sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    def submit(self, request):
        request=ResearchRequest.model_validate(request)
        identity=uuid.uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO jobs (id,created_at,updated_at,status,configuration,progress) VALUES (?,?,?,?,?,?)',
                (identity,stamp(),stamp(),'queued',encode(request.model_dump(mode='json')),encode({'stage':'queued','completed_units':0})))
        return self.get(identity)

    def get(self, identity, include_result=True):
        with self.connect() as db:
            record=db.execute('SELECT * FROM jobs WHERE id=?',(identity,)).fetchone()
        if record is None: raise KeyError('Research job not found')
        result=dict(record)
        for key in ('configuration','progress','result'):
            result[key]=json.loads(result[key]) if result[key] else None
        if not include_result: result.pop('result')
        return result

    def list(self):
        with self.connect() as db:
            ids=[r[0] for r in db.execute('SELECT id FROM jobs ORDER BY created_at DESC LIMIT 100')]
        return [self.get(identity,False) for identity in ids]

    def action(self, identity, action):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT status FROM jobs WHERE id=?',(identity,)).fetchone()
            if row is None: raise KeyError('Research job not found')
            status=row[0]
            if action=='cancel' and status in ('queued','running'):
                db.execute('UPDATE jobs SET cancel_requested=1,status=?,updated_at=? WHERE id=?',('cancelled' if status=='queued' else status,stamp(),identity))
            elif action=='resume' and status in ('cancelled','failed','interrupted','budget_exceeded'):
                db.execute("UPDATE jobs SET status='queued',cancel_requested=0,error=NULL,updated_at=? WHERE id=?",(stamp(),identity))
            else: raise ValueError('Action is not valid for this job state')
        return self.get(identity,False)

    def recover(self):
        # Only the OS-lock owner may recover a previous runner's interrupted jobs.
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='interrupted',updated_at=? WHERE status='running'",(stamp(),))

    def run_next(self, market_factory=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row: return False
            identity=row[0]
            db.execute("UPDATE jobs SET status='running',updated_at=? WHERE id=?",(stamp(),identity))
        try:
            result=self.execute(identity, market_factory)
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                cancelled=db.execute('SELECT cancel_requested FROM jobs WHERE id=?',(identity,)).fetchone()[0]
                db.execute('UPDATE jobs SET status=?,result=?,updated_at=? WHERE id=?',
                    ('cancelled' if cancelled else 'completed',None if cancelled else encode(result),stamp(),identity))
        except Exception as exc:
            status='cancelled' if isinstance(exc,Cancelled) else 'budget_exceeded' if isinstance(exc,BudgetExceeded) else 'failed'
            with self.connect() as db:
                db.execute('UPDATE jobs SET status=?,error=?,updated_at=? WHERE id=?',(status,public_error(exc),stamp(),identity))
        return True

    def execute(self, identity, market_factory=None):
        from .market import MarketData, MarketSession
        from .optimization import optimize, walk_forward, compare_ml
        req=ResearchRequest.model_validate(self.get(identity)['configuration'])
        cfg=req.backtest
        deadline=time.monotonic()+req.max_seconds
        last_check=0.
        def check(force=False):
            nonlocal last_check
            now=time.monotonic()
            if now>deadline: raise BudgetExceeded()
            if not force and now-last_check<.25: return
            last_check=now
            with self.connect() as db:
                if db.execute('SELECT cancel_requested FROM jobs WHERE id=?',(identity,)).fetchone()[0]: raise Cancelled()
                db.execute('UPDATE jobs SET updated_at=? WHERE id=?',(stamp(),identity))
        def progress(stage):
            check(True)
            with self.connect() as db:
                count=db.execute('SELECT count(*) FROM units WHERE job_id=?',(identity,)).fetchone()[0]
                db.execute('UPDATE jobs SET progress=?,updated_at=? WHERE id=?',(encode({'stage':stage,'completed_units':count}),stamp(),identity))
        progress('loading immutable dataset')
        with self.connect() as db:
            cached=db.execute('SELECT payload FROM datasets WHERE job_id=?',(identity,)).fetchone()
        if cached:
            payload=json.loads(cached[0])
            if payload.get('implementation') != implementation_digest():
                raise SafetyError('Research implementation changed; create a new experiment instead of mixing checkpoints')
        else:
            market=(market_factory or MarketData.configured)()
            # Bound warmup by every candidate, not just the display strategy.
            warmup=max([warmup_days(cfg)]+[warmup_days(cfg.model_copy(update={'strategy':c})) for c in req.candidates])
            start=cfg.start-timedelta(days=warmup)
            sessions=market.sessions(start.date(),cfg.end.date())
            bars=[]; gaps=[]
            for day in sessions:
                check(True)
                if day.open>=cfg.end or day.close<=start: continue
                part,_=market.fetch(cfg.symbols,cfg.interval,max(start,day.open),min(cfg.end,day.close),check=check)
                bars.extend(part); gaps.extend(market.last_gaps)
                if len(bars)>req.max_bars: raise BudgetExceeded()
            payload={'implementation':implementation_digest(),'bars':[b.model_dump(mode='json') for b in bars], 'sessions':[s.dump() for s in sessions], 'gaps':gaps}
            check(True)
            with self.connect() as db:
                db.execute('INSERT INTO datasets VALUES (?,?)',(identity,encode(payload)))
        bars=[Candle.model_validate(b) for b in payload['bars']]
        sessions=[MarketSession(s['date'],datetime.fromisoformat(s['open']),datetime.fromisoformat(s['close'])) for s in payload['sessions']]
        digest=hashlib.sha256(encode(payload).encode()).hexdigest()
        def checkpoint(request, bars, sessions, **kwargs):
            progress('evaluating candidates')
            model=kwargs.get('strategy_override')
            key=hashlib.sha256(encode({'request':request.model_dump(mode='json'),'model':model.artifact if model else None,'dataset':digest}).encode()).hexdigest()
            with self.connect() as db:
                prior=db.execute('SELECT result FROM units WHERE job_id=? AND key=?',(identity,key)).fetchone()
            if prior: return json.loads(prior[0])
            result=replay(request,bars,sessions,check=check,**kwargs)
            check(True)
            with self.connect() as db: db.execute('INSERT INTO units VALUES (?,?,?)',(identity,key,encode(result)))
            return result
        if req.operation=='backtest': result=checkpoint(cfg,bars,sessions)
        elif req.operation=='ml_compare': result=compare_ml(cfg,bars,sessions,replay_fn=checkpoint)
        else:
            operation=optimize if req.operation=='optimize' else walk_forward
            result=operation(cfg,req.candidates,bars,sessions,min_trades=req.min_trades,max_drawdown=req.max_drawdown,replay_fn=checkpoint)
        result['coverage']={'bars':len(bars),'sessions':len(sessions),'missing_intervals':len(payload['gaps']), 'dataset_sha256':digest,
            'first_bar':bars[0].timestamp.isoformat() if bars else None,'last_bar':bars[-1].timestamp.isoformat() if bars else None}
        result['research_status']='research candidate; not prospectively validated or activated'
        progress('complete')
        return result


def main():
    from dotenv import load_dotenv
    from .live import WorkerLock
    load_dotenv()
    if os.name=='nt':
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),0x4000)
    store=JobStore()
    with WorkerLock(str(store.path)+'.worker.lock'):
        store.recover()
        while True:
            if not store.run_next(): time.sleep(1)


if __name__=='__main__': main()
