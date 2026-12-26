"""Shared, conservative smartphone identity rules for Onliner review.

No fuzzy match is sufficient to approve a product or a supplier price.
The legacy comparison parser remains responsible for non-phone categories.
"""
import re
from difflib import SequenceMatcher

# Owner-confirmed model-specific color synonyms. Redmi 17 is scoped to 4G.
MODEL_COLORS = {
    'poco x8': {'fiery orange': 'оранжевый'},
    'google pixel 10 pro fold': {'moonstone': 'лунный камень', 'moon stone': 'лунный камень',
                                 'лунный камень': 'лунный камень'},
    'apple iphone duo': {'серебристый': 'звездный белый', 'темно синий': 'ночное небо'},
    'honor 600': {'белое золото': 'бежевый'},
    'honor magic8 pro': {'золотой рассвет': 'золотистый', 'небесная лазурь': 'голубой',
                         'черный бархат': 'черный'},
}

def is_assisst(*values):
    """Supplier marker for second-hand stock, never a new-product offer."""
    return any("assisst" in str(value or "").casefold() for value in values)

def normalize_name(name):
    """Normalize memory spelling and known brand prefixes without losing tiers."""
    s = str(name or '')
    # Leading product-type labels are not part of a model.
    s = re.sub(r'(?i)^\s*(?:смартфон|smartphone|мобильный телефон|mobile phone)\s*[:\-]?\s+(?=\w)', '', s)
    s = re.sub(r'(?i)^\s*xiaomi\s+(?=poco\b)', '', s)
    s = re.sub(r'(?i)^\s*(?=redmi\b)', 'Xiaomi ', s)
    s = re.sub(r'(?i)\b(?:4g\s*/\s*lte|lte)\b', '4G', s)
    # Normalize explicit brand + unambiguous phone family, not arbitrary SKU codes.
    s=re.sub(r'(?i)^samsung\s+(?=(?:[asmf]\d{2}(?:e|s)?\b|z\s+(?:flip|fold)\b))','Samsung Galaxy ',s)
    s=re.sub(r'(?i)^(?=pova\s+\d+\b)','Tecno ',s)
    # POVA 6 and POVA 6 Neo retain distinct names; never strip Neo or 5G.
    s=re.sub(r'(?i)^tecno\s+pova\s*(?=\d)','Tecno Pova ',s)
    # Samsung short factory code is recognized only inside a Samsung title,
    # and only in parentheses or as an explicitly labelled SM code.
    if re.match(r'(?i)^samsung\b',s):
        s=re.sub(r'(?i)\(\s*([asmf]\d{3}[a-z][a-z0-9]*)\s*\)',r'(SM-\1)',s)
    # Restrict bare capacity pairs to familiar RAM and storage values.
    pair = r'(?<![\w.])(4|6|8|12|16|18|24|32|48|64|96)(?:\s*(?:gb|гб|g)?\s*[/+]\s*|\s*(?:gb|гб|g)\s+)\s*(64|128|256|512|1024|2048)\s*(?:gb|гб|g)?(?![\w.])'
    s=re.sub(pair, lambda m: f'{m[1]}GB/{m[2]}GB', s, flags=re.I)
    tb=r'(?<![\w.])(4|6|8|12|16|18|24|32|48|64|96)\s*(?:gb|гб|g)?\s*[/+]\s*(1|2|4)\s*(?:tb|тб)(?!\w)'
    return re.sub(tb,lambda m:f'{m[1]}GB/{m[2]}TB',s,flags=re.I)

def smartphone_fields(attrs):
    """Canonical identity; Android SIM is descriptive, not a SKU discriminator."""
    a = dict(attrs)
    base = a.get('base', '')
    if base.startswith('xiaomi poco '):
        base = base[len('xiaomi '):]
    if base.startswith('redmi '):
        base = 'xiaomi ' + base
    a['base'] = base
    if not base.startswith('apple iphone '):
        a['sim'] = None
    return a

def color_key(base, color, radio=None):
    from . import comparison as cmp
    key = cmp.color_key(color, cmp.get_aliases(None))
    key = cmp.COLOR_ALIAS.get(key, key)
    if base == 'xiaomi redmi 17' and radio == '4g' and key in ('синий', 'темно синий', 'dark blue', 'navy blue'):
        return 'синий'
    return MODEL_COLORS.get(base, {}).get(key, key)

def color_matches(base, first, second, first_radio=None, second_radio=None):
    # The unlabelled directory title is the 4G convention, never a 5G match.
    scope = '4g' if '4g' in (first_radio, second_radio) and '5g' not in (first_radio, second_radio) else None
    a, b = color_key(base, first, scope), color_key(base, second, scope)
    return bool(a and b and a == b)

def radio_matches(first, second, base):
    if first == second:
        return True
    if first and second:
        return False
    return not base.startswith('apple iphone ') and '5g' not in (first, second)

def near_model(first, second):
    """Diagnostics only; never used to assign an ID or price."""
    if not first or not second:
        return False
    # Do not let a shared manufacturer dominate similarity.
    from . import comparison as cmp
    if cmp.model_family(first) != cmp.model_family(second):
        return False
    numbers = lambda s: re.findall(r'\d+', s)
    if numbers(first) != numbers(second):
        return False
    return SequenceMatcher(None, first, second).ratio() >= .78

def likely_color(base, first, second):
    """Unverified color suggestions are never exact matches."""
    return base == 'xiaomi redmi 17' and {
        color_key(base, first), color_key(base, second)
    } == {'синий', 'темно синий'}


# Category labels are removable only at the beginning of a device title.
CATEGORY_PREFIXES=r'(?:беспроводные наушники|проводные наушники|наушники|гарнитура|wireless headphones|headphones|earbuds|headset|планшетный компьютер|планшет|tablet|умные часы|смарт часы|смарт-часы|smartwatch|smart watch|фитнес браслет|фитнес-браслет|fitness tracker)'

def normalize_device_name(name,kind=None):
    s=str(name or '').strip()
    if kind in (None,'headphones','tablet','watch'):
        s=re.sub(r'(?i)^'+CATEGORY_PREFIXES+r'\s*[:\-]?\s+(?=\w)','',s)
    # Brand omitted only for these unambiguous product families.
    if kind in (None,'headphones','tablet','watch'):
        s=re.sub(r'(?i)^(?=(?:airpods|ipad|apple watch)\b)',lambda m:'' if s.lower().startswith('apple ') else 'Apple ',s) if not s.lower().startswith('apple watch') else s
        s=re.sub(r'(?i)^(?=galaxy\s+(?:tab|buds|watch)\b)','Samsung ',s)
    if kind in (None,'tablet','headphones','watch'):
        s=re.sub(r'(?i)^samsung\s+(?=(?:tab|buds|watch)\b)','Samsung Galaxy ',s)
    if kind=='tablet':
        s=normalize_name(s)
    if kind=='smartphone':
        s=normalize_name(s)
    return s


def factory_codes(name):
    """Recognize Samsung device codes, not arbitrary supplier SKU strings."""
    s=normalize_name(name)
    return frozenset('sm'+m.lower() for m in re.findall(
        r'(?i)(?<!\w)sm[\s-]?([a-z]\d{3,5}[a-z0-9]*)(?!\w)',s))

def conflicting_codes(first,second):
    a,b=factory_codes(first),factory_codes(second)
    return bool(a and b and a.isdisjoint(b))

def discovery_conflict(base,name):
    """Reject explicit different model families/tiers before variant comparison."""
    from . import comparison as cmp
    s=cmp.nrm(normalize_name(normalize_device_name(name)))
    # These families have an explicit, stable model token immediately after brand.
    pattern=r'^(?:xiaomi )?redmi (?:note )?\d+[a-z]?(?: (?:pro plus|pro|plus|ultra))?\b'
    a,b=re.match(pattern,base),re.match(pattern,s)
    if a and b:
        return a.group().removeprefix('xiaomi ')!=b.group().removeprefix('xiaomi ')
    return False


def excluded_iphone(name):
    """Assortment policy: only iPhone 15 and later (plus unnumbered Air)."""
    s=str(name or '').strip()
    m=re.match(r'(?i)^(?:apple\s+)?iphone\s+(\d+)(?!\d)',s)
    if m:return int(m.group(1))<15
    return bool(re.match(r'(?i)^(?:apple\s+)?iphone\s+(?:se|x[rs]?|[2345][cs]?)(?:\b|$)',s))

# Literal bilingual names, scoped to a specific iPhone family. No broad
# equivalence between factory colors (e.g. natural and desert titanium).
IPHONE_SHADE_GROUPS={
    'iphone 16': (('teal','бирюзовый'),('ultramarine','ультрамарин')),
    'iphone 16 plus': (('teal','бирюзовый'),('ultramarine','ультрамарин')),
    'iphone 15 pro': (('natural titanium','природный титан'),('black titanium','черный титан'),('white titanium','белый титан'),('blue titanium','синий титан')),
    'iphone 15 pro max': (('natural titanium','природный титан'),('black titanium','черный титан'),('white titanium','белый титан'),('blue titanium','синий титан')),
    'iphone 16 pro': (('natural titanium','природный титан'),('desert titanium','пустынный титан'),('black titanium','черный титан'),('white titanium','белый титан')),
    'iphone 16 pro max': (('natural titanium','природный титан'),('desert titanium','пустынный титан'),('black titanium','черный титан'),('white titanium','белый титан')),
}
def iphone_shade(model,color,name):
    from . import comparison as cmp
    family=re.match(r'iphone \d+(?: pro max| pro| plus)?\b',cmp.nrm(model).removeprefix('apple '))
    if not family:return None
    from .learning import finish_aliases, supplier_color
    groups=tuple(finish_aliases(group) for group in IPHONE_SHADE_GROUPS.get(family.group(),()))
    normalized=cmp.nrm(color)
    target=next((group for group in groups if normalized in group),None)
    if not target:return None
    s=cmp.nrm(name)
    hits=[group for group in groups if any(re.search(r'(?<!\w)'+re.escape(alias)+r'(?!\w)',s) for alias in group)]
    if hits:
        # A named finish plus a second distinct color is ambiguous, not exact.
        return hits==[target] and supplier_color(name) in target
    # Explicit basic color may not stand in for a distinct named finish.
    return None
