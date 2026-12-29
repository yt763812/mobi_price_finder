"""Read-only Telegram Mini App, sharing the bot process and PostgreSQL."""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit
from collections import OrderedDict
from datetime import datetime
from price_anomaly import mark_history
from price_history import product_identity, fetch_price_history, ensure_history_baseline, PERIOD_DAYS

log = logging.getLogger(__name__)
sessions = OrderedDict()
lock = threading.Lock()
TTL = 3600
MAX_SESSIONS = 128

def public_url():
    value = os.getenv('PRICE_HISTORY_WEBAPP_URL', '').strip()
    if not value:
        domain = os.getenv('RAILWAY_PUBLIC_DOMAIN', '').strip()
        value = 'https://' + domain if domain else ''
    return value.rstrip('/') if value.startswith('https://') else ''

def authenticate(raw, token, now=None, *, allowed_ids=None):
    if not raw or len(raw) > 16000:
        raise ValueError('Missing Telegram authorization')
    pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('Duplicate authorization fields')
    supplied = data.pop('hash', '')
    check = '\n'.join(k+'='+v for k,v in sorted(data.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied, expected):
        raise ValueError('Invalid signature')
    age = (time.time() if now is None else now) - int(data['auth_date'])
    if age < -60 or age > 3600:
        raise ValueError('Expired authorization')
    uid = str(json.loads(data['user'])['id'])
    allowed = set(re.findall(r'\d+', os.getenv('MANAGER_TELEGRAM_IDS','')))
    allowed.add(os.getenv('OWNER_TELEGRAM_ID','').strip())
    if allowed_ids is not None:allowed={str(x) for x in allowed_ids}
    if uid not in allowed:
        raise ValueError('Access denied')
    return uid

def register_search(offers, user_id):
    """Keep only displayed page offers, not entire large search results."""
    if not public_url() or not user_id:
        return None
    groups = {}
    for offer in offers:
        ident = product_identity(offer)
        if ident:
            group = groups.setdefault(ident['key'], {'key':ident['key'], 'name':ident['name'], 'offers':[]})
            group['offers'].append(offer)
    if not groups:
        return None
    key = secrets.token_urlsafe(24)
    with lock:
        now = time.time()
        for old in list(sessions):
            if sessions[old][0] < now:
                sessions.pop(old)
        sessions[key] = (now+TTL, str(user_id), groups)
        while len(sessions)>MAX_SESSIONS:
            sessions.popitem(last=False)
    return public_url()+'/history?session='+key

def get_session(key, uid):
    with lock:
        entry = sessions.get(key)
        if not entry or entry[0] < time.time() or entry[1] != uid:
            raise ValueError('Search expired; repeat search in bot')
        return entry[2]

def number(v):
    return float(v) if v is not None else None

def serialize_event(e):
    rate = e.get('rate')
    currency = e.get('currency')
    def convert(v, target):
        if v is None: return None
        if currency == target: return number(v)
        if not rate: return None
        if currency == 'USD' and target == 'BYN': return number(v*rate)
        if currency == 'BYN' and target == 'USD': return number(v/rate)
        return None
    return {'date':e['local_day'].isoformat(), 'supplier':e['supplier_name'],
            'supplier_id':str(e['supplier_id']), 'status':e['status'], 'stale':e.get('stale',False),
            'tax':e.get('tax_status'), 'currency':currency,
            'suspect_discount':e.get('suspect_discount'), 'rate':number(rate), 'original':number(e.get('closing_price')),
            'BYN':{k:convert(e.get(f), 'BYN') for k,f in [('min','min_price'),('max','max_price'),('close','closing_price')]},
            'USD':{k:convert(e.get(f), 'USD') for k,f in [('min','min_price'),('max','max_price'),('close','closing_price')]}}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass
    def send_body(self, status, body, kind='application/json; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        if urlsplit(self.path).path in ('/learning','/publication','/retail-opportunities'):
            self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self' https://telegram.org; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'")
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def reply(self,status,data):
        self.send_body(status,json.dumps(data,ensure_ascii=False).encode())
    def do_GET(self):
        path=urlsplit(self.path).path
        if path in ('/','/health'):
            self.reply(200,{'ok':True})
        elif path == '/history':
            self.send_body(200,Path(__file__).with_name('price_history_webapp.html').read_bytes(),'text/html; charset=utf-8')
        elif path in ('/learning','/learning.js'):
            name,kind=('learning_webapp.html','text/html; charset=utf-8') if path=='/learning' else ('learning_webapp.js','application/javascript; charset=utf-8')
            self.send_body(200,Path(__file__).with_name(name).read_bytes(),kind)
        elif path in ('/retail-opportunities','/retail-opportunities.js'):
            from onliner.retail_opportunities_webapp import enabled
            if not enabled():
                return self.reply(404,{'error':'Not found'})
            name,kind=('retail_opportunities_webapp.html','text/html; charset=utf-8') if path=='/retail-opportunities' else ('retail_opportunities_webapp.js','application/javascript; charset=utf-8')
            self.send_body(200,Path(__file__).with_name(name).read_bytes(),kind)
        elif path in ('/publication','/publication.js'):
            name,kind=('publication_webapp.html','text/html; charset=utf-8') if path=='/publication' else ('publication_webapp.js','application/javascript; charset=utf-8')
            self.send_body(200,Path(__file__).with_name(name).read_bytes(),kind)
        else:
            self.reply(404,{'error':'Not found'})
    def do_POST(self):
        try:
            learning=self.path in ('/api/learning/colors','/api/learning/color_decide','/api/learning/queue','/api/learning/history','/api/learning/rules','/api/learning/decide','/api/learning/rule','/api/learning/revoke','/api/learning/analytics','/api/learning/approve_proposal','/api/learning/dismiss_proposal','/api/learning/bulk','/api/learning/bulk_approve')
            publication=self.path in ('/api/publication/list','/api/publication/approve','/api/publication/competitor','/api/publication/preview','/api/publication/confirm','/api/publication/journal','/api/publication/cancel','/api/publication/lock','/api/publication/price','/api/publication/progress','/api/publication/profile','/api/publication/run','/api/publication/shop','/api/publication/withdraw','/api/publication/locked','/api/publication/unlock','/api/publication/diagnostic')
            retail=self.path in ('/api/retail-opportunities/status','/api/retail-opportunities/run','/api/retail-opportunities/daily')
            if not learning and not publication and not retail and self.path not in ('/api/session','/api/history'):
                return self.reply(404,{'error':'Not found'})
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768:
                return self.reply(400,{'error':'Invalid request'})
            self.connection.settimeout(15)
            data=json.loads(self.rfile.read(n))
            if not isinstance(data,dict):return self.reply(400,{'error':'Invalid request'})
            if retail:
                from onliner import store
                from onliner.retail_opportunities_webapp import dispatch,enabled
                if not enabled():return self.reply(404,{'error':'Not found'})
                uid=authenticate(data.get('initData',''),os.environ['TELEGRAM_BOT_TOKEN'],allowed_ids=store.approval_ids() & store.launch_ids())
                try:return self.reply(200,dispatch(self.path,data,uid))
                except PermissionError as exc:return self.reply(403,{'error':str(exc)})
                except ValueError as exc:return self.reply(409,{'error':str(exc)[:300]})
            if publication:
                from onliner import store
                from onliner.publication_webapp import dispatch
                uid=authenticate(data.get('initData',''),os.environ['TELEGRAM_BOT_TOKEN'],allowed_ids=store.approval_ids() & store.launch_ids())
                try:return self.reply(200,dispatch(self.path,data,uid))
                except PermissionError as exc:return self.reply(403,{'error':str(exc)})
                except ValueError as exc:return self.reply(409,{'error':str(exc)[:300]})
            uid=authenticate(data.get('initData',''),os.environ['TELEGRAM_BOT_TOKEN'])
            if learning:
                from learning_webapp import dispatch
                try:
                    return self.reply(200,dispatch(self.path,data,uid,uid==os.getenv('OWNER_TELEGRAM_ID','').strip()))
                except PermissionError as exc:
                    return self.reply(403,{'error':str(exc)})
                except ValueError as exc:
                    return self.reply(409,{'error':str(exc)[:300]})
            groups=get_session(data.get('session',''),uid)
            if self.path=='/api/session':
                return self.reply(200,{'products':[{'key':g['key'],'name':g['name']} for g in groups.values()]})
            key=data.get('product')
            period=data.get('period','30d')
            if key not in groups or period not in PERIOD_DAYS:
                return self.reply(400,{'error':'Invalid selection'})
            # Baseline uses current database rows only, not cached search prices.
            # Do not seed stale search results into current history.
            group=groups[key]
            from database import _connect
            ids=[o['id'] for o in group['offers'] if o.get('id') is not None]
            with _connect() as conn:
                rows=conn.execute('SELECT o.*, s.name AS supplier_name FROM offers o JOIN suppliers s ON s.id=o.supplier_id WHERE o.id=ANY(%s)',(ids,)).fetchall()
            ensure_history_baseline([o for o in rows if (product_identity(o) or {}).get('key')==key])
            events=mark_history(fetch_price_history(key,period=period))
            self.reply(200,{'events':[serialize_event(e) for e in events]})
        except (ValueError, KeyError, TypeError):
            self.reply(403,{'error':'Доступ закрыт или поиск устарел. Повтори поиск в боте.'})
        except Exception as exc:
            log.warning('Mini App request failed: %s',type(exc).__name__)
            self.reply(500,{'error':'Не удалось выполнить запрос. Попробуй снова.'})

def start_server():
    if not public_url():
        log.info('Price history Mini App disabled: no public HTTPS domain')
        return
    port=int(os.getenv('PORT','8080'))
    server=ThreadingHTTPServer(('0.0.0.0',port),Handler)
    server.daemon_threads=True
    threading.Thread(target=server.serve_forever,name='price-history-webapp',daemon=True).start()
    log.info('Price history Mini App listening on port %s',port)
    from onliner.retail_daily_report import start as start_retail_daily
    start_retail_daily()
    from retail_worker_client import probe_health
    threading.Thread(target=probe_health,name='retail-worker-health',daemon=True).start()
    return server



