"""A1 first-page-only report source; never follows restricted pagination."""
import re
from a1_catalog_dryrun import _page_choices,parse_advertised_price,SECTIONS
from onliner.retail_stock import valid_url

TITLE=re.compile(r'(?:Смартфон|Планшет|Ноутбук|Умные часы|Смарт-часы|Наушники)\s+',re.I)

def parse(html,category):
    if category not in SECTIONS:raise ValueError('unknown A1 category')
    page,choices=_page_choices(html)
    if not choices:raise ValueError('A1 product links missing')
    rows={}
    for url,text in choices.items():
        if not valid_url('shop.a1.by',url) or url in page.offline_urls:continue
        amount,_,flags=parse_advertised_price(text)
        if not amount or not amount.is_finite() or not 0<amount<100000 or 'price_sequence_review' in flags:continue
        match=TITLE.search(text)
        if not match:continue
        name=text[match.start():].strip()
        if len(name)>300 or re.search(r'уценк|восстановлен|б/у|витринн',name,re.I):continue
        rows[url]=dict(url=url,original_name=name,price=amount,category=category,delivery_workdays=None)
    return rows,len(choices),set(page.offline_urls)

def collect(policy):
    """Only fixed category landing pages; no query URLs or sitemap traversal."""
    rows={}
    unavailable=set()
    import logging
    log=logging.getLogger(__name__)
    for category,path in SECTIONS.items():
        url='https://shop.a1.by'+path
        # Policy checks every path; a denial stops rather than trying alternatives.
        found,count,offline=parse(policy.read(url),category)
        unavailable.update(offline)
        for link,row in found.items():
            if link in rows and row['price']!=rows[link]['price']:
                raise ValueError('conflicting A1 catalogue price')
            rows.setdefault(link,row)
        log.info('RETAIL_A1_PARTIAL_PAGE category=%s links=%s priced=%s',category,count,len(found))
    return {link:r for link,r in rows.items() if link not in unavailable}
