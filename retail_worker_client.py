"""Authenticated calls over Railway private networking; no public fallback."""
import logging
import os
import time
import requests

log=logging.getLogger(__name__)
# Railway allows the private DNS endpoint to differ from the service name.
ALLOWED_BASES=frozenset({'http://retail-worker.railway.internal:8080',
                         'http://retail-network-diagnostic.railway.internal:8080'})

def call(path, body=None, timeout=20, *, external=False):
    base = os.environ['RETAIL_EXTERNAL_WORKER_URL' if external else 'RETAIL_WORKER_URL'].rstrip('/')
    if base not in ALLOWED_BASES:
        raise ValueError('Unexpected retail worker endpoint')
    with requests.Session() as session:
        session.trust_env = False
        response = session.post(base+path, json=body or {}, headers={
            'Authorization': 'Bearer '+os.environ['RETAIL_WORKER_TOKEN']},
            timeout=timeout, allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError('Retail worker unavailable: HTTP '+str(response.status_code))
        return response.json()

def refresh():
    job = call('/a1/refresh')['job']
    end = time.monotonic()+1800
    while time.monotonic()<end:
        result = call('/a1/status', {'job':job})
        if result.get('code') is not None:
            return result['code'],result['detail']
        time.sleep(5)
    return 4,'A1 ещё собирается; проверь свежесть прайса позже.'

def read_stock(offer):
    return call('/a1/stock', {k:str(offer.get(k) or '') for k in
        ('source_url','original_name','price','currency','supplier_name')})['record']

def check_external(offer):
    try:
        return call('/external/stock',{k:str(offer.get(k) or '') for k in
            ('source_url','original_name','price','currency','supplier_name')},external=True)
    except Exception:
        return {'ok':False,'reason':'Европейский сервис проверки недоступен'}

def probe_health():
    """Confirm real private connectivity and auth; never touch store pages."""
    for external,key in ((False,"RETAIL_WORKER_URL"),(True,"RETAIL_EXTERNAL_WORKER_URL")):
        if not os.getenv(key):continue
        for attempt in range(2):
            try:
                result=call('/health',timeout=8,external=external)
                if result.get("ok") is not True:raise ValueError("Invalid worker health response")
                log.info("RETAIL_WORKER_HEALTH %s ok endpoint=%s",key,os.environ[key].rstrip("/"))
                break
            except Exception as exc:
                log.warning("RETAIL_WORKER_HEALTH %s failed attempt=%s type=%s",key,attempt+1,type(exc).__name__)
                if attempt==0:time.sleep(15)
