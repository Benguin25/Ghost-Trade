"""Durable paper-only outbox. Ambiguous submissions are reconciled, never retried blindly."""
from .errors import SafetyError
from datetime import datetime, timezone
import math
from sqlalchemy import select
from .db import State, Position, Order, Fill, RemoteOrder, transaction
from .runtime import runtime, save_runtime
from .portfolio import ACTIVE
from .domain import RiskConfig


def finite(value, positive=False):
    result=float(value)
    if not math.isfinite(result) or (positive and result<=0):
        raise SafetyError('Invalid broker numeric state')
    return result


def whole(value):
    value=finite(value)
    if value<0 or value!=int(value):
        raise SafetyError('Fractional or short broker position is unsupported')
    return int(value)


def value_of(value):
    return value.value if hasattr(value,'value') else str(value)


class PaperExecution:
    def __init__(self, engine, broker):
        self.engine, self.broker = engine, broker

    def reconcile(self):
        from alpaca.trading.requests import GetOrdersRequest
        from alpaca.trading.enums import QueryOrderStatus
        with transaction(self.engine) as s:
            data=runtime(s)
            data['reconciled']=False
            save_runtime(s,data)
            ids=[(r.id,r.stage) for r in s.scalars(select(RemoteOrder)) if r.stage!='terminal']
            known={r.id for r in s.scalars(select(RemoteOrder))}
        # All remote calls are outside SQLite transactions.
        remote_orders={}
        for client_id, stage in ids:
            if stage=='prepared':
                continue
            try:
                remote_orders[client_id]=self.broker.client.get_order_by_client_id(client_id)
            except Exception as exc:
                if getattr(exc,'status_code',None)==404:
                    raise SafetyError('Unknown submission outcome; entries remain blocked') from None
                raise
        open_orders=self.broker.client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN,limit=500))
        if len(open_orders)>=500 or any(o.client_order_id not in known for o in open_orders):
            raise SafetyError('Unmanaged broker orders; use a dedicated paper account')
        positions=self.broker.positions()
        remote_account=self.broker.account()
        if remote_account.trading_blocked or getattr(remote_account,'account_blocked',False):
            raise SafetyError('Broker account is blocked')
        if value_of(remote_account.status)!='ACTIVE' or getattr(remote_account,'currency','USD')!='USD':
            raise SafetyError('Require active USD paper account')
        cash=finite(remote_account.cash)
        if cash<0:
            raise SafetyError('Margin borrowing is unsupported')
        buying_power=finite(remote_account.buying_power)
        with transaction(self.engine) as s:
            state=s.get(State,1)
            data=runtime(s)
            account_id=str(remote_account.id)
            if data.get('broker_account') and data['broker_account']!=account_id:
                raise SafetyError('Broker account changed; use a new database')
            if not data.get('broker_account'):
                if positions or open_orders or known or state.cursor:
                    raise SafetyError('Bootstrap requires flat dedicated paper account and fresh ledger')
                state.cash=state.initial_cash=cash
                data['broker_account']=account_id
            for client_id, result in remote_orders.items():
                self._apply(s, client_id, result)
            s.flush()
            local={p.symbol:p for p in s.scalars(select(Position))}
            remote={p.symbol:p for p in positions}
            if set(local)!=set(remote):
                raise SafetyError('Broker position mismatch; reconciliation will retry')
            for symbol,pos in local.items():
                actual=remote[symbol]
                if value_of(actual.side)!='long' or whole(actual.qty)!=pos.qty or abs(finite(actual.avg_entry_price,True)-pos.avg_cost)>.02:
                    raise SafetyError('Broker quantity or cost mismatch')
                pos.price=finite(actual.current_price,True)
            if abs(state.cash-cash)>.05:
                raise SafetyError('Broker cash mismatch; external activity or unsettled snapshot')
            # Broker cash is authoritative after verifying all known fill deltas.
            if state.cash != cash:
                from .engine import event
                event(s,"broker_rounding",f"Verified cash rounding adjustment: {cash-state.cash:.4f} USD")
            state.cash=cash
            data.update(reconciled=True,broker_buying_power=buying_power,
                reconciled_at=datetime.now(timezone.utc).isoformat(),broker_status='paper connected')
            save_runtime(s,data)

    def _apply(self, session, client_id, remote):
        order=session.get(Order,client_id)
        intent=session.get(RemoteOrder,client_id)
        if remote.client_order_id!=client_id or remote.symbol!=order.symbol or value_of(remote.side)!=order.side or whole(remote.qty)!=order.qty:
            raise SafetyError('Broker order identity mismatch')
        filled=whole(remote.filled_qty)
        if not order.filled<=filled<=order.qty:
            raise SafetyError('Broker fill quantity regressed or exceeded order')
        total=filled*finite(remote.filled_avg_price,True) if filled else 0.
        delta=filled-order.filled
        if delta:
            price=(total-intent.cumulative_value)/delta
            if not math.isfinite(price) or price<=0:
                raise SafetyError('Invalid incremental fill value')
            state=session.get(State,1)
            pos=session.get(Position,order.symbol)
            pnl=None
            if order.side=='buy':
                state.cash-=price*delta
                if pos:
                    pos.avg_cost=(pos.avg_cost*pos.qty+price*delta)/(pos.qty+delta)
                    pos.qty+=delta
                else:
                    pos=Position(symbol=order.symbol,qty=delta,avg_cost=price,price=price,stop=price*(1-order.stop_pct),target=price*(1+order.target_pct))
                    session.add(pos)
                pos.stop=pos.avg_cost*(1-order.stop_pct)
                pos.target=pos.avg_cost*(1+order.target_pct)
            else:
                if not pos or delta>pos.qty:
                    raise SafetyError('Unexpected broker sell fill')
                pnl=(price-pos.avg_cost)*delta
                state.cash+=price*delta
                pos.qty-=delta
                if pos.qty==0: session.delete(pos)
            timestamp=remote.filled_at or remote.updated_at
            if timestamp is None or timestamp.tzinfo is None:
                raise SafetyError('Missing aware broker fill timestamp')
            session.add(Fill(order_id=client_id,symbol=order.symbol,side=order.side,qty=delta,price=price,fee=0,pnl=pnl,timestamp=timestamp.astimezone(timezone.utc).isoformat()))
        elif abs(total-intent.cumulative_value)>.01:
            raise SafetyError('Broker fill correction requires review')
        order.filled=filled
        intent.cumulative_value=total
        intent.broker_id=str(remote.id)
        status=value_of(remote.status)
        terminal={'filled':'filled','canceled':'cancelled','expired':'cancelled','rejected':'rejected'}
        if status in terminal:
            if status=='filled' and filled!=order.qty:
                raise SafetyError('Inconsistent terminal fill')
            order.status=terminal[status]
            order.reserved=0
            intent.stage='terminal'
        elif status in ('new','accepted','pending_new','partially_filled','pending_cancel','accepted_for_bidding'):
            order.status='partial' if filled else 'pending'
            order.reserved=(order.qty-filled)*(order.limit_price+.005) if order.side=='buy' else 0
            intent.stage='acknowledged'
        else:
            raise SafetyError('Unsupported broker lifecycle state')
        session.flush()

    def dispatch(self):
        from .domain import Signal
        from .risk import Approval
        with transaction(self.engine) as s:
            ids=[r.id for r in s.scalars(select(RemoteOrder)) if r.stage!='terminal']
        for client_id in ids:
            action=None
            with transaction(self.engine) as s:
                data=runtime(s)
                if not data.get('reconciled'):
                    raise SafetyError('Cannot dispatch before reconciliation')
                state=s.get(State,1)
                verified_at=datetime.fromisoformat(data['reconciled_at']) if data.get('reconciled_at') else None
                if verified_at is None or verified_at.tzinfo is None or not 0 <= (datetime.now(timezone.utc)-verified_at).total_seconds() <= RiskConfig(**state.risk).stale_seconds:
                    raise SafetyError('Broker reconciliation is stale; dispatch blocked')
                intent=s.get(RemoteOrder,client_id)
                order=s.get(Order,client_id)
                stale=(datetime.now(timezone.utc)-datetime.fromisoformat(order.created_at)).total_seconds()>RiskConfig(**state.risk).stale_seconds
                blocked=state.mode=='stopped' or (order.side=='buy' and (state.mode!='running' or state.killed))
                if intent.stage=='prepared' and (intent.cancel_requested or blocked or stale):
                    order.status,order.reserved,intent.stage='cancelled',0,'terminal'
                    continue
                if intent.cancel_requested and intent.broker_id:
                    action=('cancel',intent.broker_id)
                elif intent.stage=='prepared':
                    # Persist the uncertain state BEFORE calling the external service.
                    intent.stage='submitting'
                    action=('submit',Signal(symbol=order.symbol,timestamp=datetime.fromisoformat(order.created_at),side=order.side,reason=order.reason),Approval(order.qty,order.limit_price,'persisted risk approval'))
            if action and action[0]=='cancel':
                try:
                    self.broker.cancel(action[1])
                except Exception as exc:
                    if getattr(exc,'status_code',None) not in (404,422): raise
            elif action:
                # A timeout leaves stage=submitting; the next reconciliation searches this SAME client id.
                result=self.broker.submit(action[1],action[2],client_id)
                with transaction(self.engine) as s:
                    intent=s.get(RemoteOrder,client_id)
                    intent.broker_id=str(result.id)
                    intent.stage='acknowledged'
