"""One authoritative daily BSB USD selling rate shared by bot and Onlíner.

Cache only the Minsk calendar day. Explicit refresh/manual confirmation can
replace today's rate; a failed refresh never changes the database. A running
reconciliation keeps its own immutable quote.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import logging
import os
import threading
import time

from myfin_rate import MINSK, fetch_supported_rate, validate_rate

log = logging.getLogger(__name__)
RATE_DDL = """CREATE TABLE IF NOT EXISTS bsb_exchange_rates (
    rate_date DATE PRIMARY KEY, usd_sale_byn NUMERIC(16,6) NOT NULL,
    source TEXT NOT NULL, fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
)"""
AUDIT_DDL = """CREATE TABLE IF NOT EXISTS bsb_exchange_rate_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rate_date DATE NOT NULL, usd_sale_byn NUMERIC(16,6) NOT NULL,
    previous_rate NUMERIC(16,6), source TEXT NOT NULL,
    source_observed_at TIMESTAMPTZ, actor_id TEXT,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
)"""
_LOCK = threading.Lock()
_retry_after = 0.0
_retry_day = None


@dataclass(frozen=True)
class DailyQuote:
    day: date
    rate: Decimal
    source: str
    fetched_at: datetime


def today():
    return datetime.now(MINSK).date()


def _connect():
    import psycopg
    dsn = os.getenv('DATABASE_URL')
    if not dsn:
        raise RuntimeError('DATABASE_URL is not set')
    return psycopg.connect(dsn, connect_timeout=10)


def _quote(row):
    if not row:
        return None
    try:
        return DailyQuote(row[0], validate_rate(row[1]), row[2], row[3])
    except ValueError:
        log.error('Invalid BSB daily rate in database: %s', row[0])
        return None


def _read(conn, day):
    return _quote(conn.execute('''SELECT rate_date,usd_sale_byn,source,fetched_at
        FROM bsb_exchange_rates WHERE rate_date=%s''', (day,)).fetchone())


def _cached(day):
    with _connect() as conn:
        conn.execute(RATE_DDL)
        return _read(conn, day)


def _save(day, rate, source, *, observed_at=None, actor_id=None, previous=None, manual=False, refresh=False):
    """Atomic daily upsert and history; automatic fetch cannot overwrite a concurrent update."""
    if day != today():
        raise ValueError('Дата по Минску изменилась, получи курс заново')
    rate = validate_rate(rate)
    with _connect() as conn:
        conn.execute(RATE_DDL)
        # Serialize writes for this day across the bot and worker. Nothing is
        # locked while an external HTTP request is running.
        conn.execute('SELECT pg_advisory_xact_lock(%s, %s)', (65101, day.toordinal()))
        conn.execute(AUDIT_DDL)
        current = _read(conn, day)
        if not manual and current is not None and (not refresh or current != previous):
            return current
        if day != today():
            raise ValueError('Дата по Минску изменилась, получи курс заново')
        row = conn.execute('''INSERT INTO bsb_exchange_rates(rate_date,usd_sale_byn,source,fetched_at)
            VALUES (%s,%s,%s,now()) ON CONFLICT(rate_date) DO UPDATE SET
            usd_sale_byn=EXCLUDED.usd_sale_byn,source=EXCLUDED.source,fetched_at=EXCLUDED.fetched_at
            RETURNING rate_date,usd_sale_byn,source,fetched_at''', (day, rate, source)).fetchone()
        saved = _quote(row)
        if saved is None:
            raise RuntimeError('Не удалось сохранить курс БСБ')
        conn.execute('''INSERT INTO bsb_exchange_rate_events
            (rate_date,usd_sale_byn,previous_rate,source,source_observed_at,actor_id,fetched_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (day, rate, current.rate if current else None, source, observed_at,
             str(actor_id) if actor_id is not None else None, saved.fetched_at))
        return saved


def get_quote(day=None, *, fetch=True, refresh=False):
    """Return current-day cached rate or fetch once; never fall back to another day.

    refresh=True reports failure (None), even if today's previous quote is still
    safely stored, so UI cannot falsely claim it refreshed successfully.
    """
    global _retry_after, _retry_day
    target = day or today()
    cached = _cached(target)
    if target != today():
        return cached if day is not None else None
    if not fetch:
        return cached
    if cached is not None and not refresh:
        return cached
    with _LOCK:
        previous = _cached(target)
        if previous is not None and not refresh:
            return previous
        if target != today():
            return None
        if not refresh and _retry_day == target and time.monotonic() < _retry_after:
            return None
        try:
            quote = fetch_supported_rate()
            saved = _save(target, quote.rate, quote.source, observed_at=quote.observed_at,
                          previous=previous, refresh=refresh)
        except Exception as exc:
            log.warning('BSB_RATE day=%s unavailable: %s: %s', target, type(exc).__name__, str(exc)[:180])
            _retry_day, _retry_after = target, time.monotonic() + 60
            # Another process may have recorded the quote while our fetch failed.
            return None if refresh or target != today() else _cached(target)
        _retry_after, _retry_day = 0.0, None
        log.info('BSB_RATE daily quote day=%s rate=%s source=%s', saved.day, saved.rate, saved.source)
        return saved


def set_manual_rate(value, *, actor_id=None, day=None):
    target = day or today()
    return _save(target, value, 'Ручное подтверждение: БСБ Банк, продажа USD',
                 actor_id=actor_id, manual=True)
