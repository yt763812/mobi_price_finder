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

def list_positions():
    with requests.Session() as session:
        pub.authorize(session)
        rows = indexed_positions(pub.read_positions(session))
    with store.connect() as conn:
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
            return dict(state='blocked', detail='Есть незавершенная публикация. Замки сохранены; повторите позже.')
        # Only the explicitly selected, freshly validated shop offer IDs are sent.
        response = session.delete(exporter.API_BASE + '/pricelists',
                                  json=list(selected), timeout=30, allow_redirects=False)
        if response.status_code != 202:
            return dict(state='error', detail=f'HTTP {response.status_code}. Замки сохранены.')
        remaining = indexed_positions(pub.read_positions(session))
        return dict(state='pending' if any(oid in remaining for oid in selected) else 'removed',
                    locked=True, ids=list(selected))
