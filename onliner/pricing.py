"""Read-only, conservative procurement recommendation; no publishing."""
from stock_quantity import parse_stock_quantity, stock_quantity_text
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from collections import defaultdict, Counter
import re
from functools import lru_cache
from .scan_performance import ScanProgress, ModelPrefixIndex
from product_parser import parse_product, COLORS, REGION_FLAGS, REGION_TEXT
from . import availability as av, catalog_lookup as cat, comparison as cmp
from .sim_types import split_sim
from . import product_identity as identity
from . import macbook, phone_specs, samsung_tablet, redmagic_astra

D=Decimal
CENT=D('0.01')
VAT=D('.20')
ACQUIRING=D('.04')
# Tariff-inclusive commission percentages and maximum commission (BYN).
TARIFFS={22:('3.92',0),140:('5.08',450),40:('7.94',0),181:('3.52',0),
         131:('7.23',0),193:('2.84',0),134:('7.80',0),284:('5.25',0),
         787:('8.98',0),348:('6.83',270),481:('7.74',0),775:('5.75',0),
         574:('8.07',0),631:('7.11',0),127:('5.59',0),281:('9.75',0)}

def positive(value):
    try:
        n=D(str(value))
        return n if n.is_finite() and n>0 else None
    except (InvalidOperation,TypeError,ValueError):
        return None

def money(n):
    return str(n.quantize(CENT,rounding=ROUND_HALF_UP))

def markup(usd):
    return D('.20') if usd<=200 else D('.13') if usd<=400 else D('.10') if usd<800 else D('.08')

def purchase(offer,rate):
    quantity=parse_stock_quantity(offer.get('stock_quantity'))
    if quantity is not None and quantity<=0:return None
    if identity.is_assisst(offer.get('original_name'),offer.get('condition_tags')):return None
    rate=positive(rate)
    raw=positive(offer.get('price'))
    currency=str(offer.get('currency') or '').upper()
    days=offer.get('delivery_workdays')
    if not rate or not raw or currency not in ('USD','BYN') or days is None or not 0<=days<=2:
        return None
    # A missing/blank VAT declaration means the supplier is not charging VAT.
    tax=offer.get('tax_status') or 'without_vat'
    if str(tax).strip().lower() in ('unknown','не указан','не указано','not specified','n/a'):
        tax='without_vat'
    supplier=str(offer.get('supplier_name') or '')
    if supplier.strip().casefold() in ('shop.a1.by','shop.mts.by'):
        tax='with_vat'
    explicit_gross=positive(offer.get('price_with_vat'))
    if tax=='with_vat':
        gross=raw
    elif tax=='without_vat':
        gross=explicit_gross or raw*(1+VAT)
        if gross<raw: return None
    else:
        return None
    mult=rate if currency=='USD' else D(1)
    return dict(raw=raw,currency=currency,tax=tax,cost=gross*mult,usd=raw if currency=='USD' else raw/rate,
                raw_byn=raw*mult,supplier_name=supplier,supplier_id=offer.get('supplier_id'),
                original_name=offer.get('original_name',''),delivery_workdays=days,
                stock_quantity=stock_quantity_text(offer.get('stock_quantity')),
                offer_updated_at=offer['offer_updated_at'].isoformat() if hasattr(offer.get('offer_updated_at'),'isoformat') else offer.get('offer_updated_at'))

def quote(p,section_id,rate):
    try: tariff=TARIFFS[int(section_id)]
    except (KeyError,ValueError,TypeError): return None
    k=D(tariff[0])/100
    cap=D(tariff[1])
    m=markup(p['usd'])
    cost=p['cost']
    base=cost*(1+m)
    sale=base/(1-k-ACQUIRING)
    if cap and sale*k>cap:
        sale=(base+cap)/(1-ACQUIRING)
    sale=(sale/D(10)).to_integral_value(rounding=ROUND_FLOOR)*D(10)
    commission=min(sale*k,cap) if cap else sale*k
    if sale<=0 or sale-commission-sale*ACQUIRING<cost:return None
    result=dict(status='ok',supplier_name=p['supplier_name'],supplier_id=p['supplier_id'],
        original_name=p['original_name'],delivery_workdays=p['delivery_workdays'],
        currency=p['currency'],raw=money(p['raw']),tax=p['tax'],raw_byn=money(p['raw_byn']),
        raw_usd=money(p['usd']),cost_byn=money(cost),vat_byn=money(cost-p['raw_byn']),
        markup_percent=str(m*100),markup_byn=money(cost*m),
        commission_percent=tariff[0],commission_byn=money(commission),
        acquiring_percent='4',acquiring_byn=money(sale*ACQUIRING),
        recommended_byn=money(sale),rate=str(rate))
    if p.get('offer_updated_at'):result['offer_updated_at']=str(p['offer_updated_at'])
    if p.get('retail_stock'):result['retail_stock']=p['retail_stock']
    if p.get('stock_quantity') is not None:result['stock_quantity']=p['stock_quantity']
    return result

@lru_cache(maxsize=4096)
def _attrs_cached(name, kind, source='shop'):
    return cat.attrs(name, kind, source=source)


def _attrs(name, kind, source='shop'):
    # Callers may infer SIM or region, so never expose a mutable cached dict.
    return dict(_attrs_cached(name, kind, source))


@lru_cache(maxsize=4096)
def _parse_cached(name):
    # All pricing consumers treat parsed fields as read-only.
    return parse_product(name)


@lru_cache(maxsize=4096)
def _color_candidates(model,color,kind,supplier_radio):
    candidates={cmp.nrm(color)}
    for _,aliases in COLORS:
        if cmp.nrm(color) in {cmp.nrm(x) for x in aliases}:
            candidates.update(cmp.nrm(x) for x in aliases)
    target=_attrs(model,kind)
    from .finish_names import synonyms
    candidates.update(synonyms(target['base'], color))
    for alias in set(cmp.COLOR_ALIAS) | set(identity.MODEL_COLORS.get(target['base'],{})) | {'темно синий','dark blue','navy blue','синий'}:
        if (identity.color_matches(target['base'],color,alias,target.get('radio'),supplier_radio) if kind=='smartphone' else cat.exact_color(color,alias)): candidates.add(alias)
    return tuple(sorted(candidates,key=len,reverse=True))


def supplier_attrs(name,model,color,kind):
    """Use full model identity, not the broad availability key, for a price."""
    if identity.is_assisst(name,model,color):return None
    name=identity.normalize_device_name(name,kind)
    p=_parse_cached(name)
    if p.get('warnings') or p.get('is_accessory') or p.get('product_role') in ('accessory','component') or set(p.get('condition') or ()) & {'used','refurbished','activated','as_is'}:
        return None
    s=cmp.nrm(identity.normalize_name(name) if kind=='smartphone' else name)
    # Strip exact known color aliases only, preserving model, size, chip, RAM.
    supplier_radio=_attrs(name,kind).get('radio') if kind=='smartphone' else None
    removed=False
    for alias in _color_candidates(model,color,kind,supplier_radio):
        if not alias: continue
        pat=r'(?<!\w)'+re.escape(alias)+r'(?!\w)'
        if re.search(pat,s):
            s=re.sub(pat,' ',s)
            removed=True
            break
    if not removed: return None
    # Compare regional variants separately; China must never be treated as global.
    china=p.get('region')=='China' or _attrs(name,kind).get('region')=='china'
    for region,aliases in REGION_TEXT:
        for alias in sorted(aliases,key=len,reverse=True):
            s=re.sub(r'(?<!\w)'+re.escape(cmp.nrm(alias))+r'(?!\w)(?:\s+(?:версия|version)\b)?',' ',s)
    s=' '.join(s.split())
    if kind=='smartphone' and 'iphone' not in cmp.nrm(model):
        s=re.sub(r'\s+(?:ru|kz)$','',s)
    if cmp.nrm(model).startswith('apple ') and not s.startswith('apple '):
        s='apple '+s
    # Android price lists use abbreviated RAM/storage pairs. Normalize only
    # recognized capacities, not arbitrary numbers or model suffixes.
    if kind=='smartphone' and 'iphone' not in cmp.nrm(model):
        ram=r'(?:4|6|8|12|16|18|24|32|48|64|96)'
        disk=r'(?:64|128|256|512|1024|2048)'
        pair=r'(?<![\w.])('+ram+r')\s*(?:gb|гб|g)?\s*[/+]\s*('+disk+r')\s*(?:gb|гб|g)?(?!\w)'
        # nrm removes the plus in 6+256G, leaving a space.
        spaced=r'(?<![\w.])('+ram+r')\s*(?:gb|гб|g)?\s+('+disk+r')\s*(?:gb|гб|g)(?!\w)'
        for pattern in (pair,spaced):
            s=re.sub(pattern,lambda m:f'{m[1]}gb/{m[2]}gb',s)
        # The family prefix itself establishes Xiaomi on abbreviated offers.
        if cmp.nrm(model).startswith('xiaomi ') and re.match(r'^(?:redmi|poco)\b',s):
            s='xiaomi '+s
        s=' '.join(s.split())
    a=_attrs(s,kind)
    if china: a['region']='china'
    return a

def offer_mismatch(row,model,color,category,lookup, *, learned=None):
    from .learning import aliases_for
    if identity.is_assisst(row.get('original_name'),row.get('condition_tags'),model,color,lookup.get('title')):return 'б/у (assisst)'
    if cmp.category({'cat':category})=='laptop' and macbook.family(model):
        name=row.get('original_name') or ''
        p=_parse_cached(macbook.normalize_family(name))
        if not macbook.supplier_safe(name,p):
            return 'состояние или тип товара'
        return macbook.supplier_mismatch(model,color,lookup,name)
    from .learning import family_scope, supplier_color, substitute_color
    from .palette import index, relation
    sid=row.get('supplier_id')
    family=family_scope(lookup,category,model,color,sid) if lookup.get('status')=='exact' else None
    kind=cmp.category({'cat':category})
    # Official catalog title has the final SIM/network specification.
    target=_attrs(cat.strip_color(model,color),kind)
    title=lookup.get('title') or ''
    brand=cmp.nrm(model).split()[0] if cmp.nrm(model) else ''
    catalog_model,_=cat.catalog_name(brand,title)
    official=_attrs(catalog_model,kind,source='catalog')
    # Exact Samsung tablet cards use verified model-code evidence and a
    # multi-reason diagnostic; all other device categories keep their policy.
    if (kind=='tablet' and lookup.get('status')=='exact' and
            str(lookup.get('section_id'))=='284' and str(lookup.get('product_id') or '').isdigit()
            and target['base'] in samsung_tablet.BASES):
        return samsung_tablet.mismatch(model,color,lookup,row.get('original_name') or '')
    if (kind=='tablet' and lookup.get('status')=='exact' and
            str(lookup.get('section_id'))=='284' and str(lookup.get('product_id') or '').isdigit()
            and target['base'] in redmagic_astra.BASES):
        return redmagic_astra.mismatch(model,color,lookup,row.get('original_name') or '')
    fact=phone_specs.facts(lookup) if kind=='smartphone' else {}
    if kind=='smartphone':
        wanted_nfc=target.get('nfc') if target.get('nfc') is not None else official.get('nfc')
        if wanted_nfc is None and fact.get('nfc') is False:wanted_nfc=False
        observed_nfc=phone_specs.split_nfc(row.get('original_name') or '')[0]
        if (wanted_nfc=='conflict' or observed_nfc=='conflict' or official.get('nfc')=='conflict' or
            (target.get('nfc') is not None and official.get('nfc') is not None and target['nfc']!=official['nfc']) or
            ('nfc' in fact and wanted_nfc is not None and fact['nfc']!=wanted_nfc)):return 'NFC: противоречие'
        explicit_radio={v for v in (target.get('radio'),official.get('radio'),fact.get('radio')) if v}
        if len(explicit_radio)>1:return '4G/5G: противоречие карточки'
        # No proven supplier NFC is never "без NFC". Catalog facts describe
        # only the card, not the physical supplier unit.
    tablet=(kind=='tablet' and lookup.get('status')=='exact' and
            str(lookup.get('product_id') or '').isdigit() and target['base']==official['base'])
    detected=None
    names={}
    match=None
    if family or tablet:
        base=family[3].split('|')[0] if family else target['base']
        extra=getattr(learned,'palettes',{}).get(family[2:4],()) if family else ()
        names=index(base,extra)
        if names:
            detected=supplier_color(row.get('original_name') or '',tuple(names))
            match=relation(base,detected,cmp.nrm(color),extra) if detected else None
            if match=='conflict':
                return 'разные заводские цвета'
    if learned or family or tablet or getattr(learned,'denied',None):
        excluded=set()
        aliases=aliases_for(learned if learned is not None else {},lookup,category,model,color,sid,
                            excluded=excluded)
        if tablet and match=='verified':
            from .learning import scope, obvious_conflict
            key=scope(lookup,category,model,color)
            prior=getattr(learned,'targets',{}).get(key[:-1],{}).get(detected,set())
            if prior and prior!={key[-1]}:
                excluded.add(detected)
            elif not obvious_conflict(color,detected):
                aliases.add(detected)
        if aliases or excluded:
            if not names:
                detected=supplier_color(row.get('original_name') or '')
            if detected in excluded:
                return 'отклонённое соответствие цвета'
            if detected in aliases:
                row=dict(row, original_name=substitute_color(row['original_name'],detected,color))
    name=row.get('original_name') or ''
    if identity.conflicting_codes(model,name) or identity.conflicting_codes(title,name):return 'заводской код'
    if kind=='smartphone' and 'iphone' in target['base'] and target.get('sim') is None:
        target['sim']=official.get('sim')
    # iPhone supplier names commonly omit GB and use SIM+eSIM for the
    # standard physical-slot variant. Compare parsed identity, not word order.
    if kind=='smartphone' and 'iphone' in target['base']:
        from product_parser import detect_iphone
        expected=_parse_cached(av.candidate_name(model,color))
        actual=_parse_cached(name)
        if actual.get('warnings') or actual.get('product_role')!='device' or set(actual.get('condition') or ()) & {'used','refurbished','activated','as_is'}:
            return 'состояние или неоднозначные характеристики'
        if not detect_iphone(model) or detect_iphone(model)!=detect_iphone(name):
            return 'модель'
        if not expected.get('storage_gb') or expected['storage_gb']!=actual.get('storage_gb'):
            return 'накопитель'
        sim,_=split_sim(name)
        wanted=target.get('sim')
        if wanted=='physical':
            if sim not in ('physical','mixed'):return 'SIM'
        elif wanted=='mixed':
            if sim!='mixed':return 'SIM'
        elif not wanted or sim!=wanted:
            return 'SIM'
        if (target.get('region')=='china')!=(actual.get('region')=='China' or _attrs(name,kind).get('region')=='china'):
            return 'регион'
        if expected.get('ram_gb')!=actual.get('ram_gb'):
            return 'RAM'
        shade=identity.iphone_shade(model,color,name)
        if shade is False:return 'цвет'
        if shade is not True:
            from .learning import supplier_color, obvious_conflict
            detected=supplier_color(name)
            if detected and obvious_conflict(color,detected):return 'цвет'
            if expected.get('color') and actual.get('color'):
                if expected['color']!=actual['color']:return 'цвет'
            elif supplier_attrs(name,model,color,kind) is None:
                return 'цвет или характеристики'
        return None
    parsed=_parse_cached(identity.normalize_device_name(name,kind))
    if parsed.get('warnings'):return 'неоднозначные характеристики'
    if parsed.get('is_accessory') or parsed.get('product_role') in ('accessory','component') or set(parsed.get('condition') or ()) & {'used','refurbished','activated','as_is'}:return 'состояние или тип товара'
    a=supplier_attrs(name,model,color,kind)
    if a is None:
        # Diagnostic only: a different explicitly identified color must not
        # hide a RAM/storage/model/network mismatch. Never approve here.
        from .learning import supplier_color
        detected=supplier_color(name)
        probe=supplier_attrs(name,model,detected,kind) if detected else None
        if probe:
            if probe.get('base')!=target.get('base'):
                return 'модель/дополнительные обозначения'
            for field,label in (('ram','RAM'),('storage','накопитель'),('connectivity','подключение'),('anc','шумоподавление')):
                required=target.get(field) if target.get(field) is not None else official.get(field)
                if required is not None and probe.get(field)!=required:return label
            wanted=target.get('radio') or official.get('radio') or fact.get('radio')
            if kind=='smartphone' and not identity.radio_matches(wanted,probe.get('radio'),target['base']):
                return '4G/5G'
        return 'цвет не подтверждён'
    # Compare recognized physical RAM/storage against the official SKU as
    # well as the shop name. Missing RAM cannot confirm an explicitly sized
    # Android variant; do not borrow prices from 4/256 for 6/256.
    if kind in ('smartphone','tablet'):
        for field in ('ram','storage'):
            required=target.get(field) if target.get(field) is not None else official.get(field)
            if required is not None and a.get(field)!=required:
                return 'RAM' if field=='ram' else 'накопитель'
    # Unknown required SIM, year, storage, chipset etc cannot confirm purchase.
    # Product identity must match. Optional attributes (especially SIM) are
    # discriminators only when the candidate/catalog actually specifies them.
    # A supplier saying Nano-SIM must not be rejected just because an Android
    # catalog card omits SIM details; explicit eSIM/physical conflicts remain
    # disqualifying whenever both sides provide a value.
    for k in ('base','region','ram','storage','connectivity','anc'):
        left,right=a.get(k),target.get(k)
        if left is not None and right is not None and left!=right:
            return {'base':'модель/дополнительные обозначения','region':'регион','ram':'RAM','storage':'накопитель','connectivity':'подключение','anc':'шумоподавление'}[k]
    # For newly expanded categories never use an omitted required feature as a wildcard.
    if kind in ('tablet','headphones','watch'):
        for field,label in (('storage','накопитель'),('ram','RAM'),('connectivity','подключение'),('anc','шумоподавление')):
            required=target.get(field) if target.get(field) is not None else official.get(field)
            if required is not None and a.get(field)!=required:return label
        # Any additional model/edition/case-size/connector tokens must remain equal.
        if a['base']!=official['base']:return 'модель/комплектация каталога'
    # Per business rule, SIM is not a matching discriminator for non-Apple phones.
    # Apple SIM variants remain strict because they are distinct devices.
    if kind=='smartphone' and target['base'].startswith('apple iphone '):
        left,right=a.get('sim'),target.get('sim')
        if left is not None and right is not None and left!=right:
            return 'SIM'
    # Use the same missing-radio policy as the official catalog lookup.
    # The catalog can supply an explicit radio label absent in MobiStore.
    wanted=target.get('radio') or official.get('radio') or fact.get('radio')
    if kind=='smartphone':
        if wanted_nfc is not None:
            if observed_nfc is None:return 'NFC не указано у поставщика'
            if wanted_nfc!=observed_nfc:return 'NFC: другая версия'
        elif observed_nfc is not None and (observed_nfc is False or 'nfc' in fact) and observed_nfc!=fact.get('nfc'):
            return 'NFC: версия не подтверждена'
        if lookup.get('phone_radio_check') and not wanted:return '4G/5G карточки не подтверждено'
        if wanted=='5g' and a.get('radio') is None:return '4G/5G не указано'
    radio_ok=identity.radio_matches(wanted,a.get('radio'),target['base']) if kind=='smartphone' else cat.radio_compatible(wanted,a.get('radio'),kind,False,target.get('connectivity'))
    if not radio_ok:
        return '4G/5G'
    return None

def add_rejection_example(items,example,limit):
    def rank(x):
        reason=x.get('reason') or ''
        # Prefer the nearest variants among multi-reason tablet examples.
        if '; ' in reason:return 4+reason.count('; ')
        # A specific missing discriminator is more actionable than the first
        # broad prefix hit (which can be a different model).
        return 0 if reason.startswith(('NFC','4G/5G')) else 1 if reason in ('цвет','цвет не подтверждён','разные заводские цвета','отклонённое соответствие цвета') else 2 if reason in ('RAM','накопитель','регион','заводской код') else 3
    key=(example.get('supplier'),example.get('name'),example.get('reason'))
    if any((x.get('supplier'),x.get('name'),x.get('reason'))==key for x in items):return
    items.append(example)
    items.sort(key=rank)
    del items[limit:]

def verified_offer(row,model,color,category,lookup):
    return offer_mismatch(row,model,color,category,lookup) is None

def annotate(sheets, *, combined=False, job_id=None, exchange_rate=None):
    # Cache only within this pricing run; clear any previous-job data.
    _attrs_cached.cache_clear()
    _parse_cached.cache_clear()
    _color_candidates.cache_clear()
    samsung_tablet.read.cache_clear()
    redmagic_astra.attrs.cache_clear()
    try:
        return _annotate(sheets, combined=combined, job_id=job_id, exchange_rate=exchange_rate)
    finally:
        _attrs_cached.cache_clear()
        _parse_cached.cache_clear()
        _color_candidates.cache_clear()
        samsung_tablet.read.cache_clear()
        redmagic_astra.attrs.cache_clear()


def _annotate(sheets, *, combined=False, job_id=None, exchange_rate=None):
    from .store import connect
    from .learning import rule_keys, supplier_color, substitute_color, load_rules, obvious_conflict
    from .palette import suggestion_allowed
    from price_history import get_bsb_usd_sale_rate
    rows=[]
    lookups=[]
    results={}
    targets=set()
    # Do not mutate report rows until availability can assign its original
    # priorities and sort/move them. Results are keyed by row identity.
    for title,lines in sheets:
        if title in ('Можно добавить','Проверить') and lines:
            lookup_col=lines[0].index('Результат поиска в каталоге')
            for row in lines[1:]:
                lookup=row[lookup_col]
                results[id(row)]={'status':'unresolved_id'}
                if combined:
                    target=av.candidate_key(row[1],row[2])
                    if target:targets.add(av._freeze(target))
                if lookup.get('status')=='exact' and not identity.is_assisst(row[1],row[2],lookup.get('title')):
                    rows.append(row)
                    lookups.append(lookup)
                    results[id(row)]={'status':'no_offer'}
    phone_spec_stats={}
    if combined and job_id is not None:
        try:phone_spec_stats=phone_specs.enrich(rows,lookups,connect)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning('PHONE_SPECS failed: %s',type(exc).__name__)
    availability_index=av.AvailabilityIndex(targets) if combined else None
    rate=(exchange_rate if exchange_rate is not None else get_bsb_usd_sale_rate()) if rows else None
    rate_ok=bool(positive(rate))
    if not rate_ok:
        for row in rows:results[id(row)]={'status':'no_rate'}
    index=defaultdict(list)
    model_prefixes=ModelPrefixIndex()
    macbook_rows=defaultdict(set)
    macbook_articles=defaultdict(set)
    tablet_families=defaultdict(set)
    from . import bulk_procurement
    sampler=bulk_procurement.Samples() if combined and job_id is not None and bulk_procurement.enabled() else None
    sample_targets={}
    for i,row in enumerate(rows):
        if not rate_ok:continue
        if int(lookups[i].get('section_id') or 0) not in TARIFFS:
            results[id(row)]={'status':'no_tariff'}
            continue
        key=av.candidate_key(row[1],row[2])
        if key:index[key['model']].append((i,key))
        if sampler is not None:sample_targets[i]=key
        kind=cmp.category({'cat':row[0]})
        if kind=='laptop' and macbook.family(row[1]):
            info=lookups[i].get('macbook') or macbook.parse(row[1],row[2])
            if macbook.core_complete(info):macbook_rows[macbook.coarse(info)].add(i)
            if info and info.get('code'):macbook_articles[info['code']].add(i)
        if kind in ('smartphone','tablet','headphones','watch'):
            base=_attrs(cat.strip_color(row[1],row[2]),kind)['base']
            if kind=='tablet' and base in samsung_tablet.BASES:
                tablet_families[samsung_tablet.BASES[base]].add(i)
            # Exact model prefix is a discovery fallback, never approval evidence.
            prefixes={base}
            if kind=='tablet' and base in redmagic_astra.BASES:
                prefixes.update(redmagic_astra.BASES)
            if base.startswith(('apple iphone ','xiaomi redmi ','apple ipad ','apple airpods ','samsung galaxy ','tecno pova ')):
                prefixes.add(base.split(' ',1)[1])
            if base.startswith('samsung galaxy '):
                prefixes.add('samsung '+base.removeprefix('samsung galaxy '))
            if base.startswith('tecno pova '):
                prefixes.add(base.removeprefix('tecno '))
            for prefix in prefixes:
                if prefix and ' ' in prefix:
                    model_prefixes.add(prefix,i)
    # Load a stable snapshot once per sync, not once per price-list row.
    # Existing unit-test doubles may provide only connect().
    from . import store
    learned,denied=load_rules(store.learned_colors()) if rows and rate_ok and hasattr(store,'learned_colors') else ({},{})
    import os
    name_trial = None
    trial_stats = {}
    if combined and rows and rate_ok and os.getenv('ONLINER_NAME_SHADOW') == '1':
        try:
            from .name_shadow import NameShadow
            name_trial = NameShadow(rows, lookups, rate, learned)
        except Exception as exc:
            trial_stats = {'error': type(exc).__name__}
    color_suggestions=defaultdict(dict)
    best={}
    from . import retail_stock
    retail=defaultdict(dict)
    diagnostics=defaultdict(Counter)
    model_suppliers=defaultdict(set)
    confirmed=defaultdict(set)
    fast=defaultdict(set)
    eligible=defaultdict(set)
    rejection_reasons=defaultdict(Counter)
    rejection_examples=defaultdict(list)
    fast_rejections=defaultdict(Counter)
    fast_examples=defaultdict(list)
    fast_model_suppliers=defaultdict(set)
    confirmed_examples=defaultdict(dict)
    preliminary_rows=pricing_rows=0
    from .supplier_index import enabled as discovery_enabled
    from .supplier_prefilter import FilteredDiscovery
    model_keys=set(index)
    if combined:model_keys.update(availability_index.index)
    discovery=FilteredDiscovery(connect,active=combined and discovery_enabled(),
                                model_keys=model_keys,first_words=model_prefixes.first_words(),
                                include_macbooks=bool(macbook_rows),macbook_articles=macbook_articles,
                                tablet_platforms=samsung_tablet.required_platforms(tablet_families))
    progress=ScanProgress('SUPPLIER_SCAN' if combined else 'PRICING')
    # Even without a currency rate or exact IDs, availability must still run.
    if (combined and targets) or (rows and rate_ok):
        with discovery.stream() as cur:
            progress.report()
            for offer in cur:
                progress.tick()
                if not av.eligible_offer(offer):continue
                if name_trial is not None:
                    name_trial.observe(offer)
                key,normalized_names=discovery.get(offer,need_names=bool(rate_ok and rows))
                available=availability_index.add(key,offer['supplier_id']) if combined else False
                if available:preliminary_rows+=1
                if not rate_ok or not rows:
                    if available:progress.matched+=1
                    continue
                selected=dict(index.get(key['model'],())) if key else {}
                if macbook_rows or macbook_articles:
                    name=offer['original_name']
                    # SKU discovery is independent of family spelling or name position.
                    code=macbook.article(name)
                    for i in macbook_articles.get(code,()):
                        selected.setdefault(i,None)
                    if macbook.family(name):
                        mb=macbook.parse(name)
                        for i in macbook_rows.get(macbook.coarse(mb),()):
                            selected.setdefault(i,None)
                if tablet_families:
                    for family in samsung_tablet.code_families(offer['original_name']):
                        for i in tablet_families.get(family,()):
                            selected.setdefault(i,None)
                for normalized in normalized_names:
                    # Same ordered-subsequence discovery, indexed by first/second word.
                    for i in model_prefixes.find(normalized):
                        selected.setdefault(i,None)
                if available or selected:progress.matched += 1
                if not selected:continue
                pricing_rows+=1
                p=purchase(offer,rate)
                for i,target in selected.items():
                    row=rows[i]
                    # Use broad discovery here too; offer_mismatch is the
                    # authoritative RAM check and records its rejection reason.
                    # Model index is discovery only; strict verification below
                    # determines color, memory, region and network.
                    kind=cmp.category({'cat':row[0]})
                    if kind not in ('smartphone','tablet','headphones','watch') and not (kind=='laptop' and macbook.family(row[1])) and (not target or not key or not av.matches(target,key,check_ram=False)):continue
                    if kind=='smartphone' and identity.discovery_conflict(_attrs(cat.strip_color(row[1],row[2]),kind)['base'],offer['original_name']):continue
                    days=offer.get('delivery_workdays')
                    quick=days is not None and 0<=days<=2
                    if quick:fast_model_suppliers[i].add(offer['supplier_id'])
                    d=diagnostics[i]
                    d['matched_rows']+=1
                    model_suppliers[i].add(offer['supplier_id'])
                    lookup=lookups[i]
                    reason=offer_mismatch(offer,row[1],row[2],row[0],lookup,learned=learned) if learned or getattr(learned,"denied",None) or getattr(learned,"palettes",None) else offer_mismatch(offer,row[1],row[2],row[0],lookup)
                    if reason is not None:
                        d['variant']+=1
                        rejection_reasons[i].update(reason.split("; "))
                        if quick:
                            if sampler is not None and p:
                                sampler.add(i,reason,offer,key,sample_targets.get(i))
                            # Suggest only when changing the identified color alone
                            # makes the full, independent verifier succeed.
                            if p and reason in ('цвет','цвет не подтверждён','цвет или характеристики') and len(color_suggestions[i])<5:
                                keys=rule_keys(lookup,row[0],row[1],row[2],offer['supplier_id'])
                                alt=supplier_color(offer['original_name'])
                                suggestion_key=(offer['supplier_id'],alt)
                                if keys and alt and not obvious_conflict(row[2],alt) and suggestion_allowed(
                                    _attrs(cat.strip_color(row[1],row[2]),cmp.category({'cat':row[0]}))['base'],alt,row[2],
                                    getattr(learned,'palettes',{}).get(keys[-1][2:4],()) if keys[-1][0]=='family' else ()) and suggestion_key not in color_suggestions[i] and not any(alt in denied.get(k,()) for k in keys):
                                    changed=substitute_color(offer['original_name'],alt,row[2])
                                    if changed!=offer['original_name'] and offer_mismatch(dict(offer,original_name=changed),row[1],row[2],row[0],lookup) is None:
                                        color_suggestions[i][suggestion_key]={'color':alt,'name':offer['original_name'][:220],'supplier_id':offer['supplier_id'],
                                            'supplier':str(offer.get('supplier_name') or '')[:80],
                                            'days':days,'price':str(offer['price']),'currency':str(offer['currency'])}
                            fast_rejections[i].update(reason.split("; "))
                            add_rejection_example(fast_examples[i],{'name':str(offer['original_name'])[:180],'supplier':str(offer.get('supplier_name') or '')[:80],'reason':reason,'days':days,'price':str(offer['price']),'currency':str(offer['currency'])},3)
                        add_rejection_example(rejection_examples[i],{'name':str(offer['original_name'])[:220],'supplier':str(offer.get('supplier_name') or '')[:80],'reason':reason,'days':days,'price':str(offer['price']),'currency':str(offer['currency'])},5)
                        continue
                    confirmed[i].add(offer['supplier_id'])
                    days=offer.get('delivery_workdays')
                    sid=offer['supplier_id']
                    previous=confirmed_examples[i].get(sid)
                    if previous is None or (days is not None and (previous['days'] is None or days<previous['days'])):
                        confirmed_examples[i][sid]={'supplier':str(offer.get('supplier_name') or '')[:80],
                            'name':str(offer['original_name'])[:180], 'days':days,
                            'price':str(offer['price']), 'currency':str(offer['currency'])}
                    if days is None or not 0<=days<=2:
                        d['delivery']+=1
                        continue
                    fast[i].add(offer['supplier_id'])
                    if not p:
                        d['tax_or_price']+=1
                        continue
                    if retail_stock.is_retail(offer.get('supplier_name')):
                        # All ordinary supplier quotes take precedence. No HTTP
                        # calls inside the streaming database scan.
                        url=offer.get('source_url')
                        retail[i][(sid,url,offer['original_name'],str(offer['price']),offer['currency'])]=dict(offer)
                        continue
                    d['eligible']+=1
                    eligible[i].add(offer['supplier_id'])
                    if i not in best or (p['cost'],p['delivery_workdays'],str(p['supplier_id']))<(best[i]['cost'],best[i]['delivery_workdays'],str(best[i]['supplier_id'])):
                        best[i]=p
            progress.report(done=True)
    index_stats=discovery.finish()
    def apply_retail():
        """Resolve retail only after ordinary and manufacturer-assisted quotes."""
        checked={}
        gate=retail_stock.ScanGate()
        for i, offers in retail.items():
            row=rows[i]
            result=row[-1]
            if result.get('status')!='no_offer':continue
            choices=[]
            review=[]
            for offer in offers.values():
                k=(offer['supplier_id'],offer.get('source_url'),offer['original_name'],str(offer['price']),offer['currency'])
                if k not in checked:checked[k]=gate.check(offer)
                status=checked[k]
                if not status['ok']:
                    reason=status['reason']
                    diagnostics[i]['retail_stock']+=1
                    rejection_reasons[i][reason]+=1
                    fast_rejections[i][reason]+=1
                    example=dict(name=offer['original_name'][:180],supplier=offer['supplier_name'],
                        reason=reason,days=offer['delivery_workdays'],price=str(offer['price']),currency=offer['currency'])
                    if len(review)<8:
                        net=str(offer['supplier_name']).strip().casefold()
                        url=offer.get('source_url')
                        review.append(dict(example,url=url if retail_stock.valid_url(net,url) else None))
                    if len(fast_examples[i])<3:fast_examples[i].append(example)
                    if len(rejection_examples[i])<5:rejection_examples[i].append(example)
                    continue
                p=purchase(offer,rate)
                if p is None:continue
                p['retail_stock']=status
                q=quote(p,lookups[i]['section_id'],rate)
                if not q:continue
                diagnostics[i]['eligible']+=1
                eligible[i].add(offer['supplier_id'])
                choices.append((p['cost'],p['delivery_workdays'],str(p['supplier_id']),p['original_name'],q))
            result.update(diagnostics=dict(diagnostics[i]),rejection_reasons=dict(rejection_reasons[i]),
                          rejection_examples=rejection_examples[i],fast_rejection_reasons=dict(fast_rejections[i]),
                          fast_rejection_examples=fast_examples[i])
            if review:result['retail_review']=review
            if choices:
                result.update(min(choices,key=lambda x:x[:4])[-1])
                result['supplier_counts']['eligible']=len(eligible[i])
                result['color_suggestions']=[]
                result.pop('reason',None);result.pop('failure_stage',None)
            elif review:
                result['reason']='Закупка в А1/МТС: '+review[0]['reason']
        return dict(Counter(row[-1]['status'] for row in rows))

    for i,p in best.items():
        row=rows[i]
        results[id(row)]=quote(p,lookups[i]['section_id'],rate) or {'status':'no_offer'}
    for i,row in enumerate(rows):
        result=results[id(row)]
        if result['status'] in ('no_tariff','no_rate'):continue
        result['diagnostics']=dict(diagnostics[i])
        result['supplier_counts']={'model':len(model_suppliers[i]),'confirmed':len(confirmed[i]),'fast':len(fast[i]),'eligible':len(eligible[i])}
        result['rejection_reasons']=dict(rejection_reasons[i])
        result['rejection_examples']=rejection_examples[i]
        result['confirmed_examples']=sorted(confirmed_examples[i].values(),key=lambda x:(x['days'] is None,x['days'] if x['days'] is not None else 0,x['supplier']))[:10]
        result['fast_rejection_reasons']=dict(fast_rejections[i])
        result['fast_rejection_examples']=fast_examples[i]
        result['color_suggestions']=list(color_suggestions[i].values()) if result['status']=='no_offer' else []
        result['supplier_counts']['fast_model']=len(fast_model_suppliers[i])
        if result['status']=='no_offer':
            result['failure_stage']=('no_model' if not model_suppliers[i] else 'variant' if not confirmed[i] else 'delivery' if not fast[i] else 'tax_or_price')
    # Keep the existing report contract, including preliminary priorities,
    # strict counts for priced rows, and unresolved IDs with preliminary counts.
    availability_stats=av.apply_filter(sheets,availability_index.found,retain_missing=True) if combined else None
    confirmed_counts={id(row):len(confirmed[i]) for i,row in enumerate(rows)
                      if results[id(row)]['status'] not in ('no_tariff','no_rate')}
    for title,lines in sheets:
        if title not in ('Можно добавить','Проверить') or not lines:continue
        count_col=lines[0].index('Актуальных поставщиков')
        lines[0].append('Рекомендация цены')
        for row in lines[1:]:
            result=results[id(row)]
            if id(row) in confirmed_counts:
                if combined:
                    result['supplier_counts']['preliminary']=row[count_col]
                row[count_col]=confirmed_counts[id(row)]
            row.append(result)
    pricing_stats=dict(Counter(results[id(row)]['status'] for row in rows))
    if combined:
        scan_stats=progress.snapshot()
        shadow={}
        from . import procurement_shadow
        if procurement_shadow.enabled():
            try:
                from . import fact_procurement as fp
                verified={}
                shadow=procurement_shadow.run(sheets,rate,learned,connect,verified=verified)
                if fp.enabled():
                    suppliers={id(row):dict(model=model_suppliers[i],confirmed=confirmed[i],fast=fast[i],
                        eligible=eligible[i],fast_model=fast_model_suppliers[i]) for i,row in enumerate(rows)}
                    shadow['live']=fp.apply_verified(sheets,verified,suppliers)
                    if shadow['live'].get('priced'):
                        pricing_stats['no_offer']-=shadow['live']['priced']
                        if not pricing_stats['no_offer']:pricing_stats.pop('no_offer')
                        pricing_stats['ok']=pricing_stats.get('ok',0)+shadow['live']['priced']
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning('PROCUREMENT_SHADOW failed: %s',type(exc).__name__)
                shadow={'error':type(exc).__name__}
        pricing_stats=apply_retail()
        bulk={}
        if sampler is not None:
            try:
                sample_rows={id(row):sampler.get(i) for i,row in enumerate(rows) if row[-1].get('status')=='no_offer'}
                bulk=bulk_procurement.run(job_id,sheets,sample_rows,rate,connect)
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning('BULK_PROCUREMENT failed: %s',type(exc).__name__)
                bulk={'error':type(exc).__name__}
        if name_trial is not None:
            try:
                trial_stats = name_trial.summary()
                trial_stats['sql_filter'] = bool(index_stats.get('sql_filter'))
            except Exception as exc:
                trial_stats = {'error': type(exc).__name__}
        if trial_stats:
            scan_stats['name_shadow'] = trial_stats
        return {'availability':availability_stats,'pricing':pricing_stats,'procurement_shadow':shadow,'bulk_procurement':bulk,
                'supplier_index':index_stats,'phone_specs':phone_spec_stats,'supplier_scan':{**scan_stats,'passes':1 if progress.rows else 0,
                                 'preliminary_matched_rows':preliminary_rows,
                                 'pricing_candidate_rows':pricing_rows}}
    return apply_retail()
