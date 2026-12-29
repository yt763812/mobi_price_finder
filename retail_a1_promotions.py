"""Bounded A1 promotion pilot: only independently advertised campaign pages.

Never traverse catalogue pagination or follow product links. Conditional offers
are excluded; remaining prices are only candidates, not verified stock.
"""
import logging
from collections import Counter
import re
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from a1_catalog_dryrun import BASE, parse_advertised_price
from onliner.retail_stock import valid_url

log = logging.getLogger(__name__)
INDEX = BASE + '/promotions'
MAX_CAMPAIGNS = 12
DATE = re.compile(r'\b\d{2}\.\d{2}\.\d{4}\b')
CONDITIONAL = re.compile(r'промокод|при покупке|при подключении|только для|для клиентов|для абонентов|с тарифом|по тарифу|trade.in|трейд.ин|в обмен', re.I)
BAD = re.compile(r'уценк|восстановлен|б/у|витринн|не в наличии|нет в наличии|только в магазине|только в магазинах|недоступен для заказа|нет в продаже|отсутствует в наличии', re.I)
TYPES = [(r'Смартфон\s+', 'smartphones'), (r'Планшет\s+', 'tablets'),
         (r'Ноутбук\s+', 'laptops'), (r'(?:Умные часы|Смарт[- ]часы|Фитнес[- ]браслет)\s+', 'watches'),
         (r'(?:Беспроводные наушники|Проводные наушники|Наушники|Гарнитура)\s+', 'headphones')]


def campaign_urls(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    if not any(h.get_text(' ', strip=True).casefold() == 'акции' for h in soup.select('h1')):
        raise ValueError('A1 promotion index heading missing')
    found = []
    for a in soup.select('a[href]'):
        url = urljoin(INDEX, a['href'])
        p = urlsplit(url)
        if (p.scheme != 'https' or p.netloc != 'shop.a1.by' or p.query or p.fragment
                or not re.fullmatch(r'/promotions/[a-zA-Z0-9_-]+/?', p.path)):
            continue
        label = ' '.join(a.stripped_strings)
        if DATE.search(label) and 'архив' not in label.casefold() and url not in found:
            found.append(url)
    if not found:
        raise ValueError('A1 dated campaign links missing')
    return found[:MAX_CAMPAIGNS]


def _field(card, key):
    nodes = card.select(f'[data-qa="{key}"]')
    return nodes[0].get_text(' ', strip=True) if len(nodes) == 1 else None


def _full_price(text):
    if not text:
        return None
    # Do not accept a monthly instalment or more than one price in either field.
    amount, prices, _ = parse_advertised_price(text)
    if len(prices) != 1 or not amount or not Decimal('0') < amount < Decimal('100000'):
        return None
    if not re.fullmatch(r'[\d\s\u00a0\u202f]+[,.]\d{2}\s*(?:руб\.?|BYN)', text, re.I):
        return None
    return amount


def parse_campaign(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    main = soup.select_one('main')
    if not main or not main.select_one('h1'):
        log.info('A1_PROMOTIONS_PARSE reason=article_missing')
        return {}, 'article_missing'
    # The global footer contains a permanent Trade-in link. Ignore page chrome,
    # but preserve the article's actual conditions and keep mixed campaigns
    # conservative until separate unconditional terms can be established.
    article = BeautifulSoup(str(main), 'html.parser')
    for node in article.select('[data-qa="product-card"], header, footer, nav, script, style'):
        node.decompose()
    terms = ' '.join(article.stripped_strings)
    condition = CONDITIONAL.search(terms)
    cards = main.select('[data-qa="product-card"]')
    if condition:
        log.info('A1_PROMOTIONS_PARSE cards=%s reason=campaign_condition marker=%s', len(cards), condition.group(0))
        return {}, 'campaign_condition'
    if not cards:
        log.info('A1_PROMOTIONS_PARSE reason=product_cards_missing links=%s', len(main.select('a[href*="/catalog/p/"]')))
        return {}, 'product_cards_missing'
    rows = {}
    conflicts = set()
    rejected = Counter()
    for card in cards:
        # Only the actual product tile, not a marketing text link or prices
        # from a neighbouring tile. Never follow these links in the collector.
        urls = {urljoin(BASE, a.get('href', '')) for a in card.select('a[href]')}
        urls = {u for u in urls if valid_url('shop.a1.by', u) and urlsplit(u).netloc == 'shop.a1.by'}
        if len(urls) != 1:
            rejected['ambiguous_url'] += 1
            continue
        url = next(iter(urls))
        text = ' '.join(card.stripped_strings)
        labels = ' '.join(str(n.get(k, '')) for n in card.select('[alt], [title], [aria-label]') for k in ('alt', 'title', 'aria-label'))
        if BAD.search(text+' '+labels) or CONDITIONAL.search(text+' '+labels):
            rejected['card_condition_or_unavailable'] += 1
            continue
        name = _field(card, 'product-title')
        if not name or len(name) > 300:
            rejected['missing_title'] += 1
            continue
        kind = next((value for regex, value in TYPES if re.match(regex, name, re.I)), None)
        if not kind:
            rejected['unsupported_category'] += 1
            continue
        old = _full_price(_field(card, 'price-old'))
        amount = _full_price(_field(card, 'price-current'))
        if not old or not amount or amount >= old:
            rejected['no_explicit_discount'] += 1
            continue
        row = dict(url=url, original_name=name, price=amount, old_price=old,
                   discount_pct=((old-amount)*100/old).quantize(Decimal('0.1')),
                   category=kind, delivery_workdays=None)
        if url in rows and (rows[url]['price'] != amount or rows[url]['original_name'] != name):
            conflicts.add(url)
        rows.setdefault(url, row)
    rows = {url: row for url, row in rows.items() if url not in conflicts}
    log.info('A1_PROMOTIONS_PARSE cards=%s candidates=%s conflicts=%s rejected=%s', len(cards), len(rows), len(conflicts), dict(rejected))
    for row in sorted(rows.values(), key=lambda row: row['discount_pct'], reverse=True)[:5]:
        log.info('A1_PROMOTIONS_DISCOUNT name=%s old=%s current=%s pct=%s', row['original_name'], row['old_price'], row['price'], row['discount_pct'])
    return rows, 'ok' if rows else 'no_supported_discount_cards'


def collect(policy):
    # Do not request even the index until it passes the existing robots policy.
    urls = campaign_urls(policy.read(INDEX))
    rows = {}
    conflicts = set()
    from retail_a1_promo_documents import Probe
    docs = Probe()
    log.info('A1_PROMOTIONS_INDEX campaigns=%s', len(urls))
    for url in urls:
        try:
            policy.authorize(url)
        except PermissionError:
            log.info('A1_PROMOTIONS_SKIP path=%s reason=robots', urlsplit(url).path)
            continue
        html = policy.read(url)
        found, status = parse_campaign(html)
        try:
            docs.inspect(html, url)
        except Exception as exc:
            log.warning('A1_PROMO_PDF_PROBE_FAILED type=%s', type(exc).__name__)
        log.info('A1_PROMOTIONS_CAMPAIGN path=%s status=%s candidates=%s', urlsplit(url).path, status, len(found))
        for link, row in found.items():
            if link in rows and (rows[link]['price'] != row['price'] or rows[link]['original_name'] != row['original_name']):
                conflicts.add(link)
            rows.setdefault(link, row)
    docs.summary()
    return {link: row for link, row in rows.items() if link not in conflicts}


def merge_into_baseline(baseline, policy):
    """Never modify an existing row or publish conflicting prices from campaigns."""
    try:
        promos = collect(policy)
    except Exception as exc:
        # A failed optional source must not invalidate an otherwise good baseline.
        log.warning('A1_PROMOTIONS_STOP type=%s reason=%s', type(exc).__name__, str(exc)[:160])
        return baseline
    added = {url: row for url, row in promos.items() if url not in baseline}
    log.info('A1_PROMOTIONS_RESULT candidates=%s added=%s baseline=%s', len(promos), len(added), len(baseline))
    return {**baseline, **added}
