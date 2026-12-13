"""Conservative quality checks of human review pairs; no price or identity approval."""
from collections import Counter, defaultdict
import re
from canonical_catalog import literal
from product_matching import known_color_key
import catalog_knowledge as knowledge

PAIR=re.compile(r'(?<![\w./])(\d{1,3})\s*(?:gb|гб)?\s*[/+]\s*(\d{2,5})\s*(gb|гб|tb|тб)?(?![\w./])',re.I)
CAP=re.compile(r'(?<![\w./])(\d{1,5})\s*(gb|гб|tb|тб)(?!\w)',re.I)
WIFI=re.compile(r'(?<!\w)wi[\s-]*fi(?!\w)',re.I)
CELL=re.compile(r'(?<!\w)(?:lte|cellular|[45]g)(?!\w)',re.I)
RADIO=re.compile(r'(?<!\w)([45]g|lte)(?!\w)',re.I)
YEAR=re.compile(r'(?<![\w./])(?:19[89]\d|20[0-4]\d)(?![\w./])')
CODE=re.compile(r'(?<!\w)sm[\s-]?([a-z]\d{3,5}[a-z0-9]*)(?!\w)',re.I)
REGIONS={'china':r'(?<!\w)(?:china|китай(?:ская|ский)?)(?!\w)',
         'global':r'(?<!\w)(?:global|international|международная|глобальная)(?!\w)',
         'usa':r'(?<!\w)(?:usa|сша)(?!\w)',
         'japan':r'(?<!\w)(?:japan|япония)(?!\w)',
         'hong kong':r'(?<!\w)(?:hong kong|гонконг)(?!\w)'}
FIELDS={'storage':'Накопитель','ram':'Оперативная память','connectivity':'Подключение',
        'radio':'4G / 5G','code':'Заводской код','region':'Регион','year':'Год в названии'}
MEMORY_CATEGORIES={'мобильные телефоны','смартфоны','планшеты','ноутбуки','tablets','smartphones','laptops','phones'}
TABLET_CATEGORIES={'планшеты','tablets'}
MOBILE_CATEGORIES={'мобильные телефоны','смартфоны','smartphones','phones','планшеты','tablets'}
STAGES={'no_model','variant','delivery','tax_or_price','no_tariff','no_rate'}


def singleton(values):
    values=set(values)
    return next(iter(values)) if len(values)==1 else None


def memory(text):
    text=literal(text)
    pairs=[]
    for m in PAIR.finditer(text):
        ram,storage=int(m[1]),int(m[2])
        if m[3] in ('tb','тб'):storage*=1024
        if ram in (2,3,4,6,8,12,16,18,24,32,36,48,64,96,128) and storage>=32:
            pairs.append((ram,storage))
    if pairs:
        return (singleton(pairs) or (None,None))
    caps=[int(m[1])*(1024 if m[2] in ('tb','тб') else 1) for m in CAP.finditer(text)]
    # A single explicit capacity >=32GB is only a storage hint. Do not
    # interpret bare numbers, ambiguous multiple amounts or RAM labels.
    if len(caps)==1 and caps[0]>=32 and not re.search(r'(?<!\w)(?:ram|озу|оперативная память)(?!\w)',text):
        return None,caps[0]
    return None,None


def explicit(text,category):
    t=literal(text)
    cat=literal(category)
    result={}
    if cat in MEMORY_CATEGORIES:
        ram,storage=memory(t)
        # Single explicit laptop capacity may describe RAM, not storage.
        if cat in ('ноутбуки','laptops') and ram is None:storage=None
        if ram is not None:result['ram']=ram
        if storage is not None:result['storage']=storage
    if cat in TABLET_CATEGORIES:
        wifi,cell=bool(WIFI.search(t)),bool(CELL.search(t))
        if wifi and not cell:result['connectivity']='Wi-Fi'
        elif cell and (not wifi or re.search(r'wi[\s-]*fi\s*\+\s*(?:cellular|lte|[45]g)',t)):
            result['connectivity']='Cellular'
    if cat in MOBILE_CATEGORIES:
        radio=singleton('4g' if r=='lte' else r for r in RADIO.findall(t))
        if radio:result['radio']=radio
        region=singleton(k for k,p in REGIONS.items() if re.search(p,t))
        if region:result['region']=region
    codes=singleton('sm-'+m for m in CODE.findall(t))
    if codes:result['code']=codes
    # An explicit year disagreement is a warning, not proof of different
    # hardware; dates may refer to a launch or marketing convention.
    year=singleton(YEAR.findall(t))
    if year:result['year']=year
    return result


def compare(case,reference=None):
    """Only explicit two-sided discrepancies; missing is never a conflict."""
    reference=reference or {}
    title=reference.get('title') or case.get('official_title') or case.get('target') or ''
    source=reference.get('source') or ('saved_catalog' if case.get('official_title') else 'saved_shop')
    category=case.get('category')
    a=explicit(title,category);b=explicit(case.get('name'),category)
    # Source title may omit capacity that the shop variant explicitly has.
    # Do not silently choose conflicting reference values.
    shop=explicit(case.get('target'),category)
    for k,v in shop.items():
        if k not in a:a[k]=v
        elif a[k]!=v:a.pop(k)
    conflicts=[]
    warnings=[]
    for k in FIELDS:
        if k in a and k in b and a[k]!=b[k]:
            item=dict(field=k,label=FIELDS[k],target=a[k],supplier=b[k])
            (warnings if k=='year' else conflicts).append(item)
    return dict(reference_title=title,reference_source=source,conflicts=conflicts,warnings=warnings,
                comparable=sorted(set(a)&set(b)))


def references(conn,cases):
    """Current source title only when its link still points to saved model ID.
    Saved original title wins. No new HTTP calls, no supplier scan.
    """
    keys={(str(c.get('scope')),str(c.get('pid')),c.get('target_model_id'))
          for c in cases if c.get('scope') and c.get('pid') and c.get('target_model_id') and not c.get('official_title')}
    if not keys or not knowledge.exists(conn,'product_draft_source_links') or not knowledge.exists(conn,'product_reference_observations'):
        return {}
    # Use zipped key arrays rather than a cross product of independent IN lists.
    ordered=sorted(keys)
    rows=conn.execute("""SELECT l.scope,l.external_id,v.model_id,o.title
        FROM unnest(%s::text[],%s::text[],%s::text[]) AS q(scope,pid,model_id)
        JOIN product_draft_source_links l ON l.source='onliner' AND l.scope=q.scope AND l.external_id=q.pid
        JOIN product_variant_drafts v ON v.variant_id=l.variant_id AND v.model_id=q.model_id
        JOIN product_reference_observations o ON o.source=l.source AND o.scope=l.scope AND o.external_id=l.external_id""",
        ([k[0] for k in ordered],[k[1] for k in ordered],[k[2] for k in ordered])).fetchall()
    return {(r['scope'],r['external_id'],r['model_id']):dict(title=r['title'],source='current_catalog') for r in rows}


def inspect_cases(conn,cases):
    refs=references(conn,cases)
    return [compare(c,refs.get((str(c.get('scope')),str(c.get('pid')),c.get('target_model_id')))) for c in cases]


def delivery(case):
    d=case.get('days')
    if type(d) is not int or d<0:return 'unknown'
    return 'fast' if d<=2 else 'slow'


def failure(case):
    """Classify saved reason without inventing a live cause of missing price."""
    reason=str(case.get('legacy_reason') or 'unknown')
    if reason in STAGES:return reason
    return 'variant_reason' if reason!='unknown' else 'unknown'


def report(rows):
    counts=Counter()
    fields=Counter()
    reasons=defaultdict(Counter)
    examples=[]
    for r in rows:
        c=r['snapshot'];q=r.get('quality') or compare(c)
        if r['label']!='same_variant':continue
        counts['same_variant']+=1
        counts['conflicting']+=bool(q['conflicts'])
        counts['warning_only']+=bool(q['warnings'] and not q['conflicts'])
        counts['no_explicit_conflict']+=not q['conflicts']
        counts['no_comparable_fields']+=not q['comparable']
        for f in q['conflicts']:fields[f['field']]+=1
        d=delivery(c);stage=failure(c)
        counts['delivery_'+d]+=1
        if q['conflicts']:bucket='conflict'
        elif d=='slow':bucket='delivery_slow'
        elif d=='unknown':bucket='delivery_unknown'
        elif stage in ('delivery','tax_or_price','no_rate','no_tariff'):bucket='commercial_stage'
        elif stage in ('variant_reason','variant','no_model'):bucket='identity_review'
        else:bucket='unknown_stage'
        counts['bucket_'+bucket]+=1
        reasons[c.get('legacy_reason') or 'unknown'][bucket]+=1
        examples.append(dict(key=r['case_key'],revision=r['revision'],target=c.get('target'),
            supplier=c.get('supplier'),name=c.get('name'),color=c.get('target_color'),
            days=c.get('days'),legacy_reason=c.get('legacy_reason'),bucket=bucket,quality=q))
    priority={'conflict':0,'identity_review':1,'commercial_stage':2,'delivery_slow':3,'delivery_unknown':4,'unknown_stage':5}
    examples.sort(key=lambda e:(priority[e['bucket']],e['key']))
    return dict(counts=dict(counts),fields=dict(fields),reasons=[dict(reason=k,counts=dict(v))
        for k,v in sorted(reasons.items(),key=lambda x:(-sum(x[1].values()),x[0]))],
        examples=examples[:120],examples_total=len(examples))
