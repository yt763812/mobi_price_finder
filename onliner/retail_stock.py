"""Conservative acquisition policy for the two retail networks.

Catalogue listings only prove advertised prices. A local stock check must
prove two distinct Minsk stores for the exact offer before it can be bought.
"""
from urllib.parse import urlsplit

NETWORKS = frozenset(('shop.a1.by', 'shop.mts.by'))
UNKNOWN = 'Наличие в Минске не подтверждено'
ONE = 'Только один магазин в Минске — риск витринного экземпляра'
ZERO = 'Нет наличия в магазинах Минска'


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


def check(offer):
    """Until actual store-level evidence is supported, fail closed."""
    return dict(ok=False, reason=UNKNOWN)


def require_snapshot(pricing):
    if is_retail(pricing.get('supplier_name')):
        raise ValueError(UNKNOWN + '. Нужна проверенная закупка и новая сверка.')
