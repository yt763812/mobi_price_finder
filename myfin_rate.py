"""Read public BSB cash USD sell quotes. Reject ambiguous and stale data."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import logging
import re
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)
MINSK = ZoneInfo('Europe/Minsk')
MYFIN_URL = 'https://myfin.by/currency/minsk'
THEMONEY_URL = 'https://themoney.by/banks/bsb-bank/'
MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()


@dataclass(frozen=True)
class SourceQuote:
    rate: Decimal
    source: str
    observed_at: datetime | None = None


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'noscript'):
            self.skip += 1
        elif not self.skip and tag in ('th', 'td', 'div', 'span', 'a', 'p', 'br', 'tr'):
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript'):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _text(html):
    parser = _VisibleText()
    parser.feed(html)
    return ' '.join(''.join(parser.parts).split())


def _elements(html, tag):
    return re.findall(r'<' + tag + r'\b[^>]*>(.*?)</' + tag + r'\s*>', html, re.I | re.S)


def _cells(row):
    return re.findall(r'<(?:td|th)\b[^>]*>(.*?)</(?:td|th)\s*>', row, re.I | re.S)


def validate_rate(value):
    try:
        rate = Decimal(str(value).replace(',', '.'))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError('Некорректный курс USD/BYN') from exc
    if not rate.is_finite() or not Decimal('1') < rate < Decimal('20'):
        raise ValueError('Курс USD/BYN вне допустимого диапазона (1–20)')
    if rate != rate.quantize(Decimal('0.000001')):
        raise ValueError('Курс должен содержать не более 6 знаков после запятой')
    return rate


def _pair(buy, sell):
    # Only complete numeric cells, with an optional Myfin best-rate asterisk.
    if not all(re.fullmatch(r'\d+[.,]\d{2,6}\*?', _text(x)) for x in (buy, sell)):
        raise ValueError('Курс отсутствует или формат изменился')
    b, s = (validate_rate(_text(x).rstrip('*')) for x in (buy, sell))
    if not b <= s or s - b >= Decimal('1'):
        raise ValueError('Не подтверждено направление покупки/продажи USD')
    return s


def _unique(quotes):
    if not quotes or len(set(quotes)) != 1:
        raise ValueError('Не найден единственный однозначный курс продажи USD БСБ Банка')
    return quotes[0]


def parse_bsb_usd_sale(html: str, *, day=None) -> Decimal:
    """Myfin Minsk summary row: bank, USD buy/sell, EUR buy/sell, RUB buy/sell."""
    if day is not None:
        date_text = f'{day.day} {MONTHS[day.month - 1]} {day.year}'
        if not any(re.search(r'Курсы валют банков Минска на ' + re.escape(date_text) + r'\b',
                             _text(h), re.I) for h in _elements(html, 'h1')):
            raise ValueError('Myfin не подтвердил курсы Минска на сегодняшнюю дату')
    quotes = []
    for row in _elements(html, 'tr'):
        cells = _cells(row)
        if len(cells) < 3 or not re.match(r'^БСБ\s*Банк(?:\s*\*|$)', _text(cells[0]), re.I):
            continue
        # First two currency cells are USD in the verified Minsk summary.
        try:
            quotes.append(_pair(cells[1], cells[2]))
        except ValueError:
            continue
    return _unique(quotes)


def parse_themoney_bsb_usd_sale(html, *, now=None):
    """TheMoney BSB cash row with explicit USD, buy/sell and timezone-aware timestamp."""
    now = now or datetime.now(timezone.utc)
    if not any(re.fullmatch(r'БСБ\s*Банк', _text(h), re.I) for h in _elements(html, 'h1')):
        raise ValueError('TheMoney: не подтверждён банк')
    quotes = []
    # Require the verified cash table, not a card rate/market quote or history.
    for match in re.finditer(r'<table\b[^>]*>(.*?)</table\s*>', html, re.I | re.S):
        table = match.group(1)
        opening = match.group(0).split('>', 1)[0]
        if not re.search(r'\bdata-bank-today=[\"\']cash[\"\']', opening, re.I):
            continue
        captions = [_text(c) for c in _elements(table, 'caption')]
        header_cells = [c for row in _elements(table, 'thead') for c in _cells(row)]
        headers = [_text(c).casefold().replace('ё', 'е') for c in header_cells]
        legacy = (
            any(re.fullmatch(r'БСБ\s*Банк\s*·\s*В кассе', c, re.I) for c in captions)
            and headers == ['валюта', 'банк покупает, byn', 'банк продает, byn', 'обновлено']
        )
        # The revised bank page exposes a cash/BYN table with direction
        # labels in spans, currency identity in data-bk-row, and an ISO
        # timestamp in the last cell. Do not rely on the relative "updated"
        # label or history graphs, which can display carried-over values.
        current = (
            any(re.fullmatch(r'В кассе\s*·\s*BYN', c, re.I) for c in captions)
            and len(header_cells) == 4 and headers[0] == 'валюта'
            and [_text(c).casefold().replace('ё', 'е') for c in _elements(header_cells[1], 'span')] == ['банк покупает']
            and [_text(c).casefold().replace('ё', 'е') for c in _elements(header_cells[2], 'span')] == ['банк продает']
            and [_text(c).casefold() for c in _elements(header_cells[1], 'small')] == ['покупка']
            and [_text(c).casefold() for c in _elements(header_cells[2], 'small')] == ['продажа']
        )
        if not (legacy or current):
            continue
        for match_row in re.finditer(r'<tr\b[^>]*>(.*?)</tr\s*>', table, re.I | re.S):
            row = match_row.group(1)
            cells = _cells(row)
            if legacy:
                if len(cells) != 4 or not re.fullmatch(r'USD\s+Доллар США', _text(cells[0]), re.I):
                    continue
            else:
                opening_row = match_row.group(0).split('>', 1)[0]
                if not re.search(r'\bdata-bk-row=["\']USD["\']', opening_row, re.I):
                    continue
                if len(cells) != 4 or not re.fullmatch(r'\$?\s*USD\s+Доллар США', _text(cells[0]), re.I):
                    raise ValueError('TheMoney: неоднозначная строка USD')
            stamp = re.search(r'<time\b[^>]*\bdatetime=[\"\']([^\"\']+)[\"\']', cells[3], re.I)
            if not stamp:
                raise ValueError('TheMoney: отсутствует время обновления курса')
            observed = datetime.fromisoformat(stamp.group(1).replace('Z', '+00:00'))
            if observed.tzinfo is None or observed.astimezone(MINSK).date() != now.astimezone(MINSK).date() or observed > now + timedelta(minutes=5):
                raise ValueError('TheMoney: курс не подтверждён на сегодня по Минску')
            quotes.append((_pair(cells[1], cells[2]), observed))
    rate, observed = _unique(quotes)
    return SourceQuote(rate, 'TheMoney: БСБ Банк, продажа USD (касса)', observed)


def _fetch(url):
    request = Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (compatible; PriceFinder/1.0)',
        'Accept': 'text/html', 'Accept-Language': 'ru-RU,ru;q=0.9',
    })
    with urlopen(request, timeout=12) as response:
        if response.status != 200:
            raise ValueError(f'HTTP {response.status}')
        return response.read(3_000_000).decode('utf-8', errors='replace')


def fetch_bsb_usd_sale() -> Decimal:
    """Myfin-only compatibility entry point, with current Minsk date validation."""
    html = _fetch(MYFIN_URL)
    return parse_bsb_usd_sale(html, day=datetime.now(MINSK).date())


def fetch_themoney_bsb_usd_sale():
    return parse_themoney_bsb_usd_sale(_fetch(THEMONEY_URL))


def fetch_supported_rate():
    """Try independently verified sources, never an old quote or another bank."""
    for name, fetch in (
        ('Myfin', lambda: SourceQuote(fetch_bsb_usd_sale(), 'Myfin: БСБ Банк, курс продажи USD')),
        ('TheMoney', fetch_themoney_bsb_usd_sale),
    ):
        try:
            quote = fetch()
            validate_rate(quote.rate)
            log.info('BSB_RATE source=%s rate=%s observed_at=%s', name, quote.rate, quote.observed_at)
            return quote
        except Exception as exc:
            log.warning('BSB_RATE source=%s unavailable: %s (%s)', name, type(exc).__name__, str(exc)[:180])
    raise ValueError('Не удалось получить актуальный курс продажи USD БСБ Банка ни из одного источника')

