"""Withdraw existing shop offers, retaining product-level publication locks."""
from datetime import datetime, timezone
import logging
import time

import requests
from . import publication as pub, store

MAX_BATCH = 50
# The price export/import API allows GET, PUT and PATCH, not DELETE.
# Onliner's documented B2B deletion resource accepts an explicit JSON ID list.
DELETE_URL = 'https://b2bapi.onliner.by/pricelists'
log = logging.getLogger(__name__)

def indexed_positions(rows):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Неизвестный формат ассортимента.')
        oid = str(row.get('id') or '')
        pid = str(row.get('productId') or '')
        if not oid or not pid.isdigit() or int(pid) <= 0 or oid in result:
            raise ValueError('Не удалось однозначно определить предложения магазина.')
        result[oid] = row
    return result

def journal_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_withdrawal_log (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        offer_id TEXT NOT NULL, product_id TEXT NOT NULL, actor_id BIGINT NOT NULL,
        state TEXT NOT NULL, detail TEXT, created_at TIMESTAMPTZ DEFAULT now())""")

def _read_journal(conn):
    return [dict(r, created_at=r['created_at'].isoformat()) for r in conn.execute(
        'SELECT * FROM onliner_withdrawal_log ORDER BY id DESC LIMIT 100').fetchall()]


def journal():
    with store.connect() as conn:
        journal_table(conn)
        return _read_journal(conn)


def record(actor, selected, state, detail):
    with store.connect() as conn:
        journal_table(conn)
        for oid, pid in selected.items():
            conn.execute("""INSERT INTO onliner_withdrawal_log
                (offer_id,product_id,actor_id,state,detail) VALUES (%s,%s,%s,%s,%s)""",
                (oid,pid,actor,state,detail))

def reconcile_missing(conn, export_started, rows):
    # Never settle a withdrawal created after this export began. The list
    # may predate it. Reconcile all older missing offers in one statement.
    conn.execute("""UPDATE onliner_withdrawal_log
        SET state='removed',detail='Отсутствие подтверждено API'
        WHERE state IN ('pending','sending') AND created_at <= %s
        AND NOT (offer_id = ANY(%s::text[]))""", (export_started, list(rows)))

def _shop_snapshot(*, include_journal):
    """One validated live export; constant number of SQL round trips per list."""
    started = time.monotonic()
    export_started = datetime.now(timezone.utc)
    with requests.Session() as session:
        pub.authorize(session)
        rows = indexed_positions(pub.read_positions(session))
    api_seconds = time.monotonic() - started
    product_ids = sorted({str(row['productId']) for row in rows.values()})
    with store.connect() as conn:
        journal_table(conn)
        reconcile_missing(conn, export_started, rows)
        locked_ids = {str(r['product_id']) for r in conn.execute(
            "SELECT product_id FROM onliner_publication_locks WHERE product_id=ANY(%s::text[])",
            (product_ids,)).fetchall()}
        history = _read_journal(conn) if include_journal else []
    result = [dict(id=oid, product_id=str(row['productId']),
                   name=str(row.get('name') or row.get('model') or row['productId']),
                   vendor=str(row.get('vendor') or ''),
                   price=str(row.get('price') or ''),
                   locked=str(row['productId']) in locked_ids)
              for oid, row in rows.items()]
    log.info('SHOP_SNAPSHOT rows=%s locked_products=%s api_seconds=%.2f total_seconds=%.2f',
             len(result), len(locked_ids), api_seconds, time.monotonic() - started)
    return dict(rows=result, journal=history)


def shop_snapshot():
    """Return the shop rows and journal from the same DB transaction."""
    return _shop_snapshot(include_journal=True)


def list_positions():
    return _shop_snapshot(include_journal=False)['rows']


def withdraw(actor, entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_BATCH:
        raise ValueError('Выберите от 1 до 50 предложений.')
    selected = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Некорректное предложение.')
        oid, pid = entry.get('id'), entry.get('product_id')
        if not isinstance(oid, str) or not oid or oid in selected or not isinstance(pid, str) or not pid.isdigit():
            raise ValueError('Некорректный идентификатор предложения.')
        selected[oid] = pid
    if pub.publication_mode() == 'off':
        raise ValueError('Операции с ассортиментом отключены.')
    with requests.Session() as session:
        pub.authorize(session)
        current = indexed_positions(pub.read_positions(session))
        for oid, pid in selected.items():
            if oid not in current or str(current[oid]['productId']) != pid:
                raise ValueError('Ассортимент изменился. Обновите список.')
        with store.connect() as conn:
            conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
            metadata_table(conn)
            for oid,pid in selected.items():
                row=current[oid]
                conn.execute('''INSERT INTO onliner_withdrawal_metadata(product_id,offer_id,name,price) VALUES (%s,%s,%s,%s)
                    ON CONFLICT(product_id) DO UPDATE SET offer_id=EXCLUDED.offer_id,name=EXCLUDED.name,price=EXCLUDED.price''',
                    (pid,oid,' '.join(str(row.get(k) or '') for k in ('vendor','model')).strip(),str(row.get('price') or '')))
            for pid in set(selected.values()):
                conn.execute("""INSERT INTO onliner_publication_locks(product_id,actor_id)
                    VALUES (%s,%s) ON CONFLICT(product_id) DO NOTHING""", (pid, actor))
                conn.execute("""UPDATE onliner_publication_attempts SET state='blocked',
                    detail='Снятие с продажи',updated_at=now()
                    WHERE product_id=%s AND state='queued'""", (pid,))
            active = any(conn.execute("""SELECT 1 FROM onliner_publication_attempts
                WHERE product_id=%s AND state IN ('checking','sending','accepted','uncertain')
                LIMIT 1""", (pid,)).fetchone() for pid in set(selected.values()))
        if active:
            record(actor, selected, 'blocked', 'Есть незавершенная публикация')
            return dict(state='blocked', detail='Есть незавершенная публикация. Замки сохранены; повторите позже.')
        # Only the explicitly selected, freshly validated shop offer IDs are sent.
        record(actor, selected, 'sending', 'Запрос удаления')
        try:
            response = session.delete(DELETE_URL,
                                      json=list(selected), timeout=30, allow_redirects=False)
        except requests.RequestException:
            record(actor, selected, 'pending', 'Ответ неизвестен; проверьте ассортимент')
            return dict(state='pending', detail='Ответ неизвестен. Замки сохранены.')
        if response.status_code != 202:
            log.warning('Onliner withdrawal rejected: count=%s http=%s', len(selected), response.status_code)
            record(actor, selected, 'error', f'HTTP {response.status_code}')
            return dict(state='error', detail=f'Onlíner отклонил снятие (HTTP {response.status_code}). Замки сохранены.')
        record(actor, selected, 'pending', 'HTTP 202; ожидается подтверждение')
        log.info('Onliner withdrawal accepted: count=%s', len(selected))
        try:
            remaining = indexed_positions(pub.read_positions(session))
        except Exception as exc:
            # The DELETE was accepted; never misreport a failed confirmation
            # read as a rejected deletion or send an automatic second DELETE.
            log.warning('Onliner withdrawal confirmation unavailable: %s', type(exc).__name__)
            return dict(state='pending', locked=True, ids=list(selected),
                        detail='Запрос принят Onlíner; проверка ассортимента недоступна. Обновите список позже.')
        removed = {oid:pid for oid,pid in selected.items() if oid not in remaining}
        if removed:
            record(actor, removed, 'removed', 'Отсутствие подтверждено API')
        pending_count = len(selected)-len(removed)
        return dict(state='pending' if pending_count else 'removed',
                    locked=True, ids=list(selected), removed_count=len(removed), pending_count=pending_count,
                    detail=(f'Снято: {len(removed)}; ожидается подтверждение: {pending_count}. Обновите список.'
                            if pending_count else 'Снятие с продажи подтверждено Onlíner.'))

def metadata_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_withdrawal_metadata (
        product_id TEXT PRIMARY KEY, offer_id TEXT, name TEXT, price TEXT)""")

def locked_products():
    with store.connect() as conn:
        metadata_table(conn)
        journal_table(conn)
        rows=conn.execute("""SELECT l.product_id,l.locked_at,m.name,m.price,
            COALESCE(m.offer_id,j.offer_id) AS offer_id
            FROM onliner_publication_locks l
            LEFT JOIN onliner_withdrawal_metadata m USING(product_id)
            LEFT JOIN LATERAL (SELECT offer_id FROM onliner_withdrawal_log
                WHERE product_id=l.product_id ORDER BY id DESC LIMIT 1) j ON true
            ORDER BY l.locked_at DESC""").fetchall()
        result = [dict(r,locked_at=r['locked_at'].isoformat(),active_offers=None) for r in rows]
    if not result:
        return result
    # Read the live assortment once, outside the DB transaction. A failed
    # export means unknown status, never a claim that the offer was removed.
    export_started = datetime.now(timezone.utc)
    try:
        with requests.Session() as session:
            pub.authorize(session)
            current = indexed_positions(pub.read_positions(session))
    except Exception as exc:
        log.warning('Locked offer status unavailable: %s', type(exc).__name__)
        return result
    with store.connect() as conn:
        reconcile_missing(conn, export_started, current)
    by_product = {str(r['product_id']):r for r in result}
    for r in result:
        r['active_offers'] = []
    for oid,row in current.items():
        pid = str(row['productId'])
        if pid in by_product:
            by_product[pid]['active_offers'].append(dict(id=oid,product_id=pid,price=str(row.get('price') or '')))
    return result

def unlock(actor,pid):
    if not isinstance(pid,str) or not pid.isdigit() or int(pid)<=0:
        raise ValueError('Некорректный productId.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        journal_table(conn)
        if conn.execute("""SELECT 1 FROM onliner_publication_attempts WHERE product_id=%s
            AND state IN ('queued','checking','sending','accepted','uncertain') LIMIT 1""",(pid,)).fetchone():
            raise ValueError('Есть незавершенная публикация.')
        if conn.execute("""SELECT 1 FROM onliner_withdrawal_log j WHERE product_id=%s
            AND state IN ('sending','pending') AND NOT EXISTS
            (SELECT 1 FROM onliner_withdrawal_log n WHERE n.offer_id=j.offer_id
             AND n.id>j.id AND n.state IN ('removed','error')) LIMIT 1""",(pid,)).fetchone():
            raise ValueError('Удаление еще не подтверждено. Обновите Мои товары.')
        count=conn.execute('DELETE FROM onliner_publication_locks WHERE product_id=%s',(pid,)).rowcount
        if count:
            conn.execute("""INSERT INTO onliner_withdrawal_log
                (offer_id,product_id,actor_id,state,detail) VALUES ('',%s,%s,'unlocked','Замок снят без публикации')""",(pid,actor))
    return dict(unlocked=bool(count))
