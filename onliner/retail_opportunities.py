"""Read-only pilot for retail sourcing. No queue, database or publication writes.

Run manually on a trusted host with the project's DATABASE_URL. Results are
limited to exact cards from the latest completed Onliner reconciliation.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP
from pathlib import Path

D = Decimal
CENT = D("0.01")
NETWORKS = ("shop.a1.by", "shop.mts.by")
EXTERNAL_NETWORKS = ("stox.by","www.amd.by","shop.a1.by","shop.mts.by")
log = logging.getLogger(__name__)


def number(value, *, positive=False):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a price")
    try:
        n = D(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Invalid number") from None
    if not n.is_finite() or n < 0 or (positive and n == 0):
        raise ValueError("Invalid number")
    return n


def amount(value):
    return str(value.quantize(CENT))


def quote(cost, market, tariff_percent, cap, *, acquiring=4, halva=0,
          delivery=0, min_profit=0, undercut=1, min_markup_percent=0, min_margin_percent=0):
    """Cash-flow estimate before tax settlement, not accounting net profit.

    Payment fees are additive only when the caller explicitly configures them.
    Fees are conservatively rounded UP to cents; retail price is rounded DOWN.
    """
    cost, market = number(cost, positive=True), number(market, positive=True)
    tariff, cap = number(tariff_percent)/100, number(cap)
    acquiring, halva = number(acquiring)/100, number(halva)/100
    delivery, min_profit = number(delivery), number(min_profit)
    minimum_markup = number(min_markup_percent)/100
    minimum_margin = number(min_margin_percent)/100
    min_profit = max(min_profit, cost*minimum_markup)
    undercut = number(undercut, positive=True)
    if tariff + acquiring + halva + minimum_margin >= 1:
        raise ValueError("Total percentage fees must be below 100%")
    ceiling = (market - undercut).quantize(CENT, rounding=ROUND_DOWN)
    if ceiling <= 0:
        return None

    def amounts(price):
        commission = price * tariff
        if cap:
            commission = min(commission, cap)
        commission = commission.quantize(CENT, rounding=ROUND_UP)
        acquiring_fee = (price * acquiring).quantize(CENT, rounding=ROUND_UP)
        halva_fee = (price * halva).quantize(CENT, rounding=ROUND_UP)
        return commission, acquiring_fee, halva_fee, (
            price - cost - delivery - commission - acquiring_fee - halva_fee
        )

    commission, acquiring_fee, halva_fee, profit = amounts(ceiling)
    # Minimum continuous price, before per-fee rounding. Add 3 cents to
    # cover up to three independent fee roundings and recheck explicitly.
    def bound(base, required_margin):
        uncapped = (base + D(".03")) / (1 - tariff - acquiring - halva - required_margin)
        capped = (base + cap + D(".03")) / (1 - acquiring - halva - required_margin) if cap else uncapped
        return min(uncapped, capped)
    floor = max(bound(cost+delivery+min_profit, D(0)),
                bound(cost+delivery, minimum_margin)).quantize(CENT, rounding=ROUND_UP)
    if amounts(floor)[-1] < max(min_profit, floor*minimum_margin):
        raise ArithmeticError("Minimum price verification failed")
    return dict(sale=amount(ceiling), minimum_price_conservative=amount(floor),
                commission=amount(commission), acquiring=amount(acquiring_fee),
                halva=amount(halva_fee), delivery=amount(delivery),
                profit_before_tax=amount(profit), profitable=profit >= max(min_profit, ceiling*minimum_margin),
                margin_percent=amount(profit/ceiling*100), markup_percent=amount(profit/cost*100),
                discount_percent=amount((market-ceiling)/market*100),
                purchase_discount_percent=amount((market-cost)/market*100))


def quote_retail(offer, market, section_id, rate, *, halva=0, delivery=0, undercut=1):
    """Reuse the bot's procurement cost, commission, markup and BSB rate.

    The legacy recommended price remains a reference (rounded down by 10 BYN
    in the existing bot). The opportunity floor protects that same full
    markup after any additional explicit Halva fee and delivery.
    """
    from . import pricing
    rate=number(rate,positive=True)
    name=str(offer.get("supplier_name") or "").strip().casefold()
    if (name not in NETWORKS and not (offer.get("external") is True and name in EXTERNAL_NETWORKS)) or offer.get("currency")!="BYN":
        raise ValueError("Only verified retail networks and BYN are supported")
    # For report-only external data, price math does not depend on days.
    # Unknown delivery is never proof of a sellable offer.
    pricing_offer=offer
    if offer.get("external") is True and offer.get("delivery_workdays") is None:
        pricing_offer=dict(offer,delivery_workdays=2)
    purchase=pricing.purchase(pricing_offer,rate)
    if purchase is None or purchase["tax"]!="with_vat" or purchase["cost"]!=number(offer["price"],positive=True):
        raise ValueError("Retail purchase must already include VAT")
    standard=pricing.quote(purchase,section_id,rate)
    tariff,cap=pricing.TARIFFS[int(section_id)]
    target=pricing.markup(purchase["usd"])*100
    result=quote(purchase["cost"],market,tariff,cap,acquiring=pricing.ACQUIRING*100,
                 halva=halva,delivery=delivery,undercut=undercut,min_markup_percent=target)
    if result is not None:
        result.update(target_markup_percent=amount(target),target_profit=amount(purchase["cost"]*target/100),
                      bot_recommended_byn=standard["recommended_byn"] if standard else "",
                      purchase_vat_added="0.00",exchange_rate=str(rate))
    return result


def market_prices(data, pid, own_ids, *, own_name=None, api=None):
    """Require evidence of full response coverage. Never claim a preview is the market."""
    if api is None:
        from . import competitor as api
    own = {str(x) for x in own_ids}
    own_name = str(own_name or "").strip().casefold()
    if (not own and not own_name) or any(not x.isascii() or not x.isdigit() or int(x) <= 0 for x in own):
        raise ValueError("Explicit own shop identity required")
    rows = api.extract_positions(data)
    meta = data if isinstance(data, dict) else {}
    ids = [row.get("id") for row in rows]
    unique = all(type(x) in (str, int) and str(x) for x in ids) and len(set(map(str, ids))) == len(ids)
    grouped = meta.get("positions")
    if isinstance(grouped, dict):
        count = grouped.get("original_positions_count")
        complete = type(count) is int and count == len(rows) and unique
    else:
        page = meta.get("page")
        one_page = isinstance(page, dict) and str(page.get("current")) == str(page.get("last")) == "1"
        full_count = type(meta.get("total")) is int and meta["total"] == len(rows) and isinstance(grouped, list)
        complete = unique and (one_page or full_count)
        if isinstance(page, dict) and not one_page:
            complete = False
        if "total" in meta and (type(meta["total"]) is not int or meta["total"] != len(rows)):
            complete = False
    if isinstance(meta.get("page"),dict) and not (str(meta["page"].get("current"))==str(meta["page"].get("last"))=="1"):
        complete=False
    if "total" in meta and (type(meta["total"]) is not int or meta["total"]!=len(rows)):
        complete=False
    if not complete:
        return {"status": "incomplete_market", "observed_positions": len(rows)}
    # A name-only configuration is usable only with explicit names or slugs
    # for ALL shops in this response. Unknown identity cannot be assumed foreign.
    if not own and own_name:
        for row in rows:
            shop_record = row.get("shop")
            if not isinstance(shop_record, dict):
                return {"status": "own_identity_unverified"}
            labels = {str(shop_record[k]).strip().casefold() for k in ("name","title","key","slug")
                      if isinstance(shop_record.get(k),str) and shop_record[k].strip()}
            if not labels:
                return {"status": "own_identity_unverified"}
            if own_name in labels:
                sid = api.shop_id(row)
                if sid is None:
                    return {"status": "own_identity_unverified"}
                own.add(str(sid))
    ordinary, promos, sellers = [], [], set()
    for row in rows:
        shop = api.shop_id(row)
        if shop is None or not str(shop).isascii() or not str(shop).isdigit() or int(shop) <= 0:
            raise ValueError("Unknown shop ID")
        product = row.get("product")
        if isinstance(product, dict) and product.get("id") is not None and str(product["id"]) != str(pid):
            raise ValueError("Product ID mismatch")
        if row.get("productId") is not None and str(row["productId"]) != str(pid):
            raise ValueError("Product ID mismatch")
        if str(shop) in own:
            continue
        prices = [api.money(row.get(x)) for x in ("price", "position_price") if row.get(x) is not None]
        if not prices or None in prices or len(set(prices)) != 1:
            raise ValueError("Unverified competitor price")
        price = prices[0]
        promo_prices = [api.money(row.get(x)) for x in ("price_promo", "pricePromo", "promo_price") if row.get(x) is not None]
        valid_promos = [p for p in promo_prices if p is not None and p < price]
        ordinary.append(price)
        promos.extend(valid_promos)
        sellers.add(str(shop))
    if not ordinary:
        return {"status": "no_competitors", "seller_count": 0}
    regular = min(ordinary)
    promo = min(promos) if promos else None
    # Even a conditional advertised discount is a useful conservative ceiling,
    # but is not claimed to be an unconditional price available to everybody.
    benchmark = min([regular] + ([promo] if promo is not None else []))
    return dict(status="verified_market", market_regular=amount(regular),
                market_promo=amount(promo) if promo is not None else "",
                market=amount(benchmark), seller_count=len(sellers))


def lookup_market(session, lookup, own_ids, deadline, *, own_name=None):
    from . import competitor
    pid = str(lookup["product_id"])
    data = competitor.fetch(session, competitor.CATALOG+"/search/products", deadline,
                            params={"query": lookup["title"]})
    key = competitor.exact_key(data, pid)
    if key is None:
        return {"status": "key_unverified"}
    data = competitor.fetch(session, competitor.SHOP+"/products/"+key+"/positions", deadline)
    result = market_prices(data, pid, own_ids, own_name=own_name)
    result["market_checked_at"] = datetime.now(timezone.utc).isoformat()
    result["onliner_key"] = key
    return result


def snapshot(connect=None):
    """Read consistent, bounded production snapshot; never initialize schema."""
    from .learning import load_rules
    if connect is None:
        from . import store
        connect=store.connect
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '20s'")
        conn.execute("SET LOCAL lock_timeout = '2s'")
        job = conn.execute("SELECT id,state,finished_at FROM onliner_jobs ORDER BY id DESC LIMIT 1").fetchone()
        if not job or job["state"] != "completed":
            raise ValueError("Latest Onliner reconciliation is not completed")
        from myfin_rate import validate_rate
        rate_row=conn.execute("""SELECT rate_date,usd_sale_byn FROM bsb_exchange_rates
            WHERE rate_date=(now() AT TIME ZONE 'Europe/Minsk')::date""").fetchone()
        if not rate_row:
            raise ValueError("No current BSB exchange rate; refresh the rate in the bot")
        job=dict(job,exchange_rate=str(validate_rate(rate_row["usd_sale_byn"])),
                 rate_date=str(rate_row["rate_date"]))
        cards = conn.execute("""SELECT id,category,model,color,catalog_lookup FROM onliner_candidates
            WHERE last_job_id=%s AND catalog_lookup->>'status'='exact' AND status<>'rejected'
            ORDER BY id LIMIT 20001""", (job["id"],)).fetchall()
        offers = conn.execute("""SELECT o.id,o.supplier_id,o.original_name,o.price,o.currency,
            o.tax_status,o.condition_tags,o.warnings,o.price_with_vat,o.updated_at AS offer_updated_at,
            to_jsonb(o)->>'source_url' AS source_url,s.name AS supplier_name,s.delivery_workdays,
            TRUE AS is_fresh
            FROM suppliers s JOIN offers o ON o.supplier_id=s.id
            WHERE lower(trim(s.name))=ANY(%s) AND o.currency='BYN' AND o.price>0
                AND o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'
            ORDER BY o.id LIMIT 20001""", (list(NETWORKS),)).fetchall()
        if len(cards)>20000 or len(offers)>20000:
            raise ValueError("Pilot input safety limit exceeded; no partial report")
        rules = (conn.execute("SELECT * FROM onliner_color_learning").fetchall() +
                 conn.execute("SELECT * FROM onliner_supplier_color_learning").fetchall() +
                 conn.execute("SELECT category,family,colors FROM onliner_model_palettes").fetchall())
    learned, _ = load_rules(rules)
    return job, cards, offers, learned


# Importers attach these advisory strings to every public catalogue row.
# They are not evidence of a bad product. All retail prices still require the
# existing live unrestricted-price and online-order proof. Unknown warnings
# (including ambiguous variant, price "from", and price-sequence warnings) fail closed.
ADVISORY_WARNINGS = {
    "shop.a1.by": frozenset((
        "Публичная цена каталога A1; условия для юрлиц не подтверждены",
        "На странице указаны акционные условия",
    )),
    "shop.mts.by": frozenset((
        "Публичная цена каталога МТС; условия закупки для юрлица не подтверждены",
        "Публичная цена МТС; условия покупки юридическим лицом не подтверждены",
    )),
}


def ineligible_reason(offer):
    from . import availability as av
    from .retail_stock import valid_url
    net = str(offer.get("supplier_name") or "").strip().casefold()
    external = offer.get("external") is True and net in EXTERNAL_NETWORKS
    if (net not in NETWORKS and not external) or offer.get("currency") != "BYN":
        return "unsupported_source"
    if not av.eligible_offer(offer):
        return "condition_or_price"
    warnings = offer.get("warnings") or []
    if not isinstance(warnings, (list, tuple)) or any(
        not isinstance(w, str) or w not in ADVISORY_WARNINGS.get(net,()) for w in warnings
    ):
        return "unsafe_warning"
    if external:
        from retail_external import valid_product_url
        if not valid_product_url(net,offer.get("source_url")):return "invalid_url"
    elif not valid_url(net, offer.get("source_url")):
        return "invalid_url"
    if external and offer.get("delivery_workdays") is None:
        return None  # compare potential profit, verify delivery before confirming
    if offer.get("delivery_workdays") not in (0, 1, 2):
        return "delivery_unconfigured" if offer.get("delivery_workdays") is None else "delivery_too_long"
    return None


def discover(cards, offers, learned):
    """Use existing candidate discovery and strict verifier, separately from
    the existing retail fallback; all eligible A1/MTS offers are considered.
    No unconfirmed fuzzy match can supply a price.
    """
    from . import availability as av, comparison as cmp, pricing, catalog_lookup as cat
    from . import macbook, product_identity as identity, samsung_tablet, redmagic_astra
    from .scan_performance import ModelPrefixIndex
    from .supplier_index import derive

    models = defaultdict(set)
    prefixes = ModelPrefixIndex()
    macbooks = defaultdict(set)
    articles = defaultdict(set)
    tablets = defaultdict(set)
    stats = Counter()
    keys = {}
    targets = {}
    for card in cards:
        l = card["catalog_lookup"]
        pid = str(l.get("product_id") or "")
        if not pid.isascii() or not pid.isdigit() or int(pid)<=0 or not l.get("title"):
            stats["invalid_card"] += 1
            continue
        if str(l.get("section_id")) not in {str(x) for x in pricing.TARIFFS}:
            stats["no_tariff"] += 1
            continue
        if identity.is_assisst(card["model"], card["color"], l["title"]):
            continue
        i = card["id"]
        targets[i] = card
        key = av.candidate_key(card["model"], card["color"])
        keys[i] = key
        if key:
            models[key["model"]].add(i)
        kind = cmp.category({"cat":card["category"]})
        if kind == "laptop" and macbook.family(card["model"]):
            info = l.get("macbook") or macbook.parse(card["model"],card["color"])
            if macbook.core_complete(info):
                macbooks[macbook.coarse(info)].add(i)
            if info and info.get("code"):
                articles[info["code"]].add(i)
        if kind in ("smartphone","tablet","headphones","watch"):
            base = pricing._attrs(cat.strip_color(card["model"],card["color"]),kind)["base"]
            if kind=="tablet" and base in samsung_tablet.BASES:
                tablets[samsung_tablet.BASES[base]].add(i)
            names={base}
            if kind=="tablet" and base in redmagic_astra.BASES:
                names.update(redmagic_astra.BASES)
            if base.startswith(("apple iphone ","xiaomi redmi ","apple ipad ","apple airpods ","samsung galaxy ","tecno pova ")):
                names.add(base.split(" ",1)[1])
            if base.startswith("samsung galaxy "):
                names.add("samsung "+base.removeprefix("samsung galaxy "))
            if base.startswith("tecno pova "):
                names.add(base.removeprefix("tecno "))
            for name in names:
                if name:
                    prefixes.add(name,i)
    found = defaultdict(list)
    for offer in offers:
        stats["retail_rows"] += 1
        reason=ineligible_reason(offer)
        if reason:
            stats["retail_ineligible"] += 1
            stats[reason] += 1
            continue
        name=offer["original_name"]
        info=derive(name)
        key=info["variant"]
        selected=set(models.get(key["model"],())) if key else set()
        for normalized in info["names"]:
            selected.update(prefixes.find(normalized))
        if articles or macbooks:
            selected.update(articles.get(macbook.article(name),()))
            if macbook.family(name):
                selected.update(macbooks.get(macbook.coarse(macbook.parse(name)),()))
        for family in samsung_tablet.code_families(name) if tablets else ():
            selected.update(tablets.get(family,()))
        for i in selected:
            card=targets[i]
            kind=cmp.category({"cat":card["category"]})
            if (kind not in ("smartphone","tablet","headphones","watch")
                and not (kind=="laptop" and macbook.family(card["model"]))
                and (not keys[i] or not key or not av.matches(keys[i],key,check_ram=False))):
                continue
            if kind=="smartphone" and identity.discovery_conflict(
                pricing._attrs(cat.strip_color(card["model"],card["color"]),kind)["base"], name):
                continue
            if pricing.offer_mismatch(offer,card["model"],card["color"],card["category"],
                                      card["catalog_lookup"],learned=learned) is not None:
                stats["variant_rejected"] += 1
                continue
            found[offer["id"]].append(card)
    # One physical offer cannot establish two different Onliner product IDs.
    groups=defaultdict(list)
    offer_by_id={o["id"]:o for o in offers}
    for oid, matched in found.items():
        pids={str(c["catalog_lookup"]["product_id"]) for c in matched}
        if len(pids)!=1:
            stats["ambiguous_offer"] += 1
            continue
        card=matched[0]
        groups[next(iter(pids))].append((card,offer_by_id[oid]))
    stats["matched_products"]=len(groups)
    stats["matched_offers"]=sum(map(len,groups.values()))
    return groups, dict(stats)


def scan(groups, own_ids, *, exchange_rate, limit=40, offset=0, max_seconds=180, halva=0,
         delivery=0, undercut=1, own_name=None, session_factory=None, market=None,
         stock_check=None, progress=None):
    """One bounded pilot, no retry after 403/429 or repeated errors.
    Report every matched card; unknown/incomplete results never become deals.
    """
    if session_factory is None:
        import requests
        session_factory=requests.Session
    if stock_check is None:
        from .retail_stock import ScanGate
        gate=ScanGate(budget=max_seconds)
        def stock_check(offer):
            if offer.get("external") is True:
                from retail_worker_client import check_external
                return check_external(offer)
            return gate.check(offer)
    exchange_rate=number(exchange_rate,positive=True)
    market=market or (lambda session, lookup, own, deadline: lookup_market(session,lookup,own,deadline,own_name=own_name))
    rows=[]
    deadline=time.monotonic()+max_seconds
    checked=0
    errors=0
    stopped=False
    # Deterministic scope; one request pair per product, not per retailer.
    with session_factory() as session:
        session.headers.update({"Accept":"application/json","User-Agent":"MobiStore-PriceFinder/1.0"})
        for position,(pid,candidates) in enumerate(sorted(groups.items(),key=lambda x:int(x[0]))):
            choices=sorted(candidates,key=lambda x:(number(x[1]["price"]),str(x[1]["id"])))
            card, cheapest=choices[0]
            l=card["catalog_lookup"]
            base={"product_id":pid,"model":card["model"],"color":card["color"],
                  "category":card["category"],"supplier":cheapest["supplier_name"],
                  "supplier_url":cheapest["source_url"],"purchase":amount(number(cheapest["price"])),
                  "status":"not_checked","matched_retail_offers":len(choices)}
            if position<offset or stopped or checked>=limit or time.monotonic()>=deadline:
                rows.append(base)
                continue
            checked+=1
            if progress and (checked==1 or checked%5==0):progress(checked-1,len(groups))
            try:
                result=market(session,l,own_ids,deadline)
                errors=0
            except PermissionError:
                result={"status":"market_access_blocked"}
                stopped=True
            except Exception as exc:
                log.warning("Market product=%s error=%s",pid,type(exc).__name__)
                result={"status":"market_error"}
                errors+=1
                stopped=errors>=3
            time.sleep(min(.5,max(0,deadline-time.monotonic())))
            base.update(result)
            if result.get("status")!="verified_market":
                rows.append(base)
                continue
            price_options=dict(halva=halva,delivery=delivery,undercut=undercut)
            row=base
            for other_card, offer in choices:
                if time.monotonic()>=deadline:
                    break
                q=quote_retail(offer,result["market"],l["section_id"],exchange_rate,**price_options)
                if q is None:
                    row=dict(base,status="below_minimum")
                    break
                option=dict(base,**q)
                option.update(supplier=offer["supplier_name"],supplier_url=offer["source_url"],
                              purchase=amount(number(offer["price"])),
                              status="below_minimum" if not q["profitable"] else "stock_unverified")
                if not q["profitable"]:
                    if row is base:
                        row=option
                    continue # The existing markup tier can drop at a USD price boundary.
                proof=stock_check(offer)
                option["stock_reason"]=proof.get("reason","")
                option["stock_checked_at"]=proof.get("checked_at","")
                if row is base or row["status"]=="below_minimum":
                    row=option
                if proof.get("ok") is True:
                    row=dict(option,status="opportunity")
                    break
            if row is base:
                row=dict(base,status="stock_not_checked")
            rows.append(row)
    if progress:progress(checked,len(groups))
    return sorted(rows,key=lambda r:(r["status"]!="opportunity",
                  -D(r.get("profit_before_tax","0")),int(r["product_id"])))


def export_csv(path, rows):
    fields=("status","product_id","model","color","category","supplier","supplier_url","purchase",
            "market_regular","market_promo","market","seller_count","sale","minimum_price_conservative",
            "commission","acquiring","halva","delivery","profit_before_tax","margin_percent","markup_percent","target_markup_percent",
            "target_profit","bot_recommended_byn","purchase_vat_added","exchange_rate","discount_percent",
            "purchase_discount_percent","market_checked_at","stock_checked_at","stock_reason",
            "matched_retail_offers","onliner_key")
    def safe(value):
        # Excel must not interpret untrusted supplier titles as formulas.
        if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")):
            return "'"+value
        return value
    with Path(path).open("x", encoding="utf-8-sig", newline="") as file:
        writer=csv.DictWriter(file,fieldnames=fields,delimiter=";",extrasaction="ignore")
        writer.writeheader()
        writer.writerows({k:safe(v) if k in ("model","color","category","supplier","stock_reason") else v
                          for k,v in row.items()} for row in rows)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--own-shop-id", action="append", default=None, help="Repeat for each owned Onliner shop")
    parser.add_argument("--own-shop-name", default=os.getenv("RETAIL_OWN_SHOP_NAME",""))
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--max-seconds", type=int, default=180)
    parser.add_argument("--halva-additional", required=True, help="Additional fee in percent; explicitly use 0 if not applicable")
    parser.add_argument("--delivery", default="0")
    parser.add_argument("--undercut", default="1")
    parser.add_argument("--output", required=True, help="New CSV path; existing files are not overwritten")
    args=parser.parse_args(argv)
    own=args.own_shop_id or os.getenv("RETAIL_OWN_SHOP_IDS","").split(",")
    own=[x.strip() for x in own if x.strip()]
    if (not own and not args.own_shop_name.strip()) or any(not x.isascii() or not x.isdigit() or int(x)<=0 for x in own):
        parser.error("Provide --own-shop-id or exact --own-shop-name")
    if not 1<=args.limit<=200 or not 0<=args.offset<=20000 or not 1<=args.max_seconds<=900:
        parser.error("Pilot limits are 1–200 products and 1–900 seconds")
    options=dict(halva=args.halva_additional,delivery=args.delivery,undercut=args.undercut)
    try:
        from .pricing import ACQUIRING,TARIFFS
        quote(1,100,max(number(v[0]) for v in TARIFFS.values()),0,acquiring=ACQUIRING*100,**options)
    except ValueError as exc:
        parser.error(str(exc))
    if Path(args.output).exists():
        parser.error("Output already exists")
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    job,cards,offers,learned=snapshot()
    groups,stats=discover(cards,offers,learned)
    rows=scan(groups,own,own_name=args.own_shop_name,exchange_rate=job["exchange_rate"],limit=args.limit,offset=args.offset,max_seconds=args.max_seconds,**options)
    export_csv(args.output,rows)
    summary=dict(job_id=job["id"],exact_cards=len(cards),exchange_rate=job["exchange_rate"],rate_date=job["rate_date"],scope="latest_completed_review_candidates",
                 **stats,results=dict(Counter(r["status"] for r in rows)))
    print(json.dumps(summary,ensure_ascii=False,default=str))


if __name__=="__main__":
    main()
