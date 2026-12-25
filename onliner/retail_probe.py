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
