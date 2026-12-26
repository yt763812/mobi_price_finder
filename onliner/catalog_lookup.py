"""Read-only official catalog resolution. Never use own-offer IDs as targets."""
import logging
import os
import re
import time
from collections import Counter, defaultdict
import requests
from . import comparison as cmp
from .sim_types import split_sim
from . import product_identity as identity
from . import matching_shadow
from . import macbook, phone_specs
from product_matching import CandidateIndex

log=logging.getLogger(__name__)
BASE='https://b2bapi.onliner.by'
SECTION_ALIASES={'smartphone':181,'tablet':284,'watch':348,'headphones':131,'laptop':193}
ALIASES=cmp.get_aliases(None)

def id_map(data):
    if not isinstance(data,dict) or any(not str(k).isdigit() or int(k)<=0 or not isinstance(v,str) or not v.strip() for k,v in data.items()):
        raise ValueError('Unexpected Onliner directory response')
    return {str(k):v for k,v in data.items()}

def attrs(name, category, source='shop'):
    name=identity.normalize_device_name(name,category)
    # Keep year, display size, chip and generation in the base.
    # Normalize Wi-Fi + Cellular spelling without stripping model Plus.
    name=re.sub(r'(?i)wi[\s-]*fi\s*\+\s*cellular','cellular',name)
    # Catalog may put the network in parentheses or combine it with color.
    if category=='smartphone':
        name=re.sub(r'(?i)\b(?:4g\s*/?\s*lte|lte)\b','4G',name)
    if category=='smartphone':
        name=identity.normalize_name(name)
    nfc,name=phone_specs.split_nfc(name) if category=='smartphone' else (None,name)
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
    if category=='smartphone':a['nfc']=nfc
    return identity.smartphone_fields(a) if category=='smartphone' else a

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

def radio_compatible(a,b,kind,iphone=False,connectivity=None):
    if a==b:return True
    if a and b:return False
    # An unlabelled Android variant is not evidence of 5G.
    if kind=='smartphone' and not iphone and '5g' in (a,b):return False
    return (kind=='smartphone' and not iphone) or (kind=='tablet' and connectivity=='cellular')


class DirectoryIndex:
    """Parse each directory title once per sync and index exact model bases."""
    def __init__(self,kind,brand,products,check_deadline=lambda: None):
        self.by_base=defaultdict(list)
        self.by_numbers=defaultdict(list)
        self.shadow = CandidateIndex() if kind=='smartphone' and os.getenv('ONLINER_MATCHING_SHADOW','1')=='1' else None
        for i,(pid,title) in enumerate(products.items()):
            if i%100==0:check_deadline()
            name,col=catalog_name(brand,title)
            b=attrs(name,kind,source='catalog')
            entry=(pid,title,col,b)
            self.by_base[b['base']].append(entry)
            if kind=='smartphone':
                self.by_numbers[tuple(re.findall(r'\d+',b['base']))].append(entry)
                if self.shadow is not None:
                    try:
                        matching_shadow.index_entry(self.shadow,pid,title,name,b,col)
                    except Exception:
                        log.exception('Matching shadow index disabled for this directory')
                        self.shadow = None

def resolve_products(category,model,color,brand,products,*,index=None,check_deadline=lambda: None):
    kind=cmp.category({'cat':category})
    if kind=='laptop' and cmp.nrm(brand)=='apple' and macbook.family(model):
        return macbook.resolve(model,color,products)
    a=attrs(strip_color(model,color),kind)
    matches=[]
    rejected=[]
    radio_matches=[]
    nearby=[]
    if index is None:index=DirectoryIndex(kind,brand,products,check_deadline)
    for i,(pid,title,col,b) in enumerate(index.by_base.get(a['base'],())):
        if i%100==0:check_deadline()
        reasons=[]
        if identity.conflicting_codes(model,title):reasons.append('заводской код')
        color_ok=identity.color_matches(a['base'],color,col,a.get('radio'),b.get('radio')) if kind=='smartphone' else exact_color(color,col)
        if not color_ok:
            reasons.append('цвет (возможный синоним, требуется подтверждение)' if kind=='smartphone' and identity.likely_color(a['base'],color,col) else 'цвет')
        for field,label in (('region','регион'),('storage','накопитель'),('connectivity','подключение'),('anc','шумоподавление')):
            if a.get(field)!=b.get(field):
                reasons.append(label)
        if a.get('ram') is not None and b.get('ram') is not None and a['ram']!=b['ram']:
            reasons.append('RAM')
        iphone=kind=='smartphone' and a['base'].startswith('apple iphone ')
        if iphone and a.get('sim') is not None and a['sim']!=b.get('sim'):
            reasons.append('SIM')
        ar,br=a.get('radio'),b.get('radio')
        radio_ok=identity.radio_matches(ar,br,a['base']) if kind=='smartphone' else radio_compatible(ar,br,kind,iphone,a.get('connectivity'))
        if not radio_ok:
            reasons.append('4G/5G')
        if kind=='smartphone' and (a.get('nfc')!=b.get('nfc') or a.get('nfc')=='conflict'):reasons.append('NFC')
        if kind in ('smartphone','tablet') and not a.get('storage'):
            reasons.append('не указана память')
        if reasons:
            rejected.append((len(reasons),str(pid),title,reasons))
            continue
        matches.append((pid,title))
        if ar==br:radio_matches.append((pid,title))
    if kind=='smartphone' and not a['base'].startswith('apple iphone ') and radio_matches:
        matches=radio_matches
    if len(matches)==1:
        # An unspecified iPhone SIM is acceptable only for the conventional
        # physical-SIM listing, not a sole explicitly different variant.
        if kind=='smartphone' and a['base'].startswith('apple iphone ') and a.get('sim') is None:
            n,_=catalog_name(brand,matches[0][1])
            if attrs(n,kind,source='catalog').get('sim')!='physical':
                return dict(status='ambiguous',match_count=1,options=[{'product_id':matches[0][0],'title':matches[0][1]}])
        pid,title=matches[0]
        return dict(status='exact',product_id=pid,title=title)
    if not matches:
        rejected.sort(key=lambda x:(x[0],x[1]))
        if kind=='smartphone' and len(rejected)<20:
            for i,(pid,title,col,b) in enumerate(index.by_numbers.get(tuple(re.findall(r'\d+',a['base'])),())):
                if i%100==0:check_deadline()
                if a['base']!=b['base'] and identity.near_model(a['base'],b['base']):
                    nearby.append({'product_id':str(pid),'title':title,'reasons':['модель: '+a['base']+' != '+b['base']]})
                    if len(nearby)>=20-len(rejected):break
        return dict(status='not_found',match_count=0,options=[{'product_id':pid,'title':title,'reasons':reasons} for _,pid,title,reasons in rejected[:20]] + nearby[:max(0,20-len(rejected))])
    return dict(status='ambiguous',match_count=len(matches),options=[{'product_id':pid,'title':title} for pid,title in matches[:30]])

class Catalog:
    def __init__(self,session,deadline=None):
        self.session=session
        self.deadline=deadline
        self.cache={}
        self.index={}
        self.macbook_details=macbook.Details()
    def check_deadline(self):
        if self.deadline is not None and time.monotonic()>=self.deadline:
            raise TimeoutError('Onliner directory lookup exceeded time budget')
    def get(self,path):
        self.check_deadline()
        if path not in self.cache:
            log.info('Onliner directory request: %s',path)
            resp=self.session.get(BASE+path,timeout=(5,25))
            resp.raise_for_status()
            self.cache[path]=id_map(resp.json())
            log.info('Onliner directory received: %s entries=%s',path,len(self.cache[path]))
            self.check_deadline()
        return self.cache[path]
    def reference_directories(self):
        # Expose only successfully validated product dictionaries already fetched.
        for path,products in self.cache.items():
            match=re.fullmatch(r'/sections/(\d+)/manufacturers/(\d+)/products',path)
            if match:
                sid,mid=match.groups()
                category=self.cache.get('/sections',{}).get(sid)
                brand=self.cache.get(f'/sections/{sid}/manufacturers',{}).get(mid)
                if category and brand and products:
                    yield sid,mid,category,brand,products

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
        if kind=='smartphone' and not brands:
            norm=cmp.nrm(identity.normalize_name(model))
            brands=[(mid,brand) for mid,brand in manufacturers.items() if norm.startswith(cmp.nrm(brand)+' ')]
        if kind=='smartphone' and not brands and norm.startswith('poco '):
            brands=[(mid,brand) for mid,brand in manufacturers.items() if cmp.nrm(brand)=='xiaomi']
        if kind=='laptop' and not brands and macbook.family(model):
            brands=[(mid,brand) for mid,brand in manufacturers.items() if cmp.nrm(brand)=='apple']
        if len(brands)!=1:
            return dict(status='brand_unknown')
        mid,brand=brands[0]
        products=self.get(f'/sections/{sid}/manufacturers/{mid}/products')
        if kind=='laptop' and cmp.nrm(brand)=='apple' and macbook.family(model):
            target=macbook.parse(model,color)
            facts=self.macbook_details.get(target,products,self.check_deadline) if macbook.core_complete(target) else {}
            result=macbook.resolve(model,color,products,facts)
            result.update(section_id=sid,manufacturer_id=mid,manufacturer_name=brand,
                          directory_count=len(products),normalized_model=attrs(strip_color(model,color),kind)['base'])
            return result
        key=(sid,mid,kind)
        if key not in self.index:
            log.info('Indexing Onliner directory: section=%s manufacturer=%s entries=%s',sid,mid,len(products))
            self.index[key]=DirectoryIndex(kind,brand,products,self.check_deadline)
        result=resolve_products(category,model,color,brand,products,index=self.index[key],check_deadline=self.check_deadline)
        shadow = self.index[key].shadow
        if shadow is not None:
            try:
                raw = strip_color(model,color)
                shadow_deadline = min(self.deadline - 2 if self.deadline is not None else float('inf'), time.monotonic() + 0.15)
                def check_shadow_deadline():
                    if time.monotonic() >= shadow_deadline:
                        raise TimeoutError('shadow lookup budget')
                check_shadow_deadline()
                result['matching_shadow'] = matching_shadow.evaluate(shadow,raw,attrs(raw,kind),color,check_shadow_deadline)
            except TimeoutError:
                self.index[key].shadow = None
                log.warning('Matching shadow time budget exhausted; retaining legacy result')
            except Exception:
                log.exception('Matching shadow evaluation failed; retaining legacy result')
        result.update(section_id=sid,manufacturer_id=mid,manufacturer_name=brand,
                      directory_count=len(products),normalized_model=attrs(strip_color(model,color),kind)['base'])
        return result

def published_target(catalog, offer):
    """Confirm a shop's existing productId against the official directory.
    The exact exported ID, vendor and title must refer to the same card.
    """
    category=str(offer.get('category') or '');brand=str(offer.get('vendor') or '')
    title=str(offer.get('model') or '');pid=str(offer.get('productId') or '')
    if not pid.isdigit() or not brand or not title or not category:return None
    sections=catalog.get('/sections')
    sids=[sid for sid,name in sections.items() if cmp.nrm(name)==cmp.nrm(category)]
    if len(sids)!=1:return None
    sid=sids[0]
    manufacturers=catalog.get(f'/sections/{sid}/manufacturers')
    mids=[mid for mid,name in manufacturers.items()
          if cmp.nrm(name)==cmp.nrm(brand)]
    if len(mids)!=1:return None
    mid=mids[0];products=catalog.get(f'/sections/{sid}/manufacturers/{mid}/products');official=products.get(pid)
    if not official or cmp.nrm(official)!=cmp.nrm(title):return None
    model,color=catalog_name(brand,official)
    if not model or identity.is_assisst(model,color,official):return None
    if cmp.category({'cat':category})=='laptop' and cmp.nrm(brand)=='apple' and macbook.family(model):
        target=macbook.parse(model,color)
        facts=catalog.macbook_details.get(target,products,catalog.check_deadline) if macbook.core_complete(target) else {}
        fact=facts.get(pid)
        if not macbook.complete(fact):return None
        if not target.get('ram') and not target.get('ssd'):
            model=f"{model} {fact['ram']}/{fact['ssd']}GB"
        color=fact['color']
        return category,model,color,dict(status='exact',product_id=pid,title=official,section_id=sid,
            manufacturer_id=mid,manufacturer_name=manufacturers[mid],published_only=True,
            macbook=fact,macbook_require_article=True)
    return category,model,color,dict(status='exact',product_id=pid,title=official,
        section_id=sid,manufacturer_id=mid,manufacturer_name=manufacturers[mid],published_only=True)

def add_published_targets(sheets,catalog,published,counts):
    from decimal import Decimal
    existing={str(r[-1].get('product_id')) for label,lines in sheets
        if label in ('Можно добавить','Проверить','Уже на Onliner')
        for r in lines[1:] if isinstance(r[-1],dict) and r[-1].get('status')=='exact'}
    group=next((lines for label,lines in sheets if label=='Можно добавить'),None)
    if not group:return
    for offer in published:
        pid=str(offer.get('productId') or '')
        if pid in existing:continue
        if identity.is_assisst(offer.get('model')):continue
        if offer.get('currency')!='BYN':
            counts['published_unverified']+=1
            continue
        try:price=float(Decimal(str(offer.get('price'))))
        except (ValueError,TypeError,ArithmeticError):continue
        if not 0<price<float('inf'):continue
        target=published_target(catalog,offer)
        if not target:
            counts['published_unverified']+=1
            category=str(offer.get('category') or '')
            model=str(offer.get('model') or '')
            if not model or not pid.isdigit():continue
            color=''
            lookup=dict(status='unverified',product_id=pid,title=model,
                manufacturer_name=str(offer.get('vendor') or ''),published_only=True,
                publication_intent='update',existing_price=str(offer.get('price')),existing_promo=str(offer.get('pricePromo') or '0'))
        else:
            category,model,color,lookup=target
        fields={'Категория магазина':category,'Модель магазина':model,'Цвет магазина':color,
            'Цена, BYN':price,'Причина':'Уже опубликован: проверка закупки по точной карточке',
            'Варианты Onliner':offer.get('model'),'productId Onliner':pid,'Строка магазина':0,
            'Результат поиска в каталоге':lookup}
        group.append([fields.get(h,'') for h in group[0]])
        existing.add(pid);counts['published_only']+=1

def annotate(sheets, include_existing=False, *, progress=None, max_seconds=600, reference_directories=None,published=None):
    """Reuse each directory once per job; never publish or promote ambiguity."""
    rows=[]
    for title,lines in sheets:
        if title in ('Можно добавить','Проверить') + (('Уже на Onliner',) if include_existing else ()) and lines:
            lines[0].append('Результат поиска в каталоге')
            for row in lines[1:]:
                row.append({})
                rows.append(row)
    counts=Counter()
    if not rows and not published:
        return {}
    deadline=time.monotonic()+max_seconds
    log.info('Onliner productId lookup started: rows=%s',len(rows))
    catalog=None
    try:
        with requests.Session() as session:
            response=session.post(BASE+'/oauth/token',auth=(os.environ['ONLINER_CLIENT_ID'],os.environ['ONLINER_CLIENT_SECRET']),
                data={'grant_type':'client_credentials'},headers={'Accept':'application/json'},timeout=(5,25))
            response.raise_for_status()
            token=response.json()['access_token']
            if not isinstance(token,str) or not token:
                raise ValueError('No OAuth token')
            session.headers.update({'Authorization':'Bearer '+token,'Accept':'application/json'})
            catalog=Catalog(session,deadline)
            for i,row in enumerate(rows):
                catalog.check_deadline()
                if i%25==0:
                    if progress:progress(i,len(rows))
                    log.info('Onliner productId lookup: %s/%s',i,len(rows))
                result=catalog.resolve(str(row[0]),str(row[1]),str(row[2]))
                row[-1]=result
                counts[result['status']]+=1
            if progress:progress(len(rows),len(rows))
            if published:add_published_targets(sheets,catalog,published,counts)
    except TimeoutError:
        # Do not publish a partial review queue after a time-budget failure.
        raise
    except Exception as exc:
        # Never log bearer token, credentials or response body.
        log.warning('Catalog lookup stopped: %s',type(exc).__name__)
        for row in rows:
            if not row[-1]:
                row[-1]={'status':'api_error'}
                counts['api_error']+=1
    if reference_directories is not None and catalog is not None:
        reference_directories.extend(catalog.reference_directories())
    return dict(counts)

