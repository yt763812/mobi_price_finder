"""Authenticated calls over Railway private networking; no public fallback."""
import os
import time
import requests

def call(path, body=None, timeout=20, *, external=False):
    base = os.environ['RETAIL_EXTERNAL_WORKER_URL' if external else 'RETAIL_WORKER_URL'].rstrip('/')
    if base != 'http://retail-worker.railway.internal:8080':
        raise ValueError('Unexpected retail worker endpoint')
    with requests.Session() as session:
        session.trust_env = False
        response = session.post(base+path, json=body or {}, headers={
            'Authorization': 'Bearer '+os.environ['RETAIL_WORKER_TOKEN']},
            timeout=timeout, allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError('Retail worker unavailable')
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
