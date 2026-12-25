"""One-off read-only diagnostic of public stock data, no publication."""
import logging
from . import retail_stock

log = logging.getLogger(__name__)


def run():
    """Probe two observed A1 SKU URLs and one MTS SKU; no DB writes/orders."""
    from .store import connect
    try:
        with connect() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            rows=conn.execute("""SELECT DISTINCT ON (o.source_url)
                s.name AS supplier_name,o.original_name,o.source_url,o.price,o.currency
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE s.name='shop.a1.by' AND o.source_url IN (%s,%s)
                ORDER BY o.source_url,o.updated_at DESC LIMIT 2""",(
                    'https://shop.a1.by/catalog/p/accessories/headphones/wireless-headphones/earphones_huawei_freebuds_6i_black_1022570',
                    'https://shop.a1.by/catalog/p/phones/smartphones/apple_iphone_17_256_white_1028205',
                )).fetchall()
            mts=conn.execute("""SELECT s.name AS supplier_name,o.original_name,o.source_url,o.price,o.currency
                FROM offers o JOIN suppliers s ON s.id=o.supplier_id
                WHERE s.name='shop.mts.by' AND o.source_url IS NOT NULL
                ORDER BY CASE WHEN lower(o.original_name) LIKE '%%freebuds%%7i%%' THEN 0 ELSE 1 END,
                    o.updated_at DESC LIMIT 1""").fetchall()
        for row in [*rows,*mts]:
            result=retail_stock.check(dict(row))
            log.info('RETAIL_ONLINE_PROBE supplier=%s url=%s price=%s status=%s',
                row['supplier_name'],row['source_url'],row['price'],
                'online_minsk_verified' if result.get('ok') else result.get('reason'))
        log.info('RETAIL_ONLINE_PROBE done products=%s',len(rows)+len(mts))
    except Exception as exc:
        log.warning('RETAIL_ONLINE_PROBE unavailable type=%s',type(exc).__name__)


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
