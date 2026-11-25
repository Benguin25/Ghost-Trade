from datetime import datetime
import math
from typing import Protocol
from sqlalchemy import select
from .db import State, Position, Order, Fill
from .portfolio import account, ACTIVE
from .risk import Approval, FEE_PER_SHARE


class Broker(Protocol):
    def account(self): ...
    def positions(self): ...
    def submit(self, signal, approval: Approval, client_id: str): ...
    def cancel(self, order_id: str): ...
    def status(self, order_id: str): ...
    def close(self, signal, approval: Approval, client_id: str): ...
    def market_open(self, now: datetime): ...


class SimulationBroker:
    def __init__(self, session, *, slippage_bps=2, spread_bps=2, max_fill_qty=5, commission_per_share=FEE_PER_SHARE):
        self.commission_per_share = commission_per_share
        self.session = session
        self.slippage_bps, self.spread_bps, self.max_fill_qty = slippage_bps, spread_bps, max_fill_qty

    def account(self):
        return account(self.session)

    def positions(self):
        return list(self.session.scalars(select(Position)))

    def status(self, order_id):
        return self.session.get(Order, order_id)

    def market_open(self, now):
        from .risk import NY
        from .runtime import runtime
        data = runtime(self.session)
        if data.get("session_open"):
            return datetime.fromisoformat(data["session_open"]) < now <= datetime.fromisoformat(data["session_close"])
        d = now.astimezone(NY)
        return d.weekday() < 5 and 570 <= d.hour * 60 + d.minute < 960

    def submit(self, signal, approval, client_id):
        existing = self.status(client_id)
        if existing:
            return existing
        if approval.qty <= 0:
            raise ValueError("Risk approval required")
        from .runtime import runtime
        fee = max(FEE_PER_SHARE, runtime(self.session).get("costs", {}).get("commission_per_share", FEE_PER_SHARE))
        cfg = self.session.get(State, 1).risk
        order = Order(id=client_id, symbol=signal.symbol, side=signal.side, qty=approval.qty,
            limit_price=approval.price_bound, reserved=approval.qty * (approval.price_bound + fee) if signal.side == "buy" else 0,
            created_at=signal.timestamp.isoformat(), reason=signal.reason,
            stop_pct=cfg["stop_loss"], target_pct=cfg["take_profit"])
        self.session.add(order)
        self.session.flush()
        return order

    def close(self, signal, approval, client_id):
        if signal.side != "sell":
            raise ValueError("Closing requires an approved sell signal")
        return self.submit(signal, approval, client_id)

    def cancel(self, order_id):
        order = self.status(order_id)
        if order and order.status in ACTIVE:
            order.status, order.reserved = "cancelled", 0

    def advance(self, candle):
        if not candle.complete or not self.market_open(candle.timestamp):
            return
        state = self.session.get(State, 1)
        orders = list(self.session.scalars(select(Order).where(Order.symbol == candle.symbol, Order.status.in_(ACTIVE))))
        for order in orders:
            if candle.timestamp <= datetime.fromisoformat(order.created_at):
                continue
            from .runtime import runtime
            data = runtime(self.session)
            if data.get('session_open'):
                from datetime import timedelta
                opened=datetime.fromisoformat(data['session_open'])
                seconds=data.get('bar_minutes',1)*60
                bucket=max(0,int(((candle.timestamp-opened).total_seconds()-.001)//seconds))
                candle_open=opened+timedelta(seconds=bucket*seconds)
                if candle_open < datetime.fromisoformat(order.created_at):
                    continue
            impact = (self.slippage_bps + self.spread_bps / 2) / 10000
            price = candle.open * (1 + impact if order.side == "buy" else 1 - impact)
            qty = min(order.qty - order.filled, self.max_fill_qty, candle.volume)
            if qty <= 0:
                continue
            fee, pnl = qty * self.commission_per_share, None
            pos = self.session.get(Position, order.symbol)
            if order.side == "buy":
                if price > order.limit_price or qty * price + fee > state.cash:
                    order.status, order.reserved = "rejected", 0
                    continue
                cost = qty * price + fee
                state.cash -= cost
                if pos:
                    pos.avg_cost = (pos.qty * pos.avg_cost + cost) / (pos.qty + qty)
                    pos.qty += qty
                else:
                    pos = Position(symbol=order.symbol, qty=qty, avg_cost=cost / qty,
                                   price=candle.close, stop=0, target=0)
                    self.session.add(pos)
                pos.stop = pos.avg_cost * (1 - order.stop_pct)
                pos.target = pos.avg_cost * (1 + order.target_pct)
            else:
                if not pos or pos.qty < qty:
                    order.status, order.reserved = "rejected", 0
                    continue
                pnl = qty * (price - pos.avg_cost) - fee
                state.cash += qty * price - fee
                pos.qty -= qty
                if pos.qty == 0:
                    self.session.delete(pos)
            order.filled += qty
            order.status = "filled" if order.filled == order.qty else "partial"
            order.reserved = (order.qty - order.filled) * (order.limit_price + max(FEE_PER_SHARE, self.commission_per_share)) if order.side == "buy" else 0
            self.session.add(Fill(order_id=order.id, symbol=order.symbol, side=order.side,
                                  qty=qty, price=price, fee=fee, pnl=pnl, timestamp=candle.timestamp.isoformat()))
            self.session.flush()


class AlpacaPaperBroker:
    """Hardwired paper adapter; durable lifecycle is owned by PaperExecution."""
    def __init__(self, key, secret):
        from alpaca.trading.client import TradingClient
        from .transport import configure_transport
        self.client = configure_transport(TradingClient(key, secret, paper=True))

    def account(self):
        return self.client.get_account()

    def positions(self):
        return self.client.get_all_positions()

    def submit(self, signal, approval, client_id):
        from alpaca.trading.requests import LimitOrderRequest
        from alpaca.trading.enums import OrderSide, TimeInForce
        if approval.qty <= 0 or signal.side not in ("buy", "sell"):
            raise ValueError("Risk approval required")
        return self.client.submit_order(LimitOrderRequest(symbol=signal.symbol, qty=approval.qty,
            side=OrderSide(signal.side), time_in_force=TimeInForce.DAY,
            limit_price=math.floor(approval.price_bound * (1 if signal.side == "buy" else .995) * 100) / 100, client_order_id=client_id))

    def cancel(self, order_id):
        return self.client.cancel_order_by_id(order_id)

    def status(self, order_id):
        return self.client.get_order_by_id(order_id)

    def close(self, signal, approval, client_id):
        if signal.side != "sell":
            raise ValueError("Closing requires an approved sell signal")
        return self.submit(signal, approval, client_id)

    def market_open(self, now=None):
        return self.client.get_clock().is_open
