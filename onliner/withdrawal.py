"""Withdraw existing shop offers, retaining product-level publication locks."""
import requests
from . import publication as pub, store, exporter

MAX_BATCH = 50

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

def journal():
    with store.connect() as conn:
        journal_table(conn)
        return [dict(r, created_at=r['created_at'].isoformat()) for r in conn.execute(
            'SELECT * FROM onliner_withdrawal_log ORDER BY id DESC LIMIT 100').fetchall()]

def record(actor, selected, state, detail):
    with store.connect() as conn:
        journal_table(conn)
        for oid, pid in selected.items():
            conn.execute("""INSERT INTO onliner_withdrawal_log
                (offer_id,product_id,actor_id,state,detail) VALUES (%s,%s,%s,%s,%s)""",
                (oid,pid,actor,state,detail))

def list_positions():
    with requests.Session() as session:
        pub.authorize(session)
        rows = indexed_positions(pub.read_positions(session))
    with store.connect() as conn:
        journal_table(conn)
        pending = conn.execute("SELECT id,offer_id FROM onliner_withdrawal_log WHERE state IN ('pending','sending')").fetchall()
        for row in pending:
            if row['offer_id'] not in rows:
                conn.execute("UPDATE onliner_withdrawal_log SET state='removed',detail='Отсутствие подтверждено API' WHERE id=%s",(row['id'],))
        return [dict(id=oid, product_id=str(row['productId']),
                     name=str(row.get('name') or row.get('model') or row['productId']),
                     vendor=str(row.get('vendor') or ''),
                     price=str(row.get('price') or ''),
                     locked=pub.is_locked(conn, row['productId']))
                for oid, row in rows.items()]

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
            response = session.delete(exporter.API_BASE + '/pricelists',
                                      json=list(selected), timeout=30, allow_redirects=False)
        except requests.RequestException:
            record(actor, selected, 'pending', 'Ответ неизвестен; проверьте ассортимент')
            return dict(state='pending', detail='Ответ неизвестен. Замки сохранены.')
        if response.status_code != 202:
            record(actor, selected, 'error', f'HTTP {response.status_code}')
            return dict(state='error', detail=f'HTTP {response.status_code}. Замки сохранены.')
        record(actor, selected, 'pending', 'HTTP 202; ожидается подтверждение')
        remaining = indexed_positions(pub.read_positions(session))
        state = 'pending' if any(oid in remaining for oid in selected) else 'removed'
        if state == 'removed':
            record(actor, selected, state, 'Отсутствие подтверждено API')
        return dict(state=state,
                    locked=True, ids=list(selected))
