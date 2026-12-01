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

def variant(name):
    p=parse_product(name)
    if set(p.get('condition') or ()) & {'used','refurbished','activated'}:
        return None
    if p.get('warnings') or p.get('product_role')!='device':
        return None
    model=_model(p,name)
    if not model: return None
    storage=p.get('storage_gb')
    color=p.get('color')
    if not color: return None
    return {
        'model':model,
        'storage':int(storage) if storage is not None else None,
        'color':color,
        'year':_year(name),
        'sim':p.get('sim'),
        'network':_network(name),
    }

def candidate_name(model,color):
    model=str(model or '').strip()
    color=str(color or '').strip()
    if color and comparison.nrm(color) not in comparison.nrm(model):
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

def matches(candidate,offer):
    """Known specs must agree; unknown candidate SIM/network are wildcards."""
    for field in ('model','storage','color','year'):
        if candidate.get(field) is not None and offer.get(field) is not None and offer[field]!=candidate[field]:
            return False
    for field in ('sim','network'):
        if candidate.get(field) is not None and offer.get(field) is not None and offer[field]!=candidate[field]:
            return False
    return True

def collect_matches(rows, targets):
    found=defaultdict(set)
    for row in rows:
        if not positive(row.get('price')) or row.get('currency') not in ('USD','BYN'):
            continue
        if row.get('is_fresh') is False:
            continue
        conditions=row.get('condition_tags') or []
        if isinstance(conditions,str):
            import json
            try: conditions=json.loads(conditions)
            except Exception: conditions=[conditions]
        if set(conditions or ()) & {'used','refurbished','activated'}:
            continue
        offer=variant(row.get('original_name') or '')
        if offer is None: continue
        for key in targets:
            target=dict(key) if isinstance(key,tuple) else key
            frozen=key if isinstance(key,tuple) else _freeze(key)
            if target and matches(target,offer):
                found[frozen].add(row['supplier_id'])
    return found

def apply_filter(sheets, found, today=None):
    counts=Counter()
    deferred=[]
    for title,rows in sheets:
        if title not in ('Можно добавить','Проверить') or not rows:
            continue
        rows[0].extend(['Актуальных поставщиков','Приоритет ассортимента'])
        kept=[rows[0]]
        for row in rows[1:]:
            key=candidate_key(row[1],row[2])
            n=len(found.get(str(key),())) if False else len(found.get(_freeze(key),()))
            if not n:
                counts['no_supplier']+=1
                continue
            old=old_iphone(key,today)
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

def filter_candidates(sheets):
    from .store import connect
    targets={_freeze(candidate_key(row[1],row[2])) for title,rows in sheets
             if title in ('Можно добавить','Проверить') for row in rows[1:]}
    targets.discard(None)
    if not targets: return apply_filter(sheets,{})
    target_values=[dict(x) for x in targets]
    found=defaultdict(set)
    # One streaming pass; count suppliers once each, never load the million-row
    # supplier catalog into memory. Only fresh, priced offers qualify.
    with connect() as conn:
        with conn.cursor(name='onliner_availability') as cur:
            cur.execute("""SELECT o.original_name,o.supplier_id,o.price,o.currency,o.condition_tags
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE o.updated_at >= now() - s.validity_hours * INTERVAL '1 hour'
                  AND o.price > 0 AND o.currency IN ('USD','BYN')""")
            for row in cur:
                if not positive(row.get('price')) or row.get('currency') not in ('USD','BYN'):
                    continue
                conditions=row.get('condition_tags') or []
                if isinstance(conditions,str):
                    import json
                    try: conditions=json.loads(conditions)
                    except Exception: conditions=[conditions]
                if set(conditions or ()) & {'used','refurbished','activated'}: continue
                offer=variant(row.get('original_name') or '')
                if offer is None: continue
                for target in target_values:
                    if matches(target,offer):
                        found[_freeze(target)].add(row['supplier_id'])
    return apply_filter(sheets,found)
