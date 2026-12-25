"""One-off read-only diagnostic of public stock data, no publication."""
import logging
import re
from html import unescape
from . import retail_stock

log = logging.getLogger(__name__)


def run():
    from .store import connect
    from a1_catalog_dryrun import fetch
    try:
        with connect() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            rows = conn.execute("""SELECT DISTINCT ON (s.name)
                s.name AS network, o.original_name, to_jsonb(o)->>'source_url' AS url
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE s.name IN ('shop.a1.by','shop.mts.by')
                AND to_jsonb(o)->>'source_url' IS NOT NULL
                ORDER BY s.name, CASE WHEN lower(o.original_name) LIKE '%freebuds 6i%' THEN 0
                                      WHEN lower(o.original_name) LIKE '%freebuds 7i%' THEN 1 ELSE 2 END,
                                      o.updated_at DESC, o.original_name""").fetchall()
        for row in rows:
            net,url=row['network'],row['url']
            if not retail_stock.valid_url(net,url):
                log.info('RETAIL_PROBE invalid public URL network=%s',net)
                continue
            try:
                html=fetch(url,timeout=12,retries=1)
                # Record bounded public HTML contexts around inventory fields only.
                pattern=r'наличие в магазинах|наличие в салонах|самовывоз|Минск|stock(?:s|Level|Status|Quantity)?|pickup|storeAvailability|warehouse|pointOfService|showroom|availableForPickup'
                hits=list(re.finditer(pattern,html,re.I))
                log.info('RETAIL_PROBE network=%s url=%s bytes=%s hits=%s',net,url,len(html),len(hits))
                seen=set()
                for hit in hits:
                    label=hit.group().lower()
                    if label in seen:continue
                    seen.add(label)
                    snippet=unescape(html[max(0,hit.start()-130):min(len(html),hit.end()+230)])
                    snippet=re.sub(r'\s+',' ',snippet)
                    # No body dumps; never write request headers, cookies or credentials.
                    if re.search(r'password|token|secret|sessionid|authorization|cookie',snippet,re.I):continue
                    log.info('RETAIL_PROBE field network=%s %s',net,snippet[:360])
                    if len(seen)>=12:break
            except Exception as exc:
                log.info('RETAIL_PROBE fetch failed network=%s type=%s',net,type(exc).__name__)
        log.info('RETAIL_PROBE done networks=%s',len(rows))
    except Exception as exc:
        log.warning('RETAIL_PROBE unavailable type=%s',type(exc).__name__)


def audit():
    """Report the latest stored recommendations and strict regular alternatives."""
    from .store import connect, learned_colors
    from . import pricing, learning
    try:
        rules,_=learning.load_rules(learned_colors())
        with connect() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
            if not job or job['state']!='completed':
                log.info('RETAIL_AUDIT skipped: latest sync not completed')
                return
            jid=job['id']
            counts=conn.execute("""SELECT status,pricing->>'supplier_name' AS supplier,count(*) AS n
                FROM onliner_candidates WHERE last_job_id=%s AND pricing->>'supplier_name' IN ('shop.a1.by','shop.mts.by')
                GROUP BY status,pricing->>'supplier_name'""",(jid,)).fetchall()
            log.info('RETAIL_AUDIT job=%s stored=%s',jid,[dict(r) for r in counts])
            rows=conn.execute("""SELECT model,color,category,pricing,catalog_lookup FROM onliner_candidates
                WHERE last_job_id=%s AND model ILIKE '%%freebuds%%6i%%' AND catalog_lookup->>'status'='exact'""",(jid,)).fetchall()
            offers=conn.execute("""SELECT o.original_name,o.supplier_id,o.price,o.price_with_vat,o.currency,
                o.tax_status,o.condition_tags,s.name AS supplier_name,s.delivery_workdays
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE o.original_name ILIKE '%%freebuds%%6i%%'
                AND o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'""").fetchall()
        for row in rows:
            p=row['pricing'] or {};rate=p.get('rate')
            if not pricing.positive(rate):continue
            candidates=[]
            for offer in offers:
                if retail_stock.is_retail(offer['supplier_name']):continue
                if pricing.offer_mismatch(offer,row['model'],row['color'],row['category'],row['catalog_lookup'],learned=rules):continue
                v=pricing.purchase(offer,rate)
                if v:candidates.append(v)
            q=pricing.quote(min(candidates,key=lambda v:v['cost']),row['catalog_lookup']['section_id'],rate) if candidates else None
            log.info('RETAIL_AUDIT FreeBuds6i pid=%s color=%s stored_supplier=%s stored_cost=%s stored_sale=%s ordinary=%s',
                row['catalog_lookup']['product_id'],row['color'],p.get('supplier_name'),p.get('cost_byn'),p.get('recommended_byn'),
                {k:q[k] for k in ('supplier_name','original_name','raw','currency','tax','cost_byn','recommended_byn')} if q else None)
        log.info('RETAIL_AUDIT done')
    except Exception as exc:
        log.warning('RETAIL_AUDIT unavailable type=%s',type(exc).__name__)
