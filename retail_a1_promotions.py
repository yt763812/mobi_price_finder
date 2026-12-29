"""Bounded A1 promotion pilot: only independently advertised campaign pages.

Never traverse catalogue pagination or follow product links. Conditional offers
are excluded; remaining prices are only candidates, not verified stock.
"""
import logging
import re
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from a1_catalog_dryrun import BASE, _page_choices, parse_advertised_price
from onliner.retail_stock import valid_url

log = logging.getLogger(__name__)
INDEX = BASE + '/promotions'
MAX_CAMPAIGNS = 12
DATE = re.compile(r'\b\d{2}\.\d{2}\.\d{4}\b')
CONDITIONAL = re.compile(r'промокод|при покупке|при подключении|только для|для клиентов|для абонентов|с тарифом|по тарифу|trade.in|трейд.ин|в обмен', re.I)
BAD = re.compile(r'уценк|восстановлен|б/у|витринн|не в наличии|нет в наличии|только в магазине', re.I)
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


def parse_campaign(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    # Campaign terms can apply to all its products. Err on the conservative side.
    if not soup.select_one('h1') or CONDITIONAL.search(' '.join(soup.stripped_strings)):
        return {}, 'conditional_or_unknown'
    page, choices = _page_choices(html)
    rows = {}
    for url, card in choices.items():
        if not valid_url('shop.a1.by', url) or url in page.offline_urls or BAD.search(card) or CONDITIONAL.search(card):
            continue
        kind, match = None, None
        for regex, value in TYPES:
            match = re.search(regex, card, re.I)
            if match:
                kind = value
                break
        if not kind:
            continue
        name = card[match.start():].strip()
        amount, prices, flags = parse_advertised_price(card[:match.start()])
        if (len(prices) != 2 or not amount or not Decimal('0') < amount < prices[0] < Decimal('100000')
                or len(name) > 300 or BAD.search(name)):
            continue
        rows[url] = dict(url=url, original_name=name, price=amount, category=kind,
                         delivery_workdays=None)
    return rows, 'ok' if rows else 'no_supported_discount_cards'


def collect(policy):
    # Do not request even the index until it passes the existing robots policy.
    urls = campaign_urls(policy.read(INDEX))
    rows = {}
    conflicts = set()
    log.info('A1_PROMOTIONS_INDEX campaigns=%s', len(urls))
    for url in urls:
        try:
            policy.authorize(url)
        except PermissionError:
            log.info('A1_PROMOTIONS_SKIP path=%s reason=robots', urlsplit(url).path)
            continue
        found, status = parse_campaign(policy.read(url))
        log.info('A1_PROMOTIONS_CAMPAIGN path=%s status=%s candidates=%s', urlsplit(url).path, status, len(found))
        for link, row in found.items():
            if link in rows and (rows[link]['price'] != row['price'] or rows[link]['original_name'] != row['original_name']):
                conflicts.add(link)
            rows.setdefault(link, row)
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
