"""Read-only official catalog resolution. Never use own-offer IDs as targets."""
import logging
import os
import re
from collections import Counter
import requests
from . import comparison as cmp
from .sim_types import split_sim

log=logging.getLogger(__name__)
BASE='https://b2bapi.onliner.by'
SECTION_ALIASES={'smartphone':181,'tablet':284,'watch':348,'headphones':131,'laptop':193}
ALIASES=cmp.get_aliases(None)

def id_map(data):
    if not isinstance(data,dict) or any(not str(k).isdigit() or int(k)<=0 or not isinstance(v,str) or not v.strip() for k,v in data.items()):
        raise ValueError('Unexpected Onliner directory response')
    return {str(k):v for k,v in data.items()}

def attrs(name, category, source='shop'):
    # Keep year, display size, chip and generation in the base.
    # Normalize Wi-Fi + Cellular spelling without stripping model Plus.
    name=re.sub(r'(?i)wi[\s-]*fi\s*\+\s*cellular','cellular',name)
    # Catalog may put the network in parentheses or combine it with color.
    sim, cleaned=split_sim(name)
    a=cmp.spec(cleaned if category in ('smartphone','tablet') else name,ALIASES)
    if category in ('smartphone','tablet'):
        a['sim']=sim
    if category=='tablet':
        s=cmp.nrm(name)
        a['connectivity']='cellular' if sim or re.search(r'\b(?:5g|4g|lte|cellular|esim)\b',s) else 'wifi'
        # Cellular is the tablet variant; SIM form is not generally specified in directory titles.
        a['sim']=None
        a['radio']='5g' if re.search(r'\b5g\b',s) else '4g' if re.search(r'\b(?:4g|lte)\b',s) else None
        a['base']=re.sub(r'\b(?:wi\s*fi|cellular|lte)\b',' ',a['base'])
        a['base']=' '.join(a['base'].split())
    elif category=='smartphone' and a['base'].startswith('apple iphone '):
        if a['sim'] is None and (source=='catalog' or a['base']=='apple iphone air'):
            a['sim']='esim' if a['base']=='apple iphone air' else 'physical'
    return a

def strip_color(name,color):
    if not color:
        return name
    # Strip only a known literal suffix, not arbitrary bracketed specs.
    return re.sub(r'(?i)[\s(,]+(?:'+re.escape(color)+r')\)?\s*$','',name).strip()

def catalog_name(brand,title):
    # 5G and eSIM in parentheses are specifications, not colors.
    m=re.search(r'\(([^()]*)\)\s*$',title)
    if m:
        parts=[p.strip() for p in re.split('[,;]',m.group(1))]
        specs=[p for p in parts if re.fullmatch(r'(?i)(?:5g|4g|lte|wi[\s-]*fi(?:\s*\+\s*cellular)?|cellular)',p) or (split_sim(p)[0] and not split_sim(p)[1])]
        if specs:
            colors=[p for p in parts if p not in specs]
            name=title[:m.start()].strip()+' '+' '.join(specs)
            if brand and not cmp.nrm(name).startswith(cmp.nrm(brand)+' '):
                name=brand+' '+name
            return name,colors[0] if len(colors)==1 else ''
    return cmp.parse_catalog(brand,title)

def exact_color(a,b):
    if not a or not b:
        return False
    a,b=cmp.color_key(a,ALIASES),cmp.color_key(b,ALIASES)
    return a==b or (a in cmp.COLOR_ALIAS and b in cmp.COLOR_ALIAS and cmp.COLOR_ALIAS[a]==cmp.COLOR_ALIAS[b])

def resolve_products(category,model,color,brand,products):
    kind=cmp.category({'cat':category})
    a=attrs(strip_color(model,color),kind)
    matches=[]
    for pid,title in products.items():
        name,col=catalog_name(brand,title)
        b=attrs(name,kind,source='catalog')
        if not exact_color(color,col):
            continue
        # Onliner sometimes omits RAM from the public product title even
        # when the supplier/MobiStore gives it (e.g. 4/256GB vs 256GB).
        # Treat missing catalog RAM as unknown, not as a contradiction.
        # If both sides specify RAM, it must still match. Since all other
        # identity fields remain strict and we require a unique result below,
        # this cannot silently select between multiple RAM variants.
        if not all(a.get(k)==b.get(k) for k in ('base','region','storage','connectivity','anc')):
            continue
        if a.get('ram') is not None and b.get('ram') is not None and a['ram']!=b['ram']:
            continue
        # Android SIM labels are not a separate Onliner product variant.
        # Apple iPhone SIM versions remain distinct and are resolved strictly.
        if kind=='smartphone' and a['base'].startswith('apple iphone '):
            if a.get('sim') is not None and a['sim']!=b.get('sim'):
                continue
        if a.get('radio')!=b.get('radio'):
            # Cellular may omit the radio generation, but explicit 4G vs 5G
            # is always a conflict. Only allow generic Cellular for tablets.
            if kind!='tablet' or a['connectivity']!='cellular' or (a.get('radio') and b.get('radio')):
                continue
        # A phone/tablet without explicit capacity is not publishable.
        if kind in ('smartphone','tablet') and not a.get('storage'):
            continue
        matches.append((pid,title))
    if len(matches)==1:
        # An unspecified iPhone SIM is acceptable only for the conventional
        # physical-SIM listing, not a sole explicitly different variant.
        if kind=='smartphone' and a['base'].startswith('apple iphone ') and a.get('sim') is None:
            n,_=catalog_name(brand,matches[0][1])
            if attrs(n,kind,source='catalog').get('sim')!='physical':
                return dict(status='ambiguous',match_count=1,options=[{'product_id':matches[0][0],'title':matches[0][1]}])
        pid,title=matches[0]
        return dict(status='exact',product_id=pid,title=title)
    return dict(status='ambiguous' if matches else 'not_found',match_count=len(matches),options=[{'product_id':pid,'title':title} for pid,title in matches[:30]])

class Catalog:
    def __init__(self,session):
        self.session=session
        self.cache={}
        self.index={}
    def get(self,path):
        if path not in self.cache:
            resp=self.session.get(BASE+path,timeout=(5,25))
            resp.raise_for_status()
            self.cache[path]=id_map(resp.json())
        return self.cache[path]
    def resolve(self,category,model,color):
        kind=cmp.category({'cat':category})
        sections=self.get('/sections')
        ids=[sid for sid,title in sections.items() if cmp.nrm(title)==cmp.nrm(category)]
        if not ids and str(SECTION_ALIASES.get(kind)) in sections:
            sid=str(SECTION_ALIASES[kind])
            if cmp.category({'cat':sections[sid]})==kind:
                ids=[sid]
        if len(ids)!=1:
            return dict(status='section_unknown')
        sid=ids[0]
        manufacturers=self.get(f'/sections/{sid}/manufacturers')
        norm=cmp.nrm(model)
        brands=[(mid,brand) for mid,brand in manufacturers.items() if norm.startswith(cmp.nrm(brand)+' ')]
        if len(brands)!=1:
            return dict(status='brand_unknown')
        mid,brand=brands[0]
        products=self.get(f'/sections/{sid}/manufacturers/{mid}/products')
        result=resolve_products(category,model,color,brand,products)
        result.update(section_id=sid,manufacturer_id=mid)
        return result

def annotate(sheets):
    """Reuse each directory once per job; never publish or promote ambiguity."""
    rows=[]
    for title,lines in sheets:
        if title in ('Можно добавить','Проверить') and lines:
            lines[0].append('Результат поиска в каталоге')
            for row in lines[1:]:
                row.append({})
                rows.append(row)
    counts=Counter()
    if not rows:
        return {}
    try:
        with requests.Session() as session:
            response=session.post(BASE+'/oauth/token',auth=(os.environ['ONLINER_CLIENT_ID'],os.environ['ONLINER_CLIENT_SECRET']),
                data={'grant_type':'client_credentials'},headers={'Accept':'application/json'},timeout=(5,25))
            response.raise_for_status()
            token=response.json()['access_token']
            if not isinstance(token,str) or not token:
                raise ValueError('No OAuth token')
            session.headers.update({'Authorization':'Bearer '+token,'Accept':'application/json'})
            catalog=Catalog(session)
            for row in rows:
                result=catalog.resolve(str(row[0]),str(row[1]),str(row[2]))
                row[-1]=result
                counts[result['status']]+=1
    except Exception as exc:
        # Never log bearer token, credentials or response body.
        log.warning('Catalog lookup stopped: %s',type(exc).__name__)
        for row in rows:
            if not row[-1]:
                row[-1]={'status':'api_error'}
                counts['api_error']+=1
    return dict(counts)
