"""Small, explicitly scoped retail catalogue pilot, isolated from normal offers."""
import json
import logging
import re
import threading
import time
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from retail_source_probe import Policy

log=logging.getLogger(__name__)
HOSTS=('stox.by','www.amd.by','shop.a1.by','shop.mts.by')
AUTOMATIC_HOSTS=('stox.by','www.amd.by','shop.a1.by')
PATHS={
    'stox.by': (
        ('headphones','/catalogs/nausniki-i-garnitury'),
        ('sale','/f/catalogs/discount-hit'),
        ('smartphones','/catalogs/mobil-nye-telefony'),
        ('laptops','/catalogs/noutbuki'),
        ('watches','/catalogs/umnye-casy-i-braslety'),
        ('tablets','/catalogs/plansety'),
    ),
    'www.amd.by': (('headphones','/naushniki-i-garnitury/'),),
}
SCOPES={'stox.by':'Первые 2 страницы: распродажа и 5 категорий техники',
        'www.amd.by':'Первые 2 страницы каталога наушников',
        'shop.a1.by':'А1: первые страницы 7 категорий; пилот акций при разрешённом доступе',
        'shop.mts.by':'МТС: официальный прайс, загруженный владельцем'}
LOCKS={host:threading.Lock() for host in HOSTS}
POLICIES={}
BLOCKED={}
PRICE=re.compile(r'^([0-9][0-9\s\u00a0\u202f]*[.,][0-9]{2})(?:\s*(?:руб\.?|р\.|BYN|ƃ))?$',re.I)
TYPE=re.compile(r'^(?:беспроводные наушники|проводные наушники|наушники|гарнитура|смартфон|мобильный телефон|телефон|игровой ноутбук|ноутбук|планшет|умные часы|смарт[- ]часы)\s+',re.I)
WARNINGS={'stox.by':[], 'www.amd.by':[]}

def valid_product_url(net,url):
    try:
        p=urlsplit(url)
        if p.scheme!='https' or p.netloc!=net or p.query or p.fragment: return False
        if net in ('shop.a1.by','shop.mts.by'):
            from onliner.retail_stock import valid_url
            return valid_url(net,url)
        if net=='stox.by':return bool(re.fullmatch(r'/product/[a-zA-Z0-9_-]+/?',p.path))
        if net=='www.amd.by':return bool(re.fullmatch(r'/naushniki-i-garnitury/[a-zA-Z0-9_-]+/',p.path))
    except (ValueError,TypeError):
        pass
    return False

def price(text):
    m=PRICE.fullmatch(' '.join(str(text).split()))
    if not m:return None
    n=Decimal(re.sub(r'\s','',m.group(1)).replace(',','.'))
    return n if 0<n<100000 else None

def days(text):
    m=re.findall(r'Доставка по Минску\s*:\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*(?:день|дня|дней)',text,re.I)
    if len(set(m))!=1:return None
    low,high=m[0]
    return int(high or low) if int(high or low)<=30 else None

def amd_days(text):
    from datetime import date,datetime
    from zoneinfo import ZoneInfo
    months=('января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря')
    matches=re.findall(r'Доставка в г\.\s*Минск\s+(\d{1,2})\s+('+'|'.join(months)+r')\b',text,re.I)
    if len(set(matches))!=1:return None
    d,m=matches[0]
    today=datetime.now(ZoneInfo('Europe/Minsk')).date()
    try:
        dates=[date(y,months.index(m.lower())+1,int(d)) for y in (today.year,today.year+1)]
        future=min((x-today).days for x in dates if x>=today)
        return future if future<=30 else None
    except (ValueError,TypeError):return None

def parse_page(net,url,html,category):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    selector='.pcard' if net=='stox.by' else '.product-thumb'
    cards=soup.select(selector)
    if not cards:raise ValueError('catalogue cards not found')
    rows={}
    recognized=0
    conflicts=set()
    for card in cards:
        links=card.select('a[href]') if net=='stox.by' else card.select('.title a[href]')
        matches={}
        for a in links:
            u=urljoin(url,a.get('href',''))
            title=' '.join(a.stripped_strings)
            if valid_product_url(net,u) and len(title)>5:
                matches.setdefault(u,set()).add(title)
        if len(matches)!=1:continue
        u,titles=next(iter(matches.items()))
        name=max(titles,key=len)
        if len(name)>300:continue
        price_nodes=card.select('.pom_price' if net=='stox.by' else '.new-price')
        if len(price_nodes)!=1:continue
        amount=price(price_nodes[0].get_text(' ',strip=True))
        text=' '.join(card.stripped_strings)
        if not amount or not (re.search(r'(?:руб\b|руб\.|\bBYN\b|\bр\.)',text,re.I) or (net=='www.amd.by' and 'ƃ' in text)):continue
        recognized+=1
        if not TYPE.match(name):continue
        if re.search(r'уценк|восстановлен|б/у|витринн|не комплект',name,re.I):continue
        if u in conflicts:continue
        if u in rows and rows[u]['price']!=amount:
            conflicts.add(u);rows.pop(u,None);continue
        rows[u]=dict(url=u,original_name=name,price=amount,delivery_workdays=amd_days(text) if net=='www.amd.by' else days(text),category=category)
    if recognized < max(1,len(cards)*0.7):
        raise ValueError(f'catalogue layout validation: recognized={recognized}/{len(cards)}')
    return rows, len(cards),recognized

def create_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS retail_external_prices (
        id BIGSERIAL PRIMARY KEY, network TEXT NOT NULL, url TEXT NOT NULL,
        original_name TEXT NOT NULL, price NUMERIC(12,2) NOT NULL CHECK(price>0),
        delivery_workdays INTEGER, category TEXT NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE(network,url))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS retail_external_runs (
        network TEXT PRIMARY KEY, status TEXT NOT NULL, detail TEXT NOT NULL,
        checked_at TIMESTAMPTZ NOT NULL DEFAULT now())""")

def import_scope(net,rows):
    from database import _connect
    if not rows:raise ValueError('empty supported-product snapshot')
    with _connect() as conn:
        create_schema(conn)
        conn.execute('DELETE FROM retail_external_prices WHERE network=%s',(net,))
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO retail_external_prices
                (network,url,original_name,price,delivery_workdays,category,updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,COALESCE(%s,now()))""",
                [(net,r['url'],r['original_name'],r['price'],r['delivery_workdays'],r['category'],r.get('observed_at')) for r in rows.values()])
        conn.execute("""INSERT INTO retail_external_runs(network,status,detail)
            VALUES (%s,'success',%s) ON CONFLICT(network) DO UPDATE SET
            status=excluded.status,detail=excluded.detail,checked_at=now()""",(net,f'{len(rows)} rows; limited scope'))

def record_failure(net,reason):
    from database import _connect
    with _connect() as conn:
        create_schema(conn)
        conn.execute("""INSERT INTO retail_external_runs(network,status,detail)
            VALUES (%s,'failed',%s) ON CONFLICT(network) DO UPDATE SET
            status=excluded.status,detail=excluded.detail,checked_at=now()""",(net,reason[:200]))

def policy_for(net):
    if time.monotonic()<BLOCKED.get(net,0):raise PermissionError('source access paused')
    saved=POLICIES.get(net)
    if not saved or time.monotonic()-saved[0]>3600:
        saved=(time.monotonic(),Policy(net))
        POLICIES[net]=saved
    return saved[1]

def collect(net):
    with LOCKS[net]:
        if net not in AUTOMATIC_HOSTS:raise ValueError('manual feed only')
        policy=policy_for(net)
        if net=='shop.a1.by':
            from retail_a1_partial import collect as collect_a1
            rows=collect_a1(policy)
            from retail_a1_promotions import merge_into_baseline
            rows=merge_into_baseline(rows,policy)
            import_scope(net,rows)
            log.info('RETAIL_EXTERNAL_SAVED host=%s rows=%s',net,len(rows))
            return len(rows)
        rows={}
        for category,path in PATHS[net]:
            url='https://'+net+path
            current=url
            for page in (1,2):
                html=policy.read(current)
                parsed, cards, recognized=parse_page(net,current,html,category)
                log.info('RETAIL_EXTERNAL_PAGE host=%s category=%s page=%s cards=%s recognized=%s supported=%s',net,category,page,cards,recognized,len(parsed))
                for u,r in parsed.items():
                    if u in rows and rows[u]['price']!=r['price']:
                        raise ValueError('conflicting catalogue price')
                    if u not in rows or rows[u]['category']=='sale':rows[u]=r
                if page==1:
                    from bs4 import BeautifulSoup
                    soup=BeautifulSoup(html,'html.parser')
                    desired=url+'?page=2'
                    if not any(urljoin(current,a.get('href',''))==desired for a in soup.select('a[href],link[rel=next]')):
                        break
                    current=desired
        import_scope(net,rows)
        log.info('RETAIL_EXTERNAL_SAVED host=%s rows=%s',net,len(rows))
        return len(rows)

def run_due():
    from database import _connect
    for net in AUTOMATIC_HOSTS:
        try:
            with _connect() as conn:
                create_schema(conn)
                current=conn.execute("""SELECT status,checked_at,detail FROM retail_external_runs
                    WHERE network=%s AND checked_at>now()-INTERVAL '12 hours'""",(net,)).fetchone()
            if current and not (net=='www.amd.by' and current['detail']=='validation_or_network'):continue
            collect(net)
        except Exception as exc:
            reason='access' if isinstance(exc,PermissionError) or getattr(exc,'code',None) in (403,429) else 'validation_or_network_v2'
            if reason=='access':BLOCKED[net]=time.monotonic()+3600
            log.warning('RETAIL_EXTERNAL_FAILED host=%s reason=%s detail=%s',net,reason,str(exc)[:160])
            try:record_failure(net,reason)
            except Exception:log.exception('External failure status not saved')

def json_products(soup):
    found=[]
    def walk(v):
        if isinstance(v,dict):
            if v.get('@type')=='Product':found.append(v)
            for x in v.values():walk(x)
        elif isinstance(v,list):
            for x in v:walk(x)
    for script in soup.select('script[type="application/ld+json"]'):
        try:walk(json.loads(script.string or script.get_text()))
        except (ValueError,TypeError):continue
    return found

def detail_proof(net,url,name,amount,html):
    """Only explicit exact public offer + online order + <=2 days in Minsk."""
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    h=soup.select('h1')
    if len(h)!=1 or ' '.join(h[0].stripped_strings)!=name:return None
    if net!='stox.by':return None # AMD detail markup not yet verified.
    products=[p for p in json_products(soup) if p.get('name')==name and p.get('url')==url]
    if len(products)!=1:return None
    offer=products[0].get('offers')
    if not isinstance(offer,dict) or offer.get('url')!=url or offer.get('priceCurrency')!='BYN':return None
    if offer.get('availability')!='https://schema.org/InStock':return None
    try:
        if Decimal(str(offer.get('price')))!=Decimal(str(amount)):return None
    except Exception:return None
    node=soup.select('.product-price-bl-mini-value')
    if len(node)!=1 or price(node[0].get_text(' ',strip=True))!=Decimal(str(amount)):return None
    block=node[0]
    for parent in list(block.parents)[:6]:
        if parent.name in ('html','body'):break
        text=' '.join(parent.stripped_strings)
        if len(text)>4000:break
        d=days(text)
        buttons=[b for b in parent.select('button') if ' '.join(b.stripped_strings).casefold()=='в корзину' and not b.has_attr('disabled') and b.get('aria-disabled')!='true']
        if buttons and d is not None and 0<=d<=2 and not re.search(r'только (?:при|для)|по промокоду|при покупке',text,re.I):
            return {'ok':True,'price':str(amount),'delivery_workdays':d}
    return None

def check_live(body):
    net=body.get('supplier_name')
    url=body.get('source_url')
    if net not in HOSTS or not valid_product_url(net,url):return {'ok':False,'reason':'Некорректный источник'}
    from database import _connect
    with _connect() as conn:
        row=conn.execute("""SELECT original_name,price FROM retail_external_prices
            WHERE network=%s AND url=%s AND updated_at>=now()-INTERVAL '12 hours'""",(net,url)).fetchone()
    if not row or row['original_name']!=body.get('original_name') or str(row['price'])!=str(body.get('price')):
        return {'ok':False,'reason':'Цена или позиция изменились'}
    if not LOCKS[net].acquire(blocking=False):return {'ok':False,'reason':'Сбор прайса выполняется'}
    try:
        if net=='shop.mts.by':
            return {'ok':False,'reason':'МТС: наличие и срок закупки нужно подтвердить вручную'}
        if net=='shop.a1.by':
            from retail_web import a1_detail
            from onliner.retail_stock import evaluate
            offer=dict(supplier_name=net,source_url=url,original_name=row['original_name'],price=row['price'],currency='BYN')
            proof=evaluate(offer,a1_detail(policy_for(net).read(url),offer))
            if proof.get('ok'):
                return {'ok':False,'reason':'А1: цена и онлайн-заказ подтверждены; уточни срок поставки'}
            return proof
        proof=detail_proof(net,url,row['original_name'],row['price'],policy_for(net).read(url))
        if proof:
            from datetime import datetime,timezone
            return dict(proof,checked_at=datetime.now(timezone.utc).isoformat())
        return {'ok':False,'reason':'Цена, заказ и доставка до 2 дней не подтверждены карточкой'}
    except Exception as exc:
        if isinstance(exc,PermissionError) or getattr(exc,'code',None) in (403,429):BLOCKED[net]=time.monotonic()+3600
        return {'ok':False,'reason':'Не удалось проверить карточку магазина'}
    finally:
        LOCKS[net].release()

def read_snapshot(conn):
    """Read only for the separate Web App, never for normal supplier matching."""
    present=conn.execute("SELECT to_regclass('retail_external_prices') AS name").fetchone()
    statuses=[]
    offers=[]
    for net in HOSTS:
        base=dict(network=net,stored=0,fresh=0,delivery_workdays=None,last_price_import_at=None,
                  status='missing',scope=SCOPES[net],pilot=True)
        if present and present['name']:
            agg=conn.execute("""SELECT count(*) AS stored,count(*) FILTER (WHERE updated_at>=now()-INTERVAL '12 hours') AS fresh,
                max(updated_at) AS latest FROM retail_external_prices WHERE network=%s""",(net,)).fetchone()
            base.update(stored=agg['stored'],fresh=agg['fresh'],last_price_import_at=agg['latest'].isoformat() if agg['latest'] else None,
                        status='fresh' if agg['fresh'] else 'stale' if agg['stored'] else 'empty')
            run=conn.execute('SELECT status,detail,checked_at FROM retail_external_runs WHERE network=%s',(net,)).fetchone()
            if run:base['last_run']=dict(status=run['status'],reason=run['detail'] if run['status']=='failed' else None)
            for row in conn.execute("""SELECT id,original_name,price,url,category,delivery_workdays,updated_at
                FROM retail_external_prices WHERE network=%s AND updated_at>=now()-INTERVAL '12 hours' ORDER BY id""",(net,)).fetchall():
                offers.append(dict(id='external:'+net+':'+str(row['id']),supplier_id=None,supplier_name=net,
                    original_name=row['original_name'],price=row['price'],currency='BYN',tax_status='with_vat',
                    condition_tags=[],warnings=[],price_with_vat=row['price'],offer_updated_at=row['updated_at'],
                    source_url=row['url'],web_category=None if row['category']=='sale' else row['category'],
                    delivery_workdays=row['delivery_workdays'],is_fresh=True,external=True))
        statuses.append(base)
    return statuses,offers
