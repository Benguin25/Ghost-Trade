import json
import logging
import os
import time
from dotenv import load_dotenv
from .db import database, transaction, State
from .engine import step, event
from .runtime import bind_mode, runtime, save_runtime
from .live import WorkerLock


def main():
    load_dotenv()
    mode=os.getenv('GHOSTTRADE_MODE','simulation')
    engine=database()
    bind_mode(engine,mode)
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    interval=max(.1 if mode=='simulation' else 5,float(os.getenv('GHOSTTRADE_TICK_SECONDS','1' if mode=='simulation' else '15')))
    tick=lambda:step(engine)
    if mode!='simulation':
        from .market import MarketData, credentials
        from .live import MarketWorker
        paper=None
        if mode=='alpaca_paper':
            from .brokers import AlpacaPaperBroker
            from .paper import PaperExecution
            paper=PaperExecution(engine,AlpacaPaperBroker(*credentials()))
        worker=MarketWorker(engine,MarketData.configured(),paper)
        tick=worker.tick
    lock_path=str(engine.url.database)+'.worker.lock'
    with WorkerLock(lock_path):
        logging.info(json.dumps({'event':'worker_started','mode':mode}))
        while True:
            try:
                tick()
            except KeyboardInterrupt:
                break
            except Exception as exc:
                # Never log SDK exception text, requests, credentials, or account identifiers.
                kind=type(exc).__name__
                logging.error(json.dumps({'event':'worker_failed_closed','error_type':kind}))
                with transaction(engine) as session:
                    state=session.get(State,1)
                    from .errors import public_error
                    state.error=public_error(exc)
                    if mode=='simulation': state.mode='stopped'
                    data=runtime(session)
                    data['data_status']='unverified; entries blocked until successful recovery'
                    save_runtime(session,data)
                    event(session,'error',f'Worker failed closed: {state.error}')
            time.sleep(interval)
    engine.dispose()


if __name__=='__main__': main()
