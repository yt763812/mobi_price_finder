"""Single-item, explicitly authorized iPhone PATCH pilot; no full-list replacement."""
import os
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
    'producer':'Hong Fu Jin Precision Electronics и Building K06, Foxconn Technology Park, Comprehensive Bonded Area Airpot District, Zhengzhou City, Henan Province 4511262, Китай. Завод изготовителя: Building K06, Foxconn Technology Park, Comprehensive Bonded Area Airpot District, Zhengzhou City, Henan Province 4511262, Китай',
    'importer':'ООО «ЭффективСмарт» 220083, РБ, г. Минск, пр-т Дзержинского дом 78  офис 121',
    'serviceCenters':'Авторизованный сервисный центр Apple в Беларуси: ООО «Максолюшнс» 220004, г. Минск, ул. Немига 12А Галерея «Элатио» пом 10. оф. 7 т.+375 17 200 86 25, +375 29 603 35 23, cafeconnect.by СЦ «Сервис Точка Бай», г. Минск, ул. П. Бровки 17-101 +375 17 2840203',
    'comment':'Интернет-магазин техники с быстрой доставкой по Беларуси. Большой выбор смартфонов, бытовой техники, аксессуаров  и товаров для дома. Возможна доставка и самовывоз.',
}

def is_iphone(item):
    lookup=item.get('catalog_lookup') or {}
    return str(lookup.get('manufacturer_name','')).lower()=='apple' and str(lookup.get('section_id'))=='181' and bool(re.search(r'\biphone\b',str(item.get('model','')),re.I))

def build_payload(item):
    if not item or item.get('status')!='approved' or not is_iphone(item):
        raise ValueError('Тест доступен только для согласованного iPhone.')
    lookup=item.get('catalog_lookup') or {}; p=item.get('pricing') or {}
    pid=str(lookup.get('product_id') or '')
    if lookup.get('status')!='exact' or p.get('status')!='ok' or not pid.isdigit() or int(pid)<=0 or not lookup.get('title'):
        raise ValueError('Нет точного productId или закупки.')
    return dict(PROFILE,id='msapple'+pid,productId=int(pid),category='Мобильные телефоны',
                vendor='Apple',model=lookup['title'],article='',price=str(final_price(item)))

def init_publication(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_publication_attempts (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        product_id TEXT NOT NULL UNIQUE, candidate_id BIGINT NOT NULL,
        job_id BIGINT NOT NULL, actor_id BIGINT NOT NULL,
        payload JSONB NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
        detail TEXT, import_id TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")

def enqueue(cid,actor):
    from . import store
    from psycopg.types.json import Jsonb
    if actor not in store.approval_ids():raise ValueError('Нет доступа.')
    with store.connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        if conn.execute("SELECT id FROM onliner_publication_attempts WHERE state NOT IN ('blocked') LIMIT 1").fetchone():
            raise ValueError('Пилот ограничен одной попыткой; проверь журнал.')
        item=conn.execute('SELECT * FROM onliner_candidates WHERE id=%s FOR UPDATE',(cid,)).fetchone()
        payload=build_payload(item)
        job=conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
        if not job or job['state']!='completed' or job['id']!=item['last_job_id']:
            raise ValueError('Нужна актуальная завершённая сверка.')
        row=conn.execute("""INSERT INTO onliner_publication_attempts(product_id,candidate_id,job_id,actor_id,payload)
            VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT(product_id) DO UPDATE SET
                candidate_id=EXCLUDED.candidate_id,job_id=EXCLUDED.job_id,
                actor_id=EXCLUDED.actor_id,payload=EXCLUDED.payload,
                state='queued',detail='Manual retry after pre-send block',updated_at=now()
            WHERE onliner_publication_attempts.state='blocked'
              AND onliner_publication_attempts.import_id IS NULL
            RETURNING id""",
            (str(payload['productId']),cid,job['id'],actor,Jsonb(payload))).fetchone()
        if not row:raise ValueError('Для этого productId уже есть запись в журнале.')
        return row['id']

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

def verify_purchase(item):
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

def read_positions(session):
    result=checked_json(session,'GET',exporter.API_BASE+'/positions')
    if isinstance(result,list):return result
    if isinstance(result,dict):
        for key in ('positions','items','data'):
            if isinstance(result.get(key),list):return result[key]
    raise ValueError('GET /positions: неизвестная структура ответа')

def process_one():
    from . import store
    # Worker only; no network writes unless both independent settings allow the exact ID.
    with store.connect() as conn:
        row=conn.execute("""UPDATE onliner_publication_attempts SET state='checking',updated_at=now()
            WHERE id=(SELECT id FROM onliner_publication_attempts WHERE state='queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *""").fetchone()
    if not row:return False
    rid=row['id']; payload=row['payload']; sending=False; stage='Настройки Worker'
    try:
        if os.getenv('ONLINER_PUBLISH_ENABLED','').strip()!='1':
            raise ValueError('ONLINER_PUBLISH_ENABLED должен быть 1 в Worker.')
        if os.getenv('ONLINER_PUBLISH_TEST_PRODUCT_ID','').strip()!=row['product_id']:
            raise ValueError('ONLINER_PUBLISH_TEST_PRODUCT_ID в Worker не совпадает с productId заявки.')
        stage='Проверка согласованной позиции'
        item=store.get_candidate(row['candidate_id'])
        job=store.current_job()
        if not job or job['state']!='completed' or job['id']!=row['job_id'] or build_payload(item)!=payload:
            raise ValueError('Сверка или согласованные данные изменились.')
        stage='Проверка закупки и курса БСБ'
        verify_purchase(item)
        with requests.Session() as session:
            stage='OAuth Onlíner'
            token=checked_json(session,'POST',exporter.TOKEN_URL,
                auth=(os.environ['ONLINER_CLIENT_ID'],os.environ['ONLINER_CLIENT_SECRET']),
                data={'grant_type':'client_credentials'},
                headers={'Accept':'application/json','Content-Type':'application/x-www-form-urlencoded'})
            if not token.get('access_token'):raise ValueError('OAuth не вернул токен.')
            session.headers.update({'Authorization':'Bearer '+token['access_token'],'Accept':'application/json'})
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
            # Durable state before network call: no automatic retry after ambiguity.
            stage='PATCH /pricelists'
            finish(rid,'sending','PATCH starting; no automatic retry')
            sending=True
            response=session.patch(exporter.API_BASE+'/pricelists',json=payload,timeout=(10,60))
            if response.status_code!=202:
                finish(rid,'uncertain',f'PATCH HTTP {response.status_code}; verify manually before any retry')
                return True
            result=response.json()
            import_id=str(UUID(str(result['id'])))
            finish(rid,'accepted',str(result.get('status','STATUS_WAITING'))+'; HTTP 202 is not publication confirmation',import_id)
    except Exception as exc:
        # Never persist raw request headers, tokens or response bodies.
        response=getattr(exc,'response',None)
        http=f'; HTTP {response.status_code}' if response is not None else ''
        detail=str(exc) if type(exc) is ValueError and not sending else type(exc).__name__
        # RuntimeError may include raw responses or credentials, so omit its text.
        log.warning('Publication %s failed: stage=%s type=%s%s',rid,stage,type(exc).__name__,http)
        finish(rid,'uncertain' if sending else 'blocked',f'{stage}: {detail}{http}')
    return True
