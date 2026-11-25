import os
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import create_engine, String, Float, Integer, JSON, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session
from .domain import RiskConfig, StrategyConfig


class Base(DeclarativeBase):
    pass


class State(Base):
    __tablename__ = "state"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    cash: Mapped[float] = mapped_column(Float, default=100000)
    initial_cash: Mapped[float] = mapped_column(Float, default=100000)
    mode: Mapped[str] = mapped_column(String, default="stopped")
    killed: Mapped[int] = mapped_column(Integer, default=0)
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    risk: Mapped[dict] = mapped_column(JSON, default=lambda: RiskConfig().model_dump())
    strategy: Mapped[dict] = mapped_column(JSON, default=lambda: StrategyConfig().model_dump())
    watchlist: Mapped[list] = mapped_column(JSON, default=lambda: ["SPY", "QQQ", "AAPL", "NVDA", "MSFT", "TSLA"])
    heartbeat: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(String, nullable=True)


class Position(Base):
    __tablename__ = "positions"
    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    qty: Mapped[int] = mapped_column(Integer)
    avg_cost: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    stop: Mapped[float] = mapped_column(Float)
    target: Mapped[float] = mapped_column(Float)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    symbol: Mapped[str] = mapped_column(String)
    side: Mapped[str] = mapped_column(String)
    qty: Mapped[int] = mapped_column(Integer)
    filled: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String, default="pending")
    limit_price: Mapped[float] = mapped_column(Float)
    reserved: Mapped[float] = mapped_column(Float, default=0)
    created_at: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(String)
    stop_pct: Mapped[float] = mapped_column(Float)
    target_pct: Mapped[float] = mapped_column(Float)


class Fill(Base):
    __tablename__ = "fills"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(String)
    symbol: Mapped[str] = mapped_column(String)
    side: Mapped[str] = mapped_column(String)
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Float)
    fee: Mapped[float] = mapped_column(Float)
    pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp: Mapped[str] = mapped_column(String)


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    timestamp: Mapped[str] = mapped_column(String)
    symbol: Mapped[str] = mapped_column(String)
    side: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(String)
    result: Mapped[str] = mapped_column(String)


class Observation(Base):
    __tablename__ = "observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[str] = mapped_column(String)
    equity: Mapped[float] = mapped_column(Float)
    prices: Mapped[dict] = mapped_column(JSON)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    message: Mapped[str] = mapped_column(String)


class Runtime(Base):
    __tablename__ = "runtime"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class RemoteOrder(Base):
    __tablename__ = "remote_orders"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    stage: Mapped[str] = mapped_column(String, default="prepared")
    broker_id: Mapped[str | None] = mapped_column(String, nullable=True)
    cumulative_value: Mapped[float] = mapped_column(Float, default=0)
    cancel_requested: Mapped[int] = mapped_column(Integer, default=0)


class Experiment(Base):
    __tablename__ = "experiments"
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[str] = mapped_column(String)
    configuration: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)


def database(url=None):
    url = url or os.getenv("GHOSTTRADE_DB", "sqlite:///data/ghosttrade.db")
    if not url.startswith("sqlite:///"):
        raise ValueError("This milestone supports local SQLite only")
    path = url.removeprefix("sqlite:///")
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    with transaction(engine) as session:
        if session.get(State, 1) is None:
            session.add(State(id=1))
    return engine


@contextmanager
def transaction(engine):
    with Session(engine, expire_on_commit=False) as session:
        session.execute(text("BEGIN IMMEDIATE"))
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


def row(obj):
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}
