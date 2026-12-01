"""Read-only availability gate for Onliner candidates.

Use supplier-specific freshness. Conservative variant matching is intentional:
unrecognized products require identical normalized names, not fuzzy matches.
"""
from collections import defaultdict, Counter
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from product_parser import parse_product, normalize, COLORS
from . import comparison

def positive(value):
    try:
        n=Decimal(str(value))
        return n.is_finite() and n>0
    except (InvalidOperation, TypeError, ValueError):
        return False

def variant(name):
    p=parse_product(name)
    if set(p.get('condition') or ()) & {'used','refurbished','activated'}:
        return None
    if p.get('warnings'):
        return None
    model=p.get('model')
    if model and re.fullmatch(r'iPhone \d{1,2}(?:e| Pro Max| Pro| Plus| mini| Air| FE)?|iPhone Air',model):
        if p.get('product_role')=='device' and p.get('storage_gb') and p.get('color'):
            sim=p.get('sim')
            # Do not silently equate unknown SIM or China with other versions.
            region='china' if p.get('region')=='China' else 'other'
            return ('iphone',model.casefold(),p['storage_gb'],p['color'],sim,region)
    # For broader/lossy parsed families (laptops, watches, headphones, etc.)
    # preserve all specifications in the name, including size and chipset.
    s=comparison.nrm(name)
    return ('name',s) if s else None

def candidate_name(model,color):
    model=str(model or '').strip()
    color=str(color or '').strip()
    if color and not comparison.nrm(model).endswith(' '+comparison.nrm(color)):
        return model+' '+color
    return model

def candidate_key(model,color):
    return variant(candidate_name(model,color))

def old_iphone(key, today=None):
    if not key or key[0]!='iphone':
        return False
    m=re.match(r'iphone (\d+)',key[1])
    if not m:
        return False
    # Verified historical model generations; not an invented date for newer
    # or unrecognized devices. Year-only rule flags only certainly old ones.
    years={6:2014,7:2016,8:2017,11:2019,12:2020,13:2021,14:2022,15:2023}
    year=years.get(int(m.group(1)))
    return year is not None and (today or date.today()).year-year>3

def collect_matches(rows, targets):
    """Keep distinct supplier IDs only, not the potentially million-row catalog."""
    found=defaultdict(set)
    for row in rows:
        if not positive(row.get('price')) or row.get('currency') not in ('USD','BYN'):
            continue
        if row.get('is_fresh') is False or row.get('condition_tags') and set(row['condition_tags']) & {'used','refurbished','activated'}:
            continue
        name=row.get('original_name') or ''
        # Fast negative check for ordinary exact-name products.
        raw=('name',comparison.nrm(name))
        if raw not in targets and not re.search(r'iphone|айфон',name,re.I):
            continue
        key=variant(name)
        if key in targets:
            found[key].add(row['supplier_id'])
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
            n=len(found.get(key,()))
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
        if title=='Проверить':
            rows.extend(deferred)
        if title in ('Можно добавить','Проверить'):
            rows[1:]=sorted(rows[1:],key=lambda row: (row[-1]=='old_review',-row[-2]))
    return dict(counts)

def filter_candidates(sheets):
    from .store import connect
    targets={candidate_key(row[1],row[2]) for title,rows in sheets
             if title in ('Можно добавить','Проверить') for row in rows[1:]}
    targets.discard(None)
    if not targets:
        return apply_filter(sheets,{})
    # One database pass in a server-side cursor. Never fetch the entire
    # supplier catalog into memory and never modify supplier data.
    with connect() as conn:
        with conn.cursor(name='onliner_availability') as cur:
            cur.execute("""SELECT o.original_name,o.supplier_id,o.price,o.currency,o.condition_tags
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE o.updated_at >= now() - s.validity_hours * INTERVAL '1 hour'
                  AND o.price > 0 AND o.currency IN ('USD','BYN')""")
            found=collect_matches(cur,targets)
    return apply_filter(sheets,found)
