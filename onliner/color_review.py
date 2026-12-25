"""Owner-reviewed color rules, scoped exactly as the procurement verifier."""
from collections import defaultdict
import hashlib
import json

from catalog_knowledge import connection, exists, prepare
from . import learning, pricing, palette


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def group_rows(rows, snapshot, decisions, palettes=None):
    learned=learning.AcceptedRules()
    learned.palettes=palettes or {}
    groups = {}
    seen = set()
    for row in rows:
        model, color = row['model'], row['color']
        lookup, category = row['catalog_lookup'], row['category']
        pid = str(lookup.get('product_id'))
        for e in snapshot.get(row['id'], row['pricing'].get('color_suggestions') or []):
            sid, alt = e.get('supplier_id'), e.get('color')
            name = e.get('name') or ''
            if not sid or not alt or not name or str(e.get('pid',pid)) != pid:
                continue
            keys = learning.rule_keys(lookup, category, model, color, sid)
            if not keys:
                continue
            scope = keys[-1]
            k = (*scope, alt)
            if (k,pid,name,sid) in seen:
                continue
            seen.add((k,pid,name,sid))
            family = scope[0] == 'family'
            g = groups.setdefault(k, dict(model=scope[3].split('|')[0] if family else model,
                category=category, color=color, alt=alt, supplier=e.get('supplier') if family else None,
                scope='family' if family else 'card', items=[], allowed=True, resolved=True,
                state=decisions.get(k,{}).get('state','pending')))
            offer = dict(original_name=name, supplier_id=sid)
            args = model, color, category, lookup
            reason = pricing.offer_mismatch(offer,*args,learned=learned)
            g['base'] = pricing._attrs(pricing.cat.strip_color(model,color),
                pricing.cmp.category({'cat':category}))['base']
            g.setdefault('other_rules',False)
            g['other_rules'] |= any((*key,alt) in decisions for key in keys if key != scope)
            changed = learning.substitute_color(name, alt, color)
            direct = reason is None
            g['resolved'] &= direct
            if (direct or reason not in ('цвет','цвет не подтверждён','цвет или характеристики')
                    or learning.supplier_color(name) != alt or learning.obvious_conflict(color, alt)
                    or changed == name or pricing.offer_mismatch(dict(offer,original_name=changed),*args,learned=learned)
                    or any((*key,alt) in decisions for key in keys if key != scope)):
                g['allowed'] = False
            g['items'].append(dict(pid=pid,model=model,name=name,supplier=e.get('supplier'),
                                 price=str(e.get('price','')),currency=e.get('currency'),days=e.get('days')))
    for k,g in groups.items():
        g['key'] = digest([k,g['items'],decisions.get(k)])
        g['cards'] = len({v['pid'] for v in g['items']})
    return groups


def read(conn, write=False):
    job = conn.execute('SELECT id,state FROM onliner_jobs ORDER BY id DESC LIMIT 1').fetchone()
    if not job or job['state'] != 'completed':
        return None, {}
    jid = job['id']
    snap = defaultdict(list)
    if exists(conn,'onliner_color_review_snapshot'):
        record = conn.execute('SELECT examples FROM onliner_color_review_snapshot WHERE job_id=%s',(jid,)).fetchone()
        for e in record['examples'] if record else []:
            snap[e['candidate_id']].append(e)
    rows = conn.execute("""SELECT id,model,color,category,catalog_lookup,
        jsonb_build_object('color_suggestions',pricing->'color_suggestions') AS pricing
        FROM onliner_candidates WHERE last_job_id=%s AND pricing->>'status'='no_offer'
        AND status IN ('pending','needs_review') AND catalog_lookup->>'status'='exact'
        ORDER BY id"""+(' FOR SHARE' if write else ''),(jid,)).fetchall()
    decisions = {}
    for family, table in [(False,'onliner_color_learning'),(True,'onliner_supplier_color_learning')]:
        for r in conn.execute('SELECT * FROM '+table).fetchall():
            key = (('family',r['supplier_id'],r['category'],r['family']) if family else
                   (r['product_id'],r['category'],r['model']))
            decisions[(*key,r['shop_color'],r['supplier_color'])] = dict(
                state='accepted' if r['accepted'] else 'rejected', at=str(r['decided_at']))
    palettes={(r['category'],r['family']):tuple(r['colors']) for r in
              conn.execute('SELECT category,family,colors FROM onliner_model_palettes').fetchall()}
    groups = group_rows(rows,snap,decisions,palettes)
    for k,d in decisions.items():
        if k in groups:
            continue
        family = k[0]=='family'
        groups[k] = dict(state=d['state'],key=digest([k,d]),cards=0,items=[],allowed=False,
                         resolved=False,category=k[2] if family else k[1],
                         scope='family' if family else 'card',color=k[-2],alt=k[-1],
                         supplier=('#'+str(k[1])) if family else None,
                         model=k[3].split('|')[0] if family else k[2]+' #'+k[0])
    for (category,family),colors in palettes.items():
        key=('family',0,category,family,'','')
        groups[key]=dict(state='palette',key=digest(key),cards=0,items=[],allowed=False,
                         resolved=False,category=category,scope='model',color='',alt='',
                         supplier=None,model=family.split('|')[0])
    decorate(groups,decisions,palettes)
    return jid,groups


def decorate(groups, decisions, palettes=None):
    by_rule=defaultdict(list)
    for k,g in groups.items():
        family=k[0]=='family'
        base = k[3].split('|')[0] if family else g.get('base',g['model'])
        extra=(palettes or {}).get(k[2:4],()) if family else ()
        g['palette']=palette.profile(base,extra)
        if family:
            g['market']=' · '.join(x for x in k[3].split('|')[1:] if x)
            g['key']=digest([g['key'],extra])
        g['level'],g['note']=palette.advice(base,g['alt'],g['color'],extra)
        if g['state']=='palette':
            g.update(level='saved',note='Дополнения владельца действуют для всех поставщиков этой модели.')
            continue
        if g['level']=='conflict':
            g.update(allowed=False,resolved=False)
        if not family:
            continue
        if k[1]==0:
            g['scope']='model'
            g['supplier']=None
            continue
        broad=(*learning.all_suppliers(k[:-1]),k[-1])
        if any(other[0]=='family' and other[1] in (0,k[1]) and other[2:4]==k[2:4]
               and other[-1]==k[-1] and other[-2]!=k[-2] and d['state']=='accepted'
               for other,d in decisions.items()):
            g.update(allowed=False,level='conflict',note='Для этого обозначения уже выбран другой цвет.')
        if broad in decisions and g['state']=='pending':
            g['covered']=True
            g['allowed']=False
        by_rule[broad].append((k,g))
    for broad, related in by_rule.items():
        # No propagation over refusals, different destinations or stale examples.
        clash=any(k[0]=='family' and k[2:4]==broad[2:4] and k[-1]==broad[-1]
                  and ((k[-2]!=broad[-2] and d['state']=='accepted') or
                       (k[-2]==broad[-2] and d['state']=='rejected'))
                  for k,d in decisions.items())
        ok=(broad not in decisions and not clash and all(
            g['allowed'] and not g.get('other_rules') and g['level'] not in ('ambiguous','conflict')
            for k,g in related if g['items']))
        preview=sorted((g['key'],g['supplier'] or '',g['cards']) for k,g in related if g['items'])
        for k,g in related:
            g['wide']=bool(ok and g['items'])
            g['affected']=[x[1] for x in preview]
            g['key']=digest([g['key'],preview,ok])


def dashboard(owner,connect=None):
    with connection(connect) as conn:
        prepare(conn)
        jid, groups = read(conn)
    items = sorted(groups.values(), key=lambda g:(not g['allowed'],-g['cards'],g['model']))
    if not owner:
        for group in items:
            for item in group['items']:
                item.pop('price',None)
    return dict(job_id=jid,items=items,owner=owner)


def decide(data,actor,connect=None):
    action = data.get('action')
    if action not in ('accept','reject','undo','model','palette'):
        raise ValueError('Неизвестное действие.')
    with connection(connect) as conn:
        prepare(conn,write=True)
        conn.execute("LOCK TABLE onliner_jobs IN SHARE MODE")
        conn.execute("LOCK TABLE onliner_color_learning, onliner_supplier_color_learning, onliner_model_palettes IN SHARE ROW EXCLUSIVE MODE")
        jid, groups = read(conn, True)
        match = next(((k,g) for k,g in groups.items() if g['key']==data.get('key')),None)
        if not jid or jid != data.get('job_id') or not match:
            raise ValueError('Данные изменились. Обновите список.')
        k,g = match
        if action=='palette':
            if k[0]!='family':
                raise ValueError('Не удалось определить точную модель.')
            colors=palette.validate_colors(data.get('colors'))
            base=k[3].split('|')[0]
            standard=palette.PALETTES.get(base,{}).get('colors',())
            if {palette.nrm(x) for x in colors} & {palette.nrm(x) for x in standard}:
                raise ValueError('Введите только дополнительные цвета.')
            if colors:
                conn.execute("""INSERT INTO onliner_model_palettes(category,family,colors,actor_id)
                    VALUES (%s,%s,%s,%s) ON CONFLICT(category,family) DO UPDATE SET
                    colors=excluded.colors,actor_id=excluded.actor_id,updated_at=now()""",
                    (*k[2:4],list(colors),actor))
            else:
                conn.execute('DELETE FROM onliner_model_palettes WHERE category=%s AND family=%s',k[2:4])
            return {'ok':True}
        if g['state']=='palette':
            raise ValueError('Выберите правило цвета.')
        if action=='model':
            if not g.get('wide') or k[0]!='family' or not k[1]:
                raise ValueError('Общее правило недоступно. Проверьте конфликты и обновите список.')
            k=(*learning.all_suppliers(k[:-1]),k[-1])
            action='accept'
        elif g.get('covered') or (action=='undo') != (g['state']!='pending'):
            raise ValueError('Обновите список решений.')
        if action=='accept' and not g['allowed']:
            raise ValueError('Требуется дополнительная проверка.')
        family = k[0]=='family'
        table = 'onliner_supplier_color_learning' if family else 'onliner_color_learning'
        fields = ('supplier_id,category,family' if family else 'product_id,category,model')+',shop_color,supplier_color'
        values = k[1:] if family else k
        if action=='undo':
            conn.execute(f'DELETE FROM {table} WHERE ({fields})=(%s,%s,%s,%s,%s)',values)
        else:
            if action=='accept' and conn.execute(f"""SELECT 1 FROM {table} WHERE
                ({fields.split(',shop_color')[0]},supplier_color)=(%s,%s,%s,%s)
                AND accepted LIMIT 1""", (*values[:3],values[-1])).fetchone():
                raise ValueError('Для этого обозначения уже выбран другой цвет.')
            conn.execute(f'INSERT INTO {table} ({fields},accepted,actor_id) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                         (*values, action=='accept',actor))
        conn.execute("""CREATE TABLE IF NOT EXISTS onliner_color_review_history (
            job_id bigint, actor_id bigint, action text, rule jsonb, created_at timestamptz DEFAULT now())""")
        conn.execute('INSERT INTO onliner_color_review_history(job_id,actor_id,action,rule) VALUES (%s,%s,%s,%s::jsonb)',
                     (jid,actor,action,json.dumps(k)))
    return {'ok':True}
