"""Persistent, bounded name-derived discovery index for the combined supplier scan.

No price, stock, tax, supplier context, learned rules or match decisions are
cached. Existing strict verifier still decides every discovered purchase.
Missing/stale entries fall back to the original pure functions.
"""
from functools import lru_cache
from contextlib import contextmanager, ExitStack
import hashlib
import json
import logging
import os
from pathlib import Path
import time

log=logging.getLogger(__name__)
BATCH=1000
MAX_NAME=1000
FORMAT=1
# Hash every implementation dependency so a parser deploy cannot reuse
# obsolete evidence. No dependence on file mtimes or process identity.
DEPENDENCIES=('product_parser.py','onliner/availability.py','onliner/comparison.py',
              'onliner/product_identity.py','onliner/sim_types.py','onliner/supplier_index.py','onliner/macbook.py')
FIELDS={'model','storage','ram','color','year','sim','network'}
BASE_SELECT="""SELECT o.original_name,o.supplier_id,o.price,o.price_with_vat,o.currency,
                    o.tax_status,o.condition_tags,s.name AS supplier_name,s.delivery_workdays,o.updated_at AS offer_updated_at,
                    o.stock_quantity,
                    CASE WHEN lower(trim(s.name)) IN ('shop.a1.by','shop.mts.by') THEN to_jsonb(o)->>'source_url' END AS source_url"""
BASE_FROM=""" FROM offers o JOIN suppliers s ON s.id=o.supplier_id"""
BASE_WHERE=""" WHERE o.updated_at >= now() - s.validity_hours * INTERVAL '1 hour'
                      AND o.price > 0 AND o.currency IN ('USD','BYN')
                      AND (o.stock_quantity IS NULL OR o.stock_quantity > 0)"""
LEGACY_SQL=BASE_SELECT+BASE_FROM+BASE_WHERE
INDEX_SQL=BASE_SELECT+", d.payload AS discovery_payload"+BASE_FROM+"""
 LEFT JOIN supplier_name_discovery d
 ON d.name_hash=md5(o.original_name) AND d.original_name=o.original_name
 AND d.parser_version=%s"""+BASE_WHERE


@lru_cache(maxsize=1)
def version():
    base=Path(__file__).resolve().parent.parent
    h=hashlib.sha256(str(FORMAT).encode())
    for name in DEPENDENCIES:
        h.update(name.encode());h.update((base/name).read_bytes())
    return h.hexdigest()


def enabled():
    return os.getenv('SUPPLIER_DISCOVERY_INDEX','0')=='1'


def setting(key,default,minimum,maximum):
    try:return max(minimum,min(maximum,int(os.getenv(key,str(default)))))
    except (ValueError,TypeError):return default


def name_hash(name):
    return hashlib.md5(name.encode('utf-8'),usedforsecurity=False).hexdigest()


def derive(name):
    from . import availability as av, comparison as cmp, product_identity as identity
    return dict(variant=av.variant(name),
                names=sorted({cmp.nrm(identity.normalize_name(name)),
                              cmp.nrm(identity.normalize_device_name(name))}))


def valid(payload):
    if not isinstance(payload,dict) or set(payload)!={'variant','names'}:return False
    names=payload['names'];v=payload['variant']
    if not isinstance(names,list) or not 1<=len(names)<=2 or not all(isinstance(n,str) for n in names):return False
    if v is None:return True
    if not isinstance(v,dict) or not {'model','storage','color','year','sim','network'}<=set(v)<=FIELDS:return False
    if not isinstance(v['model'],str) or not v['model']:return False
    return all(x is None or (type(x) is int if k in ('storage','ram','year') else isinstance(x,str))
               for k,x in v.items())


def init(conn):
    conn.execute("SET LOCAL lock_timeout = '2s'")
    conn.execute("SET LOCAL statement_timeout = '30s'")
    conn.execute("""CREATE TABLE IF NOT EXISTS supplier_name_discovery (
        name_hash text PRIMARY KEY, original_name text NOT NULL,
        parser_version text NOT NULL, model_key text, payload jsonb NOT NULL,
        indexed_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("""CREATE INDEX IF NOT EXISTS supplier_name_discovery_model_idx
        ON supplier_name_discovery(parser_version,model_key) WHERE model_key IS NOT NULL""")


UPSERT="""INSERT INTO supplier_name_discovery
    (name_hash,original_name,parser_version,model_key,payload)
    VALUES (%s,%s,%s,%s,%s::jsonb)
    ON CONFLICT(name_hash) DO UPDATE SET parser_version=EXCLUDED.parser_version,
        model_key=EXCLUDED.model_key,payload=EXCLUDED.payload,indexed_at=now()
    WHERE supplier_name_discovery.original_name=EXCLUDED.original_name
      AND supplier_name_discovery.parser_version IS DISTINCT FROM EXCLUDED.parser_version"""


class Discovery:
    def __init__(self,connect,*,active=False,memo=None):
        self.connect=connect
        self.active=False
        self.write_enabled=False
        self.parser_version=None
        self.pending={}
        self.memo=memo
        self.stats=dict(enabled=active,mode='legacy',hits=0,misses=0,parsed=0,
                        queued=0,written=0,invalid=0,write_errors=0,read_fallback=0,
                        write_seconds=0.0,setup_seconds=0.0)
        if not active:return
        started=time.monotonic()
        try:
            self.parser_version=version()
            if self.memo is not None:
                self.memo.bind(self.parser_version)
                self.stats.update(memory_hits=0,memory_before=len(self.memo.entries),
                                  memory_budget_bytes=self.memo.budget)
            self.write_limit=setting('SUPPLIER_INDEX_WRITE_LIMIT',250000,0,2000000)
            max_entries=setting('SUPPLIER_INDEX_MAX_ENTRIES',2000000,1000,10000000)
            with connect() as conn:
                init(conn)
                total=conn.execute("SELECT count(*) AS n FROM supplier_name_discovery").fetchone()['n']
                current=conn.execute("SELECT count(*) AS n FROM supplier_name_discovery WHERE parser_version=%s",
                                     (self.parser_version,)).fetchone()['n']
            self.stats.update(entries_before=total,current_before=current,parser_version=self.parser_version[:12],
                              mode='indexed',write_limit=self.write_limit,max_entries=max_entries)
            # Conservative ceiling: old entries count too. Existing cached
            # entries remain usable even when the write budget is exhausted.
            self.remaining=min(self.write_limit,max(0,max_entries-total))
            self.active=True
            self.write_enabled=self.remaining>0
        except Exception as exc:
            self.stats['setup_error']=type(exc).__name__
            log.warning('SUPPLIER_INDEX setup failed: %s; legacy discovery',type(exc).__name__)
        finally:self.stats['setup_seconds']=round(time.monotonic()-started,3)

    def query(self,cur):
        if self.active:cur.execute(INDEX_SQL,(self.parser_version,))
        else:cur.execute(LEGACY_SQL)

    @contextmanager
    def stream(self):
        """Keep the transaction owning a non-holdable cursor open through FETCH.

        No nested transaction context around DECLARE on a fresh connection:
        that context would commit and destroy the cursor before iteration.
        Recover only opening errors, never partially consumed streams.
        """
        with ExitStack() as stack:
            try:
                conn=stack.enter_context(self.connect())
                cur=stack.enter_context(conn.cursor(name='onliner_pricing'))
                self.query(cur)
            except Exception:
                if not self.active:raise
                # Unwind using the real exception so psycopg rolls back.
                # A cursor's close may itself fail on an aborted transaction.
                import sys
                try:stack.__exit__(*sys.exc_info())
                except Exception as exc:
                    log.warning('SUPPLIER_INDEX cleanup failed: %s',type(exc).__name__)
                self.disable_read()
                log.warning('SUPPLIER_INDEX read setup failed; retrying legacy on a fresh connection')
                conn=stack.enter_context(self.connect())
                cur=stack.enter_context(conn.cursor(name='onliner_pricing'))
                self.query(cur)
            yield cur

    def disable_read(self):
        self.active=False;self.write_enabled=False
        self.stats['mode']='legacy';self.stats['read_fallback']+=1

    def get(self,offer,*,need_names=True):
        name=offer['original_name']
        if not self.active:
            from . import availability as av, comparison as cmp, product_identity as identity
            key=av.variant(name)
            names={cmp.nrm(identity.normalize_name(name)),cmp.nrm(identity.normalize_device_name(name))} if need_names else ()
            return key,names
        payload=offer.get('discovery_payload')
        if valid(payload):
            self.stats['hits']+=1
        else:
            if payload is not None:self.stats['invalid']+=1
            self.stats['misses']+=1
            payload=self.pending.get(name)
            if payload is None:
                payload=self.memo.get(name) if self.memo is not None else None
                if payload is None:
                    payload=derive(name);self.stats['parsed']+=1
                    if self.memo is not None:
                        self.memo.put(name,payload)
                else:
                    self.stats['memory_hits']+=1
                if self.write_enabled and len(name)<=MAX_NAME and self.remaining>0:
                    self.pending[name]=payload;self.remaining-=1;self.stats['queued']+=1
                    if len(self.pending)>=BATCH:self.flush()
        return payload['variant'],set(payload['names']) if need_names else ()

    def flush(self):
        if not self.pending:return
        pending=self.pending;self.pending={}
        if not self.write_enabled:return
        started=time.monotonic()
        try:
            with self.connect() as conn:
                conn.execute("SET LOCAL lock_timeout = '2s'")
                conn.execute("SET LOCAL statement_timeout = '30s'")
                with conn.cursor() as cur:
                    data=[]
                    for name,p in pending.items():
                        key=p['variant']
                        data.append((name_hash(name),name,self.parser_version,key['model'] if key else None,
                                     json.dumps(p,ensure_ascii=False,separators=(',',':'))))
                    cur.executemany(UPSERT,data)
                    written=cur.rowcount
            self.stats['written']+=max(0,written)
        except Exception as exc:
            self.write_enabled=False;self.stats['write_errors']+=1
            log.warning('SUPPLIER_INDEX write disabled: %s; legacy derivation on misses',type(exc).__name__)
        finally:self.stats['write_seconds']+=time.monotonic()-started

    def finish(self):
        self.flush()
        result=dict(self.stats)
        result['write_seconds']=round(result['write_seconds'],3)
        if self.active:
            n=result['hits']+result['misses']
            result['hit_pct']=round(100*result['hits']/n,2) if n else 0
            if self.memo is not None:
                result.update(memory_entries=len(self.memo.entries),
                              memory_estimated_bytes=self.memo.estimated_bytes)
        return result

