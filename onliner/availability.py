"""Fresh supplier availability for Onliner candidates.

Count distinct suppliers by the known core configuration. Missing SIM/network
in MobiStore is treated as unknown for the count, never as proof of a SIM
variant. Explicit conflicting specs remain excluded.
"""
from collections import defaultdict, Counter
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from product_parser import parse_product
from . import comparison
from . import product_identity as identity
from . import macbook
from .sim_types import split_sim, compatible
from .scan_performance import ScanProgress

def positive(value):
    try:
        n=Decimal(str(value))
        return n.is_finite() and n>0
    except (InvalidOperation, TypeError, ValueError):
        return False

def _network(name):
    s=comparison.nrm(name)
    if re.search(r'\b(?:5g|cellular|lte|4g|esim|dual sim|nano sim)\b',s):
        if re.search(r'\b5g\b',s): return '5g'
        if re.search(r'\b(?:lte|4g)\b',s): return '4g'
        return 'cellular'
    if re.search(r'\bwi[\s-]?fi\b',s): return 'wifi'
    return None

def _year(name):
    m=re.search(r'\b(20(?:1[8-9]|2[0-9]))\b',str(name))
    return int(m.group(1)) if m else None

def _model(parsed,name):
    model=parsed.get('model')
    if model:
        return comparison.nrm(model)
    # Exact normalized full-name fallback for products parser cannot identify.
    return comparison.nrm(name)

def variant(name, explicit_color=None):
    raw_name=name
    name=identity.normalize_name(macbook.normalize_family(name) if macbook.family(name) else name)
    p=parse_product(name)
    if set(p.get('condition') or ()) & {'used','refurbished','activated','as_is'}:
        return None
    if macbook.family(raw_name):
        if not macbook.supplier_safe(raw_name,p):return None
        mb=macbook.parse(raw_name,explicit_color or '')
        if macbook.complete(mb):
            return {'model':f"macbook {mb['family']} {mb['chip']} {macbook.size_class(mb['size'])}",
                    'storage':mb['ssd'],'ram':mb['ram'],'color':mb['color'],
                    'year':mb['year'],'sim':None,'network':None}
        return {'model':'exact:'+comparison.nrm(raw_name),'storage':None,'color':None,'year':None,'sim':None,'network':None}
    if p.get('warnings'):
        return None
    model=_model(p,name)
    if not model: return None
    storage=p.get('storage_gb')
    color=p.get('color')
    # Preserve exact full-name matching for accessories and unknown marketing
    # colors rather than treating missing color as a wildcard.
    raw=comparison.nrm(name)
    if not color or p.get('product_role')!='device':
        return {'model':'exact:'+raw,'storage':None,'color':None,'year':None,'sim':None,'network':None}
    sim,_=split_sim(name)
    return {
        'model':model,
        'storage':int(storage) if storage is not None else None,
        'ram':p.get('ram_gb'),
        'color':color,
        'year':_year(name),
        'sim':sim,
        'network':_network(name),
    }

def candidate_name(model,color):
    model=str(model or '').strip()
    color=str(color or '').strip()
    if color and not comparison.nrm(model).endswith(' '+comparison.nrm(color)):
        return model+' '+color
    return model

def candidate_key(model,color):
    return variant(candidate_name(model,color))

def old_iphone(key, today=None):
    if not key or not isinstance(key,dict): return False
    m=re.match(r'iphone (\d+)',key['model'])
    if not m: return False
    years={6:2014,7:2016,8:2017,11:2019,12:2020,13:2021,14:2022,15:2023}
    year=years.get(int(m.group(1)))
    return year is not None and (today or date.today()).year-year>3

def matches(candidate,offer, *, check_ram=True):
    """Known specs must agree; unknown candidate SIM/network are wildcards."""
    for field in ('model','storage'):
        if candidate.get(field)!=offer.get(field):
            return False
    if candidate.get('color')!=offer.get('color'):
        base=candidate['model']
        if base=='redmi 17': base='xiaomi redmi 17'
        if not identity.color_matches(base,candidate.get('color'),offer.get('color'),candidate.get('network'),offer.get('network')):
            return False
    if (check_ram or candidate['model'].startswith('macbook ')) and candidate.get('ram') is not None and candidate['ram']!=offer.get('ram'):
        return False
    if candidate.get('year') and offer.get('year') and candidate['year']!=offer['year']:
        return False
    pair={candidate.get('sim'),offer.get('sim')}
    standard_iphone=candidate['model'].startswith('iphone ') and pair=={'physical','mixed'}
    if candidate['model'].startswith('iphone ') and not standard_iphone and not compatible(candidate.get('sim'),offer.get('sim')):
        return False
    x,y=candidate.get('network'),offer.get('network')
    if x and y and x!=y and not ('cellular' in (x,y) and 'wifi' not in (x,y)):
        return False
    return True

def eligible_offer(row):
    if identity.is_assisst(row.get('original_name'),row.get('condition_tags')):return False
    if not positive(row.get('price')) or row.get('currency') not in ('USD','BYN'):
        return False
    if row.get('is_fresh') is False:
        return False
    conditions=row.get('condition_tags') or []
    if isinstance(conditions,str):
        import json
        try: conditions=json.loads(conditions)
        except Exception: conditions=[conditions]
    return not bool(set(conditions or ()) & {'used','refurbished','activated','as_is'})


class AvailabilityIndex:
    """Accumulate distinct suppliers using the existing preliminary rules."""
    def __init__(self, targets):
        self.found=defaultdict(set)
        self.index=defaultdict(list)
        for key in targets:
            target=dict(key) if isinstance(key,tuple) else key
            if target:
                self.index[target['model']].append((target,_freeze(target)))

    def add(self, offer, supplier_id):
        matched=False
        if offer is not None:
            for target,frozen in self.index.get(offer['model'],()):
                if matches(target,offer,check_ram=False):
                    self.found[frozen].add(supplier_id)
                    matched=True
        return matched


def collect_matches(rows, targets, *, progress=None):
    index=AvailabilityIndex(targets)
    for row in rows:
        if progress is not None: progress.tick()
        if not eligible_offer(row):continue
        matched=index.add(variant(row.get('original_name') or ''),row['supplier_id'])
        if matched and progress is not None: progress.matched += 1
    return index.found

def apply_filter(sheets, found, today=None, retain_missing=False):
    counts=Counter()
    deferred=[]
    for title,rows in sheets:
        if title not in ('Можно добавить','Проверить') or not rows:
            continue
        rows[0].extend(['Актуальных поставщиков','Приоритет ассортимента'])
        kept=[rows[0]]
        for row in rows[1:]:
            key=candidate_key(row[1],row[2])
            n=len(found.get(_freeze(key),()))
            if not n:
                counts['no_supplier']+=1
                if not retain_missing:
                    continue
            old=old_iphone(key,today) or old_iphone({'model':re.sub(r'^apple\s+','',comparison.nrm(row[1]))},today)
            priority='old_review' if old else 'high' if n>=2 else 'normal'
            row.extend([n,priority])
            counts[priority]+=1
            if old and title=='Можно добавить':
                row[4]='Старая модель: ручная проверка. '+str(row[4])
                deferred.append(row)
            else:
                kept.append(row)
        rows[:]=kept
    for title,rows in sheets:
        if title=='Проверить': rows.extend(deferred)
        if title in ('Можно добавить','Проверить'):
            rows[1:]=sorted(rows[1:],key=lambda row:(row[-1]=='old_review',-row[-2]))
    return dict(counts)

def _freeze(value):
    if value is None:return None
    return tuple(sorted(value.items()))

def filter_candidates(sheets, retain_missing=False):
    from .store import connect
    targets={_freeze(candidate_key(row[1],row[2])) for title,rows in sheets
             if title in ('Можно добавить','Проверить') for row in rows[1:]}
    targets.discard(None)
    if not targets: return apply_filter(sheets,{},retain_missing=retain_missing)

    # One streaming pass; count suppliers once each, never load the million-row
    # supplier catalog into memory. Only fresh, priced offers qualify.
    with connect() as conn:
        with conn.cursor(name='onliner_availability') as cur:
            cur.execute("""SELECT o.original_name,o.supplier_id,o.price,o.currency,o.condition_tags
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE o.updated_at >= now() - s.validity_hours * INTERVAL '1 hour'
                  AND o.price > 0 AND o.currency IN ('USD','BYN')""")
            progress=ScanProgress('AVAILABILITY')
            progress.report()
            found=collect_matches(cur,targets,progress=progress)
            progress.report(done=True)
    return apply_filter(sheets,found,retain_missing=retain_missing)

