"""Retail-only conservative Huawei/Honor tablet identity, including explicit bundles.

Never changes the main publication/availability matcher. Unknown bundle contents,
missing color, unspecified connection or conflicting codes are not exact matches.
"""
import re
from . import comparison as cmp, catalog_lookup as cat
from .learning import supplier_color
from product_parser import parse_product

BRAND=re.compile(r"^(huawei|honor)\s+(?=(?:mate\s*pad|magic\s*pad|pad)\b|(?:matepad|magicpad)\d)",re.I)
CODE=re.compile(r"[\[(]([A-Z0-9]{2,8}-[A-Z0-9]{2,8})[\])]",re.I)
TYPE=re.compile(r"^(?:планшетный компьютер|планшет|tablet)\s+",re.I)
ITEMS=(
    ("keyboard_case",r"чехол[-\s]клавиатур(?:а|ой|у|ы)|keyboard\s+case"),
    ("keyboard",r"клавиатур(?:а|ой|у|ы)|keyboard"),
    ("stylus",r"стилус(?:ом|а)?|stylus"),
)
ITEM_PATTERN=re.compile(r"(?<!\w)(?:"+"|".join(f"(?P<{k}>{v})" for k,v in ITEMS)+r")(?!\w)",re.I)
BUNDLE_HINT=re.compile(r"клавиатур|стилус|\bkeyboard\b|\bstylus\b|чехол|\bbundle\b|комплект|набор|\bkit\b",re.I)
BUNDLE_END=re.compile(r"(?:\s*\+\s*|\s*[,;(]\s*|\s+с\s+|\s+with\s+)(?=(?:"+ "|".join(v for _,v in ITEMS)+r")\b)",re.I)
WIFI=re.compile(r"(?<!\w)wi[\s-]*fi(?!\w)",re.I)
CELL=re.compile(r"(?<!\w)(?:4g|5g|lte|cellular)(?!\w)",re.I)

def applies(name):
    name=TYPE.sub("",str(name or "").strip())
    return bool(BRAND.match(name) and (CODE.search(name) or BUNDLE_HINT.search(name)))

def _parts(name,brand=""):
    name=TYPE.sub("",str(name or "").strip())
    if brand and not name.lower().startswith(brand.lower()+" "):
        name=brand+" "+name
    if not BRAND.match(name):
        return None
    codes={m.group(1).upper() for m in CODE.finditer(name) if any(c.isdigit() for c in m.group(1))}
    if len(codes)>1:return None
    name=CODE.sub(lambda m:" " if any(c.isdigit() for c in m.group(1)) else m.group(),name)
    # Strip only a known, explicitly enumerated bundle tail. No arbitrary
    # extras, quantities, "without", optional/gift terms, or accessories.
    bundle=()
    if BUNDLE_HINT.search(name):
        m=BUNDLE_END.search(name)
        if not m:return None
        tail=name[m.end():].strip(" ,;()")
        found=list(ITEM_PATTERN.finditer(tail))
        if not found or len({i.lastgroup for i in found})!=len(found):return None
        remainder=ITEM_PATTERN.sub(" ",tail)
        if re.sub(r"[\s,+;()]+|(?<!\w)(?:и|and|с|with)(?!\w)","",remainder,flags=re.I):return None
        bundle=tuple(sorted(i.lastgroup for i in found))
        name=name[:m.start()].strip(" ,;(")
    parsed=parse_product(name)
    if parsed.get("warnings") or parsed.get("is_accessory") or set(parsed.get("condition") or ()) & {"used","refurbished","activated","as_is"}:return None
    color=supplier_color(name)
    if not color:return None
    pattern=r"(?<!\w)"+r"[\s–—-]+".join(re.escape(x).replace("е","[её]") for x in color.split())+r"(?!\w)"
    hits=list(re.finditer(pattern,name,re.I))
    if len(hits)!=1:return None
    name=re.sub(pattern," ",name,flags=re.I)
    # A connection type must be explicit on both titles.
    if not WIFI.search(name) and not CELL.search(name):return None
    name=re.sub(r"(?i)\b(magic\s*pad|mate\s*pad|pad)\s*(?=\d)",lambda m:m.group(1).replace(" ","")+" ",name)
    attrs=cat.attrs(name,"tablet")
    if not attrs.get("ram") or not attrs.get("storage"):return None
    # Retain exact full model tokens (PaperMatte, Paperlike, year, etc).
    return dict(model=name.strip(" ,;()"),color=color,attrs=attrs,bundle=bundle,code=next(iter(codes),None))

def matches(a,b):
    if not a or not b or a["bundle"]!=b["bundle"] or not cat.exact_color(a["color"],b["color"]):return False
    # The explicitly bracketed code is authoritative when both sides expose it.
    # Require it on both sides when present: never replace an unknown SKU by a guess.
    if a["code"]!=b["code"]:return False
    return all(a["attrs"].get(k)==b["attrs"].get(k) for k in ("base","ram","storage","region","connectivity","radio"))

def resolve(directory,name):
    supplier=_parts(name)
    if not supplier:return {"status":"tablet_identity_unparsed"}
    brand=BRAND.match(TYPE.sub("",name.strip())).group(1)
    sections=directory.get("/sections")
    sid="284"
    if cmp.category({"cat":sections.get(sid,"")})!="tablet":return {"status":"section_unknown"}
    brands=directory.get(f"/sections/{sid}/manufacturers")
    mids=[mid for mid,label in brands.items() if cmp.nrm(label)==brand.casefold()]
    if len(mids)!=1:return {"status":"brand_unknown"}
    mid=mids[0];official_brand=brands[mid]
    products=directory.get(f"/sections/{sid}/manufacturers/{mid}/products")
    exact=[];near=[]
    for i,(pid,title) in enumerate(products.items()):
        if i%100==0:directory.check_deadline()
        candidate=_parts(title,official_brand)
        if matches(supplier,candidate):
            exact.append((pid,title,candidate))
        elif candidate and candidate["attrs"]["base"]==supplier["attrs"]["base"] and len(near)<5:
            near.append({"title":title,"reasons":["отличается код, цвет, комплектация, память или связь"]})
    if len(exact)!=1:return {"status":"ambiguous" if exact else "not_found","options":[{"title":t} for _,t,_ in exact[:5]] or near}
    pid,title,candidate=exact[0]
    return dict(status="exact",title=title,product_id=pid,section_id=sid,manufacturer_name=official_brand,
                manufacturer_id=mid,retail_tablet=True,retail_model=candidate["model"],retail_color=candidate["color"],retail_bundle=list(candidate["bundle"]),retail_code=candidate["code"])

def verify(name,result):
    return matches(_parts(name),_parts(result.get("title",""),result.get("manufacturer_name","")))
