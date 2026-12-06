"""Conservative, productId-scoped color learning; no automatic approvals."""
import re
from . import comparison as cmp
from product_parser import COLORS

def scope(lookup,category,model,color):
    pid=str((lookup or {}).get('product_id') or '')
    if (lookup or {}).get('status')!='exact' or not pid.isdigit() or not color:
        return None
    return (pid,cmp.nrm(category),cmp.nrm(model),cmp.nrm(color))

def supplier_color(name):
    """Return one unambiguous explicit color token; prefer longer phrases."""
    s=cmp.nrm(name)
    hits=[]
    terms={cmp.nrm(x) for _,aliases in COLORS for x in aliases}
    terms.update(cmp.COLOR_ALIAS)
    for term in sorted(terms,key=lambda x:(-len(x),x)):
        if not term:continue
        for match in re.finditer(r'(?<!\w)'+re.escape(term)+r'(?!\w)',s):
            if not any(match.start()<end and match.end()>start for start,end,_ in hits):
                hits.append((match.start(),match.end(),term))
    return hits[0][2] if len(hits)==1 else None

def substitute_color(name,old,new):
    # Preserve flags and punctuation; replace only a literal color spelling.
    if not old or not new:return name
    # Match whitespace/hyphen spelling differences, not arbitrary text.
    pat=r'(?<!\w)'+r'[\s-]+'.join(re.escape(x) for x in old.split())+r'(?!\w)'
    matches=list(re.finditer(pat,name,re.I))
    if len(matches)!=1:return name
    m=matches[0]
    return name[:m.start()]+new+name[m.end():]

def load_rules(rows):
    accepted,denied={},{}
    for r in rows:
        key=tuple(r[k] for k in ('product_id','category','model','shop_color'))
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
    'brown': ('brown','коричневый','коричневая'),
    'beige': ('beige','бежевый','бежевая'),
    'teal': ('teal','бирюзовый','бирюзовая'),
    'ultramarine': ('ultramarine','ультрамарин'),
    'natural_titanium': ('natural titanium','природный титан'),
    'desert_titanium': ('desert titanium','пустынный титан'),
    'black_titanium': ('black titanium','черный титан'),
    'white_titanium': ('white titanium','белый титан'),
    'blue_titanium': ('blue titanium','синий титан'),
    'burgundy': ('burgundy','бордовый','бордовая'),
    'obsidian': ('obsidian','обсидиан'),
    'moonstone': ('moonstone','лунный камень'),
    'graphite': ('graphite','графитовый','графитовый серый','графит'),
}
_BASIC_LOOKUP = {cmp.nrm(alias):key for key,aliases in BASIC_COLORS.items() for alias in aliases}

def obvious_conflict(first,second):
    a,b=_BASIC_LOOKUP.get(cmp.nrm(first)),_BASIC_LOOKUP.get(cmp.nrm(second))
    # Adjacent shades may be synonyms of one factory color; leave those for review.
    neighboring=({'blue','light_blue'},{'purple','lilac'},{'gray','silver'},{'gold','beige'})
    neighboring.update(({'teal','green'},{'teal','blue'},{'teal','light_blue'},{'ultramarine','blue'},{'ultramarine','purple'},{'black_titanium','black'},{'white_titanium','white'},{'blue_titanium','blue'},{'natural_titanium','gray'},{'natural_titanium','silver'},{'desert_titanium','gold'},{'desert_titanium','beige'},{'burgundy','red'},{'obsidian','black'},{'moonstone','gray'},{'moonstone','blue'},{'graphite','gray'},{'graphite','black'}))
    return bool(a and b and a!=b and {a,b} not in neighboring)
