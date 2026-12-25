"""Public HTML signals for retail online ordering (no checkout or API guesses)."""
from html.parser import HTMLParser
from decimal import Decimal
from urllib.parse import urljoin, urlsplit
import re
import unicodedata

OFFLINE = re.compile(
    r'^(?:товар\s+в\s+интернет[\s-]*магазине\s+отсутствует|'
    r'в\s+наличии\s+только\s+в\s+офлайн[\s-]*магазинах(?:\s+[аa]1)?|'
    r'нет\s+в\s+наличии(?:\s+в\s+интернет[\s-]*магазине)?|'
    r'нет\s+в\s+интернет[\s-]*магазине|'
    r'товар\s+отсутствует\s+в\s+интернет[\s-]*магазине|'
    r'нет\s+в\s+наличии\s+онлайн|витринный\s+образец)[.!]?$',
    re.I,
)
MONEY = re.compile(r'(?<![\d.,])(\d+(?:\s\d{3})*(?:[,.]\d{1,2})?)\s*(?:руб\.?|BYN)', re.I)
VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
SKIP = frozenset(('script','style','template','noscript'))


def norm(text):
    return ' '.join(unicodedata.normalize('NFKC',str(text or '')).casefold().replace('ё','е').replace('‑','-').replace('‐','-').split())


def offline_label(text):
    return bool(OFFLINE.fullmatch(norm(text)))


class Node:
    def __init__(self,tag,attrs=None,parent=None):
        self.tag,self.attrs,self.parent=tag,dict(attrs or {}),parent
        self.children=[]
    def is_hidden(self):
        return ('hidden' in self.attrs or self.attrs.get('aria-hidden')=='true'
                or 'hidden' in (self.attrs.get('class') or '').split()
                or bool(re.search(r'(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b',self.attrs.get('style') or '',re.I))
                or self.tag in SKIP)
    def nodes(self):
        if self.is_hidden():return
        yield self
        for child in self.children:
            if isinstance(child,Node):yield from child.nodes()
    def text(self):
        if self.is_hidden():return ''
        return ' '.join(' '.join(child.text() if isinstance(child,Node) else child for child in self.children).split())
    def find(self,tag=None,**attrs):
        return [n for n in self.nodes() if (tag is None or n.tag==tag) and all(n.attrs.get(k)==v for k,v in attrs.items())]


class Tree(HTMLParser):
    def __init__(self,html):
        super().__init__(convert_charrefs=True)
        self.root=Node('root')
        self.stack=[self.root]
        self.feed(html)
        self.close()
    def handle_starttag(self,tag,attrs):
        n=Node(tag,attrs,self.stack[-1])
        self.stack[-1].children.append(n)
        if tag not in VOID:self.stack.append(n)
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID:self.handle_endtag(tag)
    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==tag:
                del self.stack[i:]
                return
    def handle_data(self,data):
        if self.stack[-1].tag not in SKIP:self.stack[-1].children.append(data)


def a1_url(href):
    try:
        p=urlsplit(urljoin('https://shop.a1.by/',href or ''))
        if (p.scheme=='https' and p.hostname=='shop.a1.by' and not p.username and not p.password
                and p.port in (None,443) and p.path.startswith('/catalog/p/')):
            return 'https://shop.a1.by'+p.path.rstrip('/')
    except ValueError:
        pass


def a1_offline_urls(html):
    """The actual catalogue tile uses a grid-rows-subgrid/row-span-3 wrapper.

    Its status paragraph is a SIBLING of the price/title anchor. Count links as
    before; exclude only the URL belonging to that exact tile. Never propagate
    a label to a neighbouring tile, unrelated recommendation, or other colour.
    """
    root=Tree(html).root
    offline=set()
    for tile in root.nodes():
        classes=set((tile.attrs.get('class') or '').split())
        if not {'grid-rows-subgrid','row-span-3'}<=classes:continue
        urls={a1_url(a.attrs.get('href')) for a in tile.find('a')}
        urls.discard(None)
        if len(urls)==1 and any(offline_label(p.text()) for p in tile.find('p')):
            offline.update(urls)
    return offline


def prices(text):
    return {Decimal(m.group(1).replace(' ','').replace('\xa0','').replace('\u202f','').replace(',','.'))
            for m in MONEY.finditer(text)}


def a1_detail(html,offer):
    """Exact A1 product block, confirmed public ordering and price.

    A1's delivery page documents delivery in Minsk including for legal
    persons paying full price or the explicitly labelled all-customer price.
    A generic delivery badge alone never proves online stock.
    """
    url=offer.get('source_url') or ''
    root=Tree(html).root
    mains=root.find('main')
    if len(mains)!=1:return None
    main=mains[0]
    headings=main.find('h1')
    if len(headings)!=1 or norm(headings[0].text())!=norm(offer.get('original_name')):return None
    sku=re.search(r'_(\d+)$',urlsplit(url).path.rstrip('/'))
    if not sku or not any(re.fullmatch(r'код товара\s*:?\s*'+re.escape(sku.group(1)),norm(p.text())) for p in main.find('p')):
        return None
    block=main.find(**{'data-qa':'main-block'})
    if len(block)!=1:return None
    block=block[0]
    base=dict(network='shop.a1.by',url=url,complete=True,online_available=False)
    if any(offline_label(p.text()) for p in block.find('p')):
        return base
    buttons=block.find('button',**{'data-qa':'product-card-action-to-purchase','data-button-state':'add-to-cart'})
    can_order=any('disabled' not in b.attrs and b.attrs.get('aria-disabled')!='true'
                  and norm(b.text())=='в корзину' for b in buttons)
    # This is the delivery method for the product, not a footer or store-city list.
    delivery=any(norm(p.text())=='доставка: бесплатно' for p in block.find('p'))
    if not can_order or not delivery:return None
    base.update(online_available=True,city='Минск',method='delivery')
    allowed=set()
    for current in block.find(**{'data-qa':'price-current'}):
        if 'со скидкой для всех' in norm(current.text()) and 'для клиентов' not in norm(current.text()):
            amounts=prices(current.text())
            if len(amounts)==1:allowed.update(amounts)
    for full in block.find(**{'data-qa':'full-price-info'}):
        if 'полная цена' in norm(full.text()):
            amounts=prices(full.text())
            if len(amounts)==1:allowed.update(amounts)
    # A conditional customer price is never substituted for a public price;
    # if catalogue and verified public price disagree, wait for a fresh price.
    try:raw=Decimal(str(offer.get('price')))
    except (ValueError,TypeError,ArithmeticError):return None
    return dict(base,unrestricted_price=raw in allowed,currency='BYN',price=str(raw) if raw in allowed else None)


def _mts_product_areas(root,expected_name,url):
    """Only compact ancestors of the matching H1, never a page-wide text scan."""
    headings=root.find('h1')
    if len(headings)!=1 or norm(headings[0].text())!=norm(expected_name):return
    cur=headings[0].parent
    while cur and cur.tag not in ('body','html','root'):
        value=cur.text()
        if len(value)>2200:break
        # The verified MTS detail parser uses the product code and title.
        if any(re.fullmatch(r'код товара\s*:\s*[\w-]+',norm(n.text()))
               for n in cur.nodes() if n.tag in ('p','span','div','section')):
            links=[urlsplit(urljoin(url,a.attrs.get('href') or '')) for a in cur.find('a')]
            # Do not let a different product's purchase controls approve this product.
            unrelated=any(p.hostname=='shop.mts.by' and len(p.path.strip('/').split('/'))>=3
                          and p.path.rstrip('/')!=urlsplit(url).path.rstrip('/') for p in links)
            if not unrelated:yield cur
        cur=cur.parent


def _explicit_offline(node):
    return any(offline_label(n.text()) for n in node.nodes() if n.tag in ('p','span','div','button'))


def mts_detail_offline(html,expected_name,url):
    root=Tree(html).root
    return any(_explicit_offline(area) for area in _mts_product_areas(root,expected_name,url))


def mts_detail(html,offer):
    """Accept only explicit product-local online order + Minsk fulfillment.

    Unlike A1 the current MTS markup is not independently live-verified. Use no
    guessed selectors, and do not infer availability from an enabled generic
    page button, city names in the footer, or price data alone.
    """
    from scrapers.mts_modern import detail_offer
    url=offer.get('source_url') or ''
    name=offer.get('original_name')
    root=Tree(html).root
    base=dict(network='shop.mts.by',url=url,complete=True,online_available=False)
    areas=list(_mts_product_areas(root,name,url))
    if any(_explicit_offline(a) for a in areas):return base
    for area in areas:
        labels={norm(n.text()) for n in area.nodes() if n.tag in ('p','span','div')}
        # Product-local positive online status and city are mandatory.
        online=any(s in labels for s in ('в наличии в интернет-магазине','товар в наличии в интернет-магазине','доступен для заказа в интернет-магазине'))
        buttons=area.find('button')
        order=any('disabled' not in b.attrs and b.attrs.get('aria-disabled')!='true'
                  and norm(b.text()) in ('в корзину','добавить в корзину','купить','заказать') for b in buttons)
        delivery=any(re.fullmatch(r'доставка (?:в минск|по минску)(?:\s*:\s*(?:бесплатно|доступна))?',s) for s in labels)
        pickup=any(re.fullmatch(r'самовывоз в минске(?:\s*:\s*(?:бесплатно|доступен))?',s) for s in labels)
        if not (online and order and (delivery or pickup)):continue
        sku,price,error=detail_offer(html,url,name)
        restricted=re.search(r'для (?:абонентов|клиентов)\s+мтс|при подключении|с тарифом|по промокоду|при оформлении рассрочки',norm(area.text()))
        return dict(base,online_available=True,city='Минск',method='delivery' if delivery else 'pickup',
                    unrestricted_price=bool(sku and price and not error and not restricted),
                    currency='BYN',price=str(price) if price else None)
    return None


if __name__=='__main__':
    # Isolated public detail request with a hard deadline in the calling worker.
    # Reuse the existing MTS robots.txt aware fetcher, and never bypass restrictions.
    import os
    import sys
    from scrapers.core import PublicFetcher
    if len(sys.argv)!=3 or sys.argv[1]!='--mts-detail':
        raise SystemExit(2)
    fetcher=PublicFetcher('shop.mts.by',user_agent=os.getenv('SCRAPER_USER_AGENT','MobiPriceFinder/0.1'))
    sys.stdout.buffer.write(fetcher.get(sys.argv[2],exact_product=True).encode('utf-8'))
