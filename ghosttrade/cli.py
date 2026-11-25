"""Local CLI for read-only connectivity verification and persisted historical research."""
import argparse
import json
from datetime import datetime, timezone
from .market import MarketData
from .historical import HistoricalRequest,run_historical
from .domain import StrategyConfig
from .errors import public_error


def main():
    parser=argparse.ArgumentParser(description='GhostTrade paper-only tools')
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('verify',help='Read-only paper credentials, clock and data check; never submits orders')
    run=commands.add_parser('backtest',help='Run a historical IEX backtest and save its result')
    run.add_argument('--symbols',default='SPY')
    run.add_argument('--start',required=True,help='ISO aware datetime, e.g. 2026-11-02T00:00:00Z')
    run.add_argument('--end',required=True)
    run.add_argument('--interval',choices=['1m','5m','15m','1h','1d'],default='5m')
    run.add_argument('--strategy',choices=['ema','rsi','vwap','orb','momentum','bollinger','macd','combined'],default='ema')
    run.add_argument('--capital',type=float,default=100000)
    args=parser.parse_args()
    try:
        market=MarketData.configured()
        if args.command=='verify':
            from alpaca.trading.requests import GetOrdersRequest
            from alpaca.trading.enums import QueryOrderStatus
            clock=market.calendar_client.get_clock()
            account=market.calendar_client.get_account()
            positions=market.calendar_client.get_all_positions()
            orders=market.calendar_client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN,limit=500))
            print(json.dumps({'paper_auth':'ok','market_open':clock.is_open,'server_time':clock.timestamp.isoformat(),
                'account_blocked':bool(account.trading_blocked),'existing_positions':len(positions),'open_orders':len(orders),
                'fresh_ledger_ready':not positions and not orders,'note':'No account identifiers or credentials displayed; no orders submitted.'},indent=2))
        else:
            from .db import database,transaction,Experiment
            request=HistoricalRequest(symbols=args.symbols.split(','),start=datetime.fromisoformat(args.start),end=datetime.fromisoformat(args.end),interval=args.interval,capital=args.capital,strategy=StrategyConfig(name=args.strategy))
            result=run_historical(request,market)
            engine=database()
            try:
                with transaction(engine) as session:
                    experiment=Experiment(timestamp=datetime.now(timezone.utc).isoformat(),configuration=request.model_dump(mode='json'),result=result)
                    session.add(experiment);session.flush()
                    print(json.dumps({'experiment_id':experiment.id,**{k:result[k] for k in ['net_return','trade_count','max_drawdown','sharpe','sortino']}},indent=2))
            finally:engine.dispose()
    except Exception as exc:
        print(json.dumps({'error':public_error(exc)}))
        raise SystemExit(1) from None


if __name__=='__main__':main()
