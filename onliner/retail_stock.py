"""Retail fallback: exact product must be orderable online in Minsk."""
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from urllib.parse import urlsplit
import logging
import os
import time

NETWORKS = frozenset(('shop.a1.by', 'shop.mts.by'))
UNKNOWN = 'Возможность интернет-заказа в Минск не подтверждена'
OFFLINE = 'Товар отсутствует в интернет-магазине (только офлайн или нет в наличии)'
CONDITIONAL = 'Цена А1/МТС для всех покупателей не подтверждена'
FETCH_FAILED = 'Не удалось прочитать карточку интернет-магазина'
DEFERRED = 'Проверка интернет-магазина отложена: лимит времени или ошибки доступа'
POLICY = 'online_minsk_v1'
log = logging.getLogger(__name__)


def is_retail(name):
    return str(name or '').strip().casefold() in NETWORKS


def valid_url(network, url):
    try:
        p = urlsplit(url or '')
        return (network in NETWORKS and p.scheme == 'https' and p.hostname == network
                and not p.username and not p.password and p.port in (None, 443)
                and not p.query and not p.fragment
                and p.path not in ('', '/') and (network != 'shop.a1.by' or p.path.startswith('/catalog/p/')))
    except (ValueError, TypeError):
        return False


def same_price(first, second):
    try:
        a,b=Decimal(str(first)),Decimal(str(second))
        return a.is_finite() and a>0 and a==b
    except (TypeError, ValueError, InvalidOperation):
        return False


def evaluate(offer, record):
    """Only explicit online order and delivery/pickup in Minsk suffice.

    Offline stores, generic InStock metadata or delivery banners alone are
    not sufficient. Older two-store proofs must be recalculated.
    """
    net=str(offer.get('supplier_name') or '').strip().casefold()
    url=offer.get('source_url')
    if not valid_url(net,url) or not isinstance(record,dict) or record.get('network')!=net or record.get('url')!=url or record.get('complete') is not True:
        return dict(ok=False,reason=UNKNOWN)
    if record.get('online_available') is False:
        return dict(ok=False,reason=OFFLINE)
    if (record.get('online_available') is not True or record.get('city')!='Минск'
            or record.get('method') not in ('delivery','pickup')):
        return dict(ok=False,reason=UNKNOWN)
    if (str(offer.get('currency')).upper()!='BYN' or record.get('unrestricted_price') is not True
            or record.get('currency')!='BYN' or not same_price(offer.get('price'),record.get('price'))):
        return dict(ok=False,reason=CONDITIONAL)
    return dict(ok=True,policy=POLICY,network=net,url=url,city='Минск',
                online_available=True,method=record['method'],price=str(offer['price']),
                currency='BYN',checked_at=datetime.now(timezone.utc).isoformat())


def read_live(offer):
    net=str(offer.get('supplier_name') or '').strip().casefold()
    url=offer.get('source_url')
    if not valid_url(net,url):return None
    if net=='shop.a1.by':
        if os.getenv('RETAIL_WORKER_URL'):
            from retail_worker_client import read_stock
            return read_stock(offer)
        from a1_catalog_dryrun import fetch
        from retail_web import a1_detail
        return a1_detail(fetch(url,timeout=5,retries=1),offer)
    # Reuse the existing MTS public fetcher and exact single-payment parser.
    # Strict product-local labels must prove online ordering and Minsk.
    import subprocess
    import sys
    from pathlib import Path
    from retail_web import mts_detail
    script=Path(__file__).resolve().parent.parent/'retail_web.py'
    result=subprocess.run([sys.executable,str(script),'--mts-detail',url],
                          capture_output=True,timeout=12,check=True)
    return mts_detail(result.stdout.decode('utf-8'),offer)


def check(offer):
    try:
        return evaluate(offer,read_live(offer))
    except Exception as exc:
        log.info('RETAIL_ONLINE_CHECK error supplier=%s type=%s',offer.get('supplier_name'),type(exc).__name__)
        return dict(ok=False,reason=FETCH_FAILED)


class ScanGate:
    """One bounded lookup phase after ordinary suppliers have been matched."""
    def __init__(self, budget=90):
        self.deadline=time.monotonic()+budget
        self.errors={}
        self.last={}
        self.count=0
    def check(self,offer):
        net=str(offer.get('supplier_name') or '').strip().casefold()
        if time.monotonic()>=self.deadline or self.errors.get(net,0)>=2:
            return dict(ok=False,reason=DEFERRED)
        # Keep at least one second between requests to a network.
        if net in self.last:
            time.sleep(max(0,1-(time.monotonic()-self.last[net])))
        self.last[net]=time.monotonic()
        result=check(offer)
        self.count+=1
        self.errors[net]=self.errors.get(net,0)+1 if result.get('reason')==FETCH_FAILED else 0
        if self.count%10==0:log.info('RETAIL_ONLINE_SCAN checked=%s errors=%s',self.count,self.errors)
        return result


def require_snapshot(pricing):
    if not is_retail(pricing.get('supplier_name')):return
    proof=pricing.get('retail_stock')
    net=str(pricing['supplier_name']).strip().casefold()
    if (not isinstance(proof,dict) or proof.get('ok') is not True or proof.get('network')!=net
            or proof.get('policy')!=POLICY or proof.get('online_available') is not True
            or proof.get('city')!='Минск' or proof.get('method') not in ('delivery','pickup')
            or not valid_url(net,proof.get('url'))
            or proof.get('currency')!='BYN' or pricing.get('currency')!='BYN'
            or not same_price(pricing.get('raw'),proof.get('price')) or not proof.get('checked_at')):
        raise ValueError(UNKNOWN + '. Нужна проверенная закупка и новая сверка.')


def require_live(offer, pricing):
    if not is_retail(offer.get('supplier_name')) and not is_retail(pricing.get('supplier_name')):return
    if str(offer.get('supplier_name')).strip().casefold()!=str(pricing.get('supplier_name')).strip().casefold():
        raise ValueError(UNKNOWN + '. Поставщик изменился.')
    require_snapshot(pricing)
    if pricing['retail_stock']['url']!=offer.get('source_url'):
        raise ValueError(UNKNOWN + '. Ссылка на товар изменилась.')
    current=check(offer)
    if not current.get('ok'):
        raise ValueError(current.get('reason') or UNKNOWN)

