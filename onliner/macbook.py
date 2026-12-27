"""Conservative Apple notebook identities backed by ID-matched catalog facts."""
import re
import logging
import time
from functools import lru_cache

log = logging.getLogger(__name__)
PUBLIC_SEARCH = 'https://catalog.api.onliner.by/search/products'
FAMILY = re.compile(r'\b(?:mac[\s-]*book|mb)[\s-]+(air|pro|neo)\b', re.I)
CHIP = re.compile(r'(?<!\w)(m[1-9]\d*|a\d{2})(?:\s*[- ]?\s*(pro|max|ultra))?\b', re.I)
CODE = re.compile(r'(?<![\w-])(?:m[a-z][a-z0-9]{2}\d)(?:[a-z]{1,3}/a)?(?![\w-])', re.I)
CTO = re.compile(r'(?<!\w)z[0-9][a-z0-9]{5,11}(?!\w)', re.I)
PALETTE = {
    'silver': ('silver','серебристый','серебряный'),
    'sky blue': ('sky blue','light blue','голубой','небесно голубой'),
    'midnight': ('midnight','полночь'),
    'starlight': ('starlight','сияющая звезда'),
    'space gray': ('space gray','space grey','серый космос','космический серый'),
    'space black': ('space black','космический черный'),
    'dark gray': ('dark gray','dark grey','темно серый'),
    'dark blue': ('dark blue','темно синий'),
    'gray': ('gray','grey','серый'),
    'black': ('black','черный'),
    'gold': ('gold','золотистый','золотой'),
    'pink': ('pink','розовый'),
    'blue': ('blue','синий'),
    'green': ('green','зеленый'),
    'white': ('white','белый'),
    'yellow': ('yellow','желтый'),
    'red': ('red','красный'), 'orange': ('orange','оранжевый'),
    'purple': ('purple','фиолетовый'),
}
# Supplier examples and ID-matched Onliner card 5074005 establish these
# names for this SKU only. Never equate dark gray with Midnight globally.
SKU_COLORS = {'MDVH4': {'dark gray', 'midnight'}}
LABELS = {'family':'серия MacBook','chip':'процессор','size':'диагональ',
          'year':'год','ram':'RAM','ssd':'SSD','color':'цвет','code':'артикул',
          'cpu':'число ядер CPU','gpu':'число ядер GPU','special':'исполнение экрана'}
SIZE_VALUES = {'13','13.0','13.3','13.6','14','14.0','14.2','15','15.0','15.3','15.4','16','16.0','16.2'}
CAP = r'(?:gb|гб|tb|тб|g|t)'
RAMS = {8,12,16,18,24,32,36,48,64,96,128,192,256}
SSDS = {128,256,512,1024,2048,4096,8192,16384}

def norm(s):
    return ' '.join(re.sub(r'[^\w]+',' ',str(s or '').casefold().replace('ё','е')).split())

def family(name):
    m=FAMILY.search(str(name or ''))
    return m.group(1).lower() if m else None

def normalize_family(name):
    return FAMILY.sub(lambda m: 'MacBook '+m.group(1).capitalize(),str(name or ''))

def size_class(size):
    return size.split('.')[0] if size else None

def size_equal(a,b):
    if a==b:return True
    if not a or not b:return False
    return size_class(a)==size_class(b) and ('.' not in a or '.' not in b)

def unit(n,u=''):
    return int(n)*(1024 if str(u or '').lower() in ('tb','тб','t') else 1)

def shades(s):
    n=norm(s)
    hits=[]
    for k,aliases in PALETTE.items():
        for alias in aliases:
            hits.extend((m.start(),m.end(),k) for m in re.finditer(r'(?<!\w)'+re.escape(alias)+r'(?!\w)',n))
    selected=[]
    for start,end,k in sorted(hits,key=lambda x:-(x[1]-x[0])):
        if not any(start < b and end > a for a,b,_ in selected):
            selected.append((start,end,k))
    return {k for _,_,k in selected}

def shade(s):
    colors=shades(s)
    return next(iter(colors)) if len(colors)==1 else None

def article(name):
    s=str(name or '')
    custom=CTO.findall(s)
    # A configured-to-order code must never be reduced to the embedded base SKU.
    if custom:return custom[0].upper() if len(set(x.upper() for x in custom))==1 else None
    if re.search(r'(?i)\bz\d[a-z0-9]{2}[-/]',s):return None
    hits={m.group()[:5].upper() for m in CODE.finditer(s)}
    return next(iter(hits)) if len(hits)==1 else None

def article_only(name):
    # A bare known article is evidence, arbitrary text mentioning it is not.
    s=str(name or '').strip()
    s=re.sub(r'^apple\s+', '', s, flags=re.I).strip()
    s=s.strip('()').strip()
    return article(s) if CODE.fullmatch(s) or CTO.fullmatch(s) else None

@lru_cache(maxsize=16384)
def parse(name,color=''):
    s=normalize_family(name).strip()
    f=FAMILY.search(s)
    if not f:return None
    a={'family':f.group(1).lower()}
    chips={' '.join(x.lower() for x in m.groups() if x) for m in CHIP.finditer(s)}
    a['chip']=next(iter(chips)) if len(chips)==1 else None
    a['invalid']=len(chips)>1 or len({m.group(1).lower() for m in FAMILY.finditer(s)})>1
    # Both "Air 15 M5" and "Air M5 15" occur in price lists. A RAM
    # pair or number with a GB suffix is never a display size.
    sizes=set()
    size_token=r'\s*[- ]?\s*(\d{2}(?:[.,]\d)?)(?![\w/.,]|\s*(?:gb|гб|tb|тб|g|t)\b)'
    for m in re.finditer(r'(?<!\w)(\d{2}(?:[.,]\d)?)\s*(?:"|″|”|inch(?:es)?|дюйм\w*)',s,re.I):
        v=m[1].replace(',','.')
        if v in SIZE_VALUES:sizes.add(v)
    for after in [s[f.end():]]+[s[m.end():] for m in CHIP.finditer(s)]:
        after=re.sub(r'^\s*20[1-3]\d\b','',after)
        size=re.match(size_token,after,re.I)
        if size:
            v=size[1].replace(',','.')
            if v in SIZE_VALUES:sizes.add(v)
    precise={v for v in sizes if '.' in v}
    if any(not size_equal(x,y) for x in sizes for y in sizes):a['invalid']=True
    a['size']=next(iter(precise or sizes)) if len(precise or sizes)==1 else None
    years={int(v) for v in re.findall(r'\b(20[1-3]\d)\b',s)}
    if len(years)>1:a['invalid']=True
    a['year']=next(iter(years)) if len(years)==1 else None
    a['code']=article(s)
    if not a['code'] and (CODE.search(s) or CTO.search(s) or re.search(r'(?i)\bz\d[a-z0-9]{2}[-/]',s)):
        a['invalid']=True
    a['ram']=a['ssd']=None
    pair=re.search(r'(?<![\w.])(\d{1,3})\s*(?:gb|гб|g)?\s*/\s*(\d{1,5})\s*('+CAP+r')?(?![\w/])',s,re.I)
    if pair and int(pair[1]) in RAMS and unit(pair[2],pair[3]) in SSDS:
        a['ram'],a['ssd']=int(pair[1]),unit(pair[2],pair[3])
        rest=s[:pair.start()]+' '+s[pair.end():]
        if re.search(r'(?<!\w)\d+\s*'+CAP+r'\b',rest,re.I):a['invalid']=True
    else:
        if pair:a['invalid']=True
        ram=re.search(r'(?i)\b(?:ram|озу|оперативная память)\s*[:=]?\s*(\d+)\s*(?:gb|гб|g)?\b|\b(\d+)\s*(?:gb|гб|g)\s*(?:ram|озу)\b',s)
        disk=re.search(r'(?i)\b(?:ssd|накопитель)\s*[:=]?\s*(\d+)\s*('+CAP+r')\b|\b(\d+)\s*('+CAP+r')\s*(?:ssd|накопитель)\b',s)
        if ram:a['ram']=int(ram[1] or ram[2])
        if disk:a['ssd']=unit(disk[1] or disk[3],disk[2] or disk[4])
        capacities=[unit(n,u) for n,u in re.findall(r'(?<!\w)(\d+)\s*('+CAP+r')\b',s,re.I)]
        if len(capacities)>2:a['invalid']=True
        if len(capacities)==2 and not ram and not disk:
            if capacities[0] in RAMS and capacities[1] in SSDS:
                a['ram'],a['ssd']=capacities
            else:a['invalid']=True
        elif len(capacities)==1 and not ram and not disk:
            v=capacities[0]
            if v in RAMS and v in SSDS:a['ambiguous_capacity']=v
            elif v in RAMS:a['ram']=v
            elif v in SSDS:a['ssd']=v
            else:a['invalid']=True
        elif capacities:
            remaining=list(capacities)
            for v in (a['ram'],a['ssd']):
                if v in remaining:remaining.remove(v)
            if remaining:
                if len(remaining)==1 and a['ram'] is None and remaining[0] in RAMS:a['ram']=remaining[0]
                elif len(remaining)==1 and a['ssd'] is None and remaining[0] in SSDS:a['ssd']=remaining[0]
                else:a['invalid']=True
    if a['ram'] is not None and a['ram'] not in RAMS:a['invalid']=True
    if a['ssd'] is not None and a['ssd'] not in SSDS:a['invalid']=True
    colors=shades(s)|shades(color)
    if len(colors)>1:a['invalid']=True
    a['color']=next(iter(colors)) if len(colors)==1 else None
    a['special']='nano' if re.search(r'(?i)nano[ -]?texture|нанотекстур',s) else 'oled' if re.search(r'(?i)\b(?:proled|oled)\b',s) else None
    for field in ('cpu','gpu'):
        m=re.search(r'(?i)\b(\d+)\s*(?:[- ]?(?:core|cores|ядер|ядерный))?\s*'+field+r'\b|\b'+field+r'\s*[:=]?\s*(\d+)\s*(?:core|cores|ядер)?\b',s)
        a[field]=int(m[1] or m[2]) if m else None
    return a

def coarse(a):
    return (a['family'],a.get('chip'),size_class(a.get('size'))) if a else None

def conflicts(a,b,fields=LABELS, *, color_code=None):
    result=[]
    for k in fields:
        x,y=a.get(k),b.get(k)
        if x is None or y is None:continue
        if k=='color' and {x,y} <= SKU_COLORS.get(color_code,set()):continue
        if not (size_equal(x,y) if k=='size' else x==y):result.append(LABELS[k])
    return result

def complete(a):
    return core_complete(a) and all(a.get(k) is not None for k in ('ram','ssd','color'))

def core_complete(a):
    return a and not a.get('invalid') and all(a.get(k) is not None for k in ('family','chip','size'))

def official_fact(title, row, pid):
    """Use public details only for the same official ID, manufacturer and title."""
    if not isinstance(row,dict) or str(row.get('id'))!=str(pid):return None
    if (row.get('schema') or {}).get('id')!=193 or (row.get('manufacturer') or {}).get('id')!=225:return None
    if norm(row.get('name'))!=norm(title):return None
    a=parse(title)
    if not core_complete(a) or not a.get('code'):return None
    parts=row.get('description_list')
    if not isinstance(parts,list) or not all(isinstance(x,str) for x in parts):return None
    b=dict(a)
    for part in parts:
        display=re.match(r'^(\d{2}(?:[.,]\d)?)\s*["″]',part)
        if display:
            v=display[1].replace(',','.')
            if v not in SIZE_VALUES or not size_equal(v,a['size']):return None
            b['size']=v
            if re.search(r'\boled\b',part,re.I):b['special']='oled'
        chip=CHIP.search(part) if re.search(r'\bApple\b',part,re.I) else None
        if chip:
            v=' '.join(x.lower() for x in chip.groups() if x)
            if v!=a['chip']:return None
            cpu=re.search(r'\((\d+)\s*ядер\)',part,re.I)
            if cpu:b['cpu']=int(cpu[1])
        ram=re.fullmatch(r'\s*(\d+)\s*(?:ГБ|GB)(?:\s+LPDDR\w*)?\s*',part,re.I)
        if ram:b['ram']=int(ram[1])
        ssd=re.fullmatch(r'\s*SSD\s*(\d+)\s*('+CAP+r')\s*',part,re.I)
        if ssd:b['ssd']=unit(ssd[1],ssd[2])
        if re.match(r'^цвет крышки\s+',part,re.I):b['color']=shade(part)
    if conflicts(a,b) or b['ram'] not in RAMS or b['ssd'] not in SSDS:return None
    return b if complete(b) else None

def resolve(model,color,products,facts=None):
    target=parse(model,color)
    if not core_complete(target):return dict(status='not_found',match_count=0,options=[])
    if not complete(target) and not target.get('code'):return dict(status='not_found',match_count=0,options=[])
    facts=facts or {}
    good=[];uncertain=[];rejected=[]
    for pid,title in products.items():
        basic=parse(title)
        if not core_complete(basic) or conflicts(target,basic,color_code=basic.get('code')):continue
        # Owner policy: a generic shop title refers to a standard retail SKU.
        # CTO variants require their explicitly matching custom article.
        if not target.get('code') and str(basic.get('code') or '').startswith('Z'):continue
        fact=facts.get(str(pid))
        if fact is None and complete(basic):fact=basic
        if not complete(fact):
            uncertain.append(dict(product_id=str(pid),title=title,reasons=['характеристики артикула не подтверждены']))
            continue
        bad=conflicts(target,fact,color_code=fact.get('code'))
        if not target.get('code') and fact.get('special')!=target.get('special'):bad.append('исполнение экрана')
        for k in ('cpu','gpu'):
            if target.get(k) is not None and fact.get(k) is None:bad.append(LABELS[k]+' не подтверждено')
        if bad:
            rejected.append(dict(product_id=str(pid),title=title,reasons=bad))
        else:good.append((str(pid),title,fact))
    if len(good)==1 and not uncertain:
        pid,title,fact=good[0]
        return dict(status='exact',product_id=pid,title=title,macbook=dict(fact),
                    macbook_require_article=bool(target.get('code') or fact['family']=='pro' or fact.get('special') or target.get('gpu')))
    options=[dict(product_id=pid,title=title,reasons=['совпадает конфигурация']) for pid,title,_ in good]+uncertain+rejected
    return dict(status='ambiguous' if good else 'not_found',match_count=len(good),options=options[:30])

def supplier_mismatch(model,color,lookup,name):
    target=parse(model,color); official=lookup.get('macbook') or parse(lookup.get('title',''))
    if not complete(official) or not core_complete(target):return 'характеристики карточки MacBook не подтверждены'
    code=official.get('code')
    actual=parse(name)
    if not actual and article_only(name)==code and code:
        actual={'family':official['family'],'code':code}
    if not actual or actual.get('invalid'):return 'серия или характеристики MacBook не подтверждены'
    exact_code=bool(code and code==actual.get('code'))
    if actual.get('code') and not exact_code:return 'артикул'
    if conflicts(target,official,color_code=code):return 'характеристики магазина и карточки MacBook расходятся'
    bad=conflicts(official,actual,color_code=code if exact_code else None)+conflicts(target,actual,color_code=code if exact_code else None)
    if bad:return bad[0]
    if actual.get('ambiguous_capacity') is not None and actual['ambiguous_capacity'] not in (official['ram'],official['ssd']):
        return 'RAM или SSD'
    if actual.get('special') and actual['special']!=official.get('special'):return 'исполнение экрана'
    if re.search(r'(?i)\b(?:cto|bto|custom|кастом)\b',name) and not str(code or '').startswith('Z'):
        return 'заказная конфигурация требует артикула'
    if not exact_code and re.search(r'(?i)\b(?:cto|bto|custom|кастом)\b|\bпод заказную конфигурацию\b',name):return 'заказная конфигурация требует артикула'
    if not exact_code:
        if lookup.get('macbook_require_article') or official['family']=='pro' or official.get('special'):return 'артикул MacBook не подтверждён'
        if not complete(actual):return 'характеристики MacBook не указаны'
        if actual.get('special')!=official.get('special'):return 'исполнение экрана'
        for k in ('cpu','gpu'):
            if actual.get(k) is not None and official.get(k) is None:return LABELS[k]+' не подтверждено'
        # An explicitly requested core count is mandatory without the exact SKU.
        for k in ('cpu','gpu'):
            if target.get(k) is not None and target[k]!=actual.get(k):return LABELS[k]
    return None

def supplier_safe(name,parsed):
    if re.search(r'(?i)\b(?:logic board|motherboard|display assembly|replacement|spare parts|матрица|материнская плата|запчасти|донор|витринный|уценка)\b',name):
        return False
    if parsed.get('is_accessory') or parsed.get('product_role')!='device' or set(parsed.get('condition') or ()) & {'used','refurbished','activated','as_is'}:
        return False
    warnings=parsed.get('warnings') or ()
    # The old phone-oriented parser may not understand a valid laptop RAM/TB
    # pair; only override that specific warning when our parser is complete.
    return not any(w!='Несколько объёмов памяти: уточни RAM и накопитель' or not complete(parse(name)) for w in warnings)

class Details:
    """Anonymous, bounded public lookups; cache once per family/chip for a sync."""
    def __init__(self):
        self.cache={}
        self.requests=0
        self.seconds=0
    def get(self,target,products,check_deadline):
        key=(target['family'],target['chip'])
        if key in self.cache:return self.cache[key]
        found={};self.cache[key]=found
        import requests
        try:
            with requests.Session() as session:  # no B2B Authorization header
                for page in range(1,5):
                    check_deadline()
                    if self.requests>=24 or self.seconds>55:break
                    self.requests+=1
                    started=time.monotonic()
                    try:
                        r=session.get(PUBLIC_SEARCH,params={'query':f'MacBook {key[0]} {key[1]}','limit':100,'page':page},
                                      headers={'Accept':'application/json'},timeout=(3,7),allow_redirects=False)
                    finally:self.seconds+=time.monotonic()-started
                    r.raise_for_status()
                    if r.status_code!=200:break
                    data=r.json()
                    items=data.get('products')
                    if not isinstance(items,list):break
                    for row in items:
                        if not isinstance(row,dict):continue
                        pid=str(row.get('id'))
                        if pid not in products:continue
                        fact=official_fact(products[pid],row,pid)
                        if fact and (fact['family'],fact['chip'])==key:found[pid]=fact
                    info=data.get('page') or {}
                    if info.get('current')!=page or not info.get('next_items'):break
            log.info('MACBOOK_CATALOG family=%s chip=%s facts=%s requests=%s',*key,len(found),self.requests)
        except TimeoutError:raise
        except Exception as exc:
            log.warning('MACBOOK_CATALOG unavailable: %s',type(exc).__name__)
        return found
