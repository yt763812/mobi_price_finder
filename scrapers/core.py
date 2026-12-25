"""Conservative JSON-LD product collection from public catalogue pages.

No authentication, browser automation, protection bypass, or speculative APIs.
Incomplete crawls are never treated as complete snapshots.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser
import json
import time
import threading
import urllib.request
from urllib.error import HTTPError, URLError

USER_AGENT = 'MobiPriceFinder/0.1 (public catalog; contact: configure-before-use)'
CATEGORIES = ('smartphones', 'tablets', 'watches', 'headphones')

@dataclass(frozen=True)
class Product:
    shop: str
    category: str
    sku: str
    name: str
    url: str
    price: Decimal
    currency: str
    availability: str | None = None

class DocumentParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.links = []
        self._script = False
        self._buffer = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('type', '').lower() == 'application/ld+json':
            self._script = True
            self._buffer = []
        if tag == 'a' and attrs.get('href'):
            self.links.append((attrs['href'], attrs.get('rel', '')))
        if tag == 'link' and attrs.get('rel') == 'next' and attrs.get('href'):
            self.links.append((attrs['href'], 'next'))
    def handle_data(self, data):
        if self._script:
            self._buffer.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self._script:
            self.scripts.append(''.join(self._buffer))
            self._script = False

def _nodes(obj):
    if isinstance(obj, list):
        for part in obj:
            yield from _nodes(part)
    elif isinstance(obj, dict):
        yield obj
        for prop in ('@graph', 'itemListElement', 'item', 'mainEntity'):
            if prop in obj:
                yield from _nodes(obj[prop])

def parse_products(html: str, page_url: str, shop: str, category: str) -> list[Product]:
    p = DocumentParser()
    p.feed(html)
    out = {}
    for script in p.scripts:
        try:
            document = json.loads(script)
        except json.JSONDecodeError:
            continue
        for node in _nodes(document):
            kinds = node.get('@type', [])
            kinds = [kinds] if isinstance(kinds, str) else kinds
            if not any(str(t).lower().endswith('product') for t in kinds):
                continue
            offers = node.get('offers', {})
            offers = offers if isinstance(offers, list) else [offers]
            for offer in offers:
                if not isinstance(offer, dict):
                    continue
                raw_price = offer.get('price')
                spec = offer.get('priceSpecification')
                if raw_price is None and isinstance(spec, dict):
                    raw_price = spec.get('price')
                try:
                    price = Decimal(str(raw_price).replace(' ', '').replace(',', '.'))
                except (InvalidOperation, TypeError, ValueError):
                    continue
                if not price.is_finite() or price <= 0:
                    continue
                currency = str(offer.get('priceCurrency') or (spec.get('priceCurrency') if isinstance(spec, dict) else '') or '').upper()
                if currency != 'BYN':
                    continue
                name = node.get('name')
                raw_url = node.get('url') or offer.get('url')
                if not isinstance(name, str) or not name.strip() or not isinstance(raw_url, str):
                    continue
                url = urljoin(page_url, raw_url)
                if urlparse(url).netloc != urlparse(page_url).netloc:
                    continue
                sku = str(node.get('sku') or node.get('productID') or url).strip()
                availability = offer.get('availability')
                if isinstance(availability, str):
                    availability = availability.rsplit('/', 1)[-1]
                else:
                    availability = None
                product = Product(shop, category, sku, name.strip(), url, price, currency, availability)
                out[(shop, sku, url)] = product
    return list(out.values())

class RobotsUnavailable(RuntimeError):
    """Transport failure loading the public crawl policy. Never bypass it."""


class RobotsRestricted(PermissionError):
    """The site prohibits crawling or its policy could not be interpreted."""


def load_robots(domain, user_agent, timeout=12, attempts=2):
    """Bound the robots request and retry only transient network failures.

    Respect explicit restrictions and absence semantics (404/410), reject
    unexpected redirects/content and never infer permission from a timeout.
    """
    import socket
    url=f'https://{domain}/robots.txt'
    parser=RobotFileParser(url)
    for attempt in range(attempts):
        try:
            request=urllib.request.Request(url,headers={'User-Agent':user_agent,'Accept':'text/plain'})
            with urllib.request.urlopen(request,timeout=timeout) as response:
                target=urlparse(response.geturl())
                if (target.scheme!='https' or target.netloc!=domain or target.path!='/robots.txt'
                        or target.query or target.fragment):
                    raise RobotsRestricted(f'robots.txt unexpected redirect: {domain}')
                content_type=str(response.headers.get('Content-Type','')).lower()
                if 'text/html' in content_type:
                    raise RobotsRestricted(f'robots.txt returned HTML rather than crawl policy: {domain}')
                body=response.read(500_001)
                if len(body)>500_000:
                    raise RobotsRestricted(f'robots.txt too large: {domain}')
                raw=body.decode('utf-8-sig',errors='strict')
                if raw.lstrip().startswith('<'):
                    raise RobotsRestricted(f'robots.txt returned markup rather than crawl policy: {domain}')
                parser.parse(raw.splitlines())
                # A blank or comment-only file explicitly contains no rules.
                if parser.default_entry is None and not parser.entries and not parser.allow_all:
                    if not any(line.split('#',1)[0].strip() for line in raw.splitlines()):
                        parser.allow_all=True
                    else:
                        raise RobotsRestricted(f'robots.txt policy not interpretable: {domain}')
                if parser.disallow_all:
                    raise RobotsRestricted(f'robots.txt disallows crawling: {domain}')
                return parser
        except HTTPError as exc:
            if exc.code in (404,410):
                parser.allow_all=True
                return parser
            if exc.code in (401,403):
                raise RobotsRestricted(f'robots.txt HTTP {exc.code}: {domain}') from exc
            if exc.code not in (408,429,500,502,503,504):
                raise RobotsRestricted(f'robots.txt HTTP {exc.code}: {domain}') from exc
            if exc.code==429:
                # A rate-limit is not permission to retry immediately.
                raise RobotsRestricted(f'robots.txt HTTP 429: {domain}') from exc
            error=exc
        except (URLError,TimeoutError,ConnectionError,socket.timeout) as exc:
            error=exc
        except UnicodeDecodeError as exc:
            raise RobotsRestricted(f'robots.txt invalid encoding: {domain}') from exc
        if attempt+1<attempts:
            print(f'ROBOTS_RETRY {domain} attempt={attempt+1}/{attempts} type={type(error).__name__}',flush=True)
            time.sleep(3)
    raise RobotsUnavailable(f'robots.txt unreachable: {domain}; {type(error).__name__}: {error}') from error


class PublicFetcher:
    def __init__(self, domain: str, delay: float = 2.0, user_agent: str = USER_AGENT):
        self.domain = domain
        self.delay = max(1.0, delay)
        self.agent = user_agent
        self.last_request = 0.0
        self._request_lock = threading.Lock()
        self.robot=load_robots(domain,user_agent)
        # Respect a site-specific crawl-delay if it is greater than our minimum.
        site_delay=self.robot.crawl_delay(user_agent)
        if site_delay is not None:self.delay=max(self.delay,float(site_delay))
        rate=self.robot.request_rate(user_agent)
        if rate and rate.requests>0:self.delay=max(self.delay,rate.seconds/rate.requests)
    def get(self, url: str, *, exact_product=False) -> str:
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.netloc != self.domain:
            raise ValueError('URL outside allowed domain')
        if not self.robot.can_fetch(self.agent, url):
            raise PermissionError(f'robots.txt disallows {url}')
        # Keep a minimum spacing between request STARTS across all threads.
        with self._request_lock:
            wait = self.delay - (time.monotonic() - self.last_request)
            if wait > 0:
                time.sleep(wait)
            self.last_request = time.monotonic()
        request = urllib.request.Request(url, headers={'User-Agent': self.agent, 'Accept': 'text/html'})
        with urllib.request.urlopen(request, timeout=20) as response:
            if exact_product and response.geturl().rstrip('/') != url.rstrip('/'):
                raise ValueError('Product detail redirected to a different offer')
            content_type = response.headers.get('Content-Type', '')
            if 'text/html' not in content_type:
                raise ValueError('Unexpected content type')
            payload = response.read(4_000_001)
            if len(payload) > 4_000_000:
                raise ValueError('Response too large')
            return payload.decode(response.headers.get_content_charset() or 'utf-8', errors='replace')

