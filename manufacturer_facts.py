"""Manufacturer evidence registry. Data, not model-specific parser exceptions.

Only literal, scoped facts may enrich the shadow verifier. Never overwrite
an explicit conflicting specification or use evidence alone as SKU proof.
"""
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse
from canonical_catalog import literal
import catalog_knowledge as knowledge

MAX_FACTS=5000
SEED_FILE=Path(__file__).with_name('manufacturer_facts_seed.json')
MODES={'evidence','append','replace','palette'}
APPEND={('sim','physical'):'nano-SIM',('sim','esim'):'eSIM',
        ('radio','5g'):'5G',('radio','4g'):'4G'}
REPLACE_FIELDS={'generation','connector','model_code','sku'}
FIELDS={'kind','model','source_model','selectors','field','value','mode','replacement','source_url','evidence'}


def validate(data):
    if not isinstance(data,dict) or set(data)!=FIELDS:raise ValueError('Неверные поля факта.')
    out=dict(data)
    for k in ('kind','model','source_model','field','mode','replacement','source_url','evidence'):
        if not isinstance(out[k],str):raise ValueError('Поля факта должны быть строками.')
        out[k]=out[k].strip()
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',out['kind']) or not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',out['field']):
        raise ValueError('Некорректная категория или характеристика.')
    if not 3<=len(out['model'])<=180 or not 3<=len(out['source_model'])<=180:
        raise ValueError('Нужны полные модели для области действия.')
    if out['mode'] not in MODES:raise ValueError('Неизвестный режим факта.')
    sels=out['selectors']
    if not isinstance(sels,list) or len(sels)>8 or any(not isinstance(s,str) or not 3<=len(s.strip())<=180 for s in sels):
        raise ValueError('Некорректные буквальные обозначения.')
    out['selectors']=list(dict.fromkeys(s.strip() for s in sels))
    if out['mode']!='palette' and not sels:raise ValueError('Нужно точное обозначение.')
    url=urlparse(out['source_url'])
    if url.scheme!='https' or not url.hostname or url.username or url.password or len(out['source_url'])>500:
        raise ValueError('Нужна HTTPS-ссылка на источник подтверждения.')
    if not 8<=len(out['evidence'])<=700 or len(out['replacement'])>180:
        raise ValueError('Нужно основание проверки.')
    value=out['value']
    if out['mode']=='palette':
        from product_matching import known_color_key
        if out['field']!='color' or sels or out['replacement'] or not isinstance(value,(list,dict)) or not 2<=len(value)<=30:
            raise ValueError('Палитра: список или словарь заводских цветов.')
        if isinstance(value,list):
            if any(not isinstance(x,str) or not known_color_key(x) for x in value):
                raise ValueError('Палитра содержит неизвестный цвет.')
            out['value']=sorted({known_color_key(x) for x in value})
        else:
            # Manufacturer-specific labels are data. Preserve their distinct
            # identities rather than force a generic blue/black equivalence.
            from onliner.comparison import nrm
            seen={}
            palette={}
            for key,aliases in value.items():
                if not isinstance(key,str) or not 2<=len(key.strip())<=60 or not isinstance(aliases,list) or not 1<=len(aliases)<=12:
                    raise ValueError('Некорректная заводская расцветка.')
                canonical=nrm(key)
                if not canonical or canonical in palette:raise ValueError('Повтор цвета.')
                if any(not isinstance(x,str) or not 2<=len(x.strip())<=60 for x in aliases):
                    raise ValueError('Некорректное обозначение цвета.')
                terms=sorted({nrm(x) for x in [key,*aliases]})
                if not all(terms):raise ValueError('Пустое обозначение цвета.')
                for term in terms:
                    if term in seen and seen[term]!=canonical:raise ValueError('Одно название у двух заводских цветов.')
                    seen[term]=canonical
                palette[canonical]=terms
            out['value']=palette
        if len(out['value'])<2:raise ValueError('Нужно не менее двух разных цветов.')
    elif not isinstance(value,(str,int,dict)) or isinstance(value,bool) or len(json.dumps(value,ensure_ascii=False))>800:
        raise ValueError('Некорректное значение характеристики.')
    if out['mode']=='append':
        if not isinstance(value,str) or (out['field'],value) not in APPEND or out['replacement']:
            raise ValueError('Дополнение поддерживает только отсутствующие SIM/4G/5G.')
    elif out['mode']=='replace':
        if out['field'] not in REPLACE_FIELDS:raise ValueError('Замена технического обозначения не поддерживается.')
        if not out['replacement'] and out['field']!='model_code':raise ValueError('Пустая замена запрещена.')
    elif out['replacement']:raise ValueError('Этот режим не меняет название.')
    return out


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS manufacturer_facts (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        seed_key text UNIQUE, data jsonb NOT NULL,
        active boolean NOT NULL DEFAULT true, actor_id bigint NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("""CREATE TABLE IF NOT EXISTS manufacturer_fact_history (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        fact_id bigint NOT NULL REFERENCES manufacturer_facts(id),
        action text NOT NULL CHECK(action IN ('seed','accepted','revoked')),
        snapshot jsonb NOT NULL, actor_id bigint NOT NULL,
        changed_at timestamptz NOT NULL DEFAULT now())""")


def audit(conn,row,action,actor):
    conn.execute("""INSERT INTO manufacturer_fact_history(fact_id,action,snapshot,actor_id)
        VALUES (%s,%s,%s::jsonb,%s)""",(row['id'],action,json.dumps(row['data'],ensure_ascii=False),actor))


def prepare(conn):
    knowledge.prepare(conn,True)
    conn.execute("SELECT pg_advisory_xact_lock(742901686)")
    init(conn)
    for seed in json.loads(SEED_FILE.read_text(encoding='utf-8')):
        data=validate(seed['data'])
        row=conn.execute("""INSERT INTO manufacturer_facts(seed_key,data,actor_id)
            VALUES (%s,%s::jsonb,0) ON CONFLICT(seed_key) DO NOTHING RETURNING *""",
            (seed['key'],json.dumps(data,ensure_ascii=False))).fetchone()
        if row:audit(conn,row,'seed',0)


def load(*,connect=None):
    with knowledge.connection(connect) as conn:
        prepare(conn)
        rows=conn.execute("SELECT id,data FROM manufacturer_facts WHERE active ORDER BY id LIMIT %s",
                          (MAX_FACTS+1,)).fetchall()
        if len(rows)>MAX_FACTS:raise ValueError('Слишком много технических фактов.')
        return [dict(validate(r['data']),id=r['id']) for r in rows]


def accept(data,actor_id,*,connect=None):
    data=validate(data)
    if not safe_variant_fact(data):raise ValueError('Нужен отдельный заводской код модификации, а не название семейства.')
    with knowledge.connection(connect) as conn:
        prepare(conn)
        n=conn.execute("SELECT count(*) AS n FROM manufacturer_facts WHERE active").fetchone()['n']
        if n>=MAX_FACTS:raise ValueError('Лимит фактов.')
        row=conn.execute("""INSERT INTO manufacturer_facts(data,actor_id)
            VALUES (%s::jsonb,%s) RETURNING *""",(json.dumps(data,ensure_ascii=False),actor_id)).fetchone()
        audit(conn,row,'accepted',actor_id)
        return row['id']


def revoke(fact_id,actor_id,*,connect=None):
    with knowledge.connection(connect) as conn:
        prepare(conn)
        row=conn.execute("""UPDATE manufacturer_facts SET active=false,updated_at=now()
            WHERE id=%s AND active RETURNING *""",(fact_id,)).fetchone()
        if not row:raise ValueError('Активный факт не найден.')
        audit(conn,row,'revoked',actor_id)
        return row['id']


def overview(offset=0,*,connect=None):
    if not 0<=offset<=10000:raise ValueError('Некорректная страница.')
    # Viewing the registry does not seed or modify data.
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        if not knowledge.exists(conn,'manufacturer_facts'):return {'active':0,'rows':[]}
        n=conn.execute("SELECT count(*) AS n FROM manufacturer_facts WHERE active").fetchone()['n']
        rows=conn.execute("SELECT id,data,active,actor_id FROM manufacturer_facts ORDER BY active DESC,id LIMIT 6 OFFSET %s",(offset,)).fetchall()
        return dict(active=n,rows=rows)


def pattern(phrase):
    return re.compile(r'(?<!\w)'+r'\s+'.join(re.escape(x) for x in phrase.split())+r'(?!\w)',re.I)


def variant_selector(selector,source_model):
    """A distinct literal alphanumeric factory identifier, never family name."""
    from onliner.comparison import nrm
    s=str(selector).strip()
    return bool(re.fullmatch(r'(?i)[a-zа-я0-9][a-zа-я0-9-]{4,29}',s)
                and re.search(r'[a-zа-я]',s,re.I) and re.search(r'\d{3,}',s)
                and not pattern(nrm(s)).search(nrm(source_model))
                and not re.fullmatch(r'(?i)\d+(?:gb|tb|mah|hz|mm)',s))


def safe_variant_fact(r):
    # A model-family-only statement cannot identify the supplier's radio/SIM
    # variant. Existing facts remain in the audit registry, not executable.
    if r['mode']=='append' and r['field'] in ('radio','sim'):
        return bool(r['selectors']) and all(variant_selector(s,r['source_model']) for s in r['selectors'])
    return True


class Facts:
    def __init__(self,rows):
        from onliner import catalog_lookup as cat
        self.by_model=defaultdict(list)
        for r in rows:
            # Base uses exactly the legacy category parser; no fuzzy model scope.
            base=cat.attrs(r['model'],r['kind'])['base']
            self.by_model[(r['kind'],base)].append(r)

    def scoped(self,t):
        from onliner import pricing
        kind=pricing.cmp.category({'cat':t['category']})
        base=pricing._attrs(pricing.cat.strip_color(t['model'],t['color']),kind)['base']
        return self.by_model.get((kind,base),())

    def palette_conflict(self,t,name):
        from product_matching import known_color_key
        from onliner.learning import supplier_color
        actual=known_color_key(supplier_color(name))
        wanted=known_color_key(t['color'])
        from onliner.comparison import nrm
        for r in self.scoped(t):
            if r['mode']!='palette':continue
            palette=r['value']
            if isinstance(palette,list):
                if actual and wanted and actual!=wanted and {actual,wanted}<=set(palette):
                    return True
                continue
            terms={alias:k for k,aliases in palette.items() for alias in aliases}
            expected=terms.get(nrm(t['color']))
            if not expected:continue
            normalized=nrm(name)
            spans=[]
            # Prefer the longest explicit phrase, never identify light blue as
            # blue just because it is a substring of a longer defined color.
            for alias in sorted(terms,key=lambda a:(-len(a),a)):
                for m in pattern(alias).finditer(normalized):
                    if not any(m.start()<end and m.end()>start for start,end,_ in spans):
                        spans.append((m.start(),m.end(),terms[alias]))
            found={k for _,_,k in spans}
            if found and found!={expected}:return True
        return False

    def palette_rewrite(self,t,name):
        """One literal matching factory shade; no broad color substitutions."""
        from onliner.comparison import nrm
        from onliner.learning import supplier_color, obvious_conflict
        import unicodedata
        if self.palette_conflict(t,name):return name,[]
        candidates={}
        for r in self.scoped(t):
            if r['mode']!='palette' or not isinstance(r['value'],dict):continue
            if not pattern(nrm(r['source_model'])).search(nrm(name)):continue
            terms={alias:k for k,aliases in r['value'].items() for alias in aliases}
            expected=terms.get(nrm(t['color']))
            if not expected:continue
            spans=[]
            for alias in sorted(terms,key=lambda a:(-len(a),a)):
                pat=r'(?<!\w)'+r'[\s-]+'.join(re.escape(x).replace('е','[её]') for x in alias.split())+r'(?!\w)'
                for m in re.finditer(pat,name,re.I):
                    if not any(m.start()<b and m.end()>a for a,b,_ in spans):
                        spans.append((m.start(),m.end(),terms[alias]))
            if len(spans)!=1 or spans[0][2]!=expected:continue
            a,b,_=spans[0]
            detected=supplier_color(name)
            # If another known color is present outside the exact shade,
            # abstain even if the palette does not include that other color.
            if supplier_color(name[:a]+' '+name[b:]) or (detected and obvious_conflict(t['color'],detected)):continue
            if nrm(name[a:b])==nrm(t['color']):continue
            changed=name[:a]+t['color']+name[b:]
            candidates.setdefault(changed,[]).append(r)
        if len(candidates)!=1:return name,[]
        return next(iter(candidates.items()))

    def matched(self,t,name):
        from onliner import comparison as cmp
        normalized=cmp.nrm(name)
        return [r for r in self.scoped(t) if r['mode']!='palette'
                and pattern(cmp.nrm(r['source_model'])).search(normalized)
                and any(pattern(s).search(name) for s in r['selectors'])]

    def transform(self,t,name):
        """One literal enrichment at a time; competing transformations abstain."""
        from onliner.sim_types import split_sim
        from onliner import comparison as cmp
        import review_quality
        candidates={}
        facts=self.matched(t,name)
        for r in facts:
            if not safe_variant_fact(r):continue
            if r['mode']=='append':
                if r['field']=='sim':
                    # Reject any explicit SIM or other ambiguous SIM marker.
                    if split_sim(name)[0] or re.search(r'(?<!\w)(?:sim|esim)(?!\w)',cmp.nrm(name)):continue
                elif r['field']=='radio':
                    if review_quality.RADIO.search(name):continue
                changed=name+' '+APPEND[(r['field'],r['value'])]
            elif r['mode']=='replace':
                hits={(m.start(),m.end()) for s in r['selectors'] for m in pattern(s).finditer(name)}
                if len(hits)!=1:continue
                a,b=next(iter(hits))
                left,right=name[:a],name[b:]
                # Remove only punctuation immediately surrounding a proven
                # removable code. Keep slash-separated memory and other codes.
                if r['field']=='model_code' and not r['replacement']:
                    if left.rstrip().endswith('(') and right.lstrip().startswith(')'):
                        left=left.rstrip()[:-1];right=right.lstrip()[1:]
                    elif left.rstrip().endswith('/') and re.search(r'\s/\s*
            else:continue
            if changed!=name:candidates.setdefault(changed,[]).append(r)
        if len(candidates)!=1:return None,[],facts
        changed,used=next(iter(candidates.items()))
        return changed,used,facts
,left):
                        left=re.sub(r'\s/\s*
            else:continue
            if changed!=name:candidates.setdefault(changed,[]).append(r)
        if len(candidates)!=1:return None,[],facts
        changed,used=next(iter(candidates.items()))
        return changed,used,facts
,' ',left)
                changed=(left+r['replacement']+right).strip()
            else:continue
            if changed!=name:candidates.setdefault(changed,[]).append(r)
        if len(candidates)!=1:return None,[],facts
        changed,used=next(iter(candidates.items()))
        return changed,used,facts
