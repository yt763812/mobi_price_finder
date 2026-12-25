"""Conservative acquisition policy for the two retail networks.

Catalogue listings only prove advertised prices. A local stock check must
prove two distinct Minsk stores for the exact offer before it can be bought.
"""
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from urllib.parse import urlsplit
import re

NETWORKS = frozenset(('shop.a1.by', 'shop.mts.by'))
UNKNOWN = 'Наличие в Минске не подтверждено'
ONE = 'Только один магазин в Минске — риск витринного экземпляра'
ZERO = 'Нет наличия в магазинах Минска'
CONDITIONAL = 'Цена А1/МТС для всех покупателей не подтверждена'


def is_retail(name):
    return str(name or '').strip().casefold() in NETWORKS


def valid_url(network, url):
    try:
        p = urlsplit(url or '')
        return (network in NETWORKS and p.scheme == 'https' and p.hostname == network
                and not p.username and not p.password and p.port in (None, 443)
                and p.path not in ('', '/') and (network != 'shop.a1.by' or p.path.startswith('/catalog/p/')))
    except (ValueError, TypeError):
        return False


def normalize(value):
    return ' '.join(re.sub(r'[^\w]+',' ',str(value or '').casefold().replace('ё','е')).split())


def same_price(first, second):
    try:
        a,b=Decimal(str(first)),Decimal(str(second))
        return a.is_finite() and a>0 and a==b
    except (TypeError, ValueError, InvalidOperation):
        return False


def evaluate(offer, record):
    """Validate a normalized, live response from a trusted network adapter.

    An adapter must identify the exact product, complete stock list and
    unrestricted full-payment price; do not infer availability from city
    names in the HTML, a delivery banner, or global InStock metadata.
    """
    net=str(offer.get('supplier_name') or '').strip().casefold()
    url=offer.get('source_url')
    if not valid_url(net,url) or not isinstance(record,dict) or record.get('network')!=net or record.get('url')!=url or record.get('complete') is not True:
        return dict(ok=False,reason=UNKNOWN)
    stores=record.get('stores')
    if not isinstance(stores,list) or not all(isinstance(s,dict) and normalize(s.get('city')) and normalize(s.get('address')) and type(s.get('available')) is bool for s in stores):
        return dict(ok=False,reason=UNKNOWN)
    addresses={}
    listed=set()
    for s in stores:
        city=normalize(s['city'])
        if city not in ('минск','г минск','город минск','minsk'):continue
        key=normalize(s['address'])
        if s['available']:listed.add(key)
        # Duplicate/contradictory entries never establish extra stock.
        good=(s['available'] and s.get('display') is not True and s.get('last') is not True
              and (s.get('quantity') is None or type(s['quantity']) is int and s['quantity']>=2))
        if key in addresses:addresses[key]=(addresses[key][0] and good,addresses[key][1])
        else:addresses[key]=(good,s['address'])
    available=sorted({address for good,address in addresses.values() if good})
    if len(available)<2:
        return dict(ok=False,reason=ONE if listed else ZERO,stores=available)
    if (str(offer.get('currency')).upper()!='BYN' or record.get('unrestricted_price') is not True
            or record.get('currency')!='BYN' or not same_price(offer.get('price'),record.get('price'))):
        return dict(ok=False,reason=CONDITIONAL,stores=available)
    return dict(ok=True,network=net,url=url,stores=available,price=str(offer['price']),
                currency='BYN',checked_at=datetime.now(timezone.utc).isoformat())


def read_live(offer):
    """Reserved for verified store-specific adapters.

    The current public detail requests did not return verifiable inventory.
    Until a source is validated, the catalogue offers must stay excluded.
    """
    return None


def check(offer):
    try:
        return evaluate(offer,read_live(offer))
    except Exception:
        return dict(ok=False,reason=UNKNOWN)


def require_snapshot(pricing):
    if not is_retail(pricing.get('supplier_name')):return
    proof=pricing.get('retail_stock')
    net=str(pricing['supplier_name']).strip().casefold()
    if (not isinstance(proof,dict) or proof.get('ok') is not True or proof.get('network')!=net
            or not valid_url(net,proof.get('url')) or not isinstance(proof.get('stores'),list)
            or len({normalize(a) for a in proof['stores'] if isinstance(a,str) and normalize(a)})<2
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
