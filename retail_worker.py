"""Private EU A1 worker. No Telegram, no Onliner publication."""
import hmac
import json
import logging
import os
import socket
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from a1_bot_integration import collect_and_save, due_slot, claim_slot, finish_slot, MINSK
from onliner.retail_stock import read_live, valid_url, same_price

lock = threading.Lock()
network = threading.Lock()
state = {}
log = logging.getLogger(__name__)

def start(slot=None):
    with lock:
        if state and state['code'] is None:
            return state['job']
        job = uuid.uuid4().hex
        state.update(job=job,code=None,detail='running')
        def run():
            code,detail=2,'A1 worker error; old price preserved'
            try:
                with network:
                    if os.getenv('RETAIL_A1_PARTIAL')=='1':
                        from retail_external import collect,record_failure
                        try:
                            count=collect('shop.a1.by')
                            code,detail=0,f'А1: {count} цен из разрешённых страниц и доступных акций. Полный прайс не изменён.'
                        except Exception as exc:
                            record_failure('shop.a1.by','access' if isinstance(exc,PermissionError) else 'validation_or_network')
                            raise
                    else:
                        code,detail=collect_and_save(lambda msg: log.info('%s',msg))
            except Exception:
                log.exception('A1 collection failed')
            finally:
                if slot:
                    try: finish_slot(*slot,code,detail)
                    except Exception: log.exception('A1 slot status failed')
                with lock:
                    state.update(code=code,detail=detail)
                log.info('A1_RESULT code=%s detail=%s',code,detail)
        threading.Thread(target=run,daemon=True).start()
        return job

def scheduler():
    bootstrap = os.getenv('RETAIL_A1_BOOTSTRAP') == '1'
    while True:
        try:
            with lock:
                idle = not state or state['code'] is not None
            if idle and bootstrap:
                slot=(datetime.now(MINSK).date(),'eu_bootstrap')
                if claim_slot(*slot): start(slot)
                bootstrap=False
            elif idle and os.getenv('A1_DAILY_ENABLED')=='1':
                slot=due_slot()
                if slot and claim_slot(*slot): start(slot)
        except Exception:
            log.exception('Scheduler error')
        time.sleep(30)

def stock(body):
    from database import _connect
    if body.get('supplier_name','').strip().casefold()!='shop.a1.by' or body.get('currency')!='BYN' or not valid_url('shop.a1.by',body.get('source_url')):
        return None
    if not network.acquire(blocking=False):
        raise RuntimeError('A1 collection busy')
    try:
        with _connect() as conn:
            row=conn.execute("""SELECT o.original_name,o.price,o.currency,o.source_url,s.name AS supplier_name
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE lower(trim(s.name))='shop.a1.by' AND o.currency='BYN'
                  AND o.source_url=%s AND o.original_name=%s
                  AND o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'""",
                (body['source_url'],body['original_name'])).fetchone()
        if not row or not same_price(row['price'],body.get('price')): return None
        return read_live(row)
    finally:
        network.release()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,status,data):
        payload=json.dumps(data,default=str).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
    def do_POST(self):
        if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+os.environ['RETAIL_WORKER_TOKEN']):
            return self.reply(401,{})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<=length<=8192: return self.reply(400,{})
            body=json.loads(self.rfile.read(length) or b'{}')
            if not isinstance(body,dict): return self.reply(400,{})
            if self.path=='/health':
                log.info('RETAIL_WORKER_HEALTH accepted authenticated private request')
                return self.reply(200,{'ok':True})
            if self.path=='/a1/refresh': return self.reply(200,{'job':start()})
            if self.path=='/a1/status':
                with lock:
                    data=dict(state) if state.get('job')==body.get('job') else None
                return self.reply(200,data) if data else self.reply(404,{})
            if self.path=='/a1/stock': return self.reply(200,{'record':stock(body)})
            if self.path=='/external/stock' and os.getenv('RETAIL_EXTERNAL_PILOT')=='1':
                from retail_external import check_live
                return self.reply(200,check_live(body))
            return self.reply(404,{})
        except Exception as exc:
            log.info('Request failed: %s',type(exc).__name__)
            return self.reply(503,{})

class Server(ThreadingHTTPServer):
    address_family=socket.AF_INET6
    daemon_threads=True

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    if not os.getenv('RETAIL_WORKER_TOKEN') or os.getenv('A1_POLICY_REQUIRED')!='1' or os.getenv('RETAIL_WORKER_URL'):
        raise RuntimeError('Invalid retail worker configuration')
    server=Server(('::',8080),Handler)
    threading.Thread(target=scheduler,daemon=True).start()
    log.info('Retail worker ready; private port 8080')
    if os.getenv('RETAIL_SOURCE_PROBE')=='1':
        from retail_source_probe import run
        threading.Thread(target=run, daemon=True).start()
    if os.getenv('RETAIL_EXTERNAL_PILOT')=='1':
        from retail_external import run_due
        def external_loop():
            while True:
                try: run_due()
                except Exception: log.exception('External retail scheduler error')
                time.sleep(300)
        threading.Thread(target=external_loop,daemon=True).start()
    server.serve_forever()
