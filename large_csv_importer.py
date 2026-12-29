"""Streaming, atomic CSV snapshot import for the supplied 27-column Belarusian feed."""
import csv
import hashlib
import json
import os
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from stock_quantity import STOCK_HEADERS, parse_stock_quantity


REQUIRED = {'Модель', 'Розничная цена'}
MAX_CSV_BYTES = int(os.getenv('MAX_CSV_BYTES', str(1024 * 1024 * 1024)))


def _rows(path):
    # Detect encoding before yielding rows: fallback after a late decoding error
    # would replay rows already sent to COPY and inflate the import counts.
    encoding = 'utf-8-sig'
    try:
        with open(path, 'r', encoding=encoding, newline='') as f:
            while f.read(1024 * 1024):
                pass
    except UnicodeDecodeError:
        encoding = 'cp1251'
    with open(path, 'r', encoding=encoding, newline='') as f:
        reader = csv.DictReader(f, delimiter=';', quotechar='"')
        if not reader.fieldnames or not REQUIRED.issubset(set(reader.fieldnames)):
            raise ValueError('CSV должен содержать колонки «Модель» и «Розничная цена».')
        stock_headers = [h for h in reader.fieldnames if h and ' '.join(h.casefold().split()) in STOCK_HEADERS]
        if len(stock_headers) > 1:
            raise ValueError('CSV содержит несколько колонок остатка; старый прайс сохранён.')
        for record in reader:
            yield record, (stock_headers[0] if stock_headers else None)

def import_large_csv(path, supplier_id, expected_tax_status=None, progress=None):
    """COPY staged offers then atomically replace the chosen supplier's snapshot.

    Other suppliers remain untouched. Incomplete/invalid files roll back entirely.
    A name-based signature matches the existing Excel import semantics.
    """
    from database import _connect, analyze_offers
    from product_parser import parse_product
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_CSV_BYTES:
        raise ValueError('CSV не найден или превышен MAX_CSV_BYTES.')
    total = valid = skipped = no_stock = 0
    def report(stage, **extra):
        if progress is not None:
            progress(dict(stage=stage, total=total, valid=valid, skipped=skipped, **extra))
    report('prepare')
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT currency, tax_status FROM suppliers WHERE id=%s FOR UPDATE', (supplier_id,))
            supplier = cur.fetchone()
            if not supplier:
                raise ValueError('Поставщик не найден.')
            if supplier['currency'] != 'BYN':
                raise ValueError('Для этого CSV валюта выбранного поставщика должна быть BYN (настройки /settings).')
            if supplier['tax_status'] not in ('with_vat', 'without_vat'):
                raise ValueError('Для поставщика нужно настроить НДС.')
            if expected_tax_status and supplier['tax_status'] != expected_tax_status:
                raise ValueError('Настройки НДС поставщика изменились в процессе импорта.')
            # The configured capacity is an estimate, not the actual free
            # space: pg_database_size excludes WAL and some temporary files.
            capacity = int(os.getenv('CSV_DB_VOLUME_BYTES', '5000000000'))
            if capacity > 0 and path.stat().st_size > 20 * 1024 * 1024:
                cur.execute('SELECT pg_database_size(current_database()) AS n')
                remaining = capacity - cur.fetchone()['n']
                needed = path.stat().st_size * 2 + 128 * 1024 * 1024
                if remaining < needed:
                    raise ValueError('По размеру базы оценочный запас диска недостаточен для безопасного импорта. '
                                     'Проверь свободное место PostgreSQL в Railway; старый прайс сохранён.')
            cur.execute('''CREATE TEMP TABLE csv_stage (
                signature text, original_name text, brand text, model text,
                storage_gb integer, color text, region text, sim text,
                condition_tags jsonb, warnings jsonb, ram_gb integer,
                price numeric(16,2), wholesale_price numeric(16,2), stock_quantity numeric
            ) ON COMMIT DROP''')
            report('reading')
            next_report = time.monotonic() + 2
            with cur.copy('''COPY csv_stage (signature, original_name, brand, model,
                storage_gb, color, region, sim, condition_tags, warnings, ram_gb, price, wholesale_price, stock_quantity)
                FROM STDIN''') as copier:
                for record, stock_header in _rows(path):
                    total += 1
                    if total % 1000 == 0 and time.monotonic() >= next_report:
                        report('reading')
                        next_report = time.monotonic() + 2
                    name = (record.get('Модель') or '').strip()
                    raw = (record.get('Розничная цена') or '').strip().replace(' ', '').replace('\xa0', '').replace(',', '.')
                    if not name or not raw:
                        skipped += 1
                        continue
                    try:
                        amount = Decimal(raw)
                        if not amount.is_finite() or amount <= 0 or amount > Decimal('99999999999999.99'):
                            raise ValueError('invalid price')
                    except (ValueError, InvalidOperation):
                        skipped += 1
                        continue
                    quantity = parse_stock_quantity(record.get(stock_header)) if stock_header else None
                    if quantity is not None and quantity <= 0:
                        skipped += 1
                        no_stock += 1
                        continue
                    wholesale = None
                    for key, value in record.items():
                        if key and key.strip().casefold() in ('оптовая цена', 'цена оптовая', 'опт', 'цена опт', 'wholesale price', 'wholesale'):
                            try:
                                candidate = Decimal((value or '').strip().replace(' ', '').replace('\xa0', '').replace(',', '.'))
                                if candidate.is_finite() and Decimal('0.005') <= candidate <= Decimal('99999999999999.99'):
                                    wholesale = candidate
                            except (InvalidOperation, ValueError):
                                pass
                            break
                    item = parse_product(name)
                    valid += 1
                    copier.write_row((hashlib.sha256(name.encode('utf-8')).hexdigest(), name,
                        item.get('brand') or (record.get('Бренд') or '').strip() or None,
                        item.get('model'), item.get('storage_gb'), item.get('color'),
                        item.get('region'), item.get('sim'),
                        json.dumps(item.get('condition') or [], ensure_ascii=False),
                        json.dumps(item.get('warnings') or [], ensure_ascii=False),
                        item.get('ram_gb'), amount, wholesale, quantity))
            if total == 0 or valid == 0 or (valid + no_stock) / total < 0.5:
                raise ValueError('CSV пустой или слишком много некорректных строк; старый прайс сохранён.')
            # Deduplicate inline rather than storing a second full copy.
            # Upsert in place, keeping IDs and refreshing offer validity;
            # only missing signatures are removed. Everything is transactional.
            report('write')
            cur.execute('''INSERT INTO offers (supplier_id, signature, original_name, brand, model,
                    storage_gb, color, region, sim, condition_tags, warnings, ram_gb,
                    price, currency, tax_status, wholesale_price, stock_quantity)
                SELECT %s, signature, original_name, brand, model, storage_gb, color,
                    region, sim, condition_tags, warnings, ram_gb,
                    price, 'BYN', %s, wholesale_price, stock_quantity
                FROM (SELECT DISTINCT ON (signature) * FROM csv_stage
                      ORDER BY signature, price ASC) AS d
                ON CONFLICT (supplier_id, signature) DO UPDATE SET
                    original_name=EXCLUDED.original_name, brand=EXCLUDED.brand,
                    model=EXCLUDED.model, storage_gb=EXCLUDED.storage_gb,
                    color=EXCLUDED.color, region=EXCLUDED.region, sim=EXCLUDED.sim,
                    condition_tags=EXCLUDED.condition_tags, warnings=EXCLUDED.warnings,
                    ram_gb=EXCLUDED.ram_gb, price=EXCLUDED.price,
                    currency=EXCLUDED.currency, tax_status=EXCLUDED.tax_status,
                    wholesale_price=EXCLUDED.wholesale_price, price_with_vat=NULL, stock_quantity=EXCLUDED.stock_quantity,
                    updated_at=now()''', (supplier_id, supplier['tax_status']))
            saved = cur.rowcount
            report('remove_stale', saved=saved)
            cur.execute('''DELETE FROM offers o WHERE o.supplier_id=%s
                AND NOT EXISTS (SELECT 1 FROM csv_stage s WHERE s.signature=o.signature)''',
                (supplier_id,))
            cur.execute('UPDATE suppliers SET last_price_import_at=now() WHERE id=%s', (supplier_id,))
            report('commit', saved=saved)
    report('analyze', saved=saved)
    # The snapshot is committed before maintenance; failure to refresh planner
    # statistics cannot roll back or invalidate the newly imported price list.
    analyze_offers()
    report('done', saved=saved)
    return {'total': total, 'saved': saved, 'skipped': skipped, 'duplicates': valid - saved}
