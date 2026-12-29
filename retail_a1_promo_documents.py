"""Read-only probe for official PDF discount tables linked from A1 campaigns.

Document rows describe models, not purchasable SKU/colour or availability.
They must never be inserted into the normal offers or external price snapshot.
"""
from decimal import Decimal
from io import BytesIO
import logging
import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener
from urllib.error import HTTPError

from retail_robots import NoRedirect, UA
from retail_source_probe import Policy

log = logging.getLogger(__name__)
HOST = 'static.a1.by'
MAX_DOCUMENTS = 4
MAX_BYTES = 2_000_000
MAX_PAGES = 10
MONEY = re.compile(r'(?:\d{1,5}|\d{1,2}(?:[ \u00a0\u202f]\d{3}))(?:[,.]\d{2})?\Z')
PATH = re.compile(r'/documents/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.pdf\Z', re.I)
CONTEXT = re.compile(r'скидк|акционн|цен|переч[её]нь', re.I)


def document_urls(html, campaign_url):
    from bs4 import BeautifulSoup
    main = BeautifulSoup(html, 'html.parser').select_one('main')
    if not main or not main.select_one('h1'):
        return []
    found = []
    for link in main.select('a[href]'):
        url = urljoin(campaign_url, link['href'])
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc != HOST or p.query or p.fragment or not PATH.fullmatch(p.path):
            continue
        context = link.parent.get_text(' ', strip=True) if link.parent else link.get_text(' ', strip=True)
        if CONTEXT.search(context) and url not in found:
            found.append(url)
    return found


def validate_document_url(url):
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc != HOST or p.query or p.fragment or not PATH.fullmatch(p.path):
        raise PermissionError('outside official PDF source')


class MissingDocumentRobots:
    # RFC 9309 permits access when robots.txt is unavailable (404).
    # This intentionally applies only to explicit public A1 PDF links,
    # never to product pages or any other host.
    delay = 1.5

    def __init__(self):
        self.last = time.monotonic()

    def authorize(self, url):
        validate_document_url(url)


def document_policy():
    try:
        return Policy(HOST)
    except HTTPError as exc:
        if exc.code != 404 or exc.geturl() != f'https://{HOST}/robots.txt':
            raise
        exc.close()
        log.info('A1_PROMO_PDF_ROBOTS_ABSENT host=%s status=404 scope=linked_public_pdf_only', HOST)
        return MissingDocumentRobots()


def read_pdf(policy, url):
    validate_document_url(url)
    policy.authorize(url)
    time.sleep(max(0, policy.delay-(time.monotonic()-policy.last)))
    policy.last = time.monotonic()
    req = Request(url, headers={'User-Agent': UA, 'Accept': 'application/pdf'})
    with build_opener(NoRedirect()).open(req, timeout=10) as response:
        if response.status != 200 or response.headers.get_content_type() not in ('application/pdf','application/octet-stream'):
            raise ValueError('not an official PDF response')
        data = response.read(MAX_BYTES+1)
    if len(data)>MAX_BYTES or not data.startswith(b'%PDF-'):
        raise ValueError('invalid or oversized PDF')
    return data


def _money(text):
    text = text.strip()
    if not MONEY.fullmatch(text):
        return None
    n = Decimal(re.sub(r'\s','',text).replace(',','.'))
    return n if 0 <= n < 100000 else None


def parse_table(layout, plain):
    """Strictly recognize the two observed public full-payment table shapes."""
    header = ' '.join(plain.casefold().split())
    if not all(s in header for s in ('модель', 'цена без акции', 'цена по акции', 'одним платежом', 'скидка', 'руб')):
        raise ValueError('unrecognized public-price table header')
    private = bool(re.search(r'для\s+клиентов\s+а1',header))
    if private and not re.search(r'для\s+всех',header):
        raise ValueError('no public price column')
    count = 5 if private else 3
    rows = {}
    conflicts = set()
    pending = []
    for line in layout.splitlines():
        line=line.strip()
        if not line:
            continue
        cols=re.split(r' {2,}|\t+',line)
        # Some narrow table cells wrap the entire model above the price row.
        if len(cols)==count and pending and all(_money(v) is not None for v in cols):
            cols=['']+cols
        if len(cols) < count+1:
            # Single-column text can be a wrapped model name. Ignore headers,
            # numeric-only partial rows and unrelated text.
            if len(cols)==1 and re.search(r'[a-zа-я]',line,re.I) and not re.search(r'модель|цен[аы]|скидк|руб\.?|платеж|клиент|для всех',line,re.I):
                if len(line)<=120:
                    pending=(pending+[line])[-2:]
            else:
                pending=[]
            continue
        values=[_money(v) for v in cols[-count:]]
        if len(cols)!=count+1 or any(v is None for v in values):
            pending=[]
            continue
        name=' '.join(pending+[cols[0]]).strip()
        pending=[]
        old, sale, discount=values[:3]
        if not (0<sale<old and old-sale==discount and 3<=len(name)<=180 and re.search(r'[a-zа-я]',name,re.I)):
            continue
        if private and not (0<values[3]<=old and old-values[3]==values[4]):
            continue
        record=dict(model=name,old_price=old,price=sale,discount=discount,
                    discount_pct=((old-sale)*100/old).quantize(Decimal('0.1')))
        if name in rows and rows[name]!=record:
            conflicts.add(name)
        rows.setdefault(name,record)
    if not rows:
        raise ValueError('no validated public-price rows')
    return [row for name,row in rows.items() if name not in conflicts]


def parse_pdf(data):
    from pypdf import PdfReader
    reader=PdfReader(BytesIO(data),strict=True)
    if reader.is_encrypted or not 1<=len(reader.pages)<=MAX_PAGES:
        raise ValueError('unsupported PDF size or encryption')
    plain='\n'.join(page.extract_text() or '' for page in reader.pages)
    layout='\n'.join(page.extract_text(extraction_mode='layout') or '' for page in reader.pages)
    if len(plain)>250_000 or len(layout)>500_000:
        raise ValueError('PDF text limit')
    return parse_table(layout,plain)


class Probe:
    def __init__(self):
        self.policy=None
        self.seen=set()
        self.stopped=False
        self.count=0

    def inspect(self, html, campaign_url):
        if self.stopped:
            return
        for url in document_urls(html,campaign_url):
            if url in self.seen or len(self.seen)>=MAX_DOCUMENTS:
                continue
            self.seen.add(url)
            log.info('A1_PROMO_PDF_LINK campaign=%s path=%s',urlsplit(campaign_url).path,urlsplit(url).path)
            if self.policy is None:
                try:
                    self.policy=document_policy()
                except Exception as exc:
                    self.stopped=True
                    log.warning('A1_PROMO_PDF_STOP stage=robots type=%s reason=%s',type(exc).__name__,str(exc)[:160])
                    return
            try:
                data=read_pdf(self.policy,url)
            except Exception as exc:
                if isinstance(exc, HTTPError) and exc.code == 404 and exc.geturl() == url:
                    exc.close()
                    log.warning('A1_PROMO_PDF_MISSING path=%s status=404',urlsplit(url).path)
                    continue
                self.stopped=True
                log.warning('A1_PROMO_PDF_STOP stage=document type=%s reason=%s',type(exc).__name__,str(exc)[:160])
                return
            try:
                rows=parse_pdf(data)
            except Exception as exc:
                log.warning('A1_PROMO_PDF_PARSE_FAILED path=%s type=%s reason=%s',urlsplit(url).path,type(exc).__name__,str(exc)[:160])
                continue
            self.count+=len(rows)
            log.info('A1_PROMO_PDF_PARSED path=%s models=%s report_only=true',urlsplit(url).path,len(rows))
            for row in sorted(rows,key=lambda r:r['discount_pct'],reverse=True)[:5]:
                log.info('A1_PROMO_PDF_DISCOUNT model=%s old=%s price=%s discount_pct=%s',row['model'],row['old_price'],row['price'],row['discount_pct'])

    def summary(self):
        log.info('A1_PROMO_PDF_RESULT files=%s models=%s stopped=%s report_only=true',len(self.seen),self.count,self.stopped)
