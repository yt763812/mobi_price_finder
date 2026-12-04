"""Persistent discount policy for new offers; no API writes."""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import re
from .publication_draft import final_price

D=Decimal
CENT=D('.01')
DEFAULT=(D(0),)*4
LABELS=('До 200 USD включительно','Свыше 200 до 400 USD включительно','Свыше 400 до 800 USD (не включительно)','От 800 USD')

def parse_settings(values):
    if len(values)!=4:raise ValueError('Формат: /onlpromo 5 4 3 2 (четыре процента)')
    out=[]
    for value in values:
        s=str(value).strip().replace(',','.')
        if not re.fullmatch(r'\d{1,2}(?:\.\d{1,2})?',s):
            raise ValueError('Процент: от 0 до 99.99, максимум два знака после запятой.')
        n=D(s)
        if not 0<=n<100:raise ValueError('Недопустимый процент.')
        out.append(n)
    return tuple(out)

def init_settings(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS onliner_promo_settings (
        id INTEGER PRIMARY KEY CHECK(id=1), discounts JSONB NOT NULL,
        actor_id BIGINT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")

def get_settings(conn=None):
    if conn is None:
        from .store import connect
        with connect() as db:return get_settings(db)
    row=conn.execute('SELECT discounts FROM onliner_promo_settings WHERE id=1').fetchone()
    return parse_settings(row['discounts']) if row else DEFAULT

def save_settings(values,actor):
    from .store import connect, approval_ids
    from psycopg.types.json import Jsonb
    if actor not in approval_ids():raise ValueError('Нет доступа.')
    settings=parse_settings(values)
    with connect() as conn:
        conn.execute('LOCK TABLE onliner_publication_attempts IN SHARE ROW EXCLUSIVE MODE')
        conn.execute("""INSERT INTO onliner_promo_settings(id,discounts,actor_id) VALUES(1,%s,%s)
            ON CONFLICT(id) DO UPDATE SET discounts=EXCLUDED.discounts,actor_id=EXCLUDED.actor_id,updated_at=now()""",
            (Jsonb([str(x) for x in settings]),actor))
    return settings

def tier(usd):
    return 0 if usd<=200 else 1 if usd<=400 else 2 if usd<800 else 3

def promo_quote(item,discounts=None):
    settings=DEFAULT if discounts is None else discounts
    off={'price':'0.00','percent':D(0),'blocked':False,'remaining':None}
    if not any(settings):return off
    try:
        p=item['pricing']
        usd=D(str(p['raw_usd']))
        if not usd.is_finite() or usd<=0:raise ValueError('invalid USD')
        percent=settings[tier(usd)]
        if not percent:return off
        regular=final_price(item)
        price=(regular*(1-percent/100)).quantize(CENT,rounding=ROUND_HALF_UP)
        from .pricing import TARIFFS, ACQUIRING
        tariff,cap=TARIFFS[int(item['catalog_lookup']['section_id'])]
        commission=price*D(tariff)/100
        if cap:commission=min(commission,D(cap))
        remaining=price-commission-price*ACQUIRING-D(str(p['cost_byn']))
        return {'price':str(price),'percent':percent,'blocked':price<=0 or price>=regular or remaining<0,
                'remaining':remaining.quantize(CENT,rounding=ROUND_HALF_UP)}
    except (KeyError,ValueError,TypeError,ArithmeticError):
        return dict(off,blocked=True)

def label(item,settings):
    if (item.get('pricing') or {}).get('status')!='ok':return ''
    q=promo_quote(item,settings)
    if q['blocked']:return '\n⚠️ Промоцена не проходит проверку; отправка заблокирована.'
    if not q['percent']:return '\nПромокод: скидка не задана'
    return f"\n🎟 Промокод {q['percent']}%: {q['price']} BYN\nОстаток после закупки и комиссий: {q['remaining']} BYN"

def settings_text(settings):
    return '🎟 Настройки промокодов (закупка USD до НДС)\n'+'\n'.join(f'{name}: {n}%' for name,n in zip(LABELS,settings))+'\nИзменить: /onlpromo 5 4 3 2 (пример). Ноль — скидка не задана. Действующий прайс и уже подтверждённые заявки не меняются.'
