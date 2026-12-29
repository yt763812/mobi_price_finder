"""Independent, bounded read-only search of fresh retail catalogue rows.

Only exact identities from the existing Onliner B2B directory plus the
existing offer verifier qualify. No dependency on onliner_jobs, no writes.
"""
from collections import Counter, defaultdict
from datetime import datetime
import logging
import os
import re
import time
from urllib.parse import urlsplit

from . import retail_opportunities as ro

log = logging.getLogger(__name__)
NETWORKS = ro.NETWORKS
PAGE_SIZE = 40
LABELS = {
    "smartphone": "Мобильные телефоны", "tablet": "Планшеты", "watch": "Умные часы",
    "headphones": "Наушники", "laptop": "Ноутбуки",
}
PREFIXES = {
    "smartphone": r"смартфон|smartphone|мобильный телефон|mobile phone",
    "tablet": r"планшетный компьютер|планшет|tablet",
    "watch": r"умные часы|смарт[- ]часы|smart[- ]?watch|фитнес[- ]браслет|fitness tracker",
    "headphones": r"беспроводные наушники|проводные наушники|наушники|гарнитура|wireless headphones|headphones|earbuds|headset",
    "laptop": r"ноутбук|laptop|notebook",
}
CATEGORY_KEYS = {
    "smartphones": "smartphone", "tablets": "tablet", "laptops": "laptop",
    "watches": "watch", "watches_sim": "watch", "watches_no_sim": "watch",
    "headphones": "headphones", "headphones_wired": "headphones",
    "headphones_wireless": "headphones",
}
RUN_TABLES = {"shop.a1.by": "a1_twice_daily_runs", "shop.mts.by": "mts_twice_daily_runs"}


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _run_reason(network, row):
    if row["status"] != "failed":
        return None
    detail = str(row.get("detail") or "").casefold()
    if network == "shop.mts.by" and detail == "exit_code=4":
        return "network"
    if any(token in detail for token in ("403/429", "robots_restricted", "доступ запрещён", "политика сайта")):
        return "access"
    if any(token in detail for token in ("remotedisconnected", "timed out", "timeout", "fetch failed", "network error")):
        return "network"
    return "validation_or_import"


def source_status(conn):
    """Expose aggregate supplier state and scheduled-run outcome, never raw logs."""
    rows = conn.execute("""SELECT lower(trim(s.name)) AS network,
        s.last_price_import_at, s.validity_hours, s.delivery_workdays,
        count(o.id) AS stored,
        count(o.id) FILTER (WHERE o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'
          AND o.currency='BYN' AND o.price>0) AS fresh,
        max(o.updated_at) AS latest_offer
        FROM suppliers s LEFT JOIN offers o ON o.supplier_id=s.id
        WHERE lower(trim(s.name))=ANY(%s)
        GROUP BY s.id,s.name,s.last_price_import_at,s.validity_hours,s.delivery_workdays
        ORDER BY s.id""", (list(NETWORKS),)).fetchall()
    result = []
    for network in NETWORKS:
        matched = [r for r in rows if r["network"] == network]
        # Multiple supplier records for one host are a configuration fault.
        base = dict(network=network, stored=0, fresh=0, last_price_import_at=None,
                    latest_offer=None, validity_hours=None, delivery_workdays=None)
        if len(matched) == 1:
            base.update({k: _iso(v) for k,v in matched[0].items()})
            base["status"] = "fresh" if base["fresh"] else "stale" if base["stored"] else "empty"
        else:
            base["status"] = "duplicate" if matched else "missing"
        table = RUN_TABLES[network]  # constant allowlist, not a request value
        present = conn.execute("SELECT to_regclass(%s) AS name", (table,)).fetchone()
        if present and present["name"]:
            run = conn.execute(f"""SELECT status,started_at,finished_at,detail FROM {table}
                ORDER BY local_day DESC, started_at DESC LIMIT 1""").fetchone()
            if run:
                base["last_run"] = dict(status=run["status"], started_at=_iso(run["started_at"]),
                                        finished_at=_iso(run["finished_at"]), reason=_run_reason(network,run))
        result.append(base)
    return result


def snapshot(connect=None):
    """One read-only transaction, independent from previous reconciliation."""
    from .learning import load_rules
    from myfin_rate import validate_rate
    if connect is None:
        from .store import connect
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '20s'")
        conn.execute("SET LOCAL lock_timeout = '2s'")
        sources = source_status(conn)
        active = [r["network"] for r in sources if r["status"] == "fresh"]
        offers = conn.execute("""SELECT o.id,o.supplier_id,o.original_name,o.price,o.currency,
            o.tax_status,o.condition_tags,o.warnings,o.price_with_vat,o.updated_at AS offer_updated_at,
            to_jsonb(o)->>'source_url' AS source_url,to_jsonb(o)->>'web_category' AS web_category,
            s.name AS supplier_name,s.delivery_workdays,TRUE AS is_fresh
            FROM suppliers s JOIN offers o ON o.supplier_id=s.id
            WHERE lower(trim(s.name))=ANY(%s) AND o.currency='BYN' AND o.price>0
                AND o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'
            ORDER BY o.id LIMIT 20001""", (active,)).fetchall()
        if os.getenv("RETAIL_EXTERNAL_ENABLED")=="1":
            from retail_external import read_snapshot
            extra_sources,extra_offers=read_snapshot(conn)
            sources.extend(extra_sources)
            # If a full A1/MTS source becomes fresh, keep it authoritative.
            offers.extend(o for o in extra_offers if o["supplier_name"] not in active)
        if len(offers)>20000:
            raise ValueError("Retail source safety limit exceeded")
        rate = conn.execute("""SELECT rate_date,usd_sale_byn FROM bsb_exchange_rates
            WHERE rate_date=(now() AT TIME ZONE 'Europe/Minsk')::date""").fetchone()
        meta = dict(id=None, sources=sources, exchange_rate=None, rate_date=None)
        if rate:
            meta.update(exchange_rate=str(validate_rate(rate["usd_sale_byn"])),rate_date=str(rate["rate_date"]))
        rules = (conn.execute("SELECT * FROM onliner_color_learning").fetchall() +
                 conn.execute("SELECT * FROM onliner_supplier_color_learning").fetchall() +
                 conn.execute("SELECT category,family,colors FROM onliner_model_palettes").fetchall()) if offers else []
    learned, _ = load_rules(rules)
    return meta, offers, learned


def identity_fields(offer):
    """Use explicit category evidence and a literal known color suffix only."""
    from . import product_identity as identity
    from product_parser import parse_product
    from .learning import supplier_color
    from .comparison import nrm
    original = str(offer.get("original_name") or "").strip()
    if not original:
        return None
    kinds = set()
    cleaned = original
    for kind, prefix in PREFIXES.items():
        if offer.get("external") is True:
            if kind=="smartphone":prefix+=r"|телефон"
            if kind=="laptop":prefix+=r"|игровой ноутбук"
        m = re.match(r"(?i)^(?:" + prefix + r")\s*[:\-]?\s+", original)
        if m:
            kinds.add(kind)
            cleaned = original[m.end():].strip()
    key = str(offer.get("web_category") or "").strip().casefold()
    if key in CATEGORY_KEYS:
        kinds.add(CATEGORY_KEYS[key])
    # Old MTS catalogue rows may not store web_category. Known path prefixes
    # are explicit category evidence, not a model guess.
    if offer.get("supplier_name") == "shop.mts.by":
        path = urlsplit(offer["source_url"]).path
        for prefix,kind in (("/phones/","smartphone"),("/tabletpc/tablet/","tablet"),
                            ("/tabletpc/laptops/","laptop"),("/gadgets/smart-watch/","watch"),
                            ("/gadgets/headphones/","headphones")):
            if path.startswith(prefix):
                kinds.add(kind)
    if len(kinds)!=1:
        return None
    kind = kinds.pop()
    p = parse_product(original)
    if p.get("warnings") or p.get("is_accessory") or p.get("product_role") in ("accessory","component"):
        return None
    if offer.get("external") is True:
        # Keep the original unchanged for verification; remove only known
        # explicit neutral regional suffix from the catalogue lookup string.
        cleaned=re.sub(r",\s*международная версия\)$",")",cleaned,flags=re.I)
    # Use existing literal color dictionary (including gray/red/beige and
    # established factory shades), never a fuzzy or inferred color.
    color = supplier_color(cleaned)
    if not color:
        return None
    pattern = r"(?<!\w)" + r"[\s–—-]+".join(re.escape(x).replace("е","[её]") for x in color.split()) + r"(?!\w)"
    hits=list(re.finditer(pattern,cleaned,re.I))
    if len(hits)!=1:
        return None
    hit=hits[0]
    # Remove only the observed color; preserve other specs, including
    # memory, radio, manufacturer codes, suffixes and editions.
    if hit.start()==0:
        return None
    before=cleaned[:hit.start()].rstrip()
    after=cleaned[hit.end():].lstrip()
    if before.endswith("(") and after.startswith(")"):
        before=before[:-1].rstrip()
        after=after[1:].lstrip()
    elif before.endswith(",") and (not after or after.startswith(")")):
        before=before[:-1].rstrip()
    if not after and before.endswith("("):
        return None
    model=identity.normalize_device_name((before+" "+after).strip(" ,;"),kind)
    if kind=="smartphone" and model.lower().startswith("iphone "):
        model="Apple "+model
    if len(nrm(model).split())<2:
        return None
    return LABELS[kind], model, color


def resolve_batch(offers, learned, *, offset=0, limit=PAGE_SIZE, catalog=None, max_seconds=100, progress=None):
    """Resolve a bounded slice or whole snapshot in one cached directory session."""
    from . import catalog_lookup as cat, pricing, retail_tablet_identity as tablet
    stats = Counter(retail_rows=len(offers))
    candidates = []
    rejected = []
    def reject(offer, reason, result=None, fields=None):
        if len(rejected)<100:
            item={"name":str(offer.get("original_name") or "")[:300],"supplier":offer.get("supplier_name"),"reason":reason}
            if fields:item["searched_model"]=str(fields[1])[:300]
            if result:
                item["nearby"]=[{"title":str(x.get("title",""))[:300],"reasons":[str(r)[:150] for r in x.get("reasons",[])[:5]]}
                                for x in result.get("options",[])[:3] if isinstance(x,dict)]
            rejected.append(item)
    def update():
        if progress:progress(dict(stats),len(groups))
    for offer in offers:
        reason = ro.ineligible_reason(offer)
        if reason:
            stats[reason]+=1
            stats["retail_ineligible"]+=1
            reject(offer,reason)
            continue
        name=str(offer.get("original_name") or "")
        special=offer.get("external") is True and offer.get("web_category")=="tablets" and tablet.applies(name)
        if special:
            fields=("Планшеты",name,"") if tablet._parts(name) else None
            if fields is None:
                stats["tablet_identity_unparsed"]+=1
                reject(offer,"tablet_identity_unparsed")
                continue
        else:
            fields=identity_fields(offer)
        if not fields:
            stats["identity_unparsed"]+=1
            reject(offer,"identity_unparsed")
            continue
        candidates.append((offer, fields))
    stats["eligible_offers"]=len(candidates)
    batch=candidates[offset:offset+limit]
    stats["batch_offers"]=len(batch)
    groups=defaultdict(list)
    update()
    if not batch:
        return groups, dict(stats,matched_products=0,matched_offers=0,rejected_examples=rejected)
    deadline=time.monotonic()+max_seconds

    def work(directory):
        for offer,(category,model,color) in batch:
            if time.monotonic()>=deadline:
                stats["catalog_timeout"]+=1
                break
            stats["catalog_attempted"]+=1
            if stats["catalog_attempted"]%5==1:update()
            special=category=="Планшеты" and not color
            result=tablet.resolve(directory,model) if special else directory.resolve(category,model,color)
            status=result.get("status")
            if status!="exact":
                reason="catalog_"+str(status or "unknown")
                stats[reason]+=1
                reject(offer,reason,result,(category,model,color))
                continue
            pid=str(result.get("product_id") or "")
            if not pid.isascii() or not pid.isdigit() or int(pid)<=0 or not result.get("title") or str(result.get("section_id")) not in {str(x) for x in pricing.TARIFFS}:
                stats["invalid_card"]+=1
                continue
            if special:
                if not tablet.verify(offer["original_name"],result):
                    stats["variant_rejected"]+=1
                    reject(offer,"variant_rejected: комплект/код")
                    continue
                official_model=result["retail_model"]
                bundle_names={"keyboard":"клавиатура","keyboard_case":"чехол-клавиатура","stylus":"стилус"}
                if result["retail_bundle"]:
                    official_model+=" + "+", ".join(bundle_names[k] for k in result["retail_bundle"])
                if result["retail_code"]:official_model+=" ["+result["retail_code"]+"]"
                card=dict(id=offer["id"],category=category,model=official_model,color=result["retail_color"],catalog_lookup=result)
                groups[pid].append((card,offer))
                continue
            official_model,official_color=cat.catalog_name(result.get("manufacturer_name") or "",result["title"])
            # Independent verification against the actual directory title, not a self-match.
            # For external titles strip only the already validated leading type,
            # e.g. "Ноутбук". The original offer remains intact for live checks.
            checked=offer
            if offer.get("external") is True:
                from .comparison import category as category_kind
                kind=category_kind({"cat":category})
                prefix=PREFIXES[kind]
                if kind=="smartphone":prefix+=r"|телефон"
                if kind=="laptop":prefix+=r"|игровой ноутбук"
                name=re.sub(r"(?i)^(?:"+prefix+r")\s*[:\-]?\s+","",offer["original_name"])
                checked=dict(offer,original_name=name)
            mismatch=pricing.offer_mismatch(checked,official_model,official_color,category,result,learned=learned) if official_color else "цвет каталога отсутствует"
            if mismatch is not None:
                stats["variant_rejected"]+=1
                reject(offer,"variant_rejected: "+str(mismatch))
                continue
            card=dict(id=offer["id"],category=category,model=official_model,color=official_color,catalog_lookup=result)
            groups[pid].append((card,offer))
        return groups

    try:
        if catalog is not None:
            work(catalog)
        else:
            import requests
            from . import competitor
            class BoundedCatalog(cat.Catalog):
                def get(self,path):
                    self.check_deadline()
                    if path not in self.cache:
                        self.cache[path]=cat.id_map(competitor.fetch(self.session,cat.BASE+path,self.deadline))
                    return self.cache[path]
            with requests.Session() as session:
                response=session.post(cat.BASE+"/oauth/token",
                    auth=(os.environ["ONLINER_CLIENT_ID"],os.environ["ONLINER_CLIENT_SECRET"]),
                    data={"grant_type":"client_credentials"},headers={"Accept":"application/json"},timeout=(5,10))
                if response.status_code in (403,429):
                    raise PermissionError("catalog access")
                response.raise_for_status()
                token=response.json()["access_token"]
                if not isinstance(token,str) or not token:
                    raise ValueError("No OAuth token")
                session.headers.update({"Authorization":"Bearer "+token,"Accept":"application/json"})
                work(BoundedCatalog(session,deadline))
    except PermissionError:
        stats["catalog_access_blocked"]+=1
        groups.clear() # no follow-up market calls after an explicit access denial
    except TimeoutError:
        stats["catalog_timeout"]+=1
    except Exception as exc:
        stats["catalog_error"]+=1
        log.warning("Independent retailer catalog lookup stopped: %s",type(exc).__name__)
    stats["matched_products"]=len(groups)
    stats["matched_offers"]=sum(map(len,groups.values()))
    update()
    return groups,dict(stats,rejected_examples=rejected)
