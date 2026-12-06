"""Read-only public Onliner price comparison; never uses merchant credentials."""
import logging
import time
import threading
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import re
import requests

SHOP_ID='19936'
SHOP_NAME='НВ ТЕХНО'
CATALOG='https://catalog.api.onliner.by'
SHOP='https://shop.api.onliner.by'
log=logging.getLogger(__name__)

def stamp(status,**kwargs):
    return dict(status=status,shop_id=SHOP_ID,checked_at=datetime.now(timezone.utc).isoformat(),**kwargs)

def money(value):
    # Public price objects use amount/currency. Never assume a scalar is BYN.
    if not isinstance(value,dict) or str(value.get('currency','')).upper()!='BYN':return None
    try:
        n=Decimal(str(value['amount']))
        if n.is_finite() and n>0:return n
    except (ValueError,TypeError,ArithmeticError,KeyError):pass
    return None

def exact_key(data,pid):
    if not isinstance(data,dict) or not isinstance(data.get('products'),list):
        raise ValueError('catalog response shape')
    keys={p.get('key') for p in data['products'] if isinstance(p,dict) and str(p.get('id'))==str(pid) and isinstance(p.get('key'),str)}
    if len(keys)==1:
        key=keys.pop()
        if re.fullmatch(r'[A-Za-z0-9_-]+',key):return key
    return None

def shop_id(row):
    shop=row.get('shop')
    nested=shop.get('id') if isinstance(shop,dict) else None
    flat=row.get('shop_id')
    if nested is not None and flat is not None and str(nested)!=str(flat):raise ValueError('shop identity conflict')
    return str(nested if nested is not None else flat) if nested is not None or flat is not None else None

def schema(value,depth=0):
    # Log field names and types only; never raw response values.
    if depth>=3:return type(value).__name__
    if isinstance(value,dict):
        return '{'+','.join(str(k)[:40]+':'+schema(v,depth+1) for k,v in list(value.items())[:18])+'}'
    if isinstance(value,list):return '['+(schema(value[0],depth+1) if value else 'empty')+']'
    return type(value).__name__

def extract_positions(data):
    if isinstance(data,list):
        rows=data
    elif isinstance(data,dict):
        grouped=data.get('positions')
        if isinstance(grouped,dict):
            primary=grouped.get('primary')
            extra=grouped.get('extra')
            if not isinstance(primary,list) or not isinstance(extra,list):
                raise ValueError('positions.primary/extra: '+schema(grouped))
            rows=primary+extra
        else:
            rows=next((data[k] for k in ('positions','offers','shops','items','data') if isinstance(data.get(k),list)),None)
        if rows is None and isinstance(data.get('data'),dict):
            return extract_positions(data['data'])
        if rows is None:raise ValueError('структура JSON: '+schema(data)[:450])
    else:raise ValueError('структура JSON: '+schema(data)[:450])
    result=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError('строка: '+schema(row))
        children=row.get('positions',row.get('offers'))
        if isinstance(children,list):
            sid=shop_id(row)
            # For a shop-group object, its own ID refers to the shop only
            # when the response explicitly identifies it as such.
            if sid is None and isinstance(data,dict) and data.get('shops') is rows:
                sid=row.get('id')
            if sid is None:raise ValueError('группа без shop ID: '+schema(row)[:350])
            for child in children:
                if not isinstance(child,dict):raise ValueError('position shape')
                child_sid=shop_id(child)
                if child_sid is not None and child_sid!=str(sid):raise ValueError('shop identity conflict')
                result.append(dict(child,shop_id=str(sid)))
        else:result.append(row)
    return result

def parse_positions(data,pid):
    rows=extract_positions(data)
    meta=data if isinstance(data,dict) else {}
    page=meta.get('page')
    complete=False
    if isinstance(page,dict):
        try:complete=int(page['current'])==int(page['last'])==1
        except (ValueError,TypeError,KeyError):pass
    if isinstance(meta.get('total'),int) and meta['total']==len(rows) and isinstance(meta.get('positions'),list):complete=True
    grouped=meta.get('positions')
    if isinstance(grouped,dict):
        # The public endpoint may return a preview, not the full shop list.
        # Count alone cannot prove coverage when duplicate rows are present.
        total=grouped.get('original_positions_count')
        ids=[r.get('id') for r in rows]
        complete=(type(total) is int and total==len(rows) and
                  (not rows or (all(isinstance(i,(str,int)) and not isinstance(i,bool) for i in ids)
                   and len(set(map(str,ids)))==len(rows))))

    prices=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError('position shape')
        sid=shop_id(row)
        if sid is None:raise ValueError('shop ID missing: '+schema(row)[:350])
        if sid!=SHOP_ID:continue
        product=row.get('product')
        if isinstance(product,dict) and product.get('id') is not None and str(product['id'])!=str(pid):
            raise ValueError('product ID mismatch')
        if row.get('productId') is not None and str(row['productId'])!=str(pid):
            raise ValueError('product ID mismatch')
        ordinary=money(row.get('price')) or money(row.get('position_price'))
        if ordinary is None:raise ValueError('shop price not verified: '+schema(row)[:350])
        promo=money(row.get('price_promo')) or money(row.get('pricePromo')) or money(row.get('promo_price'))
        if promo is not None and promo>=ordinary:promo=None
        prices.append((ordinary,promo))
    if prices:
        # Keep promo and normal price from the same offer. For multiple
        # offers on incomplete export do not claim the minimum is exhaustive.
        ordinary,promo=min(prices,key=lambda p:p[0])
        return stamp('found',price=str(ordinary),promo=str(promo) if promo is not None else None,complete=complete)
    return stamp('not_found' if complete else 'unverified')

class PublicAPIError(ValueError):
    pass

def fetch(session,url,deadline,**kwargs):
    if time.monotonic()>=deadline:raise TimeoutError('competitor budget')
    remaining=deadline-time.monotonic()
    response=session.get(url,timeout=(min(4,max(.1,remaining/2)),min(8,max(.1,remaining/2))),**kwargs)
    endpoint='поиск карточки' if '/search/' in url else 'предложения магазинов'
    if response.status_code in (403,429):raise PermissionError(f'{endpoint}: HTTP {response.status_code}')
    if not response.ok:raise PublicAPIError(f'{endpoint}: HTTP {response.status_code}')
    try:return response.json()
    except ValueError:raise PublicAPIError(f'{endpoint}: ответ не JSON') from None

def lookup(session,lookup,deadline):
    pid=str(lookup['product_id'])
    title=lookup['title']
    # Search by title only to discover the key; exact numerical ID is mandatory.
    data=fetch(session,CATALOG+'/search/products',deadline,params={'query':title})
    try:key=exact_key(data,pid)
    except ValueError:raise PublicAPIError('поиск карточки: неизвестная структура JSON') from None
    if key is None:return stamp('key_unverified')
    data=fetch(session,SHOP+'/products/'+key+'/positions',deadline)
    try:return parse_positions(data,pid)
    except ValueError as exc:
        log.warning('Competitor response schema product=%s: %s',pid,schema(data)[:1800])
        raise PublicAPIError('предложения магазинов: '+str(exc)) from None

def annotate(sheets,*,progress=None,max_seconds=900):
    targets={}
    for title,lines in sheets:
        if title not in ('Можно добавить','Проверить') or not lines:continue
        header=lines[0]
        if 'Рекомендация цены' not in header or 'Результат поиска в каталоге' not in header:continue
        pcol=header.index('Рекомендация цены')
        lcol=header.index('Результат поиска в каталоге')
        for row in lines[1:]:
            p,l=row[pcol],row[lcol]
            if not isinstance(p,dict) or not isinstance(l,dict):continue
            if p.get('status')=='ok' and l.get('status')=='exact':
                pid=str(l.get('product_id') or '')
                if pid.isdigit() and l.get('title'):targets.setdefault(pid,[]).append((p,l))
    deadline=time.monotonic()+max_seconds
    stopped=None
    consecutive_errors=0
    network_errors=0
    results={}
    deferred=[]
    with requests.Session() as session:
        session.headers.update({'Accept':'application/json','User-Agent':'MobiStore-PriceFinder/1.0'})
        def attempt(pid,entries,retry=False):
            nonlocal stopped,consecutive_errors,network_errors
            if stopped or time.monotonic()>=deadline:
                return stamp('not_checked',reason=stopped or 'истёк лимит времени')
            try:
                result=lookup(session,entries[0][1],deadline)
                consecutive_errors=network_errors=0
                return result
            except (PermissionError,TimeoutError) as exc:
                stopped=str(exc)
                log.warning('Competitor API stopped: %s',stopped)
                return stamp('api_error',reason=stopped)
            except (requests.Timeout,requests.ConnectionError) as exc:
                reason=type(exc).__name__
                consecutive_errors=0
                network_errors+=1
                if not retry:deferred.append(pid)
                # Repeated outages get a bounded cooldown, not a permanent
                # stop after three individual connection timeouts.
                delay=min(2**min(network_errors,5),30)
                log.warning('Competitor product %s: %s; cooldown %ss',pid,reason,delay)
                time.sleep(min(delay,max(0,deadline-time.monotonic())))
                return stamp('api_error',reason=reason)
            except (requests.RequestException,ValueError,TypeError,KeyError) as exc:
                reason=str(exc) if isinstance(exc,PublicAPIError) else type(exc).__name__
                consecutive_errors+=1
                network_errors=0
                if consecutive_errors>=3:stopped='три ошибки формата/HTTP подряд: '+reason
                log.warning('Competitor product %s: %s',pid,reason)
                return stamp('api_error',reason=reason)
            finally:
                time.sleep(.15)
        # Prioritize the first pass; a single retry per transient failure
        # runs only while the same global time budget permits.
        for i,(pid,entries) in enumerate(targets.items()):
            if progress and i%10==0:progress(i,len(targets))
            results[pid]=attempt(pid,entries)
        for i,pid in enumerate(deferred):
            if stopped or time.monotonic()>=deadline:break
            if progress:progress(len(targets)+i,len(targets)+len(deferred))
            results[pid]=attempt(pid,targets[pid],retry=True)
    counts=Counter()
    for pid,entries in targets.items():
        result=results[pid]
        for p,l in entries:p['competitor']=result
        counts[result['status']]+=1
    if progress:progress(len(targets)+len(deferred),len(targets)+len(deferred))
    return dict(counts)

# Shared by both managers in the bot process. Do not send concurrent
# batches or immediately retry a public API rate limit.
_page_lock=threading.Lock()
_pause_until=0.0

def cached(item,now=None):
    value=(item.get('pricing') or {}).get('competitor') or {}
    if value.get('shop_id')!=SHOP_ID:return False
    if value.get('status') in ('found','not_found'):return True
    if value.get('status')=='not_checked':return False
    try:
        age=((now or datetime.now(timezone.utc))-datetime.fromisoformat(value['checked_at'])).total_seconds()
        return 0<=age<120
    except (ValueError,TypeError,KeyError):return False

def page_prices(items,max_seconds=20):
    """Fetch only the displayed page. Persist results for this sync, not future jobs."""
    from . import store
    from psycopg.types.json import Jsonb
    global _pause_until
    targets={}
    for item in items:
        p=item.get('pricing') or {}
        l=item.get('catalog_lookup') or {}
        pid=str(l.get('product_id') or '')
        if p.get('status')=='ok' and l.get('status')=='exact' and pid.isdigit() and l.get('title') and not cached(item):
            targets.setdefault((item['last_job_id'],pid),[]).append(item)
    if not targets:return
    if not _page_lock.acquire(blocking=False):return
    try:
        deadline=time.monotonic()+max_seconds
        with requests.Session() as session:
            session.headers.update({'Accept':'application/json','User-Agent':'MobiStore-PriceFinder/1.0'})
            for (job_id,pid),entries in targets.items():
                if time.monotonic()>=deadline or time.monotonic()<_pause_until:break
                # Check the job and cached result again after obtaining the lock.
                with store.connect() as conn:
                    row=conn.execute("""SELECT c.pricing FROM onliner_candidates c
                        JOIN onliner_jobs j ON j.id=c.last_job_id
                        WHERE c.last_job_id=%s AND c.catalog_lookup->>'product_id'=%s
                        AND j.state='completed' AND j.id=(SELECT max(id) FROM onliner_jobs)
                        AND c.pricing ? 'competitor' ORDER BY c.id LIMIT 1""",(job_id,pid)).fetchone()
                if row and cached(row):
                    result=row['pricing']['competitor']
                else:
                    try:
                        result=lookup(session,entries[0]['catalog_lookup'],deadline)
                    except PermissionError as exc:
                        _pause_until=time.monotonic()+300
                        result=stamp('api_error',reason=str(exc))
                    except (requests.RequestException,ValueError,TypeError,KeyError,TimeoutError) as exc:
                        reason=str(exc) if isinstance(exc,PublicAPIError) else type(exc).__name__
                        result=stamp('api_error',reason=reason)
                    time.sleep(.15)
                with store.connect() as conn:
                    updated=conn.execute("""UPDATE onliner_candidates c SET pricing=jsonb_set(c.pricing,'{competitor}',%s,true)
                        WHERE c.last_job_id=%s AND c.catalog_lookup->>'product_id'=%s
                        AND c.pricing->>'status'='ok' AND c.catalog_lookup->>'status'='exact'
                        AND EXISTS (SELECT 1 FROM onliner_jobs j WHERE j.id=c.last_job_id
                            AND j.state='completed' AND j.id=(SELECT max(id) FROM onliner_jobs))""",
                        (Jsonb(result),job_id,pid)).rowcount
                if updated:
                    for item in entries:item['pricing']['competitor']=result
    finally:
        _page_lock.release()

def labels(item):
    l=item.get('catalog_lookup') or {}
    if l.get('status')!='exact':return []
    p=item.get('pricing') or {}
    c=p.get('competitor') or {}
    if c.get('shop_id')!=SHOP_ID:return [f'🏪 {SHOP_NAME}: цена ещё не проверена']
    status=c.get('status')
    when=str(c.get('checked_at',''))[:10]
    suffix=f' (сверка {when})' if when else ''
    if status!='found':
        msg={'not_found':'предложение не найдено в полном ответе API','key_unverified':'ключ карточки не подтверждён','not_checked':'не проверено','api_error':'API недоступен или формат неизвестен','unverified':'предложение не подтверждено'}.get(status,'цена не проверена')
        reason=c.get('reason')
        if reason:msg+=' — '+str(reason)[:180]
        return [f'🏪 {SHOP_NAME}: {msg}{suffix}']
    try:
        price=Decimal(c['price'])
        recommended=Decimal(str(p['recommended_byn']))
        if not price.is_finite() or price<=0:return [f'🏪 {SHOP_NAME}: цена не подтверждена']
        diff=recommended-price
        percent=diff/price*100
        scope='' if c.get('complete') else ' (найденное предложение)'
        lines=[f'🏪 {SHOP_NAME}: {price:.2f} BYN{scope}{suffix}']
        if diff>0:lines.append(f'🔺 Рекомендуемая выше на {diff:.2f} BYN ({percent:.2f}%)')
        elif diff<0:lines.append(f'🔻 Рекомендуемая ниже на {-diff:.2f} BYN ({-percent:.2f}%)')
        else:lines.append('➖ Рекомендуемая цена совпадает')
        if c.get('promo') is not None:lines.append(f"🎟 {SHOP_NAME} по промокоду: {Decimal(c['promo']):.2f} BYN")
        return lines
    except (ValueError,TypeError,ArithmeticError,KeyError):return [f'🏪 {SHOP_NAME}: цена не подтверждена']
