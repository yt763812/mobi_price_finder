"""Exact REDMAGIC Astra 2 global Wi-Fi tablet identity.

Manufacturer: https://global.redmagic.gg/pages/redmagic-astra-2-gaming-tablet-specs/
Only 12/256 and 16/512, Starfrost (Silver) and Eclipse (Black).
Do not conflate an Astra, Astra 2, smartphone or accessory.
"""
import re
from functools import lru_cache
from . import comparison as cmp, product_identity as identity
from product_parser import parse_product

BASES={'nubia redmagic astra 2','redmagic astra 2'}
COLORS={'starfrost':'silver','silver':'silver','серебристый':'silver',
        'eclipse':'black','black':'black','черный':'black'}
PAIR=re.compile(r'(?<!\w)(\d+)\s*(?:gb)?\s*/\s*(\d+)\s*gb(?!\w)')
ONE=re.compile(r'(?<!\w)(\d+)\s*gb(?!\w)')
NETWORK=re.compile(r'\b(?:wi\s*fi|5g|4g|lte|cellular|esim|nano sim)\b')
REGION=re.compile(r'\b(?:международная версия|глобальная версия|глобальный|global|international|eu|ru|kz|us|usa|eac|hk|ae|china|cn|китайская версия|китай)\b')

@lru_cache(maxsize=2048)
def attrs(name):
    s=cmp.nrm(identity.normalize_device_name(name,'tablet'))
    errors=[]
    # Full name must identify this exact tablet; arbitrary residual tokens
    # (bundles, accessories, other generations) never silently disappear.
    colors=set()
    for alias,shade in COLORS.items():
        s,n=re.subn(r'(?<!\w)'+re.escape(alias)+r'(?!\w)',' ',s)
        if n:colors.add(shade)
    if len(colors)>1:errors.append('цвет: противоречие')
    shade=next(iter(colors)) if len(colors)==1 else None
    if any(not x.startswith('wi') for x in NETWORK.findall(s)):errors.append('подключение Wi-Fi/5G отличается')
    s=NETWORK.sub(' ',s)
    # Supplier writes ROM before RAM, with explicit GB on both values.
    pairs=[tuple(map(int,p)) for p in PAIR.findall(s)]
    s=PAIR.sub(' ',s)
    singles=[int(x) for x in ONE.findall(s)]
    s=ONE.sub(' ',s)
    mem=None
    if len(pairs)==1 and not singles:mem=pairs[0]
    elif not pairs and len(singles)==2:
        ram=[v for v in singles if v in (12,16)]
        disk=[v for v in singles if v in (256,512)]
        if len(ram)==len(disk)==1:mem=(ram[0],disk[0])
    if (pairs or singles) and mem not in ((12,256),(16,512)):
        errors.append('память: другая или неоднозначная конфигурация')
    # No Chinese edition may borrow prices from the official global card.
    if re.search(r'\b(?:china|cn|китайская версия|китай)\b',s):errors.append('регион')
    s=' '.join(REGION.sub(' ',s).split())
    if s not in BASES:errors.append('модель/дополнительные обозначения')
    return mem,shade,tuple(errors)

def mismatch(model,color,lookup,name):
    target=attrs(model+' '+color)
    card=attrs(lookup.get('title') or '')
    if target[2] or card[2] or target[0] is None or card[0] is None or target[0]!=card[0] or target[1] is None or target[1]!=card[1]:
        return 'характеристики карточки Astra 2 не подтверждены'
    p=parse_product(name)
    if identity.is_assisst(name) or p.get('warnings') or p.get('is_accessory') or p.get('product_role') in ('accessory','component') or set(p.get('condition') or ())&{'used','refurbished','activated','as_is'}:
        return 'состояние или тип товара'
    actual=attrs(name)
    errors=list(actual[2])
    if actual[0]!=target[0]:errors.append('память не подтверждена' if actual[0] is None else 'RAM/накопитель отличается')
    if actual[1]!=target[1]:errors.append('цвет не подтверждён' if actual[1] is None else 'разные заводские цвета')
    return '; '.join(dict.fromkeys(errors)) if errors else None
