"""Opt-in iPhone automation. Plan one completed sync and use the existing PATCH queue."""
from collections import Counter
from decimal import Decimal
import logging
from uuid import uuid4

import requests
from . import publication as pub, promo
from .product_identity import excluded_iphone

log = logging.getLogger(__name__)
MAX_CHANGE = Decimal('0.10')
MAX_BATCH = 500
DEFAULT = {'enabled': False, 'revision': 0, 'actor_id': None}
ACTIVE = ('queued', 'checking', 'sending', 'accepted')


def init_settings(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_autopilot_settings (
        id INTEGER PRIMARY KEY CHECK(id=1), enabled BOOLEAN NOT NULL DEFAULT FALSE,
        revision BIGINT NOT NULL DEFAULT 0, actor_id BIGINT,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_autopilot_runs (
        job_id BIGINT PRIMARY KEY, batch_id UUID NOT NULL UNIQUE,
        revision BIGINT NOT NULL, summary JSONB NOT NULL,
        reported BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")


def get_settings(conn=None):
    if conn is None:
        from .store import connect
        with connect() as db:
            return get_settings(db)
    return dict(conn.execute('SELECT enabled,revision,actor_id FROM onliner_autopilot_settings WHERE id=1').fetchone() or DEFAULT)


def authorized(actor):
    from . import store
    return type(actor) is int and actor in store.launch_ids() and actor in store.approval_ids()


def set_enabled(actor, enabled, expected_revision):
    """Persist explicit consent, and revoke auto-only queued requests on disable."""
    from .store import connect
    if not authorized(actor):
        raise PermissionError('Доступ только согласующим администраторам Onlíner.')
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        old = get_settings(conn)
        if old['revision'] != expected_revision:
            raise ValueError('Настройки изменились. Открой автопилот заново.')
        if old['enabled'] == enabled:
            return old, 0
        revision = old['revision'] + 1
        conn.execute("""INSERT INTO onliner_autopilot_settings(id,enabled,revision,actor_id)
            VALUES(1,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET enabled=EXCLUDED.enabled,
            revision=EXCLUDED.revision,actor_id=EXCLUDED.actor_id,updated_at=now()""",
            (enabled, revision, actor))
        cancelled = 0
        if not enabled:
            cancelled = conn.execute("""UPDATE onliner_publication_attempts
                SET state='blocked',detail='Автопилот отключён до отправки',updated_at=now()
                WHERE autopilot_revision IS NOT NULL AND state='queued'""").rowcount
        return {'enabled': enabled, 'revision': revision, 'actor_id': actor}, cancelled


def live(settings):
    return settings['enabled'] and authorized(settings['actor_id']) and pub.publication_mode() == 'iphone'


def sync_settings():
    """Capture consent at the start; never retroactively publish an old sync."""
    try:
        settings = get_settings()
        return settings if live(settings) else dict(DEFAULT)
    except Exception as exc:
        log.warning('Autopilot settings unavailable: %s',type(exc).__name__)
        return dict(DEFAULT)


def auto_payload(item, discounts):
    """Use the manual approval checks, with extra automatic exclusions."""
    from .publication_webapp import approval_check
    lookup = item.get('catalog_lookup') or {}
    if (item.get('assortment_priority') == 'old_review'
            or excluded_iphone(item.get('model')) or excluded_iphone(lookup.get('title'))):
        raise ValueError('Старая модель')
    if lookup.get('autopilot_intent') not in ('new','update'):
        raise ValueError('Нет подтверждённого направления сверки')
    if item.get('manager_price_byn') is not None:
        raise ValueError('Цена задана вручную')
    digest, payload = approval_check(item, discounts)
    # Bind the actual intended operation as well as the approved quote.
    return digest, payload


def guarded_plan(item, payload, whole, section):
    plan = pub.offer_plan(whole, section, payload)
    intent = item['catalog_lookup']['autopilot_intent']
    mode = plan['mode']
    if mode == 'same':
        return plan
    if mode != intent:
        raise ValueError('Наличие на Onlíner изменилось после сверки')
    if mode == 'update':
        old = plan['old']
        if old.get('inStock') is not True and str(old.get('inStock')).strip().lower() not in ('да','true','1'):
            raise ValueError('Действующее предложение не в наличии; ручная проверка')
        regular, old_promo = Decimal(str(old['price'])), Decimal(str(old.get('pricePromo') or '0'))
        new_regular, new_promo = Decimal(payload['price']), Decimal(payload['pricePromo'])
        if old_promo >= regular:
            raise ValueError('Некорректная действующая промоцена')
        # Bound both public prices (regular and effective promotional price).
        effective = old_promo if old_promo > 0 else regular
        new_effective = new_promo if new_promo > 0 else new_regular
        if (abs(new_regular-regular) > regular*MAX_CHANGE
                or abs(new_effective-effective) > effective*MAX_CHANGE):
            raise ValueError('Изменение цены более 10%; ручная проверка')
    return plan


def _pid(item):
    return str((item.get('catalog_lookup') or {}).get('product_id') or '')


def _counts(rows):
    return Counter(_pid(row) for row in rows if _pid(row))


def _history_blocks(conn, pid, job):
    # Later manually verified submissions can resolve an older import error.
    # Do not automatically retry an unresolved/failed prior submission.
    latest = conn.execute("""SELECT job_id,state,import_id FROM onliner_publication_attempts
        WHERE product_id=%s AND state<>'blocked' ORDER BY id DESC LIMIT 1""",(pid,)).fetchone()
    if conn.execute("""SELECT 1 FROM onliner_publication_attempts WHERE product_id=%s
        AND (state IN ('queued','checking','sending','accepted','uncertain')
        OR (job_id=%s AND state<>'blocked')) LIMIT 1""",(pid,job)).fetchone():
        return True
    return bool(latest and latest['state'] in ('uncertain','review_required','import_error'))


def _current(conn, job_id, consent):
    job = conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
    if not job or job['state'] != 'completed' or job['id'] != job_id:
        raise ValueError('Сверка уже не актуальна')
    if get_settings(conn) != consent or not live(consent):
        raise ValueError('Автопилот отключён или настройки изменились')
    if conn.execute("""SELECT 1 FROM onliner_publication_attempts
        WHERE state IN ('queued','checking','sending','accepted','uncertain') LIMIT 1""").fetchone():
        raise ValueError('Есть незавершённая публикация; сначала проверь журнал')
    if conn.execute('SELECT 1 FROM onliner_autopilot_runs WHERE job_id=%s',(job_id,)).fetchone():
        raise ValueError('Автопилот уже обработал эту сверку')


def run(job_id, consent):
    """Plan from two read-only exports, then atomically authorize and queue.

    No PATCH here. The worker rechecks official identity, purchase, price,
    current export, and consent before each individual request.
    """
    from .store import connect
    from psycopg.types.json import Jsonb
    if not live(consent):
        raise ValueError('Автопилот недоступен')
    with connect() as conn:
        _current(conn,job_id,consent)
        rows = conn.execute("""SELECT c.*, (l.product_id IS NOT NULL) AS publication_locked FROM onliner_candidates c
            LEFT JOIN onliner_publication_locks l ON l.product_id=c.catalog_lookup->>'product_id'
            WHERE c.last_job_id=%s ORDER BY c.id""",(job_id,)).fetchall()
        discounts = promo.get_settings(conn)
    counts = _counts(rows)
    skipped = Counter()
    candidates = []
    for item in rows:
        if not pub.is_iphone(item):
            continue
        try:
            if counts[_pid(item)] != 1:
                raise ValueError('Повтор productId')
            digest,payload = auto_payload(item,discounts)
            candidates.append((item,digest,payload))
        except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
            skipped[str(exc)[:160]] += 1
    planned = []
    same = 0
    if candidates:
        with requests.Session() as session:
            pub.authorize(session)
            whole,section = pub.read_positions(session),pub.read_positions(session,181)
        for item,digest,payload in candidates:
            try:
                plan = guarded_plan(item,payload,whole,section)
                if plan['mode'] == 'same':
                    same += 1
                    continue
                planned.append((item,digest,payload,plan))
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                skipped[str(exc)[:160]] += 1
    batch = str(uuid4())
    queued = Counter()
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        _current(conn,job_id,consent)
        current = conn.execute('SELECT * FROM onliner_candidates WHERE last_job_id=%s ORDER BY id FOR UPDATE',(job_id,)).fetchall()
        by_id = {row['id']:row for row in current}
        current_counts = _counts(current)
        current_discounts = promo.get_settings(conn)
        if current_discounts != discounts:
            raise ValueError('Промокоды изменились после расчёта')
        for original,digest,payload,plan in planned:
            try:
                item = by_id[original['id']]
                if current_counts[_pid(item)] != 1:
                    raise ValueError('Повтор productId')
                current_digest,current_payload = auto_payload(item,current_discounts)
                if (current_digest,current_payload) != (digest,payload):
                    raise ValueError('Данные изменились после расчёта')
                pub.ensure_unlocked(conn,_pid(item))
                if _history_blocks(conn,_pid(item),job_id):
                    raise ValueError('Предыдущая отправка требует проверки')
                if sum(queued.values()) >= MAX_BATCH:
                    raise ValueError('Лимит 500 отправок за сверку')
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                skipped[str(exc)[:160]] += 1
                continue
            actor = consent['actor_id']
            conn.execute("""UPDATE onliner_candidates SET status='approved',decision_by=%s,decided_at=now()
                WHERE id=%s""",(actor,item['id']))
            conn.execute("""INSERT INTO onliner_decisions(candidate_id,actor_id,previous_status,new_status)
                VALUES (%s,%s,'pending','approved')""",(item['id'],actor))
            conn.execute("""INSERT INTO onliner_publication_attempts
                (product_id,candidate_id,job_id,actor_id,payload,previous_offer,detail,batch_id,autopilot_revision)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (_pid(item),item['id'],job_id,actor,Jsonb(payload),Jsonb(plan['old']),
                 'Автопилот: '+plan['mode'],batch,consent['revision']))
            queued[plan['mode']] += 1
        summary = {'new':queued['new'],'update':queued['update'],'same':same,
                   'skipped':sum(skipped.values()),'reasons':dict(skipped)}
        conn.execute("""INSERT INTO onliner_autopilot_runs(job_id,batch_id,revision,summary,reported)
            VALUES (%s,%s,%s,%s,%s)""",(job_id,batch,consent['revision'],Jsonb(summary),not bool(queued)))
    return summary


def check_consent(conn, row, item=None):
    """Called under the publication lock just before marking PATCH as sending."""
    config = get_settings(conn)
    if (not live(config) or config['revision'] != row['autopilot_revision']
            or config['actor_id'] != row['actor_id']):
        raise ValueError('Автопилот отключён или согласие изменилось')
    if item is not None and pub.build_payload(item,promo.get_settings(conn)) != row['payload']:
        raise ValueError('Цена или промокоды изменились после автосогласования')


def report_one():
    """Claim a completed batch report once; only actual API verification is success."""
    from .store import connect
    with connect() as conn:
        row = conn.execute("""UPDATE onliner_autopilot_runs SET reported=TRUE
            WHERE job_id=(SELECT r.job_id FROM onliner_autopilot_runs r
                WHERE NOT r.reported AND NOT EXISTS (
                    SELECT 1 FROM onliner_publication_attempts a WHERE a.batch_id=r.batch_id
                    AND a.state IN ('queued','checking','sending','accepted'))
                ORDER BY r.job_id FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *""").fetchone()
        if not row:
            return None
        states = conn.execute("""SELECT state,count(*) AS n FROM onliner_publication_attempts
            WHERE batch_id=%s GROUP BY state""",(row['batch_id'],)).fetchall()
        return row['job_id'],row['summary'],{x['state']:x['n'] for x in states}


def summary_text(job_id, summary):
    reasons = '; '.join(f'{reason}: {n}' for reason,n in sorted(summary['reasons'].items(),key=lambda x:-x[1])[:6])
    return (f'🤖 Автопилот iPhone — сверка #{job_id}\n'
            f'В очередь добавлений: {summary["new"]}; обновлений цен: {summary["update"]}.\n'
            f'Цена уже совпадает: {summary["same"]}. Ручная проверка/пропуск: {summary["skipped"]}.\n'
            + (f'Причины: {reasons}\n' if reasons else '')
            + 'Очередь не означает публикацию. Проверенные отправки — в журнале.')
