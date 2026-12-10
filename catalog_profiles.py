"""Versioned draft category attribute profiles, independent of production search.

A profile describes expected evidence, not a model list or an extraction rule.
Unknown categories remain unconfigured; no implicit defaults certify identity.
"""
import json
import re
from product_matching import text_key

KINDS={'text','number','code','boolean'}
# Bootstrap drafts only. Existing database definitions are never overwritten.
# New categories and fields can be added as data without a deploy.
SEEDS={
    'Мобильные телефоны': [('storage','Накопитель','number','GB',True),('ram','RAM','number','GB',True),('color','Цвет','text','',True),('sim','SIM','text','',True),('radio','Сеть','text','',True),('region','Регион','text','',True)],
    'Планшеты': [('storage','Накопитель','number','GB',True),('ram','RAM','number','GB',False),('color','Цвет','text','',True),('connectivity','Подключение','text','',True),('display_size','Диагональ','number','inch',False)],
    'Наушники': [('color','Цвет','text','',True),('anc','Шумоподавление','boolean','',False),('connectivity','Подключение','text','',False)],
    'Умные часы': [('case_size','Размер корпуса','number','mm',True),('color','Цвет','text','',True),('case_material','Материал корпуса','text','',False),('radio','Сеть','text','',False)],
    'Фитнес-браслеты': [('color','Цвет','text','',True),('connectivity','Подключение','text','',False)],
    'Ноутбуки': [('cpu','Процессор','text','',True),('gpu','Видеокарта','text','',False),('ram','RAM','number','GB',True),('storage','Накопитель','number','GB',True),('display_size','Диагональ','number','inch',False),('mpn','Артикул производителя','code','',False)],
    'Телевизоры': [('display_size','Диагональ','number','inch',True),('mpn','Артикул производителя','code','',False),('region','Регион','text','',False)],
    'Холодильники': [('mpn','Артикул производителя','code','',True),('color','Цвет','text','',False),('capacity','Объём','number','L',False)],
    'Стиральные машины': [('mpn','Артикул производителя','code','',True),('load','Загрузка','number','kg',False),('color','Цвет','text','',False)],
}


def seed_fields(rows):
    return [dict(key=k,label=l,kind=t,unit=u,required=r) for k,l,t,u,r in rows]


def validate(category, fields):
    if not isinstance(category,str) or not text_key(category) or len(category)>120:
        raise ValueError('Некорректная категория (до 120 символов).')
    if not isinstance(fields,list) or not 1<=len(fields)<=30:
        raise ValueError('Нужно от 1 до 30 характеристик.')
    result=[]
    keys=set()
    for f in fields:
        if not isinstance(f,dict) or set(f)-{'key','label','kind','unit','required'}:
            raise ValueError('Некорректная структура характеристики.')
        key,label,kind,unit,required=(f.get('key'),f.get('label'),f.get('kind'),f.get('unit',''),f.get('required'))
        if (not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',key)
                or key in keys or not isinstance(label,str) or not label.strip() or len(label)>80
                or not isinstance(kind,str) or kind not in KINDS
                or not isinstance(unit,str) or len(unit)>20 or (unit and kind!='number')
                or type(required) is not bool):
            raise ValueError('Проверь key, label, kind, unit и required; ключи должны быть уникальны.')
        keys.add(key)
        result.append(dict(key=key,label=label.strip(),kind=kind,unit=unit.strip(),required=required))
    if not any(f['required'] for f in result):
        raise ValueError('Нужна хотя бы одна обязательная характеристика.')
    return result


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS product_category_profiles (
        category_key text PRIMARY KEY, category text NOT NULL,
        fields jsonb NOT NULL, revision integer NOT NULL DEFAULT 1,
        updated_by bigint, updated_at timestamptz NOT NULL DEFAULT now()
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_category_profile_history (
        category_key text NOT NULL, revision integer NOT NULL,
        category text NOT NULL, fields jsonb NOT NULL, actor_id bigint,
        changed_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(category_key,revision)
    )""")
    for category,rows in SEEDS.items():
        fields=seed_fields(rows)
        conn.execute("""WITH inserted AS (
            INSERT INTO product_category_profiles(category_key,category,fields)
            VALUES (%s,%s,%s::jsonb) ON CONFLICT(category_key) DO NOTHING
            RETURNING category_key,category,fields,revision
        ) INSERT INTO product_category_profile_history(category_key,category,fields,revision)
            SELECT category_key,category,fields,revision FROM inserted
            ON CONFLICT DO NOTHING""",
            (text_key(category),category,json.dumps(fields,ensure_ascii=False)))


def _connection(connect):
    if connect is None:
        from onliner.store import connect
    return connect()


def _prepare(conn):
    conn.execute("SET LOCAL lock_timeout = '3s'")
    conn.execute("SET LOCAL statement_timeout = '10s'")
    # Serializes the first lazy migration across bot processes.
    conn.execute("SELECT pg_advisory_xact_lock(742901681)")
    init(conn)


def profiles(*, connect=None):
    with _connection(connect) as conn:
        _prepare(conn)
        return conn.execute("""SELECT category,category_key,fields,revision
            FROM product_category_profiles ORDER BY category_key LIMIT 200""").fetchall()


def get_profile(category, *, connect=None):
    with _connection(connect) as conn:
        _prepare(conn)
        return conn.execute("""SELECT category,category_key,fields,revision
            FROM product_category_profiles WHERE category_key=%s""",(text_key(category),)).fetchone()


def save_profile(category, fields, actor_id, *, connect=None):
    """Owner-authorized caller only; revision history written atomically."""
    fields=validate(category,fields)
    with _connection(connect) as conn:
        _prepare(conn)
        row=conn.execute("""INSERT INTO product_category_profiles(category_key,category,fields,updated_by)
            VALUES (%s,%s,%s::jsonb,%s) ON CONFLICT(category_key) DO UPDATE SET
            category=EXCLUDED.category,fields=EXCLUDED.fields,updated_by=EXCLUDED.updated_by,
            revision=product_category_profiles.revision+1,updated_at=now()
            RETURNING category_key,category,fields,revision,updated_by""",
            (text_key(category),category.strip(),json.dumps(fields,ensure_ascii=False),actor_id)).fetchone()
        conn.execute("""INSERT INTO product_category_profile_history
            (category_key,category,fields,revision,actor_id) VALUES (%s,%s,%s::jsonb,%s,%s)""",
            (row['category_key'],row['category'],json.dumps(row['fields'],ensure_ascii=False),row['revision'],actor_id))
        return row


def compare_evidence(fields, left, right):
    """Compare already normalized, typed observations; no guessing or extraction.

    The result concerns attributes only. Brand, model and product type must
    be verified separately before any actual product match.
    """
    conflicts=[]
    missing=[]
    def valid(value, kind):
        if kind=='boolean':return type(value) is bool
        if kind=='number':
            import math
            return type(value) in (int,float) and math.isfinite(value)
        return isinstance(value,str) and bool(value.strip())
    for f in fields:
        k=f['key']
        a,b=left.get(k),right.get(k)
        av,bv=valid(a,f['kind']),valid(b,f['kind'])
        if av and bv:
            if a!=b:conflicts.append(k)
        elif f['required'] or av or bv:
            missing.append(k)
    return {'status':'conflict' if conflicts else 'uncertain' if missing or not fields else 'attributes_equal',
            'conflicts':conflicts,'missing':missing}
