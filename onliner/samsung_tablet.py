"""Conservative Samsung tablet identity from verified manufacturer model codes.

Only the listed full articles prove a color/memory combination. A platform
code proves model/network, never storage or color. Unknown regional suffixes
must be supported by explicit text; do not infer a SKU from its letters.
"""
import re
from functools import lru_cache
from . import comparison as cmp, product_identity as identity
from product_parser import parse_product

PLATFORMS = {
    'X400': ('s10 lite', 'wifi'), 'X406B': ('s10 lite', '5g'),
    'X820': ('s10 plus', 'wifi'), 'X826B': ('s10 plus', '5g'),
    'X730': ('s11', 'wifi'), 'X736B': ('s11', '5g'),
}
# Onliner directory uses the numeric 5G platform without its B suffix.
# These are exact short aliases, NOT a rule for arbitrary Samsung SKUs.
SHORT_PLATFORMS={'X406':'X406B','X826':'X826B','X736':'X736B'}
BASES = {'samsung galaxy tab '+family: family for family, _ in PLATFORMS.values()}
CODE = re.compile(r'(?<!\w)SM[\s-]?(X\d{3}[A-Z0-9]*)(?!\w)', re.I)
# Manufacturer's Romanian campaign lists, November 2025 and July 2025:
# https://images.samsung.com/is/content/samsung/assets/ro/terms-and-conditions/Regulament-Campanie-BMSM-Cross-Nov-Feb-2025-2026.pdf
# https://images.samsung.com/is/content/samsung/assets/ro/terms-and-conditions/Regulament-Campanie-BMSM-Cross-Iulie2025.pdf
# S10+ 512GB: https://images.samsung.com/is/content/samsung/assets/sk/akcie/members/Podrobne_pravidla_Bonus_Galaxy_Tab_S10.pdf
ARTICLES = {}
for platform, (family, network) in PLATFORMS.items():
    prefix = platform + ('N' if network == 'wifi' else '') + 'Z'
    colors = {'A':'gray', 'S':'silver'}
    if family == 's10 lite':
        colors['R'] = 'coral'
        capacities = {'P':(8,256), 'R':(6,128)}
    elif family == 's10 plus':
        capacities = {'R':(12,256),'P':(12,512)}
    else:
        capacities = {'P':(12,256),'R':(12,128),'T':(12,512)}
    for letter, shade in colors.items():
        for size, (ram, storage) in capacities.items():
            ARTICLES[prefix+letter+size+'EUE'] = (family,network,ram,storage,shade)
# Additional individually verified Samsung NL/IE product pages (EUB).
for code in ('X400NZSREUB','X400NZSPEUB','X400NZAPEUB','X820NZSREUB','X826BZAREUB','X730NZAPEUB','X730NZSPEUB'):
    ARTICLES[code] = ARTICLES[code[:-1]+'E']
# Individually verified Russian-market product pages on samsung.com/ru.
# CAU memory letters differ from EUE; never derive one suffix from another.
for code, cfg in {
    'X400NZSECAU':('s10 lite','wifi',8,256,'silver'),
    'X400NZAECAU':('s10 lite','wifi',8,256,'gray'),
    'X400NZRACAU':('s10 lite','wifi',6,128,'coral'),
    'X406BZSECAU':('s10 lite','5g',8,256,'silver'),
    'X406BZAECAU':('s10 lite','5g',8,256,'gray'),
    'X820NZSRCAU':('s10 plus','wifi',12,256,'silver'),
    'X820NZARCAU':('s10 plus','wifi',12,256,'gray'),
    'X736BZSECAU':('s11','5g',12,256,'silver'),
    'X736BZAECAU':('s11','5g',12,256,'gray'),
}.items():
    ARTICLES[code]=cfg


COLORS = {
    'gray': ('moonstone gray','moonstone grey','лунный серый','серый лунный камень','gray','grey','серый'),
    'silver': ('platinum silver','платиновый серебристый','серебристый платиновый','silver','серебристый','серебряный','серебро','серебристая'),
    'coral': ('coralred','coral red','коралловый','кораллово красный'),
}
# These terms describe distinct colors even when not offered in this palette.
OTHER = ('black','черный','white','белый','blue','синий','green','зеленый','pink','розовый','purple','фиолетовый','red','красный','gold','золотой','orange','оранжевый','graphite','графитовый')
TERMS = sorted([(term,shade) for shade,aliases in COLORS.items() for term in aliases]+[(term,term) for term in OTHER],key=lambda x:-len(x[0]))
FAMILY = re.compile(r'(?:(?:samsung )?(?:galaxy )?tab )(s10 lite|s10 plus|s11)\Z')
RAM_STORAGE = re.compile(r'(?<!\w)(\d+)\s*gb/(\d+)\s*gb(?!\w)')
STORAGE = re.compile(r'(?<!\w)(\d+)\s*gb(?!\w)')
NETWORK = re.compile(r'\b(?:wi\s*fi|5g|4g|lte|cellular|esim|nano sim)\b')
REGION = re.compile(r'\b(?:china|chinese|китай|китайская|китайский|cn)\b')
REGION_SUFFIX = re.compile(r'\b(?:ru|kz|ae|us|usa|eu|eac|ca|jp|hk|in|kr|uk|uae|глобальная версия|международная версия|европейская версия|китайская версия|китайский|китай|china|chinese|cn|global|international)\b')

def platform(code):
    """Match exact short models or their documented full-code structure."""
    if code in SHORT_PLATFORMS:return SHORT_PLATFORMS[code]
    for p in PLATFORMS:
        if code==p or (PLATFORMS[p][1]=='wifi' and code==p+'N'):
            return p
        prefix=p+('NZ' if PLATFORMS[p][1]=='wifi' else 'Z')
        if code.startswith(prefix) and len(code)==len(prefix)+5:
            return p
    return None

def short_code(code,p):
    return code in (p,p+'N') or SHORT_PLATFORMS.get(code)==p

def required_platforms(families):
    canonical={p for p,(family,_) in PLATFORMS.items() if family in families}
    return canonical|{alias for alias,p in SHORT_PLATFORMS.items() if p in canonical}

def code_families(name):
    name=str(name or '')
    if 'sm' not in name.lower():return set()
    return {PLATFORMS[p][0] for code in CODE.findall(name) if (p:=platform(code.upper()))}

def shade(value):
    return next((v for t,v in TERMS if cmp.nrm(value)==t),None)

@lru_cache(maxsize=8192)
def read(name):
    raw=str(name or '')
    codes=set(c.upper() for c in CODE.findall(raw))
    parts={p for code in codes if (p:=platform(code))}
    full={code for code in codes if code in ARTICLES}
    facts={ARTICLES[code] for code in full}
    errors=[]
    long_codes={c for c in codes if (p:=platform(c)) and not short_code(c,p)}
    if len(long_codes)>1 or len(parts)>1 or len(facts)>1:
        errors.append('заводской код: противоречие')
    if codes and (not parts or any(platform(c) is None for c in codes)):
        errors.append('заводской код не подтверждён')
    fact=next(iter(facts)) if len(facts)==1 else None
    plat=PLATFORMS[next(iter(parts))] if len(parts)==1 else None
    s=CODE.sub(' ',raw)
    s=re.sub(r'(?i)\bwi[\s-]*fi\s*\+\s*cellular\b','cellular',s)
    s=re.sub(r'(?i)^\s*samsung\s+(?:планшет|tablet)\s+(?=samsung\b)','',s)
    s=identity.normalize_device_name(s,'tablet')
    s=cmp.nrm(s)
    color_hits=set()
    for term,color in TERMS:
        s,n=re.subn(r'(?<!\w)'+re.escape(term)+r'(?!\w)',' ',s)
        if n:color_hits.add(color)
    if len(color_hits)>1:errors.append('цвет: противоречие')
    color=next(iter(color_hits)) if len(color_hits)==1 else None
    networks=set()
    for hit in NETWORK.findall(s):
        networks.add('wifi' if hit.startswith('wi') else '5g' if hit=='5g' else '4g' if hit in ('4g','lte') else 'cellular')
    s=NETWORK.sub(' ',s)
    if '5g' in networks or '4g' in networks:networks.discard('cellular')
    if len(networks)>1:errors.append('подключение: противоречие')
    network=next(iter(networks)) if len(networks)==1 else None
    pairs={(int(r),int(d)) for r,d in RAM_STORAGE.findall(s)}
    s=RAM_STORAGE.sub(' ',s)
    storage_values={int(x) for x in STORAGE.findall(s)}
    s=STORAGE.sub(' ',s)
    if len(pairs)>1 or len(storage_values)>1 or (pairs and storage_values and {d for _,d in pairs}!=storage_values):
        errors.append('память: противоречие')
    ram,storage=next(iter(pairs)) if len(pairs)==1 else (None,next(iter(storage_values)) if len(storage_values)==1 else None)
    region='china' if REGION.search(s) else 'global'
    # Remove known region tags only as complete terms, not model text.
    s=' '.join(REGION_SUFFIX.sub(' ',s).split())
    fm=FAMILY.fullmatch(s)
    family=fm.group(1) if fm else None
    if not family and not (s in ('','samsung') and fact):
        errors.append('модель/дополнительные обозначения')
    if plat:
        if family and family!=plat[0]:errors.append('модель: противоречие артикула')
        if network and network!=plat[1] and not (network=='cellular' and plat[1]=='5g'):
            errors.append('подключение: противоречие артикула')
        family=family or plat[0]
        network=plat[1]
    if fact:
        if ram is not None and ram!=fact[2]:errors.append('RAM: противоречие артикула')
        if storage is not None and storage!=fact[3]:errors.append('накопитель: противоречие артикула')
        ram,storage=fact[2:4]
        # Only a verified full article can override ONE supplier color label.
        color=fact[4]
    return family,network,ram,storage,color,region,tuple(errors)

def mismatch(model,color,lookup,name):
    """Return all independent reasons; only exact catalog cards reach here."""
    title=lookup.get('title') or ''
    target=read(model+' '+color)
    card=read(title)
    errors=[]
    # Card and shop must identify the same device. Never learn facts from a
    # supplier to fill a missing required identity on a catalog card.
    expected=[]
    for i,reason in enumerate(('модель','подключение','RAM','накопитель','цвет')):
        a,b=target[i],card[i]
        if a is not None and b is not None and a!=b:errors.append(reason+': противоречие карточки')
        value=a if a is not None else b
        if value is None:errors.append(reason+' карточки не подтверждён')
        expected.append(value)
    if target[5]!=card[5]:errors.append('регион: противоречие карточки')
    if target[6] or card[6]:errors.extend('карточка: '+x for x in (*target[6],*card[6]))
    if expected[4]!=shade(color):errors.append('цвет: противоречие карточки')
    if expected[1] not in ('wifi','5g'):errors.append('подключение карточки не подтверждено')
    if errors:return '; '.join(dict.fromkeys(errors))
    p=parse_product(name)
    if p.get('warnings'):return 'неоднозначные характеристики'
    if p.get('is_accessory') or p.get('product_role') in ('accessory','component') or set(p.get('condition') or ()) & {'used','refurbished','activated','as_is'}:
        return 'состояние или тип товара'
    actual=read(name)
    errors=list(actual[6])
    # If both sides explicitly specify different full articles, only
    # documented identical configurations permit ignoring a market suffix.
    def full_codes(value):
        return {c for c in (x.upper() for x in CODE.findall(value))
                if (p:=platform(c)) and not short_code(c,p)}
    expected_codes=full_codes(model+' '+title)
    actual_codes=full_codes(name)
    if expected_codes and actual_codes and expected_codes.isdisjoint(actual_codes):
        observed_facts={ARTICLES.get(c) for c in actual_codes}
        expected_facts={ARTICLES.get(c) for c in expected_codes}
        if None in observed_facts or observed_facts!=expected_facts:
            errors.append('заводской код отличается')

    labels=('модель','подключение Wi-Fi/5G','RAM','накопитель','цвет')
    for i,(wanted,observed) in enumerate(zip(expected,actual)):
        if wanted!=observed:
            errors.append(('цвет не подтверждён' if observed is None else 'разные заводские цвета') if i==4 else labels[i]+(' не подтверждено' if observed is None else ' отличается'))
    if actual[5]!=target[5]:errors.append('регион')
    return '; '.join(dict.fromkeys(errors)) if errors else None
