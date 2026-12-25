"""Dedicated Onliner job and approval storage; no writes to supplier tables."""
import hashlib
import json
import logging
import os
import re
import time
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)
RESULT_BATCH_SIZE = 500
RESULT_UPSERT = '''INSERT INTO onliner_candidates
    (fingerprint,first_job_id,last_job_id,category,model,color,price_byn,reason,candidate_product_ids,review_kind,status,supplier_count,assortment_priority,catalog_lookup,pricing)
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON CONFLICT (fingerprint) DO UPDATE SET last_job_id=EXCLUDED.last_job_id,
    price_byn=EXCLUDED.price_byn,reason=EXCLUDED.reason,
    candidate_product_ids=EXCLUDED.candidate_product_ids,
    review_kind=EXCLUDED.review_kind,supplier_count=EXCLUDED.supplier_count,assortment_priority=EXCLUDED.assortment_priority,catalog_lookup=EXCLUDED.catalog_lookup,pricing=EXCLUDED.pricing,last_seen_at=now()'''


def connect():
    return psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row, connect_timeout=10)


def ids(key):
    return {int(x) for x in re.findall(r'\d+', os.getenv(key, ''))}


def launch_ids():
    return ids('ONLINER_LAUNCH_ADMIN_IDS')


def approval_ids():
    return ids('ONLINER_APPROVAL_ADMIN_IDS')


def init():
    with connect() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS onliner_jobs (
          id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','completed','failed')),
          stage TEXT NOT NULL DEFAULT 'queued',
          started_by BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ,
          heartbeat_at TIMESTAMPTZ,
          summary JSONB NOT NULL DEFAULT '{}'::jsonb, error TEXT)''')
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS onliner_one_active_job ON onliner_jobs ((1)) WHERE state IN ('queued','running')")
        conn.execute('''CREATE TABLE IF NOT EXISTS onliner_candidates (
          id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          fingerprint TEXT NOT NULL UNIQUE,
          first_job_id BIGINT REFERENCES onliner_jobs(id),
          last_job_id BIGINT REFERENCES onliner_jobs(id),
          category TEXT, model TEXT NOT NULL, color TEXT,
          price_byn NUMERIC(16,2), reason TEXT,
          candidate_product_ids TEXT,
          review_kind TEXT NOT NULL CHECK (review_kind IN ('candidate','uncertain')),
          status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','needs_review')),
          decision_by BIGINT, decided_at TIMESTAMPTZ,
          last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now())''')
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS supplier_count INTEGER NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS assortment_priority TEXT NOT NULL DEFAULT 'normal'")
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS catalog_lookup JSONB NOT NULL DEFAULT '{}'::jsonb")
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS pricing JSONB NOT NULL DEFAULT '{}'::jsonb")
        conn.execute('''CREATE TABLE IF NOT EXISTS onliner_decisions (
          id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          candidate_id BIGINT NOT NULL REFERENCES onliner_candidates(id),
          actor_id BIGINT NOT NULL,
          previous_status TEXT NOT NULL, new_status TEXT NOT NULL,
          changed_at TIMESTAMPTZ NOT NULL DEFAULT now())''')
        init_learning(conn)
        from .promo import init_settings
        init_settings(conn)
        from .publication import init_publication
        init_publication(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS onliner_preparation_slots (
            slot TIMESTAMPTZ PRIMARY KEY, job_id BIGINT NOT NULL REFERENCES onliner_jobs(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        from .autopilot import init_settings as init_autopilot
        init_autopilot(conn)
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS manager_price_byn NUMERIC(16,2)")
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS manager_price_by BIGINT")
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS manager_price_at TIMESTAMPTZ")
        conn.execute("ALTER TABLE onliner_candidates ADD COLUMN IF NOT EXISTS price_fixed BOOLEAN NOT NULL DEFAULT FALSE")


def init_learning(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_model_palettes (
        category TEXT NOT NULL, family TEXT NOT NULL, colors TEXT[] NOT NULL,
        actor_id BIGINT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY(category,family))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_color_learning (
        product_id TEXT NOT NULL, category TEXT NOT NULL, model TEXT NOT NULL,
        shop_color TEXT NOT NULL, supplier_color TEXT NOT NULL,
        accepted BOOLEAN NOT NULL, actor_id BIGINT NOT NULL,
        decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY(product_id,category,model,shop_color,supplier_color))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_supplier_color_learning (
        supplier_id BIGINT NOT NULL, category TEXT NOT NULL, family TEXT NOT NULL,
        shop_color TEXT NOT NULL, supplier_color TEXT NOT NULL,
        accepted BOOLEAN NOT NULL, actor_id BIGINT NOT NULL,
        decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY(supplier_id,category,family,shop_color,supplier_color))""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS onliner_supplier_color_one_target
        ON onliner_supplier_color_learning(supplier_id,category,family,supplier_color)
        WHERE accepted""")


def learned_colors():
    with connect() as conn:
        return (conn.execute('SELECT * FROM onliner_color_learning').fetchall() +
                conn.execute('SELECT * FROM onliner_supplier_color_learning').fetchall() +
                conn.execute('SELECT category,family,colors FROM onliner_model_palettes').fetchall())


def decide_color(candidate_id, index, actor_id, accepted):
    if actor_id not in approval_ids():return 'denied'
    from .learning import scope, family_scope, obvious_conflict
    with connect() as conn:
        row=conn.execute('SELECT * FROM onliner_candidates WHERE id=%s FOR UPDATE',(candidate_id,)).fetchone()
        if not row or row['status'] not in ('pending','needs_review'):return 'missing'
        lookup=row.get('catalog_lookup') or {}
        options=(row.get('pricing') or {}).get('color_suggestions') or []
        if lookup.get('status')!='exact' or not 0<=index<len(options):return 'missing'
        ex=options[index]
        key=scope(lookup,row['category'],row['model'],row['color'])
        if not key or not ex.get('color'):return 'missing'
        if accepted and obvious_conflict(row['color'],ex['color']):return 'conflict'
        family_key=family_scope(lookup,row['category'],row['model'],row['color'],ex.get('supplier_id'))
        if accepted and family_key:
            from .palette import advice
            profile=conn.execute('SELECT colors FROM onliner_model_palettes WHERE category=%s AND family=%s',
                                 family_key[2:4]).fetchone()
            if advice(family_key[3].split('|')[0],ex['color'],row['color'],
                      tuple(profile['colors']) if profile else ())[0]=='conflict':
                return 'conflict'
        if family_key:
            # One supplier alias must not point at two different colors of the
            # same model/market. The unique index also protects concurrent edits.
            try:
                conn.execute("""INSERT INTO onliner_supplier_color_learning
                    (supplier_id,category,family,shop_color,supplier_color,accepted,actor_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(supplier_id,category,family,shop_color,supplier_color)
                    DO UPDATE SET accepted=EXCLUDED.accepted,actor_id=EXCLUDED.actor_id,decided_at=now()""",
                    (*family_key[1:],ex['color'],bool(accepted),actor_id))
            except psycopg.errors.UniqueViolation:
                conn.rollback()
                return 'conflict'
            return 'ok'
        conn.execute("""INSERT INTO onliner_color_learning
            (product_id,category,model,shop_color,supplier_color,accepted,actor_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(product_id,category,model,shop_color,supplier_color)
            DO UPDATE SET accepted=EXCLUDED.accepted,actor_id=EXCLUDED.actor_id,decided_at=now()""",
            (*key,ex['color'],bool(accepted),actor_id))
        return 'ok'


def enqueue(user_id):
    try:
        with connect() as conn:
            conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
            if conn.execute("SELECT id FROM onliner_publication_attempts WHERE state IN ('queued','checking','sending','accepted') LIMIT 1").fetchone():
                raise ValueError('Сначала завершите очередь публикаций Onlíner.')
            row = conn.execute('INSERT INTO onliner_jobs(started_by) VALUES (%s) RETURNING id', (user_id,)).fetchone()
            # Review items belong to one sync session only. A new session starts
            # with an empty queue; do not accumulate stale candidates across runs.
            conn.execute('DELETE FROM onliner_decisions')
            deleted = conn.execute('DELETE FROM onliner_candidates').rowcount
            return row['id'], True
    except psycopg.errors.UniqueViolation:
        with connect() as conn:
            row = conn.execute("SELECT id FROM onliner_jobs WHERE state IN ('queued','running') ORDER BY id LIMIT 1").fetchone()
            return (row['id'] if row else None), False


def schedule_slot(now):
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    local=now.astimezone(ZoneInfo('Europe/Minsk'))
    for hour in (17,11):
        slot=local.replace(hour=hour,minute=0,second=0,microsecond=0)
        if slot<=local<slot+timedelta(hours=3):return slot
    return None

def enqueue_scheduled(now):
    """Claim a Minsk schedule slot and its sync in the same DB transaction."""
    slot=schedule_slot(now)
    if slot is None:return None
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        if conn.execute('SELECT 1 FROM onliner_preparation_slots WHERE slot=%s',(slot,)).fetchone():return None
        if conn.execute("SELECT 1 FROM onliner_publication_attempts WHERE state IN ('queued','checking','sending','accepted') LIMIT 1").fetchone():return None
        if conn.execute("SELECT 1 FROM onliner_jobs WHERE state IN ('queued','running') LIMIT 1").fetchone():return None
        # A manual preparation just before the schedule covers the same slot.
        prior=conn.execute("""SELECT id FROM onliner_jobs WHERE created_at>=%s::timestamptz-interval '10 minutes'
            AND state='completed' ORDER BY id DESC LIMIT 1""",(slot,)).fetchone()
        if prior:
            conn.execute('INSERT INTO onliner_preparation_slots(slot,job_id) VALUES (%s,%s)',(slot,prior['id']))
            return None
        row=conn.execute("INSERT INTO onliner_jobs(started_by) VALUES (NULL) RETURNING id").fetchone()
        conn.execute('INSERT INTO onliner_preparation_slots(slot,job_id) VALUES (%s,%s)',(slot,row['id']))
        conn.execute('DELETE FROM onliner_decisions')
        conn.execute('DELETE FROM onliner_candidates')
        return row['id']

def current_job():
    with connect() as conn:
        return conn.execute('SELECT * FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()


def claim():
    with connect() as conn:
        row = conn.execute("""UPDATE onliner_jobs SET state='running',stage='starting',started_at=now(),heartbeat_at=now()
            WHERE id=(SELECT id FROM onliner_jobs WHERE state='queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *""").fetchone()
        return row


def stage(job_id, label):
    with connect() as conn:
        conn.execute("UPDATE onliner_jobs SET stage=%s,heartbeat_at=now() WHERE id=%s AND state='running'", (label, job_id))


def fail(job_id, error):
    with connect() as conn:
        conn.execute("UPDATE onliner_jobs SET state='failed',stage='error',finished_at=now(),error=%s WHERE id=%s", (str(error)[:1800], job_id))


def complete(job_id, sheets, stats, parser_stats):
    """Atomic result commit; never publish; never reset prior administrator decisions."""
    started = time.monotonic()
    pending = 0
    review = 0
    batch = []
    batches = proof_checks = 0
    with connect() as conn:
        def flush():
            nonlocal batches
            if not batch:
                return
            # Psycopg 3.2 pipelines executemany; avoid one network round trip
            # per product while preserving statement order, including repeated
            # fingerprints. All batches share the original transaction.
            with conn.cursor() as cur:
                cur.executemany(RESULT_UPSERT, batch)
            batches += 1
            batch.clear()

        profiles={x['product_id']:x for x in conn.execute('SELECT * FROM onliner_publication_profiles').fetchall()}
        for title, kind in (('Можно добавить','candidate'),('Проверить','uncertain')):
            rows = next((r for name,r in sheets if name == title), [])
            if not rows: continue
            header = [str(v) for v in rows[0]]
            if len(set(header)) != len(header):
                raise RuntimeError('Onliner: duplicate report columns')
            for values in rows[1:]:
                if len(values) != len(header):
                    raise RuntimeError('Onliner: report row/header length mismatch')
                data = dict(zip(header, values))
                if int(data.get('Актуальных поставщиков') or 0) < 0:
                    raise RuntimeError('Onliner: invalid supplier count')
                model = str(data.get('Модель магазина') or '').strip()
                if not model: continue
                category = str(data.get('Категория магазина') or '')
                color = str(data.get('Цвет магазина') or '')
                fingerprint = hashlib.sha256(json.dumps([category.casefold(),model.casefold(),color.casefold()], ensure_ascii=False).encode()).hexdigest()
                price = data.get('Цена, BYN')
                if not isinstance(price,(float,int)) or price <= 0: continue
                reason = str(data.get('Причина') or '')
                candidates = str(data.get('productId Onliner') or '')
                new_pricing=data.get('Рекомендация цены') or {}
                new_lookup=data.get('Результат поиска в каталоге') or {}
                if new_lookup.get('published_only'):
                    fingerprint=hashlib.sha256(json.dumps([category,model,color,'published',new_lookup.get('product_id')],ensure_ascii=False).encode()).hexdigest()
                profile=profiles.get(str(new_lookup.get('product_id')))
                if profile and str(new_lookup.get('section_id'))==profile['section_id'] and str(new_lookup.get('manufacturer_id'))==profile['manufacturer_id'] and str(new_pricing.get('supplier_id'))==profile['supplier_id']:
                    new_lookup=dict(new_lookup,publication_profile=profile['profile'])
                if new_pricing.get('manufacturer_proof'):
                    # Do not silently carry an old approval to a new fact-backed
                    # quote. Preserve rejected rows and record system re-review.
                    # The prior ordered upserts must already be visible to this
                    # check (including a previous row with the same fingerprint).
                    flush()
                    proof_checks += 1
                    previous=conn.execute("""SELECT id,status,pricing,catalog_lookup FROM onliner_candidates
                        WHERE fingerprint=%s AND status='approved' FOR UPDATE""",(fingerprint,)).fetchone()
                    if previous:
                        fields=('supplier_id','original_name','cost_byn','recommended_byn','manufacturer_proof')
                        changed=any(previous['pricing'].get(k)!=new_pricing.get(k) for k in fields)
                        changed=changed or str(previous['catalog_lookup'].get('product_id'))!=str(new_lookup.get('product_id'))
                        if changed:
                            reset='pending' if kind=='candidate' else 'needs_review'
                            conn.execute("""UPDATE onliner_candidates SET status=%s,decision_by=NULL,decided_at=NULL
                                WHERE id=%s""",(reset,previous['id']))
                            conn.execute("""INSERT INTO onliner_decisions(candidate_id,actor_id,previous_status,new_status)
                                VALUES (%s,0,'approved',%s)""",(previous['id'],reset))
                batch.append((fingerprint,job_id,job_id,category,model,color,price,reason,candidates,kind,
                     'pending' if kind == 'candidate' else 'needs_review',int(data.get('Актуальных поставщиков') or 0),str(data.get('Приоритет ассортимента') or 'normal'),Jsonb(new_lookup),Jsonb(new_pricing)))
                if len(batch) >= RESULT_BATCH_SIZE:
                    flush()
                if kind == 'candidate': pending += 1
                else: review += 1
        flush()
        # Reapply persistent product-level prices only to exact catalog matches.
        conn.execute("""UPDATE onliner_candidates c SET manager_price_byn=f.price,
            manager_price_by=f.actor_id,manager_price_at=f.updated_at,price_fixed=TRUE
            FROM onliner_fixed_prices f WHERE c.last_job_id=%s
            AND c.catalog_lookup->>'status'='exact'
            AND c.catalog_lookup->>'product_id'=f.product_id""",(job_id,))
        summary = dict(stats)
        summary.update({'candidate_rows': pending, 'uncertain_rows':review, 'parser':parser_stats,
                        'result_storage': {'rows':pending+review,'batches':batches,'proof_checks':proof_checks}})
        conn.execute("UPDATE onliner_jobs SET state='completed',stage='done',finished_at=now(),summary=%s WHERE id=%s",(Jsonb(summary),job_id))
    log.info('RESULT_STORAGE job=%s rows=%s batches=%s proof_checks=%s seconds=%.2f',
             job_id,pending+review,batches,proof_checks,time.monotonic()-started)
    return summary


def counts():
    with connect() as conn:
        return conn.execute("SELECT status,count(*) AS n FROM onliner_candidates GROUP BY status").fetchall()


APPLE_READY = "catalog_lookup->>'status'='exact' AND pricing->>'status'='ok' AND lower(catalog_lookup->>'manufacturer_name')='apple'"
IPHONE_FIRST = "CASE WHEN lower(catalog_lookup->>'manufacturer_name')='apple' AND (model ~* '(^|[[:space:]])iphone([[:space:]]|$)') THEN 0 WHEN lower(catalog_lookup->>'manufacturer_name')='apple' THEN 1 ELSE 2 END"

QUEUE_FILTERS={
    'all': 'TRUE',
    'fast_review': "pricing->>'status'='no_offer' AND COALESCE((pricing->'supplier_counts'->>'fast_model')::int,0)>0 AND COALESCE((pricing->'supplier_counts'->>'fast')::int,0)=0",
    'learning': "pricing->>'status'='no_offer' AND jsonb_array_length(COALESCE(pricing->'color_suggestions','[]'::jsonb))>0",
    'ready': "catalog_lookup->>'status'='exact' AND pricing->>'status'='ok' AND (lower(catalog_lookup->>'manufacturer_name')='apple' OR catalog_lookup->>'publication_intent' IN ('new','update'))",
    'ready_all': "pricing->>'status'='ok'",
    'procurement': "catalog_lookup->>'status'='exact' AND COALESCE(pricing->>'status','')<>'ok'",
    'missing': "catalog_lookup->>'status'='not_found' AND COALESCE(catalog_lookup->'public_lookup'->>'status','')<>'public_exact' AND COALESCE(assortment_priority,'')<>'old_review'",
    'public_found': "catalog_lookup->>'status'='not_found' AND catalog_lookup->'public_lookup'->>'status'='public_exact'",
    'old_devices': "catalog_lookup->>'status'='not_found' AND assortment_priority='old_review' AND COALESCE(catalog_lookup->'public_lookup'->>'status','')<>'public_exact'",
    'ambiguous': "catalog_lookup->>'status'='ambiguous'",
    'other': "COALESCE(catalog_lookup->>'status','') NOT IN ('exact','not_found','ambiguous')",
}

def list_candidates(offset=0, limit=5, group='all'):
    clause=QUEUE_FILTERS.get(group)
    if clause is None: raise ValueError('unknown queue group')
    with connect() as conn:
        return conn.execute("""SELECT * FROM onliner_candidates WHERE status IN ('pending','needs_review')
            AND ("""+clause+""")
            ORDER BY """+IPHONE_FIRST+""", CASE WHEN assortment_priority='old_review' THEN 2 WHEN status='pending' THEN 0 ELSE 1 END,supplier_count DESC,id LIMIT %s OFFSET %s""",(limit,offset)).fetchall()

def queue_counts():
    with connect() as conn:
        row=conn.execute("""SELECT """+', '.join('count(*) FILTER (WHERE ('+clause+')) AS '+key for key,clause in QUEUE_FILTERS.items() if key!='all')+"""
            FROM onliner_candidates WHERE status IN ('pending','needs_review')""").fetchone()
        return dict(row)


def procurement_export():
    """Snapshot all unpriced exact-ID candidates of the latest completed job."""
    with connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        if not job or job['state']!='completed':
            raise ValueError('Для выгрузки нужна завершённая сверка.')
        rows=conn.execute("""SELECT * FROM onliner_candidates WHERE last_job_id=%s AND ("""+QUEUE_FILTERS['procurement']+""")
            ORDER BY """+IPHONE_FIRST+""",category,model,color,id""",(job['id'],)).fetchall()
        return job['id'],rows


def get_candidate(candidate_id):
    with connect() as conn:
        return conn.execute('SELECT * FROM onliner_candidates WHERE id=%s',(candidate_id,)).fetchone()


def set_manager_price(candidate_id,actor_id,value):
    from .publication_draft import parse_price
    if actor_id not in approval_ids():return 'denied'
    price=parse_price(value) if value is not None else None
    with connect() as conn:
        row=conn.execute('SELECT * FROM onliner_candidates WHERE id=%s FOR UPDATE',(candidate_id,)).fetchone()
        if not row or row['status'] not in ('pending','needs_review'):return 'missing'
        if row.get('price_fixed'):return 'unresolved'
        lookup=row.get('catalog_lookup') or {}
        p=row.get('pricing') or {}
        if lookup.get('status')!='exact' or p.get('status')!='ok' or (str(lookup.get('manufacturer_name','')).lower()!='apple' and lookup.get('publication_intent') not in ('new','update')):return 'unresolved'
        conn.execute('UPDATE onliner_candidates SET manager_price_byn=%s,manager_price_by=%s,manager_price_at=now() WHERE id=%s',
                     (price,actor_id,candidate_id))
        return 'ok'


def approved_apple():
    with connect() as conn:
        job=conn.execute('SELECT * FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        if not job or job['state']!='completed':return []
        return conn.execute("SELECT * FROM onliner_candidates WHERE last_job_id=%s AND status='approved' AND ("+APPLE_READY+") ORDER BY "+IPHONE_FIRST+",id",(job['id'],)).fetchall()


def decide(candidate_id, actor_id, new_status):
    if new_status not in ('approved','rejected'): raise ValueError('invalid decision')
    if actor_id not in approval_ids():return 'denied'
    with connect() as conn:
        with conn.transaction():
            row = conn.execute('SELECT * FROM onliner_candidates WHERE id=%s FOR UPDATE',(candidate_id,)).fetchone()
            if not row: return 'missing'
            if row['status'] not in ('pending','needs_review'): return 'already'
            if new_status=='approved' and ((row.get('catalog_lookup') or {}).get('status')!='exact' or (row.get('pricing') or {}).get('status')!='ok' or (str((row.get('catalog_lookup') or {}).get('manufacturer_name','')).lower()!='apple' and (row.get('catalog_lookup') or {}).get('publication_intent') not in ('new','update'))): return 'unresolved'
            if new_status=='approved' and ((row.get('pricing') or {}).get('manufacturer_proof') or (row.get('pricing') or {}).get('verification')=='manufacturer_facts'):
                from .publication import verify_purchase
                try:verify_purchase(row)
                except Exception:return 'purchase_changed'
            conn.execute('''UPDATE onliner_candidates SET status=%s,decision_by=%s,decided_at=now() WHERE id=%s''',(new_status,actor_id,candidate_id))
            conn.execute('''INSERT INTO onliner_decisions(candidate_id,actor_id,previous_status,new_status)
                VALUES (%s,%s,%s,%s)''',(candidate_id,actor_id,row['status'],new_status))
            return 'ok'


