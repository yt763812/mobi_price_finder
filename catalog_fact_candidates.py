"""Catalog-derived technical observations, NOT verified manufacturer facts.

Keep source IDs and exact observed titles. Generic extraction is applicable
to any category; no automatic facts, model links, or publication decisions.
"""
import json
import re
import time
from collections import Counter
import catalog_knowledge as knowledge
import review_quality
from canonical_catalog import literal

MAX_ROWS=50000
BATCH=500
# Uppercase/mixed letter-digit codes are hypotheses (including model names).
CODE=re.compile(r'(?<![\w/-])[A-ZА-Я0-9][A-ZА-Я0-9/-]{4,29}(?![\w/-])')
LABELLED=re.compile(r'(?i)(?<!\w)(?:mpn|model(?:\s+number)?|артикул|код(?:\s+модели)?)\s*[:#]\s*([a-zа-я0-9][a-zа-я0-9/-]{3,29})(?![\w/-])')
UNITS={'volume_l':r'(?:л|l|литр(?:а|ов)?)','power_w':r'(?:w|вт)',
       'voltage_v':r'(?:v|в)','frequency_hz':r'(?:hz|гц)',
       'length_mm':r'(?:mm|мм)','mass_kg':r'(?:kg|кг)'}
UNIT_PATTERN={k:re.compile(r'(?<![\w.,])(\d{1,5}(?:[.,]\d{1,3})?)\s*'+v+r'(?!\w)',re.I) for k,v in UNITS.items()}


def extract(title,label,category):
    raw=' '.join((str(title or ''),str(label or ''))).strip()
    candidates=set(CODE.findall(raw))|set(LABELLED.findall(raw))
    codes=[]
    for token in candidates:
        u=token.upper()
        if not any(x.isalpha() for x in u) or not any(x.isdecimal() for x in u):continue
        if re.fullmatch(r'\d+(?:GB|TB|MB|ГБ|ТБ|МАЧ|MAH|HZ|ГЦ|W|ВТ|V|MM|ММ|KG|КГ|G)',u):continue
        if re.fullmatch(r'\d+(?:GB|ГБ)?/\d+(?:GB|TB|ГБ|ТБ|G)?',u):continue
        codes.append(u)
    fields=review_quality.explicit(raw,category)
    for k,p in UNIT_PATTERN.items():
        values=sorted({m.replace(',','.') for m in p.findall(raw)})
        if values:fields[k]=values
    return sorted(set(codes))[:16],fields


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS catalog_technical_observations (
        source text NOT NULL, scope text NOT NULL, external_id text NOT NULL,
        codes text[] NOT NULL, fields jsonb NOT NULL,
        PRIMARY KEY(source,scope,external_id),
        FOREIGN KEY(source,scope,external_id)
          REFERENCES product_reference_observations(source,scope,external_id))""")
    conn.execute("""CREATE INDEX IF NOT EXISTS catalog_technical_codes_idx
        ON catalog_technical_observations USING gin(codes)""")


def refresh(*,connect=None):
    start=time.monotonic()
    counts=Counter()
    with knowledge.connection(connect) as conn:
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute("SET LOCAL statement_timeout='30s'")
        conn.execute("SELECT pg_advisory_xact_lock(742901687)")
        if not knowledge.exists(conn,'product_reference_observations'):
            return dict(observed=0,with_codes=0,with_fields=0,seconds=0.0)
        init(conn)
        conn.execute("""CREATE TEMP TABLE catalog_tech_stage(
            source text,scope text,external_id text,codes text[],fields jsonb) ON COMMIT DROP""")
        with conn.cursor(name='catalog_tech_read') as cur:
            cur.execute("""SELECT source,scope,external_id,title,variant_label,category
                FROM product_reference_observations ORDER BY source,scope,external_id LIMIT %s""",(MAX_ROWS+1,))
            while batch:=cur.fetchmany(BATCH):
                staged=[]
                for r in batch:
                    if counts['observed']>=MAX_ROWS:
                        counts['truncated']=1;break
                    codes,fields=extract(r['title'],r['variant_label'],r['category'])
                    counts['observed']+=1
                    counts['with_codes']+=bool(codes)
                    counts['with_fields']+=bool(fields)
                    staged.append((r['source'],r['scope'],r['external_id'],codes,json.dumps(fields,ensure_ascii=False)))
                if staged:
                    with conn.cursor() as writer:
                        with writer.copy("COPY catalog_tech_stage(source,scope,external_id,codes,fields) FROM STDIN") as copy:
                            for row in staged:copy.write_row(row)
                if counts['truncated']:break
        conn.execute("""DELETE FROM catalog_technical_observations t USING catalog_tech_stage s
            WHERE (t.source,t.scope,t.external_id)=(s.source,s.scope,s.external_id)
            AND cardinality(s.codes)=0 AND s.fields='{}'::jsonb""")
        conn.execute("""INSERT INTO catalog_technical_observations(source,scope,external_id,codes,fields)
            SELECT source,scope,external_id,codes,fields FROM catalog_tech_stage
            WHERE cardinality(codes)>0 OR fields<>'{}'::jsonb
            ON CONFLICT(source,scope,external_id) DO UPDATE SET codes=EXCLUDED.codes,fields=EXCLUDED.fields
            WHERE (catalog_technical_observations.codes,catalog_technical_observations.fields)
                IS DISTINCT FROM (EXCLUDED.codes,EXCLUDED.fields)""")
        counts['stored']=conn.execute("SELECT count(*) AS n FROM catalog_technical_observations").fetchone()['n']
    return dict(counts,seconds=round(time.monotonic()-start,2))


def overview(*,connect=None):
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        if not knowledge.exists(conn,'catalog_technical_observations'):
            return dict(total=0,codes=0,fields=0,brands=0,categories=0,groups=[])
        result=dict(conn.execute("""SELECT count(*) AS total,
            count(*) FILTER(WHERE cardinality(t.codes)>0) AS codes,
            count(*) FILTER(WHERE t.fields<>'{}'::jsonb) AS fields,
            count(DISTINCT r.brand_key) AS brands,count(DISTINCT r.category_key) AS categories
            FROM catalog_technical_observations t JOIN product_reference_observations r USING(source,scope,external_id)""").fetchone())
        result['groups']=conn.execute("""SELECT r.category,count(*) AS n
            FROM catalog_technical_observations t JOIN product_reference_observations r USING(source,scope,external_id)
            GROUP BY r.category ORDER BY n DESC,r.category LIMIT 15""").fetchall()
        return result


def search(query,*,connect=None):
    query=str(query or '').strip()
    if not 2<=len(query)<=150:raise ValueError('Запрос 2–150 символов.')
    escaped=query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
    like='%'+escaped+'%'
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        if not knowledge.exists(conn,'catalog_technical_observations'):return []
        return conn.execute("""SELECT t.source,t.scope,t.external_id,t.codes,t.fields,
            r.title,r.variant_label,r.brand,r.category,r.last_job_id
            FROM catalog_technical_observations t JOIN product_reference_observations r USING(source,scope,external_id)
            WHERE t.codes @> ARRAY[%s]::text[] OR r.brand ILIKE %s ESCAPE '\\'
            OR r.title ILIKE %s ESCAPE '\\'
            ORDER BY (t.codes @> ARRAY[%s]::text[]) DESC,r.last_job_id DESC,t.source,t.scope,t.external_id LIMIT 10""",
            (query.upper(),like,like,query.upper())).fetchall()
