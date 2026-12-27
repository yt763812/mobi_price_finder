"""Manufacturer-assisted procurement: shared independent guard and live proof.

A fact can enrich a title, never stand in for the existing verifier.
Only a bounded set of live no_offer cards is eligible. No publication here.
"""
from collections import Counter, defaultdict
from decimal import Decimal
import os
import re
import json
import review_quality
from product_matching import known_color_key
from . import availability as av, pricing, product_identity as identity
from .sim_types import split_sim

# A bare capacity is an explicit contradiction only when it immediately
# follows a confirmed generation selector. It is not positive SKU evidence.
BARE_CAPACITY=re.compile(r'^\s*[\s,(\[]*(64|128|256|512|1024|2048|4096)(?![\w./])(?=\s|[,)\]]|$)',re.I)
CONNECTORS={'usb-c':re.compile(r'(?<!\w)(?:usb[\s-]*type[\s-]*c|usb[\s-]*c|type[\s-]*c)(?!\w)',re.I),
            'lightning':re.compile(r'(?<!\w)lightning(?!\w)',re.I)}


def enabled():
    return os.getenv('MANUFACTURER_FACTS_ENABLED','1')=='1' and os.getenv('MANUFACTURER_FACTS_LIVE','1')=='1'


def explicit(name,category):
    data=review_quality.explicit(name,category)
    kind=pricing.cmp.category({'cat':category})
    sim,_=split_sim(name)
    if kind=='smartphone' and 'iphone' in pricing.cmp.nrm(name) and sim:data['sim']=sim
    if kind=='headphones':
        hits=[k for k,p in CONNECTORS.items() if p.search(name)]
        if len(hits)==1:data['connector']=hits[0]
    return data


def bare_storage(t,name,facts):
    if pricing.cmp.category({'cat':t['category']})!='tablet':return None
    from manufacturer_facts import pattern
    found=set()
    for f in facts.matched(t,name):
        if f['field']!='generation':continue
        for selector in f['selectors']:
            for m in pattern(selector).finditer(name):
                tail=name[m.end():]
                cap=BARE_CAPACITY.match(tail)
                if cap:found.add(int(cap[1]))
    return next(iter(found)) if len(found)==1 else None


def sim_agrees(wanted,actual):
    return wanted==actual or (wanted=='physical' and actual=='mixed')


def conflicts(t,name,facts):
    """Report all independent explicit conflicts; missing is never a match."""
    category=t['category'];target=explicit(t['model'],category)
    official=explicit(t['lookup'].get('title') or '',category)
    actual=explicit(name,category)
    out=set()
    for field in set(target)&set(official):
        if target[field]!=official[field] and not (field=='sim' and sim_agrees(target[field],official[field])):
            out.add('reference_'+field)
    reference=dict(official,**target)
    if 'storage' not in actual:
        bare=bare_storage(t,name,facts)
        if bare:actual['storage']=bare
    for field in set(reference)&set(actual):
        if field=='sim':
            if not sim_agrees(reference[field],actual[field]):out.add(field)
        elif reference[field]!=actual[field]:
            out.add(field)
    if identity.conflicting_codes(t['model'],name) or identity.conflicting_codes(t['lookup'].get('title') or '',name):
        out.add('factory_code')
    from .learning import supplier_color, obvious_conflict
    detected=supplier_color(name)
    if facts.palette_conflict(t,name) or (detected and obvious_conflict(t['color'],detected)):
        out.add('color')
    # A matched fact can contradict explicit attributes or another fact.
    values=defaultdict(set)
    for f in facts.matched(t,name):
        field=f['field'];value=f['value']
        values[field].add(json.dumps(value,ensure_ascii=False,sort_keys=True))
        if field in ('sim','radio','connector') and isinstance(value,str):
            if field in actual and not (sim_agrees(value,actual[field]) if field=='sim' else value==actual[field]):
                out.add('fact_'+field)
            if field in reference and not (sim_agrees(reference[field],value) if field=='sim' else value==reference[field]):
                out.add('fact_'+field)
        if field=='sku' and isinstance(value,dict):
            for src,dest in (('storage_gb','storage'),('ram_gb','ram'),('connectivity','connectivity')):
                if src not in value:continue
                fact_value=value[src]
                if dest=='connectivity':
                    fact_value={'wifi':'Wi-Fi','cellular':'Cellular'}.get(fact_value,fact_value)
                for side in (actual,reference):
                    if dest in side and side[dest]!=fact_value:out.add('fact_'+dest)
            if value.get('color'):
                c=known_color_key(value['color'])
                if c and any(x and x!=c for x in (known_color_key(t['color']),known_color_key(detected))):
                    out.add('fact_color')
    for field,items in values.items():
        if len(items)>1:out.add('fact_conflict_'+field)
    return sorted(out)


def condition_ok(t,offer):
    if not av.eligible_offer(offer):return False
    kind=pricing.cmp.category({'cat':t['category']})
    p=pricing._parse_cached(identity.normalize_device_name(offer['original_name'],kind))
    return not (p.get('warnings') or p.get('product_role')!='device' or
                set(p.get('condition') or ())&{'used','refurbished','activated','as_is'})


def proof_rows(used):
    return sorted([dict(id=f['id'],field=f['field'],value=f['value'],source_url=f['source_url'])
                   for f in used],key=lambda f:f['id'])


def verify(t,offer,facts):
    """Used by diagnostic pricing, approval and final live publication check."""
    raw=offer['original_name']
    if not condition_ok(t,offer) or conflicts(t,raw,facts):return []
    changed,used,matched=facts.transform(t,raw)
    if not changed:changed=raw;used=[]
    # Only a verified generation relation can disambiguate a single bare
    # tablet capacity immediately after its exact literal selector.
    if any(f['field']=='generation' for f in used) and 'storage' not in explicit(raw,t['category']):
        from manufacturer_facts import pattern
        bare=bare_storage(t,raw,facts)
        # Reconstruct the local span from the actual replacement, never
        # borrow capacity from the target; require one explicit Wi-Fi/cellular.
        if bare and explicit(raw,t['category']).get('connectivity'):
            replacements={f['replacement'] for f in used if f['field']=='generation' and f['replacement']}
            hits=[]
            for replacement in replacements:
                for m in pattern(replacement).finditer(changed):
                    cap=BARE_CAPACITY.match(changed[m.end():])
                    if cap and int(cap[1])==bare:
                        hits.append(m.end()+cap.end(1))
            if len(set(hits))==1:
                at=hits[0];changed=changed[:at]+'GB'+changed[at:]
    if any(f['field']=='connector' and f['value']=='usb-c' for f in used):
        # Deduplicate only a matching explicit connector added by the
        # verified year transformation; never strip Lightning or other text.
        hits=list(CONNECTORS['usb-c'].finditer(changed))
        if len(hits)==2 and len(list(CONNECTORS['usb-c'].finditer(raw)))==1:
            last=hits[-1]
            changed=(changed[:last.start()]+changed[last.end():]).strip()
    # A palette can complement one model rewrite, not replace independent
    # variant/region/SIM/storage checks. Proof records both facts.
    changed,palette=facts.palette_rewrite(t,changed)
    used=[*used,*palette]
    if changed==raw or not used:return []
    probe=dict(offer,original_name=changed)
    if not condition_ok(t,probe) or conflicts(t,changed,facts):return []
    # No learned color rewrite for this new pathway. Preserve all ordinary
    # strict checks and the original source title for the real quote.
    if pricing.offer_mismatch(probe,t['model'],t['color'],t['category'],t['lookup']) is not None:
        return []
    return proof_rows(used)


def quote_rank(q):
    return Decimal(q['cost_byn']),q['delivery_workdays'],str(q['supplier_id']),q['original_name']


def apply_verified(sheets,quotes,confirmed_by_row):
    """Attach live verified quotes to no_offer rows only; never move review groups."""
    stats=Counter()
    changes=[]
    targets=defaultdict(list)
    from .procurement_shadow import key,scope
    for title,lines in sheets:
        if title not in ('Можно добавить','Проверить') or not lines:continue
        header=lines[0];lc=header.index('Результат поиска в каталоге')
        pc=header.index('Рекомендация цены');cc=header.index('Актуальных поставщиков')
        for row in lines[1:]:
            lookup=row[lc]
            if lookup.get('status')!='exact':continue
            k=key(row[0],row[1],row[2],scope(lookup))
            if k:targets[str(lookup['product_id'])].append((k,title,row,pc,cc))
    for pid,entries in targets.items():
        if len(entries)!=1:
            if any(k in quotes for k,_,_,_,_ in entries):stats['duplicate_product_id']+=1
            continue
        k,title,row,pc,cc=entries[0]
        if k not in quotes or row[pc].get('status')!='no_offer':continue
        found=quotes[k];q=dict(found['quote'])
        old=row[pc]
        supplier_ids=set(found['suppliers'])
        if not supplier_ids or not q.get('manufacturer_proof'):continue
        q['supplier_counts']=dict(old.get('supplier_counts') or {})
        old_sets=confirmed_by_row.get(id(row),{})
        for field in ('model','confirmed','fast','eligible','fast_model'):
            q['supplier_counts'][field]=len(set(old_sets.get(field,()))|supplier_ids)
        q['legacy_failure_stage']=old.get('failure_stage')
        q['legacy_diagnostics']=dict(old.get('diagnostics') or {})
        changes.append((row,pc,cc,q))
        stats['priced']+=1
        stats['candidate_group' if title=='Можно добавить' else 'review_group']+=1
    # Compute the complete plan before changing any report row.
    for row,pc,cc,q in changes:
        row[pc]=q
        row[cc]=q['supplier_counts']['confirmed']
    return dict(stats)

