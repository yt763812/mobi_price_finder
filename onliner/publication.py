"""Single-item, explicitly authorized iPhone PATCH pilot; no full-list replacement."""
import os
import hashlib
import json
import logging
import re
from decimal import Decimal
from uuid import UUID
import requests
from .publication_draft import final_price
from . import exporter, catalog_lookup as cat, pricing

log=logging.getLogger(__name__)

PROFILE = {
    'currency':'BYN', 'warranty':12, 'deliveryTownTime':1,
    'deliveryCountryTime':3, 'isCashless':'да', 'termHalva':3,
    'hasOnlinerPrime':'нет',
    'inStock':'да', 'pricePromo':'0.00',
    'producer':'Hong Fu Jin Precision Electronics и Building K06, Foxconn Technology Park, Comprehensive Bonded Area Airpot District, Zhengzhou City, Henan Province 4511262, Китай. Завод изготовителя: Building K06, Foxconn Technology Park, Comprehensive Bonded Area Airpot District, Zhengzhou City, Henan Province 4511262, Китай',
    'importer':'ООО «ЭффективСмарт» 220083, РБ, г. Минск, пр-т Дзержинского дом 78  офис 121',
    'serviceCenters':'Авторизованный сервисный центр Apple в Беларуси: ООО «Максолюшнс» 220004, г. Минск, ул. Немига 12А Галерея «Элатио» пом 10. оф. 7 т.+375 17 200 86 25, +375 29 603 35 23, cafeconnect.by СЦ «Сервис Точка Бай», г. Минск, ул. П. Бровки 17-101 +375 17 2840203',
    'comment':'Интернет-магазин техники с быстрой доставкой по Беларуси. Большой выбор смартфонов, бытовой техники, аксессуаров  и товаров для дома. Возможна доставка и самовывоз.',
}

def is_iphone(item):
    lookup=item.get('catalog_lookup') or {}
    return str(lookup.get('manufacturer_name','')).lower()=='apple' and str(lookup.get('section_id'))=='181' and bool(re.search(r'\biphone\b',str(item.get('model','')),re.I))

def build_payload(item, discounts=None):
    if not item or item.get('status')!='approved' or not is_iphone(item):
        raise ValueError('Публикация доступна только для согласованного iPhone.')
    lookup=item.get('catalog_lookup') or {}; p=item.get('pricing') or {}
    pid=str(lookup.get('product_id') or '')
    if lookup.get('status')!='exact' or p.get('status')!='ok' or not pid.isdigit() or int(pid)<=0 or not lookup.get('title'):
        raise ValueError('Нет точного productId или закупки.')
    from .promo import promo_quote
    promo=promo_quote(item,discounts)
    if promo['blocked']:raise ValueError('Промоцена убыточна или не рассчитана: '+str(pid))
    return dict(PROFILE,pricePromo=promo['price'],id=pid,productId=int(pid),category='Мобильные телефоны',
                vendor='Apple',model=lookup['title'],article='',price=str(final_price(item)))

def payload_matches(item,payload):
    # The explicitly confirmed promo price is frozen in the queue, not
    # recalculated from settings changed after confirmation.
    try:
        base=build_payload(item)
        promo=Decimal(str(payload.get('pricePromo','0.00')))
        if not promo.is_finite() or promo<0 or (promo>0 and promo>=final_price(item)):return False
        return dict(base,pricePromo=str(payload.get('pricePromo','0.00')))==payload
    except (ValueError,TypeError,ArithmeticError,KeyError):return False

def init_publication(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_attempts (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        product_id TEXT NOT NULL UNIQUE, candidate_id BIGINT NOT NULL,
        job_id BIGINT NOT NULL, actor_id BIGINT NOT NULL,
        payload JSONB NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
        detail TEXT, import_id TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.execute('ALTER TABLE onliner_publication_attempts ADD COLUMN IF NOT EXISTS import_report JSONB')

def publication_mode():
    if os.getenv('ONLINER_PUBLISH_ENABLED','').strip()!='1':return 'off'
    return 'iphone' if os.getenv('ONLINER_PUBLISH_MODE','').strip().lower()=='iphone' else 'pilot'

def enqueue(cid,actor,expected_digest):
    return enqueue_many([cid],actor,expected_digest)[0]

def publication_snapshot():
    from . import store
    with store.connect() as conn:
        job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        result={'job':job,'eligible':[],'excluded':[],'pending':0,'approved':0,'other_approved':0}
        if not job or job['state']!='completed':return result
        rows=conn.execute("""SELECT c.*, a.state AS publication_state,
            a.import_id AS publication_import_id, a.detail AS publication_detail
            FROM onliner_candidates c
            LEFT JOIN onliner_publication_attempts a ON a.product_id=c.catalog_lookup->>'product_id'
            WHERE c.last_job_id=%s ORDER BY c.id""",(job['id'],)).fetchall()
        for item in rows:
            if not is_iphone(item):
                if item['status']=='approved':result['other_approved']+=1
                continue
            if item['status'] in ('pending','needs_review'):
                result['pending']+=1
                continue
            if item['status']!='approved':continue
            result['approved']+=1
            state=item['publication_state']
            if state is not None and (state!='blocked' or item['publication_import_id'] is not None):
                result['excluded'].append((item,'Журнал: '+state))
                continue
            try:
                build_payload(item)
            except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
                result['excluded'].append((item,'Не готов к отправке: '+str(exc)))
                continue
            result['eligible'].append(item)
        return result

def eligible_items():
    return publication_snapshot()['eligible']

def snapshot_text(snapshot):
    job=snapshot['job']
    if not job:return 'Сверок пока не было.'
    if job['state']!='completed':return f"Сверка #{job['id']}: {job['state']}. Для публикации нужна завершённая сверка."
    return (f"Сверка #{job['id']}\n"
            f"Согласовано iPhone: {snapshot['approved']}\n"
            f"Ожидают согласования: {snapshot['pending']}\n"
            f"Доступно для отправки: {len(snapshot['eligible'])}\n"
            f"Исключено из отправки: {len(snapshot['excluded'])}\n"
            f"Согласовано других позиций (не iPhone или не подтверждён раздел 181): {snapshot['other_approved']}")

def batch_digest(items, discounts=None):
    data=[(str(x['id']),build_payload(x,discounts)) for x in sorted(items,key=lambda x:x['id'])]
    return hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]

def enqueue_many(cids,actor,expected_digest=None):
    from . import store
    from psycopg.types.json import Jsonb
    if actor not in store.approval_ids():raise ValueError('Нет доступа.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        # A stale preview cannot authorize different products or prices.
        job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        if not job or job['state']!='completed':raise ValueError('Нужна актуальная завершённая сверка.')
        if not cids or len(cids)!=len(set(cids)):raise ValueError('Пустой список или повтор кандидата.')
        items=conn.execute('SELECT * FROM onliner_candidates WHERE id=ANY(%s) ORDER BY id FOR UPDATE',(list(cids),)).fetchall()
        if len(items)!=len(cids) or any(x['last_job_id']!=job['id'] for x in items):
            raise ValueError('Очередь изменилась. Открой список заново.')
        from .promo import get_settings
        discounts=get_settings(conn)
        if expected_digest is None or batch_digest(items,discounts)!=expected_digest:
            raise ValueError('Состав или цены изменились. Подтверди заново.')
        payloads=[build_payload(item,discounts) for item in items]
        if len({p['productId'] for p in payloads})!=len(payloads):
            raise ValueError('В списке повторяется productId. Разреши конфликт вручную.')
        ids=[]
        for item,payload in zip(items,payloads):
            row=conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT(product_id) DO UPDATE SET
                    candidate_id=EXCLUDED.candidate_id,job_id=EXCLUDED.job_id,
                    actor_id=EXCLUDED.actor_id,payload=EXCLUDED.payload,
                    state='queued',detail='Manual retry after pre-send block',updated_at=now()
                WHERE onliner_publication_attempts.state='blocked'
                  AND onliner_publication_attempts.import_id IS NULL
                RETURNING id""",
                (str(payload['productId']),item['id'],job['id'],actor,Jsonb(payload))).fetchone()
            if not row:raise ValueError('Для productId '+str(payload['productId'])+' уже есть активная или завершённая отправка.')
            ids.append(row['id'])
        return ids

def cancel_queued(actor):
    from . import store
    if actor not in store.approval_ids():raise ValueError('Нет доступа.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        return conn.execute("UPDATE onliner_publication_attempts SET state='blocked',detail='Отменено администратором до отправки',updated_at=now() WHERE state='queued'").rowcount

def state_counts():
    from .store import connect
    with connect() as conn:
        return {r['state']:r['n'] for r in conn.execute('SELECT state,count(*) AS n FROM onliner_publication_attempts GROUP BY state').fetchall()}

def recent():
    from .store import connect
    with connect() as conn:
        return conn.execute('SELECT * FROM onliner_publication_attempts ORDER BY id DESC LIMIT 15').fetchall()

def finish(rid,state,detail,import_id=None):
    from .store import connect
    with connect() as conn:
        conn.execute('UPDATE onliner_publication_attempts SET state=%s,detail=%s,import_id=%s,updated_at=now() WHERE id=%s',
                     (state,str(detail)[:500],import_id,rid))

def recover_interrupted():
    from .store import connect
    with connect() as conn:
        conn.execute("UPDATE onliner_publication_attempts SET state='blocked',detail='Worker restarted before PATCH' WHERE state='checking'")
        conn.execute("""UPDATE onliner_publication_attempts SET state='uncertain',
            detail='Worker restarted during attempt; verify manually, no retry',updated_at=now()
            WHERE state='sending'""")

def verify_purchase(item, payload=None):
    from .store import connect
    from .learning import load_rules
    from .store import learned_colors
    from price_history import get_bsb_usd_sale_rate
    lookup=item['catalog_lookup']; p=item['pricing']
    rate=get_bsb_usd_sale_rate()
    rules,_=load_rules(learned_colors())
    with connect() as conn:
        rows=conn.execute("""SELECT o.original_name,o.supplier_id,o.price,o.price_with_vat,o.currency,
            o.tax_status,o.condition_tags,s.name AS supplier_name,s.delivery_workdays
            FROM offers o JOIN suppliers s ON s.id=o.supplier_id
            WHERE o.supplier_id=%s AND o.original_name=%s
            AND o.updated_at >= now()-s.validity_hours*INTERVAL '1 hour'""",
            (p['supplier_id'],p['original_name'])).fetchall()
    for offer in rows:
        if set(offer.get('condition_tags') or ()) & {'used','refurbished','activated'}:continue
        if pricing.offer_mismatch(offer,item['model'],item['color'],item['category'],lookup,learned=rules):continue
        purchase=pricing.purchase(offer,rate)
        if purchase:
            q=pricing.quote(purchase,lookup['section_id'],rate)
            if q and q['cost_byn']==p['cost_byn'] and q['recommended_byn']==p['recommended_byn']:
                # No loss at the approved price after the modeled commissions.
                price=final_price(item)
                promo=Decimal(str((payload or {}).get('pricePromo','0.00')))
                if promo>0:price=min(price,promo)
                if price*(Decimal('1')-Decimal(q['commission_percent'])/100-Decimal('.04'))>=Decimal(q['cost_byn']):
                    return
    raise ValueError('Закупка изменилась, устарела или итоговая цена ниже себестоимости с комиссиями. Нужна новая сверка.')

def check_absent(items,payload):
    if not items or not all(isinstance(x,dict) and str(x.get('productId') or '').isdigit() for x in items):
        raise ValueError('Не удалось надежно проверить полный действующий прайс.')
    if any(str(x['productId'])==str(payload['productId']) or str(x.get('id'))==payload['id'] for x in items):
        raise ValueError('Товар или идентификатор предложения уже есть в прайсе. Замена запрещена.')

def checked_json(session,method,url,**kwargs):
    """Report only safe HTTP metadata, never OAuth credentials or response body."""
    try:
        response=session.request(method,url,timeout=(10,60),**kwargs)
    except requests.RequestException as exc:
        raise ValueError(f'{method}: ошибка сети ({type(exc).__name__})') from None
    if not response.ok:
        raise ValueError(f'{method}: HTTP {response.status_code}')
    try:
        return response.json()
    except ValueError:
        raise ValueError(f'{method}: API вернул не JSON') from None

def read_positions(session,section=None):
    path='/positions' if section is None else f'/sections/{int(section)}/positions'
    result=checked_json(session,'GET',exporter.API_BASE+path)
    if isinstance(result,list):return result
    if isinstance(result,dict):
        for key in ('positions','items','data'):
            if isinstance(result.get(key),list):return result[key]
    raise ValueError('GET /positions: неизвестная структура ответа')

def authorize(session):
    # Same form-encoded OAuth request as the proven standalone script.
    token=checked_json(session,'POST',exporter.TOKEN_URL,
        auth=(os.environ['ONLINER_CLIENT_ID'].strip(),os.environ['ONLINER_CLIENT_SECRET'].strip()),
        data={'grant_type':'client_credentials'},
        headers={'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded'})
    if not isinstance(token,dict) or not isinstance(token.get('access_token'),str) or not token['access_token']:
        raise ValueError('OAuth не вернул токен.')
    session.headers.update({'Authorization':'Bearer '+token['access_token'],'Accept':'application/json'})

def status_code(result):
    if not isinstance(result,dict):return 'UNKNOWN'
    return str(result.get('status_code') or result.get('status') or 'UNKNOWN').upper()

def position_differences(items,payload):
    matches=[p for p in items if isinstance(p,dict) and str(p.get('productId'))==str(payload['productId'])]
    if len(matches)!=1:return [f'productId: найдено строк {len(matches)}, ожидалась одна']
    p=matches[0]
    differences=[]
    if str(p.get('id'))!=str(payload['id']):differences.append('id предложения отличается')
    try:
        if Decimal(str(p.get('price')).replace(' ','').replace(',','.'))!=Decimal(payload['price']):
            differences.append('цена отличается')
    except (ValueError,TypeError,ArithmeticError):differences.append('цена отсутствует или некорректна')
    if str(p.get('currency') or '').strip().upper()!='BYN':differences.append('валюта не подтверждена')
    if Decimal(str(payload.get('pricePromo','0.00')))>0:
        try:
            if Decimal(str(p.get('pricePromo')).replace(',','.'))!=Decimal(payload['pricePromo']):differences.append('промоцена отличается')
        except (ValueError,TypeError,ArithmeticError):differences.append('промоцена не подтверждена')
    stock=p.get('inStock')
    if stock is not True and str(stock).strip().lower() not in ('да','true','1'):
        differences.append('наличие не подтверждено')
    return differences

def position_verified(items,payload):
    return not position_differences(items,payload)

def verify_export(session,payload):
    # Section export may omit a recently imported offer. Check the full
    # export too, but never treat absence or conflicting values as success.
    section=read_positions(session,181)
    differences=position_differences(section,payload)
    if not differences:return []
    whole=read_positions(session)
    other=position_differences(whole,payload)
    if not other:return []
    return ['раздел: '+ '; '.join(differences),'весь прайс: '+ '; '.join(other)]

def poll_one():
    """Read-only follow-up for accepted imports; no retry of PATCH."""
    from .store import connect
    from psycopg.types.json import Jsonb
    with connect() as conn:
        row=conn.execute("""UPDATE onliner_publication_attempts SET updated_at=now()
            WHERE id=(SELECT id FROM onliner_publication_attempts
                WHERE state IN ('accepted','review_required') AND import_id IS NOT NULL
                  AND updated_at < now()-CASE WHEN state='review_required' THEN interval '10 minutes' ELSE interval '30 seconds' END
                ORDER BY updated_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *""").fetchone()
    if not row:return False
    rid=row['id']; iid=row['import_id']
    try:
        with requests.Session() as session:
            authorize(session)
            base=exporter.API_BASE+'/pricelists/'+str(UUID(iid))
            status=checked_json(session,'GET',base+'/status')
            code=status_code(status)
            if code in ('STATUS_WAITING','STATUS_PROCESSING'):
                finish(rid,row['state'],code,iid)
                return True
            if code not in ('STATUS_OK','STATUS_PROCESS_ERROR','STATUS_ERROR','STATUS_FAILED'):
                finish(rid,row['state'],'Неизвестный статус импорта; проверка продолжится',iid)
                return True
            # Keep full report in PostgreSQL for inspection, not in application logs.
            report=checked_json(session,'GET',base+'/report')
            with connect() as conn:
                conn.execute('UPDATE onliner_publication_attempts SET import_report=%s WHERE id=%s',(Jsonb(report),rid))
            if code!='STATUS_OK':
                finish(rid,'import_error',code+'; отчёт сохранён; повтор запрещён',iid)
                return True
            differences=verify_export(session,row['payload'])
            if not differences:
                finish(rid,'verified','STATUS_OK; предложение, цена и наличие подтверждены в API',iid)
            else:
                # Import is terminal, but the offer is not independently verified.
                # Never resend this product automatically. Permit a fresh sync.
                finish(rid,'review_required','STATUS_OK; '+ '; '.join(differences),iid)
    except Exception as exc:
        # Keep import UUID and accepted state; only retry read-only checks.
        detail=str(exc) if type(exc) is ValueError else type(exc).__name__
        finish(rid,row['state'],'Проверка импорта: '+detail,iid)
    return True

def process_one():
    from . import store
    # Serialize active imports. review_required means the import reached STATUS_OK;
    # its unique product ID remains reserved, but unrelated new IDs may proceed.
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        row=conn.execute("""UPDATE onliner_publication_attempts SET state='checking',updated_at=now()
            WHERE id=(SELECT id FROM onliner_publication_attempts WHERE state='queued'
                AND NOT EXISTS (SELECT 1 FROM onliner_publication_attempts WHERE state IN ('checking','sending','accepted','uncertain','import_error'))
                ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *""").fetchone()
    if not row:return False
    rid=row['id']; payload=row['payload']; sending=False; stage='Настройки Worker'
    try:
        mode=publication_mode()
        if mode=='off':
            raise ValueError('ONLINER_PUBLISH_ENABLED должен быть 1 в Worker.')
        if mode=='pilot':
            if os.getenv('ONLINER_PUBLISH_TEST_PRODUCT_ID','').strip()!=row['product_id']:
                raise ValueError('Для всех iPhone нужен ONLINER_PUBLISH_MODE=iphone в Worker.')
            with store.connect() as conn:
                if conn.execute("SELECT id FROM onliner_publication_attempts WHERE id<>%s AND state IN ('verified','accepted','sending','review_required','uncertain','import_error') LIMIT 1",(rid,)).fetchone():
                    raise ValueError('Пилот уже выполнен; включи режим iphone.')
        stage='Проверка согласованной позиции'
        item=store.get_candidate(row['candidate_id'])
        job=store.current_job()
        if not job or job['state']!='completed' or job['id']!=row['job_id'] or not payload_matches(item,payload):
            raise ValueError('Сверка или согласованные данные изменились.')
        stage='Проверка закупки и курса БСБ'
        verify_purchase(item,payload)
        with requests.Session() as session:
            stage='OAuth Onlíner'
            authorize(session)
            catalog=cat.Catalog(session)
            lookup=item['catalog_lookup']
            stage='Справочник разделов Onlíner'
            section=catalog.get('/sections').get(str(lookup['section_id']))
            stage='Справочник производителей Onlíner'
            manufacturers=catalog.get('/sections/'+str(lookup['section_id'])+'/manufacturers')
            mid=str(lookup['manufacturer_id'])
            stage='Справочник карточек Onlíner'
            title=catalog.get('/sections/'+str(lookup['section_id'])+'/manufacturers/'+mid+'/products').get(row['product_id'])
            if not section or manufacturers.get(mid)!='Apple' or title!=payload['model']:
                raise ValueError('Карточка официального каталога изменилась.')
            payload=dict(payload,category=section)
            stage='GET /positions: проверка отсутствия товара'
            check_absent(read_positions(session),payload)
            stage='GET /sections/181/positions: повторная проверка'
            check_absent(read_positions(session,181),payload)
            # Durable state before network call: no automatic retry after ambiguity.
            stage='PATCH /pricelists'
            finish(rid,'sending','PATCH starting; no automatic retry')
            sending=True
            response=session.patch(exporter.API_BASE+'/pricelists',json=[payload],headers={'Content-Type':'application/json'},timeout=(10,60))
            if response.status_code!=202:
                finish(rid,'uncertain',f'PATCH HTTP {response.status_code}; verify manually before any retry')
                return True
            result=response.json()
            raw_id=next((result[k] for k in ('id','uuid','pricelistId','priceListId','taskId') if isinstance(result,dict) and isinstance(result.get(k),str)),None) if isinstance(result,dict) else result
            import_id=str(UUID(str(raw_id)))
            finish(rid,'accepted',status_code(result)+'; HTTP 202 is not publication confirmation',import_id)
    except Exception as exc:
        # Never persist raw request headers, tokens or response bodies.
        response=getattr(exc,'response',None)
        http=f'; HTTP {response.status_code}' if response is not None else ''
        detail=str(exc) if type(exc) is ValueError and not sending else type(exc).__name__
        # RuntimeError may include raw responses or credentials, so omit its text.
        log.warning('Publication %s failed: stage=%s type=%s%s',rid,stage,type(exc).__name__,http)
        finish(rid,'uncertain' if sending else 'blocked',f'{stage}: {detail}{http}')
    return True
