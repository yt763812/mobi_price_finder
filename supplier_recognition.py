"""Bounded supplier-name discovery and persisted diagnostic samples.

Draft candidates never authorize a purchase. The legacy matcher is untouched.
A sample from the previous report measures retrieval, not identity accuracy.
"""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import heapq
import json
import re
import time

from product_matching import model_key, text_key, known_color_key
from canonical_catalog import explicit_capacity, literal
from reference_catalog import tokens

VERSION=1
MAX_QUERY=300
MAX_TOKENS=40
MAX_POSTING=3000
MAX_POOL=600
MAX_MODELS=8
MAX_VARIANTS=12
MAX_SAMPLE=120


@dataclass(frozen=True)
class Model:
    model_id: str
    category: str
    brand: str
    model: str
    terms: tuple

    @classmethod
    def from_row(cls,row):
        # Brand is not part of the intrinsic model. It is separate evidence.
        return cls(row['model_id'],row['category'],row['brand'],row['model'],
                   model_key(row['model']))


class Index:
    """Load active model drafts once per diagnostic, not once per supplier row."""
    def __init__(self, rows):
        self.models={}
        self.postings=defaultdict(set)
        for row in rows:
            m=Model.from_row(row)
            if not m.terms:continue
            self.models[m.model_id]=m
            for token in set(m.terms)|set(model_key(m.brand)):
                self.postings[token].add(m.model_id)

    def candidates(self,name,*,limit=MAX_MODELS,category=None,brand=None):
        if not 1<=limit<=MAX_MODELS:raise ValueError('Invalid candidate limit')
        terms=model_key(name)
        if not terms or len(name)>MAX_QUERY or len(terms)>MAX_TOKENS:return [],False
        q=Counter(terms)
        qkeys=set(q)
        words=[t for t in qkeys if not t.isdecimal() and len(t)>=2 and t in self.postings]
        if not words:return [],False
        # All moderately sized word postings; common words are combined with
        # another query token. Numbers alone cannot discover a model.
        word_order=sorted(words,key=lambda t:(len(self.postings[t]),t))[:16]
        counts=Counter()
        clipped=len(words)>16
        for word in word_order:
            ids=self.postings[word]
            if len(ids)<=MAX_POSTING:
                counts.update(ids)
            else:
                other=sorted((t for t in qkeys if t!=word and t in self.postings),
                             key=lambda t:(len(self.postings[t]),t))[:4]
                if not other:clipped=True
                for token in other:
                    intersection=ids & self.postings[token]
                    if len(intersection)<=MAX_POSTING:counts.update(intersection)
                    else:clipped=True
        # Prefilter by actual model overlap, not by supplier-specific exceptions.
        # Pool truncation is disclosed; all results remain diagnostic.
        def rough(mid):
            m=self.models[mid]
            shared=set(m.terms)&qkeys
            return (-len(shared),len(set(m.terms)-qkeys),-counts[mid],mid)
        eligible=(mid for mid in counts if
            (not category or text_key(self.models[mid].category)==text_key(category)) and
            (not brand or text_key(self.models[mid].brand)==text_key(brand)))
        pool=heapq.nsmallest(MAX_POOL+1,eligible,key=rough)
        clipped=clipped or len(pool)>MAX_POOL
        ranked=[]
        for mid in pool[:MAX_POOL]:
            m=self.models[mid]
            mt=Counter(m.terms)
            common=mt&q
            # At least one real model word, not just manufacturer or generation.
            if not any(not t.isdecimal() and len(t)>=2 for t in common):continue
            missing=list((mt-q).elements())
            shared=sum(common.values())
            coverage=shared/sum(mt.values())
            if coverage<.40:continue
            bt=Counter(model_key(m.brand))
            brand_seen=bool(bt) and all(q[t]>=n for t,n in bt.items())
            remaining=list((q-mt-bt).elements())
            # Order-independent discovery; missing tiers, model years and
            # connector words remain explicit evidence gaps, never aliases.
            score=(coverage,shared,int(brand_seen),-len(missing),-len(remaining))
            ranked.append((score,mid,missing,remaining,brand_seen))
        ranked.sort(key=lambda x:(tuple(-v for v in x[0]),x[1]))
        clipped=clipped or len(ranked)>limit
        return [dict(model_id=mid,category=self.models[mid].category,brand=self.models[mid].brand,
                     model=self.models[mid].model,missing_model_tokens=missing,
                     remaining_tokens=remaining,brand_seen=brand_seen,
                     coverage=round(score[0],3)) for score,mid,missing,remaining,brand_seen in ranked[:limit]],clipped


def color_evidence(name, model):
    # Remove tokens already accounted for by the model/brand; a model named
    # Black Shark must not be interpreted as a black product.
    remaining=Counter(text_key(name).split())-Counter(text_key(model['model']).split())-Counter(text_key(model['brand']).split())
    words=text_key(name).split()
    found=set()
    used=set()
    # Longest first: "sky blue" must not also be treated as plain blue.
    for size in (3,2,1):
        for i in range(len(words)-size+1):
            positions=set(range(i,i+size))
            part=words[i:i+size]
            if positions&used or any(remaining[t]<n for t,n in Counter(part).items()):continue
            color=known_color_key(' '.join(part))
            if color:
                found.add(color);used.update(positions)
                remaining.subtract(part)
    return next(iter(found)) if len(found)==1 else None


def variant_evidence(name, model, evidence):
    conflicts=[];missing=[];hints=[]
    capacity,_=explicit_capacity(literal(name))
    expected=evidence.get('capacity_gb_candidate')
    if expected is not None:
        if capacity is None:
            # Bare numbers are only hints, never interpreted as proven storage.
            if str(expected) in model['remaining_tokens']:hints.append('bare_capacity')
            missing.append('capacity')
        elif capacity!=expected:conflicts.append('capacity')
    elif capacity is not None:missing.append('catalog_capacity')
    color=color_evidence(name,model)
    expected_color=evidence.get('literal_color')
    if expected_color:
        if color is None:missing.append('color')
        elif color!=expected_color:conflicts.append('color')
    elif color is not None:missing.append('catalog_color')
    if evidence.get('unresolved_variant_label'):
        missing.append('unresolved_catalog_label')
    if model['missing_model_tokens']:missing.append('model_tokens')
    if not model['brand_seen']:missing.append('brand')
    # Never infer eSIM/dual eSIM, generation, connectors or marketing palette.
    if model['remaining_tokens']:missing.append('unverified_supplier_tokens')
    return dict(status='conflict' if conflicts else 'review',conflicts=conflicts,missing=missing,hints=hints)


def connection(connect):
    if connect is None:
        from onliner.store import connect
    return connect()


def _index(conn):
    rows=conn.execute("""SELECT m.model_id,m.category,m.brand,m.model
        FROM product_model_drafts m WHERE EXISTS (
            SELECT 1 FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
            WHERE v.model_id=m.model_id)""").fetchall()
    return Index(rows)


def _prepare(conn,readonly=True):
    if readonly:conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '15s'")
    conn.execute("SET LOCAL lock_timeout = '3s'")


def _has_drafts(conn):
    return bool(conn.execute("SELECT to_regclass('product_model_drafts') AS name").fetchone()['name'])


def _variants(conn, model_ids):
    if not model_ids:return {}
    # Rank by source count only for display. Never make a match decision from
    # the truncated variant list.
    rows=conn.execute("""SELECT * FROM (
        SELECT v.model_id,v.variant_id,v.evidence,
            count(*) AS observations, row_number() OVER (PARTITION BY v.model_id
                ORDER BY count(*) DESC,v.variant_id) AS rank
        FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
        WHERE v.model_id=ANY(%s) GROUP BY v.variant_id
        ) ranked WHERE rank<=%s ORDER BY model_id,rank""",(model_ids,MAX_VARIANTS+1)).fetchall()
    grouped=defaultdict(list)
    for row in rows:grouped[row['model_id']].append(row)
    return grouped


def describe(conn,index,name,category=None,brand=None):
    models,clipped=index.candidates(name,category=category,brand=brand)
    variants=_variants(conn,[m['model_id'] for m in models])
    for m in models:
        candidates=variants.get(m['model_id'],[])
        m['variants_truncated']=len(candidates)>MAX_VARIANTS
        evaluated=[]
        for row in candidates[:MAX_VARIANTS]:
            ev=variant_evidence(name,m,row['evidence'])
            evaluated.append(dict(variant_id=row['variant_id'],evidence=row['evidence'],**ev))
        evaluated.sort(key=lambda r:(len(r['conflicts']),len(r['missing']),r['variant_id']))
        m['variants']=evaluated[:3]
    return dict(name=name,status='review' if models else 'not_found',models=models,truncated=clipped)


def recognize(name,*,category=None,brand=None,connect=None):
    if not name or len(name)>MAX_QUERY:raise ValueError('Название до 300 символов')
    started=time.monotonic()
    with connection(connect) as conn:
        _prepare(conn)
        if not _has_drafts(conn):return dict(name=name,status='no_catalog',models=[],truncated=False)
        index=_index(conn)
        result=describe(conn,index,name,category,brand)
    result['seconds']=round(time.monotonic()-started,3)
    return result


def sample_cases(rows,limit=MAX_SAMPLE):
    """Stratified bounded sample from actual failed procurement examples."""
    buckets=defaultdict(deque)
    seen=set()
    for row in rows:
        lookup=row['catalog_lookup'] or {}
        p=row['pricing'] or {}
        pid=str(lookup.get('product_id') or '')
        sid=str(lookup.get('section_id') or '')
        mid=str(lookup.get('manufacturer_id') or '')
        if not pid or not sid or not mid:continue
        for ex in p.get('fast_rejection_examples',[])+p.get('rejection_examples',[])+p.get('confirmed_examples',[]):
            name=str(ex.get('name') or '').strip()
            if not name or len(name)>MAX_QUERY:continue
            key=(sid,mid,pid,name)
            if key in seen:continue
            seen.add(key)
            reason=str(ex.get('reason') or p.get('failure_stage') or 'unknown')
            case=dict(name=name,supplier=str(ex.get('supplier') or ''),category=row['category'],
                      target=row['model'],target_color=row['color'],scope=f'{sid}/{mid}',pid=pid,
                      legacy_reason=reason,days=ex.get('days'))
            buckets[(row['category'],reason)].append(case)
    out=[]
    while buckets and len(out)<limit:
        for key in list(buckets):
            out.append(buckets[key].popleft())
            if not buckets[key]:del buckets[key]
            if len(out)>=limit:break
    return out


def _target_models(conn):
    return {(r['scope'],r['external_id']):r['model_id'] for r in conn.execute(
        """SELECT l.scope,l.external_id,v.model_id
            FROM product_draft_source_links l JOIN product_variant_drafts v USING(variant_id)
            WHERE l.source='onliner'""").fetchall()}


def evaluate_cases(index,cases,targets):
    counts=Counter()
    examples=[]
    for case in cases:
        target=targets.get((case['scope'],case['pid']))
        models,clipped=index.candidates(case['name'])
        ids=[m['model_id'] for m in models]
        if not target:status='target_not_in_drafts'
        elif target in ids:status='target_top1' if ids[0]==target else 'target_top8'
        elif models:status='target_not_retrieved'
        else:status='no_candidates'
        counts[status]+=1
        if clipped:counts['bounded_results']+=1
        # Retain all sampled cases (bounded by MAX_SAMPLE) for later learning;
        # no approval or alias is written.
        examples.append(dict(case,status=status,options=[
            {k:m[k] for k in ('model_id','brand','model','category','missing_model_tokens','remaining_tokens')}
            for m in models[:3]],target_model_id=target))
    return dict(counts),examples


def run_sample(*,connect=None):
    started=time.monotonic()
    with connection(connect) as conn:
        _prepare(conn,readonly=False)
        conn.execute("SELECT pg_advisory_xact_lock(742901683)")
        if not _has_drafts(conn):raise ValueError('Сначала построй модели и модификации.')
        job=conn.execute("""SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1""").fetchone()
        if not job or job['state']!='completed':raise ValueError('Нужна последняя завершённая сверка.')
        rows=conn.execute("""SELECT category,model,color,catalog_lookup,pricing FROM onliner_candidates
            WHERE last_job_id=%s AND catalog_lookup->>'status'='exact'
            AND pricing->>'status'='no_offer' ORDER BY category,id LIMIT 3000""",(job['id'],)).fetchall()
        cases=sample_cases(rows)
        index=_index(conn)
        counts,examples=evaluate_cases(index,cases,_target_models(conn))
        summary=dict(version=VERSION,job_id=job['id'],sampled=len(cases),report_rows=len(rows),
                     counts=counts,seconds=round(time.monotonic()-started,2))
        conn.execute("""CREATE TABLE IF NOT EXISTS product_recognition_runs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            job_id bigint NOT NULL, summary jsonb NOT NULL, examples jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""INSERT INTO product_recognition_runs(job_id,summary,examples)
            VALUES (%s,%s::jsonb,%s::jsonb)""",(job['id'],json.dumps(summary),json.dumps(examples,ensure_ascii=False)))
        return summary


def last_sample(*,connect=None):
    with connection(connect) as conn:
        _prepare(conn)
        if not conn.execute("SELECT to_regclass('product_recognition_runs') AS name").fetchone()['name']:return None,[]
        row=conn.execute("""SELECT summary,examples FROM product_recognition_runs ORDER BY id DESC LIMIT 1""").fetchone()
        return (row['summary'],row['examples']) if row else (None,[])
