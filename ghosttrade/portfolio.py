from sqlalchemy import select
from .db import Position, Order, State

ACTIVE = ("pending", "partial")


def account(session):
    state = session.get(State, 1)
    positions = list(session.scalars(select(Position)))
    reserved = sum(o.reserved for o in session.scalars(select(Order).where(Order.status.in_(ACTIVE))))
    invested = sum(p.qty * p.price for p in positions)
    return {"cash": state.cash, "reserved": reserved, "buying_power": state.cash - reserved,
            "invested": invested, "equity": state.cash + invested,
            "pnl": state.cash + invested - state.initial_cash, "initial_cash": state.initial_cash}
