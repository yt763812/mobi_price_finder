"""Supplementary read-only public catalog discovery for unresolved products."""
import logging
import time
from collections import Counter
import requests
from . import catalog_lookup as cat
from . import comparison as cmp

URL='https://catalog.api.onliner.by/search/products'
log=logging.getLogger(__name__)

def public_products(data):
    if not isinstance(data,dict) or not isinstance(data.get('products'),list):
        raise ValueError('public catalog response shape')
    products={}
    for p in data['products']:
        if not isinstance(p,dict):continue
        pid=str(p.get('id') or '')
        # full_name is the public catalog title including the configuration;
        # never infer a variant from the short model name alone.
        title=p.get('full_name')
        if not isinstance(title,str) or not title.strip() or not pid.isdigit() or int(pid)<=0:continue
        if pid in products and products[pid]!=title:raise ValueError('conflicting public product titles')
        products[pid]=title
    return products

def diagnose(category,model,color,lookup,products):
    brand=lookup.get('manufacturer_name')
    if not brand:return {'status':'brand_unverified'}
    result=cat.resolve_products(category,model,color,brand,products)
    if result['status']=='exact':
        return {'status':'public_exact','product_id':str(result['product_id']),'title':result['title']}
    if result['status']=='ambiguous':
        return {'status':'public_ambiguous','options':result.get('options',[])[:5]}
    return {'status':'public_no_exact','options':result.get('options',[])[:5]}

def annotate(sheets,*,progress=None,max_seconds=180):
    targets={}
    for title,lines in sheets:
        if title not in ('Можно добавить','Проверить','Уже на Onliner') or not lines:continue
        col=lines[0].index('Результат поиска в каталоге')
        for row in lines[1:]:
            lookup=row[col]
            if lookup.get('status')!='not_found' or not lookup.get('manufacturer_name'):continue
            category,model,color=map(str,row[:3])
            # Cache by exact search text, but validate each variant independently.
            query=' '.join((cat.strip_color(model,color),color)).strip()
            targets.setdefault(query,[]).append((category,model,color,lookup))
    # Start with current iPhones; older devices remain eligible for diagnosis.
    def priority(query):
        import re
        m=re.search(r'\biphone\s+(\d+)\b',query,re.I)
        return (0,-int(m.group(1))) if m else (1,0)
    counts=Counter()
    deadline=time.monotonic()+max_seconds
    stopped=False
    errors=0
    with requests.Session() as session:
        session.headers.update({'Accept':'application/json','User-Agent':'MobiStore-PriceFinder/1.0'})
        for i,query in enumerate(sorted(targets,key=priority)):
            if progress and i%10==0:progress(i,len(targets))
            entries=targets[query]
            products=None
            status='not_checked'
            if not stopped and time.monotonic()<deadline:
                try:
                    r=session.get(URL,params={'query':query},timeout=(4,8))
                    if r.status_code in (403,429):stopped=True
                    r.raise_for_status()
                    products=public_products(r.json())
                    errors=0
                except (requests.RequestException,ValueError,TypeError) as exc:
                    errors+=1
                    status='api_error'
                    if errors>=3:stopped=True
                    log.warning('Public catalog fallback: %s',type(exc).__name__)
                time.sleep(.15)
            for category,model,color,lookup in entries:
                if products is None:result={'status':status}
                else:
                    try:result=diagnose(category,model,color,lookup,products)
                    except (ValueError,TypeError,KeyError):result={'status':'api_error'}
                lookup['public_lookup']=result
                counts[result['status']]+=1
    if progress:progress(len(targets),len(targets))
    return dict(counts)
