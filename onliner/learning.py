"""Color vocabulary and reviewed supplier/model-scoped aliases; no automatic approvals."""
import re
from functools import lru_cache
from . import comparison as cmp
from .finish_names import TRANSLATIONS
from product_parser import COLORS, PIXEL_MOONSTONE

def scope(lookup,category,model,color):
    pid=str((lookup or {}).get('product_id') or '')
    if (lookup or {}).get('status')!='exact' or not pid.isdigit() or not color:
        return None
    return (pid,cmp.nrm(category),cmp.nrm(model),cmp.nrm(color))

# Distinctive spelling/abbreviation aliases for named finishes, not broad
# color substitutions. Applied automatically only inside a known model palette.
FINISH_ALIASES = {
    'desert titanium': ('desert', 'десерт', 'дезерт', 'десерт титан', 'дезерт титан'),
    'natural titanium': ('natural', 'натурал', 'натуральный титан'),
}


def finish_aliases(group):
    return tuple(dict.fromkeys((*group, *(a for key in group for a in FINISH_ALIASES.get(key, ())))))


@lru_cache(maxsize=4096)
def _family(category, model, color, title):
    from . import catalog_lookup as cat
    kind = cmp.category({'cat':category})
    if kind != 'smartphone':
        return None
    target = cat.attrs(cat.strip_color(model,color),kind)
    brand = cmp.nrm(model).split()[0] if cmp.nrm(model) else ''
    catalog_model,_ = cat.catalog_name(brand,title)
    official = cat.attrs(catalog_model,kind,source='catalog')
    base = target.get('base')
    if not base or base != official.get('base'):
        return None
    # Storage/RAM/SIM are not part of this color scope. Keep radio and region:
    # distinct network/market editions may have distinct palettes.
    # NFC editions do not share learned colors with an unlabelled edition.
    if target.get('nfc') is False:base+=' без nfc'
    elif target.get('nfc') is True:base+=' nfc'
    return '|'.join((base, str(official.get('radio') or target.get('radio') or ''),
                     str(official.get('region') or target.get('region') or '')))


def family_scope(lookup,category,model,color,supplier_id):
    if not scope(lookup,category,model,color) or not str(supplier_id or '').isdigit():
        return None
    family = _family(category,model,color,str(lookup.get('title') or ''))
    if not family:
        return None
    from .phone_specs import facts
    evidence=facts(lookup)
    base,radio,region=family.split('|')
    if not radio and evidence.get('radio'):radio=evidence['radio']
    return ('family',int(supplier_id),cmp.nrm(category),'|'.join((base,radio,region)),cmp.nrm(color))


def rule_keys(lookup,category,model,color,supplier_id):
    return tuple(k for k in (scope(lookup,category,model,color),
                             family_scope(lookup,category,model,color,supplier_id)) if k)


# Real supplier IDs are positive. Zero denotes an explicit model-wide decision.
def all_suppliers(key):
    return ('family',0,*key[2:])


class AcceptedRules(dict):
    """Keep negative decisions available when resolving broader aliases."""


def aliases_for(rules,lookup,category,model,color,supplier_id, *, excluded=None):
    keys = rule_keys(lookup,category,model,color,supplier_id)
    exact = set().union(*(rules.get(k,()) for k in keys))
    denied = getattr(rules,'denied',{})
    blocked = set().union(*(denied.get(k,()) for k in keys))
    if keys and keys[-1][0]=='family':
        local=keys[-1]
        broad=all_suppliers(local)
        exact.update(rules.get(broad,()))
        from .palette import VERIFIED, index, relation
        base=local[3].split('|')[0]
        extra=getattr(rules,'palettes',{}).get(local[2:4],())
        names=index(base,extra)
        if local[-1] in names:
            exact.update(a for a in names if a!=local[-1] and
                         relation(base,a,local[-1],extra)=='verified' and not obvious_conflict(a,local[-1]))
        blocked.update(a for a in exact if relation(base,a,local[-1],extra)=='conflict')
        if local[3].endswith('|global'):
            exact.update(a for (m,a),c in VERIFIED.items() if m==base and c==local[-1])
        blocked.update(denied.get(broad,()))
        for key in (local,broad,keys[0]):
            other=getattr(rules,'targets',{}).get(key[:-1],{})
            blocked.update(alias for alias,colors in other.items() if colors != {key[-1]})
    if excluded is not None:
        excluded.update(blocked)
    return exact-blocked


@lru_cache(maxsize=32768)
def supplier_color(name, extra=()):
    """Return one unambiguous explicit color token; prefer longer phrases."""
    s=cmp.nrm(name)
    hits=[]
    for term in _terms(extra):
        if not term or term not in s:continue
        for match in re.finditer(r'(?<!\w)'+re.escape(term)+r'(?!\w)',s):
            if not any(match.start()<end and match.end()>start for start,end,_ in hits):
                hits.append((match.start(),match.end(),term))
    return hits[0][2] if len(hits)==1 else None

def substitute_color(name,old,new):
    # Preserve flags and punctuation; replace only a literal color spelling.
    if not old or not new:return name
    # Match whitespace/hyphen spelling differences, not arbitrary text.
    pat=r'(?<!\w)'+r'[\s-]+'.join(re.escape(x).replace('е','[её]') for x in old.split())+r'(?!\w)'
    matches=list(re.finditer(pat,name,re.I))
    if len(matches)!=1:return name
    m=matches[0]
    return name[:m.start()]+new+name[m.end():]

def load_rules(rows):
    accepted,denied=AcceptedRules(),{}
    accepted.targets={}
    accepted.palettes={}
    accepted.denied=denied
    for r in rows:
        if 'colors' in r:
            accepted.palettes[(r['category'],r['family'])]=tuple(r['colors'])
            continue
        if r.get('family') is not None:
            key=('family',int(r['supplier_id']),r['category'],r['family'],r['shop_color'])
        else:
            key=tuple(r[k] for k in ('product_id','category','model','shop_color'))
        if r['accepted']:
            accepted.targets.setdefault(key[:-1],{}).setdefault(r['supplier_color'],set()).add(key[-1])
        if obvious_conflict(r['shop_color'],r['supplier_color']):
            denied.setdefault(key,set()).add(r['supplier_color'])
            continue
        (accepted if r['accepted'] else denied).setdefault(key,set()).add(r['supplier_color'])
    return accepted,denied

# Unambiguous everyday color terms only. Marketing shades are deliberately
# not mapped to broad families here: they may represent different factory SKUs.
BASIC_COLORS = {
    'black': ('black','blk','черный','черная','черное','чорний'),
    'white': ('white','белый','белая','белое','білий'),
    'green': ('green','зеленый','зеленая','зеленое','зелений'),
    'blue': ('blue','синий','синяя','синее','синій'),
    'light_blue': ('light blue','sky blue','голубой','голубая'),
    'red': ('red','красный','красная','червоний'),
    'orange': ('orange','оранжевый','оранжевая'),
    'yellow': ('yellow','желтый','желтая'),
    'pink': ('pink','розовый','розовая'),
    'purple': ('purple','фиолетовый','фиолетовая'),
    'lilac': ('lilac','сиреневый','сиреневая'),
    'gray': ('gray','grey','серый','серая','сірий'),
    'silver': ('silver','серебристый','серебристая'),
    'gold': ('gold','золотой','золотистый','золотая'),
    'brown': ('brown','коричневый','коричневая','коричнивый'),
    'beige': ('beige','бежевый','бежевая'),
    'teal': ('teal','бирюзовый','бирюзовая'),
    'ultramarine': ('ultramarine','ультрамарин'),
    'natural_titanium': ('natural titanium','природный титан', *FINISH_ALIASES['natural titanium']),
    'desert_titanium': ('desert titanium','пустынный титан', *FINISH_ALIASES['desert titanium']),
    'black_titanium': ('black titanium','черный титан'),
    'white_titanium': ('white titanium','белый титан'),
    'blue_titanium': ('blue titanium','синий титан'),
    'burgundy': ('burgundy','бордовый','бордовая'),
    'obsidian': ('obsidian','обсидиан'),
    'moonstone': ('moonstone','лунный камень'),
    'graphite': ('graphite','графитовый','графитовый серый','графит'),
}
_BASIC_LOOKUP = {cmp.nrm(alias):key for key,aliases in BASIC_COLORS.items() for alias in aliases}

# Model-scoped translations are applied only by pricing. Here the vocabulary
# can veto conflicting decisions; sharing a family is never approval.
for _palette in TRANSLATIONS.values():
    for _original, _localized in _palette.items():
        _group = _BASIC_LOOKUP.get(_original, _original)
        _BASIC_LOOKUP.setdefault(_original, _group)
        _BASIC_LOOKUP.setdefault(_localized, _group)
_BASIC_LOOKUP['лавандовый'] = 'lavender'


def obvious_conflict(first,second):
    a,b=_BASIC_LOOKUP.get(cmp.nrm(first)),_BASIC_LOOKUP.get(cmp.nrm(second))
    # Adjacent shades may be synonyms of one factory color; leave those for review.
    neighboring=({'blue','light_blue'},{'purple','lilac'},{'gray','silver'},{'gold','beige'})
    neighboring += ({'teal','green'},{'teal','blue'},{'teal','light_blue'},{'ultramarine','blue'},{'ultramarine','purple'},{'black_titanium','black'},{'white_titanium','white'},{'blue_titanium','blue'},{'natural_titanium','gray'},{'natural_titanium','silver'},{'desert_titanium','gold'},{'desert_titanium','beige'},{'desert_titanium','brown'},{'burgundy','red'},{'obsidian','black'},{'moonstone','gray'},{'moonstone','blue'},{'graphite','gray'},{'graphite','black'})
    return bool(a and b and a!=b and {a,b} not in neighboring)


@lru_cache(maxsize=1024)
def _terms(extra):
    terms={cmp.nrm(x) for _,aliases in COLORS for x in aliases}
    terms.update(cmp.COLOR_ALIAS)
    terms.update(PIXEL_MOONSTONE)
    terms.update(_BASIC_LOOKUP)
    terms.update(a for aliases in FINISH_ALIASES.values() for a in aliases)
    terms.update(extra)
    return sorted(terms,key=lambda x:(-len(x),x))
