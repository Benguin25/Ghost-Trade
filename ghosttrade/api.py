import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from datetime import datetime, timezone
from dotenv import load_dotenv
from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from sqlalchemy import select
from .db import database, transaction, State, Position, Order, Fill, Decision, Observation, Event, Experiment, row
from .domain import RiskConfig, StrategyConfig, StrictModel
from .engine import control, event
from .portfolio import account, ACTIVE
from .data import FEED_LABEL, SESSION_BARS
from .backtest import run_backtest
from .historical import HistoricalRequest
from .errors import public_error


class ControlRequest(StrictModel):
    action: Literal["start", "pause", "stop", "kill", "clear-kill", "cancel", "flatten"]


from .jobs import ResearchRequest, JobStore
from .search import SearchSpace


class ComparisonRequest(StrictModel):
    strategies: list[StrategyConfig] = Field(min_length=1, max_length=8)
    metric: Literal["expectancy", "profit_factor", "net_return", "max_drawdown"] = "expectancy"
    min_trades: int = Field(default=10, ge=1)
    max_drawdown: float = Field(default=.1, ge=0, le=1)


class WatchlistRequest(StrictModel):
    symbols: list[str] = Field(min_length=1, max_length=10)


def create_app(db_engine=None, api_token=None):
    load_dotenv()

    @asynccontextmanager
    async def lifespan(app):
        app.state.db = db_engine if db_engine is not None else database()
        from .runtime import bind_mode
        bind_mode(app.state.db, os.getenv("GHOSTTRADE_MODE", "simulation"))
        yield
        if db_engine is None:
            app.state.db.dispose()

    app = FastAPI(title="GhostTrade 2.0 — PAPER ONLY", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type", "Authorization"])

    def authorize(authorization: str = Header(default="")):
        expected = api_token if api_token is not None else os.getenv("GHOSTTRADE_API_TOKEN", "")
        if not expected:
            raise HTTPException(503, "Set GHOSTTRADE_API_TOKEN in .env to enable controls")
        if not secrets.compare_digest(authorization, "Bearer " + expected):
            raise HTTPException(401, "Invalid API token")

    @app.get("/api/state")
    def snapshot():
        with transaction(app.state.db) as session:
            state = session.get(State, 1)
            observations = list(session.scalars(select(Observation).order_by(Observation.id)))
            hb = datetime.fromisoformat(state.heartbeat) if state.heartbeat else None
            from .runtime import runtime
            operational = runtime(session)
            mode = operational.get('execution_mode','simulation')
            public_runtime = {k:v for k,v in operational.items() if k not in ('broker_account','namespace','candles')}
            return {"paper": True, "feed": FEED_LABEL if mode=='simulation' else 'Alpaca IEX - single exchange', "broker": "Alpaca paper" if mode=='alpaca_paper' else "Local simulation", "execution_mode": mode, "runtime": public_runtime, "state": row(state),
                    "worker_online": hb is not None and (datetime.now(timezone.utc) - hb).total_seconds() < (10 if mode=="simulation" else 60),
                    "account_verified": mode != "alpaca_paper" or bool(operational.get("broker_account") and operational.get("reconciled")),
                    "session_bars": SESSION_BARS if mode=="simulation" else 0, "account": account(session),
                    "positions": [row(p) for p in session.scalars(select(Position))],
                    "orders": [row(o) for o in session.scalars(select(Order).order_by(Order.created_at.desc()))],
                    "fills": [row(f) for f in session.scalars(select(Fill).order_by(Fill.id.desc()).limit(200))],
                    "decisions": [row(d) for d in session.scalars(select(Decision).order_by(Decision.timestamp.desc()).limit(100))],
                    "observations": [row(o) for o in observations],
                    "events": [row(e) for e in session.scalars(select(Event).order_by(Event.id.desc()).limit(100))]}

    @app.post("/api/control", dependencies=[Depends(authorize)])
    def set_control(request: ControlRequest):
        try:
            control(app.state.db, request.action)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"accepted": request.action}

    @app.put("/api/risk", dependencies=[Depends(authorize)])
    def set_risk(request: RiskConfig):
        with transaction(app.state.db) as session:
            state = session.get(State, 1)
            if state.mode == "running" or list(session.scalars(select(Order).where(Order.status.in_(ACTIVE)))):
                raise HTTPException(409, "Pause and cancel pending orders before editing risk")
            state.risk = request.model_dump()
            event(session, "configuration", "Risk configuration updated")
        return request

    @app.put("/api/strategy", dependencies=[Depends(authorize)])
    def set_strategy(request: StrategyConfig):
        with transaction(app.state.db) as session:
            state = session.get(State, 1)
            if state.mode == "running":
                raise HTTPException(409, "Pause before editing strategy")
            state.strategy = request.model_dump()
            event(session, "configuration", "Strategy configuration updated")
        return request

    @app.put("/api/watchlist", dependencies=[Depends(authorize)])
    def set_watchlist(request: WatchlistRequest):
        import re
        symbols = list(dict.fromkeys(s.upper().strip() for s in request.symbols))
        if any(not re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", s) for s in symbols):
            raise HTTPException(422, "Invalid symbol")
        with transaction(app.state.db) as session:
            state = session.get(State, 1)
            if state.mode != "stopped" or list(session.scalars(select(Position))) or list(session.scalars(select(Order).where(Order.status.in_(ACTIVE)))):
                raise HTTPException(409, "Stop and clear positions and pending orders before editing watchlist")
            state.watchlist = symbols
            event(session, "configuration", "Watchlist updated")
        return {"symbols": symbols}

    def persist_research(configuration, result):
        with transaction(app.state.db) as session:
            e=Experiment(timestamp=datetime.now(timezone.utc).isoformat(),configuration=configuration,result=result)
            session.add(e)
            session.flush()
            return {**result,'experiment_id':e.id}

    @app.post("/api/historical-backtest", dependencies=[Depends(authorize)])
    def historical_backtest(request: HistoricalRequest):
        from .market import MarketData
        from .historical import run_historical
        try:
            result=run_historical(request,MarketData.configured())
        except Exception as exc:
            raise HTTPException(422 if isinstance(exc,ValueError) else 503,
                'Historical run failed closed: '+public_error(exc)) from None
        return persist_research(request.model_dump(mode='json'),result)

    @app.post("/api/research", dependencies=[Depends(authorize)])
    def historical_research(request: ResearchRequest):
        from .market import MarketData
        from .optimization import optimize, walk_forward, compare_ml
        from datetime import timedelta
        try:
            cfg=request.backtest
            from .historical import warmup_days
            bars,sessions=MarketData.configured().fetch(cfg.symbols,cfg.interval,cfg.start-timedelta(days=warmup_days(cfg)),cfg.end)
            if request.operation=='backtest':
                from .historical import replay
                result=replay(cfg,bars,sessions)
            elif request.operation=='ml_compare':
                result=compare_ml(cfg,bars,sessions)
            else:
                operation=optimize if request.operation=='optimize' else walk_forward
                result=operation(cfg,request.candidates,bars,sessions,min_trades=request.min_trades,max_drawdown=request.max_drawdown)
        except Exception as exc:
            raise HTTPException(422 if isinstance(exc,ValueError) else 503,
                'Research failed closed: '+public_error(exc)) from None
        return persist_research(request.model_dump(mode='json'),result)

    @app.post("/api/research/candidates", dependencies=[Depends(authorize)])
    def generate_candidates(request: SearchSpace):
        from .search import generate
        try: return [c.model_dump() for c in generate(request)]
        except ValueError as exc: raise HTTPException(422, str(exc)) from None

    @app.post("/api/research/jobs", dependencies=[Depends(authorize)])
    def queue_research(request: ResearchRequest):
        return JobStore().submit(request)

    @app.get("/api/research/jobs")
    def research_jobs():
        return JobStore().list()

    @app.get("/api/research/jobs/{identity}")
    def research_job(identity: str):
        try: return JobStore().get(identity)
        except KeyError: raise HTTPException(404, 'Research job not found') from None

    @app.post("/api/research/jobs/{identity}/{action}", dependencies=[Depends(authorize)])
    def research_job_action(identity: str, action: Literal['cancel','resume']):
        try: return JobStore().action(identity, action)
        except KeyError: raise HTTPException(404, 'Research job not found') from None
        except ValueError as exc: raise HTTPException(409, str(exc)) from None

    @app.get("/api/candles")
    def candles():
        from .runtime import runtime
        with transaction(app.state.db) as session:
            data=runtime(session)
            if data.get('execution_mode','simulation')=='simulation':
                from .data import synthetic_candle
                state=session.get(State,1)
                return [synthetic_candle(symbol,i).model_dump(mode='json') for symbol in state.watchlist for i in range(max(0,state.cursor-120),min(state.cursor,SESSION_BARS))]
            return data.get('candles',[])

    @app.get("/api/strategies")
    def strategies():
        from .strategies import REGISTRY
        return {"strategies": REGISTRY, "configuration_schema": StrategyConfig.model_json_schema()}

    @app.get("/api/experiments")
    def experiments(summary: bool = False):
        with transaction(app.state.db) as session:
            entries=[row(e) for e in session.scalars(select(Experiment).order_by(Experiment.id.desc()).limit(100))]
            return [{k:v for k,v in e.items() if k!='result'} for e in entries] if summary else entries

    @app.get("/api/experiments/{experiment_id}")
    def experiment(experiment_id: int):
        with transaction(app.state.db) as session:
            entry=session.get(Experiment,experiment_id)
            if entry is None: raise HTTPException(404,'Experiment not found')
            return row(entry)

    @app.post("/api/compare", dependencies=[Depends(authorize)])
    def compare(request: ComparisonRequest):
        from .research import rank_results
        with transaction(app.state.db) as session:
            state = session.get(State, 1)
            risk, watchlist = state.risk, state.watchlist
        experiments = []
        for strategy in request.strategies:
            config = strategy.model_dump()
            result = run_backtest(risk, config, watchlist)
            configuration = {"risk": risk, "strategy": config, "watchlist": watchlist}
            with transaction(app.state.db) as session:
                e = Experiment(timestamp=datetime.now(timezone.utc).isoformat(), configuration=configuration, result=result)
                session.add(e)
                session.flush()
                experiments.append({"id": e.id, "configuration": configuration, "result": result})
        return rank_results(experiments, request.metric, request.min_trades, request.max_drawdown)

    @app.post("/api/backtest", dependencies=[Depends(authorize)])
    def backtest():
        with transaction(app.state.db) as session:
            state = session.get(State, 1)
            risk, strategy, watchlist = state.risk, state.strategy, state.watchlist
        result = run_backtest(risk, strategy, watchlist)
        with transaction(app.state.db) as session:
            experiment = Experiment(timestamp=datetime.now(timezone.utc).isoformat(),
                configuration={"risk": risk, "strategy": strategy, "watchlist": watchlist}, result=result)
            session.add(experiment)
            session.flush()
            result = {**result, "experiment_id": experiment.id}
        return result

    @app.api_route("/api/{unknown:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def unknown_api(unknown: str):
        raise HTTPException(404, "Unknown API endpoint")

    dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
    return app


app = create_app()
