"""Human-label analytics and conservative, owner-reviewed model-alias proposals.

No supplier scan. Labels are exact-pair decisions; proposals are hypotheses.
No procurement authority. No automatic application to unreviewed pairs.
"""
from collections import Counter, defaultdict
import hashlib
import json
import re
import catalog_knowledge as knowledge
from canonical_catalog import literal
from product_matching import model_key

POSITIVE={'same_variant','same_model'}
LABELS=('same_variant','same_model','different_model','uncertain','pending')
HITS={'target_top1','target_top8'}
MAX_REVIEWED=5000
MAX_PROPOSALS=50
MAX_ID=9223372036854775807


def summarize(rows):
    counts=Counter({k:0 for k in LABELS})
    categories=defaultdict(Counter)
    suppliers=defaultdict(Counter)
    reasons=defaultdict(Counter)
    retrieval=Counter()
    for r in rows:
        c=r['snapshot'];label=r['label']
        counts[label]+=1
        categories[c.get('category') or 'Не указана'][label]+=1
        suppliers[c.get('supplier') or 'Не указан'][label]+=1
        reasons[c.get('legacy_reason') or 'Не указана'][label]+=1
        if label in POSITIVE:
            retrieval['positive']+=1
            if c.get('status') in HITS:retrieval['positive_top8']+=1
            if c.get('status')=='target_top1':retrieval['positive_top1']+=1
            if not c.get('status'):retrieval['positive_status_unknown']+=1
        elif label=='different_model':
            retrieval['negative']+=1
            if c.get('status') in HITS:retrieval['negative_in_top8']+=1
    def breakdown(groups):
        return [dict(name=name,total=sum(c.values()),counts=dict(c))
                for name,c in sorted(groups.items(),key=lambda x:(-sum(x[1].values()),x[0]))]
    return dict(total=sum(counts.values()),reviewed=sum(counts[k] for k in LABELS if k!='pending'),
                counts=dict(counts),retrieval=dict(retrieval),
                categories=breakdown(categories),suppliers=breakdown(suppliers),reasons=breakdown(reasons))


def current_rows(conn):
    if not knowledge.exists(conn,'product_review_decisions'):return [],False
    rows=conn.execute("""SELECT case_key,label,revision,snapshot FROM product_review_decisions
        ORDER BY updated_at DESC,case_key LIMIT %s""",(MAX_REVIEWED+1,)).fetchall()
    return rows[:MAX_REVIEWED],len(rows)>MAX_REVIEWED


def full_counts(conn):
    if not knowledge.exists(conn,'product_review_decisions'):return dict.fromkeys(LABELS,0)
    result=dict.fromkeys(LABELS,0)
    result.update({r['label']:r['n'] for r in conn.execute(
        'SELECT label,count(*) AS n FROM product_review_decisions GROUP BY label').fetchall()})
    return result


def phrase_candidates(name):
    """Literal contiguous windows; never delete words or infer equivalence."""
    text=literal(name)
    if len(text)>300:return set()
    words=text.split()
    if len(words)>40:return set()
    result=set()
    for length in range(2,min(len(words),8)+1):
        for start in range(len(words)-length+1):
            phrase=' '.join(words[start:start+length])
            if not 8<=len(phrase)<=150:continue
            if not phrase[0].isalnum() or not phrase[-1].isalnum():continue
            terms=model_key(phrase)
            # At least two distinct lexical/alphanumeric components;
            # never create a numeric-only or single generic-word alias.
            if len(set(terms))<2 or not any(len(t)>=2 and not t.isdecimal() for t in terms):continue
            result.add(phrase)
    return result


def pattern(phrase):
    return re.compile(r'(?<!\w)'+re.escape(phrase)+r'(?!\w)')


def proposal_id(mid,sid,phrase,support):
    payload=[mid,sid,phrase,sorted((r['case_key'],r['revision']) for r in support)]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def generate(rows,models,rules):
    """At most one hypothesis per supplier/model scope. No automatic rules.

    Different draft IDs may represent different variants of one real model.
    Treat cross-ID positive evidence conservatively as a blocking ambiguity.
    """
    by_supplier=defaultdict(list)
    positive=defaultdict(list)
    for r in rows:
        c=r['snapshot'];sid=c.get('supplier_id');mid=c.get('target_model_id')
        if type(sid) is not int or sid<=0 or not c.get('name'):continue
        by_supplier[sid].append(r)
        if r['label'] in POSITIVE and mid in models:
            positive[(sid,mid)].append(r)
    proposals=[]
    blocked=Counter()
    existing=defaultdict(list)
    for r in rules:
        if r['kind']=='model_alias':existing[r['supplier_id']].append(r)
    for (sid,mid),support in positive.items():
        distinct={literal(r['snapshot']['name']) for r in support}
        if len(distinct)<2:continue
        # Find recurrent literal phrases, independently of target text.
        occurrences=defaultdict(set)
        for name in sorted(distinct):
            for phrase in phrase_candidates(name):occurrences[phrase].add(name)
        brand=set(model_key(models[mid]['brand']))
        candidates=[(p,names) for p,names in occurrences.items()
                    if len(names)>=2 and set(model_key(p))-brand]
        # Prefer support count, then specificity. Bounded proposals per group.
        candidates.sort(key=lambda x:(-len(x[1]),-len(model_key(x[0])),-len(x[0]),x[0]))
        for phrase,names in candidates[:30]:
            matcher=pattern(phrase)
            # Do not suggest a phrase that has an overlapping existing rule.
            if any(r['phrase']==phrase or pattern(r['phrase']).search(phrase)
                   or matcher.search(r['phrase']) for r in existing[0]+existing[sid]):
                blocked['existing_rule']+=1
                continue
            conflict=False
            for r in by_supplier[sid]:
                c=r['snapshot']
                if not matcher.search(literal(c['name'])):continue
                other=c.get('target_model_id')!=mid
                if (r['label'] in POSITIVE and other) or (not other and r['label'] in ('different_model','uncertain')):
                    conflict=True;break
            if conflict:
                blocked['review_conflict']+=1;continue
            matched=[r for r in support if matcher.search(literal(r['snapshot']['name']))]
            if len({literal(r['snapshot']['name']) for r in matched})<2:continue
            # Explicitly retain the distinct reviewed strings and revisions.
            # The phrase remains a hypothesis even if no sampled conflict exists.
            c=matched[0]['snapshot']
            proposals.append(dict(id=proposal_id(mid,sid,phrase,matched),kind='model_alias',
                model_id=mid,supplier_id=sid,supplier=c.get('supplier'),category=c.get('category'),
                target=models[mid]['model'],brand=models[mid]['brand'],phrase=phrase,
                support_count=len(matched),distinct_names=len(names),
                examples=[dict(name=r['snapshot']['name'],target=r['snapshot'].get('target'),
                    color=r['snapshot'].get('target_color'),label=r['label'],
                    case_key=r['case_key'],revision=r['revision']) for r in matched]))
            break
    proposals.sort(key=lambda p:(-p['distinct_names'],-p['support_count'],p['id']))
    return proposals[:MAX_PROPOSALS],dict(blocked)


def active_models(conn,rows):
    ids=sorted({r['snapshot'].get('target_model_id') for r in rows
                if r['label'] in POSITIVE and r['snapshot'].get('target_model_id')})
    if not ids or not knowledge.exists(conn,'product_model_drafts'):return {}
    return {r['model_id']:r for r in conn.execute("""SELECT m.model_id,m.brand,m.model,m.category
        FROM product_model_drafts m WHERE m.model_id=ANY(%s) AND EXISTS (
          SELECT 1 FROM product_variant_drafts v JOIN product_draft_source_links l USING(variant_id)
          WHERE v.model_id=m.model_id)""",(ids,)).fetchall()}


def build(conn,rows,truncated):
    if truncated:return [],{'review_limit':1}
    models=active_models(conn,rows)
    rules=knowledge.load(conn) if models else []
    # Deleted or renamed suppliers must not inherit a stale name mapping.
    ids=sorted({r['snapshot']['supplier_id'] for r in rows
                if type(r['snapshot'].get('supplier_id')) is int and r['snapshot']['supplier_id']>0})
    live={r['id']:r['name'] for r in conn.execute('SELECT id,name FROM suppliers WHERE id=ANY(%s)',(ids,)).fetchall()} if ids else {}
    eligible=[r for r in rows if live.get(r['snapshot'].get('supplier_id'))==r['snapshot'].get('supplier')
              and r['snapshot'].get('supplier_id') in live]
    return generate(eligible,models,rules)


def dashboard(*,connect=None):
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        rows,truncated=current_rows(conn)
        proposals,blocked=build(conn,rows,truncated)
        summary=summarize(rows)
        summary.update(all_counts=full_counts(conn),limited=truncated,limit=MAX_REVIEWED)
        # Keep the HTTP response bounded. All evidence stays in the database
        # and is revalidated on approval.
        for p in proposals:
            p['examples']=p['examples'][:12]
        return dict(summary=summary,proposals=proposals,blocked=blocked)


def approve(pid,evidence,actor_id,*,connect=None):
    if not isinstance(pid,str) or not re.fullmatch(r'[0-9a-f]{64}',pid):
        raise ValueError('Некорректное предложение.')
    if not isinstance(evidence,str) or not 8<=len(evidence.strip())<=350:
        raise ValueError('Укажи основание проверки (8–350 символов).')
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn,True)
        # Same order as decision writes; serialize with review changes and
        # rule changes. Recompute from current labels, not client-supplied data.
        conn.execute("SELECT pg_advisory_xact_lock(742901685)")
        conn.execute("SELECT pg_advisory_xact_lock(742901684)")
        rows,truncated=current_rows(conn)
        proposals,_=build(conn,rows,truncated)
        p=next((x for x in proposals if x['id']==pid),None)
        if p is None:raise ValueError('Предложение изменилось или уже принято. Обнови аналитику.')
        proof=evidence.strip()+f" | предложение {pid}; проверенных пар: {p['support_count']}"
        data=knowledge.validate(p['model_id'],p['supplier_id'],'model_alias',p['phrase'],proof)
        row=knowledge.accept_in_transaction(conn,data,actor_id)
        conn.execute("""CREATE TABLE IF NOT EXISTS product_knowledge_proposal_history (
            rule_id bigint PRIMARY KEY REFERENCES product_knowledge_rules(id),
            proposal_id text NOT NULL, snapshot jsonb NOT NULL,
            actor_id bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""INSERT INTO product_knowledge_proposal_history(rule_id,proposal_id,snapshot,actor_id)
            VALUES (%s,%s,%s::jsonb,%s)""",(row['id'],pid,json.dumps(p,ensure_ascii=False),actor_id))
        return dict(id=row['id'],support_count=p['support_count'])
