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
        (accepted if r['accepted'] else denied).setdefault(key,set()).add(r['supplier_color'])
    return accepted,denied
