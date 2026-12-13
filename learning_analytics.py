"""Human-label analytics and conservative, owner-reviewed model-alias proposals.

No supplier scan. Labels are exact-pair decisions; proposals are hypotheses.
No procurement authority. No automatic application to unreviewed pairs.
"""
from collections import Counter, defaultdict
import hashlib
import json
import re
import catalog_knowledge as knowledge
import review_quality as quality
from canonical_catalog import literal
from product_matching import model_key, known_color_key, text_key
from difflib import SequenceMatcher

POSITIVE={'same_variant','same_model'}
LABELS=('same_variant','same_model','different_model','uncertain','pending')
HITS={'target_top1','target_top8'}
MAX_REVIEWED=5000
MAX_PROPOSALS=50
PROPOSAL_VERSION=2
PROOF_OPTIONS={'manufacturer':'Проверено по официальным данным производителя',
               'catalog':'Сопоставлено по проверенной карточке каталога',
               'supplier':'Подтверждено поставщиком',
               'manual':'Проверено вручную по исходным товарам'}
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


# Generic syntax, not a model or manufacturer allowlist. Do not remove
# numbers/tiers from an identity: these are used only to reject a noisy alias.
CAPACITY=re.compile(r'(?<!\w)(?:\d{1,5}\s*[/+]\s*)?\d{1,6}\s*(?:gb|гб|tb|тб)(?!\w)|(?<!\w)\d{1,5}\s*[/+]\s*\d{1,6}(?!\w)',re.I)
YEAR=re.compile(r'(?:19|20)\d{2}\Z')
COMPOUND=re.compile(r'(?=.*[a-zа-я])(?=.*\d)[a-zа-я\d-]{2,20}\Z',re.I)
# Generic packaging/category words, not model-specific synonyms.
NOISE=set('смартфон телефон планшет наушники часы ноутбук smart smartphone phone tablet headphones laptop new новый новая оригинал original version версия international global china китайская международная ram rom озу память storage'.split())
TECH=set('esim sim dual nano wifi wi fi lte 4g 5g usb type c bluetooth gps cellular nfc anc'.split())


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
            if len(set(terms))<2 or not any(len(t)>=2 and not t.isdecimal() for t in terms):continue
            result.add(phrase)
    return result


def pattern(phrase):
    return re.compile(r'(?<!\w)'+re.escape(phrase)+r'(?!\w)')


def color_spans(name):
    # Literal known colors only. The longest span wins; multiple color
    # mentions remain ambiguous. Do not guess marketing shade meanings.
    words=list(re.finditer(r'[^\W_]+(?:-[^\W_]+)*',literal(name)))
    text=literal(name)
    hits=[];used=set()
    for n in (3,2,1):
        for i in range(len(words)-n+1):
            group=words[i:i+n]
            pos=set(range(i,i+n))
            if used&pos:continue
            phrase=text[group[0].start():group[-1].end()]
            color=known_color_key(phrase)
            if color:
                hits.append((phrase,color));used.update(pos)
    return hits


def noisy_phrase(phrase):
    terms=set(model_key(phrase))
    if CAPACITY.search(phrase) or terms&NOISE or terms&TECH or color_spans(phrase):
        return True
    # Bare memory-looking values are not interpreted as storage. A long
    # standalone number is ambiguous and not suitable in a new alias unless
    # it is a four-digit year. Compound codes remain intact.
    return any(w.isdecimal() and len(w)>=3 and not YEAR.fullmatch(w)
               for w in phrase.split())


def stem_tokens(model):
    # Remove explicit capacity only for comparing novelty. This is not a
    # canonical merge and never removes a known variant conflict.
    text=CAPACITY.sub(' ',literal(model['model']))
    terms=list(model_key(text))
    brand=list(model_key(model.get('brand','')))
    if brand and terms[:len(brand)]==brand:terms=terms[len(brand):]
    return tuple(terms)


def semantic_difference(phrase,model):
    source=list(model_key(phrase))
    brand=list(model_key(model.get('brand','')))
    if brand and source[:len(brand)]==brand:source=source[len(brand):]
    target=stem_tokens(model)
    if not source or not target:return None
    # Need a shared leading model anchor. A fragment of a familiar title,
    # an extra capacity/color or an omitted suffix is not new knowledge.
    prefix=0
    for a,b in zip(source,target):
        if a!=b:break
        prefix+=1
    if not prefix or not any(len(t)>=4 and not t.isdecimal() for t in source[:prefix]):return None
    if prefix==len(target) or prefix==len(source):return None
    matcher=SequenceMatcher(None,target,source,autojunk=False)
    edits=[(op,target[i:j],source[k:l]) for op,i,j,k,l in matcher.get_opcodes() if op!='equal']
    # Only one local replacement; do not infer a broad equivalence from
    # multiple missing/added labels (Pro/Max/Note etc. could be different).
    if len(edits)!=1 or edits[0][0]!='replace':return None
    _,old,new=edits[0]
    if not old or not new or len(old)>3 or len(new)>4:return None
    if set(new)&(NOISE|TECH) or set(new)<=set(target):return None
    # Known literal model year vs another written year or short compound
    # designation is a generation-label hypothesis, not a CPU assertion.
    if len(old)==1 and YEAR.fullmatch(old[0]):
        changed=''.join(new)
        if YEAR.fullmatch(changed) or COMPOUND.fullmatch(changed):
            return dict(kind='attribute',field='generation',canonical_value=old[0],
                        old_fragment=old[0],new_fragment=' '.join(new),type='generation')
    # A pure numeric change (17 -> 18) or an unverified different tier
    # is not an alias suggestion. Require a substantive lexical alternative,
    # not a single small suffix. This favors precision over coverage.
    if all(t.isdecimal() for t in old+tuple(new)) or len(new)==1 and len(new[0])<4:return None
    if any(t.isdecimal() for t in old) and not any(t.isdecimal() for t in new):return None
    if any(t.isdecimal() for t in new) and not any(t.isdecimal() for t in old):return None
    if prefix<2:return None
    return dict(kind='model_alias',field='',canonical_value='',old_fragment=' '.join(old),
                new_fragment=' '.join(new),type='model_alias')


def proposal_id(mid,sid,phrase,support,kind='model_alias',field='',value=''):
    payload=[PROPOSAL_VERSION,mid,sid,kind,field,value,phrase,
             sorted((r['case_key'],r['revision']) for r in support)]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def proposal(mid,sid,phrase,matched,model,change):
    c=matched[0]['snapshot']
    names={literal(r['snapshot']['name']) for r in matched}
    return dict(id=proposal_id(mid,sid,phrase,matched,change['kind'],change['field'],change['canonical_value']),
        model_id=mid,supplier_id=sid,supplier=c.get('supplier'),category=c.get('category'),
        target=model['model'],brand=model['brand'],phrase=phrase,
        support_count=len(matched),distinct_names=len(names),
        examples=[dict(name=r['snapshot']['name'],target=r['snapshot'].get('target'),
            color=r['snapshot'].get('target_color'),label=r['label'],
            case_key=r['case_key'],revision=r['revision']) for r in matched],**change)


def overlaps(rule,phrase):
    return rule['phrase']==phrase or pattern(rule['phrase']).search(phrase) or pattern(phrase).search(rule['phrase'])


def source_color(row,model):
    c=row['snapshot']
    hits=color_spans(c['name'])
    if len(hits)!=1:return None
    phrase,color=hits[0]
    # Avoid interpreting model words (Black Shark etc.) as a color.
    if set(model_key(phrase)) & (set(model_key(model['model']))|set(model_key(model.get('brand','')))):return None
    return phrase,color


def generate(rows,models,rules):
    """One local model difference and one color hypothesis per scope at most.

    All positive pair labels are human annotations, not proof of a shared
    synonym. Color requires same_variant; same_model is insufficient.
    """
    by_supplier=defaultdict(list)
    positive=defaultdict(list)
    for r in rows:
        c=r['snapshot'];sid=c.get('supplier_id');mid=c.get('target_model_id')
        if type(sid) is not int or sid<=0 or not c.get('name'):continue
        by_supplier[sid].append(r)
        if r['label'] in POSITIVE and mid in models:
            check=r.get('quality') or quality.compare(c,{'title':models[mid]['model'],'source':'draft_model'})
            if r['label']=='same_variant' and check['conflicts']:
                continue
            positive[(sid,mid)].append(r)
    proposals=[]
    blocked=Counter()
    existing=defaultdict(list)
    for r in rules:existing[r['supplier_id']].append(r)
    for (sid,mid),support in positive.items():
        distinct={literal(r['snapshot']['name']) for r in support}
        if len(distinct)<2:continue
        model=models[mid]
        scoped=existing[0]+existing[sid]
        occurrences=defaultdict(set)
        for name in sorted(distinct):
            for phrase in phrase_candidates(name):occurrences[phrase].add(name)
        candidates=[]
        for phrase,names in occurrences.items():
            if len(names)<2:continue
            if noisy_phrase(phrase):
                blocked['variant_noise']+=1;continue
            change=semantic_difference(phrase,model)
            if not change:
                blocked['not_novel']+=1;continue
            candidates.append((phrase,names,change))
        # Prefer specific differences supported by more independent strings;
        # use the shortest context only after retaining a leading model anchor.
        candidates.sort(key=lambda x:(-len(x[1]),-len(model_key(x[0])),-len(x[0]),x[0]))
        for phrase,names,change in candidates[:30]:
            matcher=pattern(phrase)
            # Cross-kind overlap with an active model alias also blocks a
            # generation proposal. Scoped attributes cannot be duplicated.
            if any(overlaps(r,phrase) and (r['kind']=='model_alias' or
                   (r.get('model_id')==mid and r.get('field')==change['field'])) for r in scoped):
                blocked['existing_rule']+=1;continue
            conflict=False
            for r in by_supplier[sid]:
                c=r['snapshot']
                if not matcher.search(literal(c['name'])):continue
                other=c.get('target_model_id')!=mid
                if (r['label'] in POSITIVE and other) or (not other and r['label'] in ('different_model','uncertain','pending')):
                    conflict=True;break
            if conflict:
                blocked['review_conflict']+=1;continue
            matched=[r for r in support if matcher.search(literal(r['snapshot']['name']))]
            if len({literal(r['snapshot']['name']) for r in matched})<2:continue
            proposals.append(proposal(mid,sid,phrase,matched,model,change))
            break
        # A separate, conservative color track: only same-variant labels,
        # explicit distinct known colors, never ordinary translations.
        colors=defaultdict(list)
        for r in support:
            if r['label']!='same_variant':continue
            c=r['snapshot']
            target=known_color_key(c.get('target_color',''))
            source=source_color(r,model)
            if target and source and source[1]!=target:
                colors[(source[0],target)].append(r)
        for (phrase,target),matched in sorted(colors.items(),key=lambda x:(-len(x[1]),x[0])):
            if len({literal(r['snapshot']['name']) for r in matched})<2:continue
            if any(r['kind']=='attribute' and r.get('model_id')==mid and r.get('field')=='color'
                   and overlaps(r,phrase) for r in scoped):
                blocked['existing_rule']+=1;continue
            conflict=False
            for r in by_supplier[sid]:
                c=r['snapshot']
                if c.get('target_model_id')!=mid or not pattern(phrase).search(literal(c['name'])):continue
                # A different variant may differ in other attributes, but
                # must not be used to approve a color mapping automatically.
                if r['label']!='same_variant' or known_color_key(c.get('target_color',''))!=target:
                    conflict=True;break
            if conflict:
                blocked['review_conflict']+=1;continue
            change=dict(kind='attribute',field='color',canonical_value=target,
                        old_fragment=target,new_fragment=phrase,type='color')
            proposals.append(proposal(mid,sid,phrase,matched,model,change))
            break
    proposals.sort(key=lambda p:(-p['distinct_names'],-p['support_count'],p['type'],p['id']))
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
    enriched=[dict(r,quality=q) for r,q in zip(eligible,quality.inspect_cases(conn,[r['snapshot'] for r in eligible]))]
    proposals,blocked=generate(enriched,models,rules)
    blocked['quality_conflict']=sum(r['label']=='same_variant' and bool(r['quality']['conflicts']) for r in enriched)
    return proposals,blocked


def dismissed(conn):
    if not knowledge.exists(conn,'product_knowledge_proposal_dismissals'):return set()
    return {r['proposal_id'] for r in conn.execute(
        'SELECT proposal_id FROM product_knowledge_proposal_dismissals').fetchall()}


def visible_proposals(conn,rows,truncated):
    proposals,blocked=build(conn,rows,truncated)
    hidden=dismissed(conn)
    blocked['dismissed']=sum(p['id'] in hidden for p in proposals)
    return [p for p in proposals if p['id'] not in hidden],blocked


def dismiss(pid,actor_id,*,connect=None):
    if not isinstance(pid,str) or not re.fullmatch(r'[0-9a-f]{64}',pid):
        raise ValueError('Некорректное предложение.')
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn,True)
        conn.execute("SELECT pg_advisory_xact_lock(742901685)")
        conn.execute("SELECT pg_advisory_xact_lock(742901684)")
        rows,truncated=current_rows(conn)
        proposals,_=visible_proposals(conn,rows,truncated)
        p=next((x for x in proposals if x['id']==pid),None)
        if p is None:raise ValueError('Предложение уже скрыто или изменилось. Обнови аналитику.')
        conn.execute("""CREATE TABLE IF NOT EXISTS product_knowledge_proposal_dismissals (
            proposal_id text PRIMARY KEY, actor_id bigint NOT NULL, snapshot jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""INSERT INTO product_knowledge_proposal_dismissals(proposal_id,actor_id,snapshot)
            VALUES (%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
            (pid,actor_id,json.dumps(p,ensure_ascii=False)))
        return {'id':pid}


def dashboard(*,connect=None):
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn)
        rows,truncated=current_rows(conn)
        proposals,blocked=visible_proposals(conn,rows,truncated)
        summary=summarize(rows)
        summary.update(all_counts=full_counts(conn),limited=truncated,limit=MAX_REVIEWED)
        # Keep the HTTP response bounded. All evidence stays in the database
        # and is revalidated on approval.
        for p in proposals:
            p['examples']=p['examples'][:12]
        checked=[dict(r,quality=q) for r,q in zip(rows,quality.inspect_cases(conn,[r['snapshot'] for r in rows]))]
        return dict(summary=summary,proposals=proposals,blocked=blocked,proof_options=PROOF_OPTIONS,
                    quality=quality.report(checked))


def approve(pid,evidence,actor_id,*,proof_type=None,connect=None):
    if not isinstance(pid,str) or not re.fullmatch(r'[0-9a-f]{64}',pid):
        raise ValueError('Некорректное предложение.')
    if proof_type is not None:
        if proof_type not in PROOF_OPTIONS:raise ValueError('Выбери основание проверки.')
        if not isinstance(evidence,str) or len(evidence.strip())>220:raise ValueError('Комментарий до 220 символов.')
        evidence=PROOF_OPTIONS[proof_type]+(': '+evidence.strip() if evidence.strip() else '')
    if not isinstance(evidence,str) or not 8<=len(evidence.strip())<=350:
        raise ValueError('Укажи основание проверки (8–350 символов).')
    with knowledge.connection(connect) as conn:
        knowledge.prepare(conn,True)
        # Same order as decision writes; serialize with review changes and
        # rule changes. Recompute from current labels, not client-supplied data.
        conn.execute("SELECT pg_advisory_xact_lock(742901685)")
        conn.execute("SELECT pg_advisory_xact_lock(742901684)")
        rows,truncated=current_rows(conn)
        proposals,_=visible_proposals(conn,rows,truncated)
        p=next((x for x in proposals if x['id']==pid),None)
        if p is None:raise ValueError('Предложение изменилось или уже принято. Обнови аналитику.')
        proof=evidence.strip()+f" | предложение {pid}; проверенных пар: {p['support_count']}"
        data=knowledge.validate(p['model_id'],p['supplier_id'],p['kind'],p['phrase'],proof,
                                p['field'],p['canonical_value'])
        row=knowledge.accept_in_transaction(conn,data,actor_id)
        conn.execute("""CREATE TABLE IF NOT EXISTS product_knowledge_proposal_history (
            rule_id bigint PRIMARY KEY REFERENCES product_knowledge_rules(id),
            proposal_id text NOT NULL, snapshot jsonb NOT NULL,
            actor_id bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT now())""")
        conn.execute("""INSERT INTO product_knowledge_proposal_history(rule_id,proposal_id,snapshot,actor_id)
            VALUES (%s,%s,%s::jsonb,%s)""",(row['id'],pid,json.dumps(p,ensure_ascii=False),actor_id))
        return dict(id=row['id'],support_count=p['support_count'])
