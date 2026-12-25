"""Railway worker: catalog sync, administrator review, gated publication queue."""
import asyncio
import logging
import os
import time
from datetime import datetime, timezone

import requests

from . import comparison, mobistore_api, exporter, store, availability, catalog_lookup, pricing
from . import review_pipeline, publication, public_catalog, autopilot, product_identity
from .scan_performance import SyncStages

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', force=True)
log = logging.getLogger(__name__)


def fetch_positions():
    client_id = os.environ['ONLINER_CLIENT_ID']
    secret = os.environ['ONLINER_CLIENT_SECRET']
    session = requests.Session()
    session.headers['Accept'] = 'application/json'
    token = exporter.request_json(session, 'POST', exporter.TOKEN_URL,
                                  auth=(client_id, secret), data={'grant_type':'client_credentials'})
    access_token = token.get('access_token')
    if not access_token: raise RuntimeError('Onliner OAuth: нет access_token')
    session.headers['Authorization'] = 'Bearer ' + access_token
    items = exporter.get_all_positions(session)
    if not items or not all(isinstance(v,dict) for v in items):
        raise RuntimeError('Onliner /positions: пустой или некорректный ответ')
    return items


def onliner_table(items):
    result = [['Раздел','Бренд','Модель','productId']]
    for item in items:
        if item.get('productId') and item.get('model'):
            result.append([str(item.get('category') or ''),str(item.get('vendor') or ''),
                           str(item['model']),str(item['productId'])])
    if len(result) <= 1: raise RuntimeError('Onliner: нет записей с моделью и productId')
    return result


def shop_table(rows):
    return [['Категория','Модель (карточка)','Цвет','Цена, BYN','Тип цены','Дата выгрузки'],*rows]


def notify(message):
    token = os.getenv('TELEGRAM_BOT_TOKEN')
    if not token: return
    for telegram_id in store.approval_ids():
        try:
            r = requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
                              json={'chat_id':telegram_id,'text':message},timeout=15)
            r.raise_for_status()
        except requests.RequestException as exc:
            # Requests exceptions can embed the full Telegram URL (bot token).
            status = exc.response.status_code if exc.response is not None else None
            log.warning('Notification to admin %s failed: %s HTTP status=%s',
                        telegram_id, type(exc).__name__, status)


async def process(job_id):
    stages = SyncStages(job_id, store.stage)
    stages.advance('check_exchange_rate')
    from bsb_rate import get_quote
    exchange_quote = await asyncio.to_thread(get_quote)
    if exchange_quote is None:
        raise RuntimeError('Нет актуального курса продажи USD БСБ Банка. Обнови курс или подтверди его вручную в меню бота; затем запусти сверку заново.')
    log.info('Job %s exchange rate %s BYN/USD, date=%s, source=%s',
             job_id, exchange_quote.rate, exchange_quote.day, exchange_quote.source)
    stages.advance('fetch_onliner')
    online = await asyncio.to_thread(fetch_positions)
    log.info('Job %s: Onliner offers %s',job_id,len(online))
    stages.advance('fetch_mobistore_api')
    log.info('Job %s: fetching MobiStore REST API only',job_id)
    catalog = await asyncio.to_thread(mobistore_api.collect_catalog, progress=stages.progress, max_seconds=600)
    log.info('Job %s: MobiStore source=%s pages=%s products=%s priced_products=%s priced_variants=%s skipped_unpriced_variants=%s issues=%s',
             job_id,catalog.get('source','web_scraper'),catalog.get('api_pages','—'),
             catalog['products_discovered'],catalog['products_priced'],
             catalog.get('api_variants_priced','—'),catalog.get('api_variants_skipped_no_price','—'),catalog['problems'])
    # Fail closed on incomplete snapshots; no administrator queue for unreliable crawls.
    if catalog['products_priced'] == 0 or catalog['products_processed'] != catalog['products_priced']:
        raise RuntimeError('Парсинг неполный: количество обработанных карточек не совпало с количеством карточек с ценой')
    if not catalog['rows']:
        raise RuntimeError('Парсер вернул пустой каталог')
    max_problem_rate = float(os.getenv('ONLINER_MAX_PARSER_PROBLEM_RATE','0.10'))
    if catalog['problems'] / catalog['products_priced'] > max_problem_rate:
        raise RuntimeError('Слишком много проблем при парсинге; результат не отправлен на согласование')
    # Exclude fallback prices without proven variant/color from approval candidates.
    valid_rows = [r for r in catalog['rows'] if len(r) >= 5 and not product_identity.is_assisst(r[1],r[2],r[4]) and not any(
        marker in str(r[4]).lower() for marker in ('цвет не проверен','цвет не определён'))]
    if not valid_rows:
        raise RuntimeError('Нет достаточно проверенных позиций MobiStore')
    stages.advance('compare')
    aliases = comparison.get_aliases(None)
    shops, positions, excluded = comparison.build(shop_table(valid_rows),onliner_table(online),aliases)
    sheets,report_counts,_ = comparison.make_report(shops,positions,excluded,{}, {})
    # make_report returns Counter; job summary contains nested mappings as well.
    # Counter.update adds counts and cannot merge nested dicts.
    stats = dict(report_counts)
    stats['exchange_rate'] = {'date': str(exchange_quote.day), 'rate': str(exchange_quote.rate),
                              'source': exchange_quote.source}
    stats['onliner_positions_total'] = len(online)
    from .product_identity import excluded_iphone
    skipped=0
    for title,rows in sheets:
        if title in ('Можно добавить','Проверить') and rows:
            kept=[row for row in rows[1:] if not excluded_iphone(row[1])]
            skipped+=len(rows)-1-len(kept)
            rows[1:]=kept
            stats[title]=len(kept)
    stats['excluded_legacy_iphone']=skipped
    stages.advance('lookup_product_ids')
    reference_directories=[]
    stats['catalog_lookup'] = await asyncio.to_thread(catalog_lookup.annotate, sheets, True,
        progress=stages.progress,reference_directories=reference_directories,published=online)
    # Independent knowledge store: never influence legacy matching or publication.
    if os.getenv('PRODUCT_REFERENCE_ENABLED','1')=='1':
        from reference_catalog import persist
        started=time.monotonic()
        stages.advance('reference_catalog')
        try:
            stats['reference_catalog']=await asyncio.to_thread(
                persist,job_id,catalog.get('reference_records',[]),reference_directories)
            stats['reference_catalog']['seconds']=round(time.monotonic()-started,2)
            log.info('REFERENCE_CATALOG job=%s %s',job_id,stats['reference_catalog'])
        except Exception as exc:
            stats['reference_catalog']={'error':type(exc).__name__}
            log.warning('REFERENCE_CATALOG job=%s failed: %s; legacy sync continues',job_id,type(exc).__name__)
    reference_directories.clear()
    catalog.pop('reference_records',None)
    if 'observed' in stats.get('reference_catalog',{}) and os.getenv('PRODUCT_DRAFT_ENABLED','1')=='1':
        from canonical_catalog import build as build_drafts
        started=time.monotonic()
        try:
            stages.advance('draft_catalog')
            stats['draft_catalog']=await asyncio.to_thread(build_drafts)
            stats['draft_catalog']['seconds']=round(time.monotonic()-started,2)
            log.info('DRAFT_CATALOG job=%s %s',job_id,stats['draft_catalog'])
        except Exception as exc:
            stats['draft_catalog']={'error':type(exc).__name__}
            log.warning('DRAFT_CATALOG job=%s failed: %s; legacy sync continues',job_id,type(exc).__name__)
    if 'observed' in stats.get('reference_catalog',{}) and os.getenv('CATALOG_TECHNICAL_HINTS_ENABLED','1')=='1':
        from catalog_fact_candidates import refresh
        try:
            stages.advance('catalog_technical_hints')
            stats['catalog_technical_hints']=await asyncio.to_thread(refresh)
            log.info('CATALOG_TECHNICAL_HINTS job=%s %s',job_id,stats['catalog_technical_hints'])
        except Exception as exc:
            stats['catalog_technical_hints']={'error':type(exc).__name__}
            log.warning('CATALOG_TECHNICAL_HINTS job=%s failed: %s',job_id,type(exc).__name__)
    # Compare engines before public fallback or availability can change the report.
    from . import matching_shadow
    try:
        shadow_counts, shadow_reasons, shadow_examples = matching_shadow.summarize(sheets)
        if shadow_counts:
            stats['matching_shadow'] = shadow_counts
            log.info('MATCHING_SHADOW job=%s counts=%s reasons=%s',job_id,shadow_counts,shadow_reasons)
            for example in shadow_examples:
                log.info('MATCHING_SHADOW_EXAMPLE job=%s %s',job_id,example)
    except Exception:
        log.exception('Matching shadow summary failed; retaining legacy results')
    stages.advance('public_catalog_lookup')
    try:
        stats['public_catalog']=await asyncio.to_thread(public_catalog.annotate,sheets,progress=stages.progress)
    except Exception as exc:
        log.warning('Public catalog fallback failed: %s',type(exc).__name__)
        stats['public_catalog']={'error':type(exc).__name__}
    existing={}
    for offer in online:
        if not offer.get('productId'):continue
        pid=str(offer['productId'])
        data=existing.setdefault(pid,dict(price=str(offer.get('price') or ''),promo=str(offer.get('pricePromo') or '0'),count=0))
        data['count']+=1
    stats['coverage'] = review_pipeline.reconcile(sheets,set(existing),publication=True,existing=existing)
    log.info('Job %s catalog coverage: %s',job_id,stats['coverage'])
    stages.advance('supplier_scan')
    log.info('Job %s starting combined supplier availability and pricing scan',job_id)
    combined = await asyncio.to_thread(pricing.annotate, sheets, combined=True, job_id=job_id, exchange_rate=exchange_quote.rate)
    stats.update(combined)
    log.info('Job %s supplier availability: %s',job_id,stats['availability'])
    log.info('Job %s pricing: %s',job_id,stats['pricing'])
    log.info('Job %s supplier scan: %s',job_id,stats['supplier_scan'])
    log.info('SUPPLIER_INDEX job=%s %s',job_id,stats.get('supplier_index',{}))
    log.info('BULK_PROCUREMENT job=%s %s',job_id,stats.get('bulk_procurement',{}))
    log.info('PROCUREMENT_SHADOW job=%s %s',job_id,{k:v for k,v in stats.get('procurement_shadow',{}).items() if k!='examples'})
    for title, rows in sheets:
        if title in ('Можно добавить','Проверить','Уже на Onliner'):
            stats[title] = len(rows)-1
    from collections import Counter, defaultdict
    failure_stages,reasons,fast_reasons=Counter(),Counter(),Counter()
    fast_blocked=0
    by_category=defaultdict(Counter)
    for title, lines in sheets:
        if title in ('Можно добавить','Проверить'):
            col=lines[0].index('Рекомендация цены')
            for row in lines[1:]:
                p=row[col]
                if p.get('status')=='no_offer':
                    failure_stages[p.get('failure_stage','unknown')]+=1
                    by_category[row[0]][p.get('failure_stage','unknown')]+=1
                    reasons.update(p.get('rejection_reasons') or {})
                    fast_reasons.update(p.get('fast_rejection_reasons') or {})
                    counts=p.get('supplier_counts') or {}
                    if counts.get('fast_model',0) and not counts.get('fast',0):fast_blocked+=1
    stats['procurement_diagnostics']={'stages':dict(failure_stages),'reasons':dict(reasons.most_common()),
        'by_category':{k:dict(v) for k,v in by_category.items()},
        'fast_reasons':dict(fast_reasons.most_common()),'fast_blocked':fast_blocked}
    review_pipeline.finalize(sheets)
    for title, rows in sheets:
        if title in ('Можно добавить','Проверить'):
            stats[title] = len(rows)-1
    stats['competitor']={'mode':'on_demand'}
    stages.advance('save_results')
    summary = store.complete(job_id,sheets,stats,{
        key:catalog[key] for key in ('products_discovered','products_priced','products_processed','problems','api_pages','api_variants_priced','api_variants_skipped_no_price','source') if key in catalog})
    stages.finish()
    log.info('Job %s completed: %s',job_id,summary)
    parser_summary = summary.get('parser', {})
    notify(f'✅ Сверка Onlíner #{job_id} завершена.\n'
           f'В действующем прайсе: {summary["onliner_positions_total"]}.\n'
           f'Вариантов MobiStore с ценой: {parser_summary.get("api_variants_priced", 0)}.\n'
           f'Предложений к согласованию: {summary.get("candidate_rows",0)}. '
           f'Требуют проверки: {summary.get("uncertain_rows",0)}.\n'
           f'Не удалось подтвердить карточку действующего товара: {summary.get("catalog_lookup",{}).get("published_unverified",0)}.\n'
           f'Расчёт цен: {summary.get("pricing",{})}.\n'
           'Предложения готовы в Web App: /onliner → Массовая публикация товаров. Публикации не было.')
    if summary.get('bulk_procurement'):
        notify(f'🔬 Массовая диагностика #{job_id}: {summary["bulk_procurement"]}.\n/catalog → Центр обучения → Массовая диагностика.')


def reap_stale_jobs():
    # Worker is single-service; stale running job from a crashed worker is marked failed,
    # not automatically replayed to avoid accidentally publishing partial observations.
    with store.connect() as conn:
        rows = conn.execute("""UPDATE onliner_jobs SET state='failed',stage='worker_interrupted',
            finished_at=now(),error='Worker restarted; rerun manually'
            WHERE state='running' RETURNING id""").fetchall()
    for row in rows:
        notify(f'⚠️ Сверка Onlíner #{row["id"]} прервана при перезапуске Worker. Запусти её заново через /onliner.')


def retry_scheduled_preparation():
    """Opt-in recovery for one interrupted schedule. Never clear a queue or retry a send."""
    requested = os.getenv('ONLINER_RETRY_SCHEDULED_JOB', '')
    if not requested.isascii() or not requested.isdigit() or len(requested) > 18:
        return
    with store.connect() as conn:
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        conn.execute('LOCK TABLE onliner_jobs IN SHARE ROW EXCLUSIVE MODE')
        row = conn.execute("""INSERT INTO onliner_jobs(started_by)
            SELECT NULL FROM onliner_jobs j
            WHERE j.id=%s AND j.id=(SELECT max(id) FROM onliner_jobs)
              AND j.state='failed' AND j.stage='worker_interrupted' AND j.started_by IS NULL
              AND j.finished_at > now() - interval '3 hours'
              AND EXISTS (SELECT 1 FROM onliner_preparation_slots WHERE job_id=j.id)
              AND NOT EXISTS (SELECT 1 FROM onliner_candidates)
              AND NOT EXISTS (SELECT 1 FROM onliner_publication_attempts
                              WHERE state IN ('queued','checking','sending','accepted','uncertain'))
            RETURNING id""", (int(requested),)).fetchone()
    log.info('Scheduled preparation recovery %s: %s', requested, row['id'] if row else 'skipped')


def main():
    store.init()
    if not store.launch_ids() or not store.approval_ids():
        raise RuntimeError('Set ONLINER_LAUNCH_ADMIN_IDS and ONLINER_APPROVAL_ADMIN_IDS')
    reap_stale_jobs()
    publication.recover_interrupted()
    publication.disable_automatic()
    log.info('Onliner worker started. Scheduled preparation, manual publication only.')
    try:
        retry_scheduled_preparation()
    except Exception as exc:
        log.warning('Scheduled recovery skipped: %s', type(exc).__name__)
    audit_job = os.getenv('ONLINER_COLOR_AUDIT_JOB', '')
    if audit_job.isascii() and audit_job.isdigit() and len(audit_job) <= 18:
        from threading import Thread
        from . import color_audit
        Thread(target=color_audit.run, args=(int(audit_job), os.getenv('ONLINER_COLOR_AUDIT_PRODUCT')), daemon=True).start()
    if os.getenv('ONLINER_RETAIL_PROBE') in ('1','audit'):
        from threading import Thread
        from . import retail_probe
        Thread(target=retail_probe.audit if os.getenv('ONLINER_RETAIL_PROBE')=='audit' else retail_probe.run,daemon=True).start()
    last_schedule_check=0
    while True:
        try:
            report=autopilot.report_one()
            if report:
                job_id,summary,states=report
                notify(f'🤖 Автопилот iPhone #{job_id}: обработка завершена.\n'
                       f'Подтверждено в API: {states.get("verified",0)}. '
                       f'Заблокировано до отправки: {states.get("blocked",0)}. '
                       f'Требуют проверки: {sum(states.get(s,0) for s in ("uncertain","review_required","import_error"))}.\n'
                       'Подробности: /onliner → Журнал отправок.')
        except Exception as exc:
            log.warning('Autopilot report failed: %s',type(exc).__name__)
        try:
            if time.monotonic()-last_schedule_check>=30:
                last_schedule_check=time.monotonic()
                scheduled=store.enqueue_scheduled(datetime.now(timezone.utc))
                if scheduled:log.info('Scheduled preparation job %s queued',scheduled)
        except Exception as exc:
            log.warning('Preparation schedule: %s',type(exc).__name__)
        job = store.claim()
        if not job:
            # Historical read-only import checks must not starve queued manual sends.
            try:
                diagnostic=publication.diagnostic_one()
                sent=publication.process_one()
                polled=publication.poll_one()
                if not sent and not polled and not diagnostic:time.sleep(5)
            except Exception:
                log.exception('Publication queue iteration failed')
                time.sleep(5)
            continue
        try:
            asyncio.run(process(job['id']))
        except Exception as exc:
            log.exception('Job %s failed',job['id'])
            store.fail(job['id'],str(exc))
            notify(f'❌ Сверка Onlíner #{job["id"]} завершилась ошибкой: {str(exc)[:400]}. Проверь Worker Logs.')


if __name__ == '__main__':
    main()

