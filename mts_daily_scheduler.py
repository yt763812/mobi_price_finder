"""Daily MTS updater attached to the existing Telegram bot.

Disabled unless MTS_DAILY_ENABLED=1. Schedule: 07:00 and 15:00 Europe/Minsk,
with catch-up after restart and one delayed retry per slot on transport error.
"""
import asyncio
import logging
import os
from functools import lru_cache
from datetime import datetime, time
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
MINSK = ZoneInfo('Europe/Minsk')
DDL = '''CREATE TABLE IF NOT EXISTS mts_twice_daily_runs (
  local_day DATE NOT NULL,
  run_slot TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ,
  detail TEXT,
  attempts INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(local_day,run_slot)
)'''
SLOTS = (("morning", time(7, 0)), ("afternoon", time(15, 0)))


def due_slot(now=None):
    local = (now or datetime.now(MINSK)).astimezone(MINSK)
    for slot, starts in reversed(SLOTS):
        scheduled = datetime.combine(local.date(), starts, MINSK)
        seconds = (local - scheduled).total_seconds()
        if 0 <= seconds <= int(os.getenv('MTS_SCHEDULE_GRACE_MINUTES', '90')) * 60:
            return local.date(), slot
    return None


@lru_cache(maxsize=1)
def ensure_schema():
    import psycopg
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute('ALTER TABLE mts_twice_daily_runs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 1')


def claim_slot(day, slot):
    import psycopg
    ensure_schema()
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=10) as conn:
        with conn.cursor() as cur:
            # Only a transient network failure can retry, once after 20 min.
            # An active slot or validation/policy failure is never reclaimed.
            cur.execute('''INSERT INTO mts_twice_daily_runs(local_day,run_slot,status)
                VALUES (%s,%s,'running')
                ON CONFLICT (local_day,run_slot) DO UPDATE SET
                    status='running',started_at=now(),finished_at=NULL,detail=NULL,
                    attempts=mts_twice_daily_runs.attempts+1
                WHERE mts_twice_daily_runs.status='failed'
                    AND mts_twice_daily_runs.detail='exit_code=4'
                    AND mts_twice_daily_runs.attempts<2
                    AND mts_twice_daily_runs.finished_at<=now()-INTERVAL '20 minutes'
                RETURNING local_day''', (day, slot))
            return cur.fetchone() is not None


def finish_slot(day, slot, success, detail):
    import psycopg
    with psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=10) as conn:
        conn.execute('''UPDATE mts_twice_daily_runs
            SET status=%s,finished_at=now(),detail=%s
            WHERE local_day=%s AND run_slot=%s''',
            ('success' if success else 'failed', str(detail)[:2000], day, slot))


def snapshot_status():
    """Read-only real import timestamp and eligible stored offer count."""
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(os.environ['DATABASE_URL'],connect_timeout=10,row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        row=conn.execute("""SELECT s.last_price_import_at, s.validity_hours,
            COUNT(o.id) AS stored,
            COUNT(o.id) FILTER (WHERE o.updated_at>=now()-s.validity_hours*INTERVAL '1 hour') AS fresh,
            MAX(o.updated_at) AS latest_offer
            FROM suppliers s LEFT JOIN offers o ON o.supplier_id=s.id
            WHERE s.name='shop.mts.by'
            GROUP BY s.id,s.last_price_import_at,s.validity_hours""").fetchone()
        return dict(row) if row else dict(last_price_import_at=None,validity_hours=None,stored=0,fresh=0,latest_offer=None)


def run_worker(day, slot):
    from web_worker import run, CATEGORIES
    result = 1
    try:
        before=snapshot_status()['last_price_import_at']
        result = run(list(CATEGORIES), int(os.getenv('MTS_MAX_PAGES', '100')))
        if result==0:
            try:
                after=snapshot_status()['last_price_import_at']
                if after is None or before is not None and after<=before:
                    logger.warning('MTS reported success without advancing supplier import timestamp')
                    result=5
            except Exception:
                logger.exception('MTS could not verify actual supplier import')
                result=2
        return result
    finally:
        try:
            finish_slot(day, slot, result == 0, f'exit_code={result}')
        except Exception:
            logger.exception('Failed to record MTS scheduled result')


def log_snapshot_status():
    try:
        row=snapshot_status()
        logger.info('MTS_SNAPSHOT_STATUS last_import=%s validity_hours=%s stored=%s fresh=%s latest_offer=%s',
                    row['last_price_import_at'],row['validity_hours'],row['stored'],row['fresh'],row['latest_offer'])
    except Exception:
        logger.exception('MTS_SNAPSHOT_STATUS could not read supplier state')


async def schedule_loop():
    logger.info('MTS scheduler enabled: 07:00 and 15:00 Europe/Minsk')
    await asyncio.to_thread(log_snapshot_status)
    while True:
        try:
            due = due_slot()
            if due:
                day, slot = due
                if await asyncio.to_thread(claim_slot, day, slot):
                    logger.info('MTS scheduled crawl started: %s %s', day, slot)
                    result = await asyncio.to_thread(run_worker, day, slot)
                    logger.info('MTS scheduled crawl finished: exit=%s', result)
                    await asyncio.to_thread(log_snapshot_status)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('MTS scheduler error; bot continues running')
        await asyncio.sleep(30)


async def post_init(application):
    if os.getenv('MTS_DAILY_ENABLED', '0').strip() != '1':
        logger.info('MTS daily scraper disabled (set MTS_DAILY_ENABLED=1 to enable)')
        return
    application.create_task(schedule_loop(), name='mts_daily_scheduler')

