"""Small display-only snapshot of saved procurement diagnostics."""
from .phone_specs import facts

STAGES={
    'no_model':'У поставщиков не обнаружены предложения этой модели',
    'variant':'Не подтверждены характеристики предложений поставщиков',
    'delivery':'Совпадающий товар найден, но доставка не подходит (до 2 рабочих дней)',
    'tax_or_price':'Закупка не прошла проверку цены, НДС или наличия',
}
STATUSES={'unresolved_id':'Сначала нужно подтвердить карточку Onlíner',
          'no_rate':'Не подтверждён курс USD', 'no_tariff':'Нет тарифа для категории'}

def view(pricing,lookup):
    state=pricing.get('status')
    evidence=facts(lookup)
    if state=='ok':
        return {'facts':evidence} if evidence else None
    if not state:return None
    stage=pricing.get('failure_stage')
    summary=STAGES.get(stage) or STATUSES.get(state) or ('Закупочная цена не подтверждена' if state=='no_offer' else 'Нужна проверка закупки')
    counts=pricing.get('supplier_counts') or {}
    reasons=pricing.get('fast_rejection_reasons') or pricing.get('rejection_reasons') or {}
    reasons=[{'reason':str(k)[:120],'count':v} for k,v in sorted(reasons.items(),key=lambda x:(-x[1] if isinstance(x[1],int) else 0,str(x[0])))[:4] if isinstance(v,int) and v>0]
    examples=[];seen=set()
    for row in [*(pricing.get('confirmed_examples') or [])[:3],*(pricing.get('fast_rejection_examples') or []),*(pricing.get('rejection_examples') or [])]:
        if not isinstance(row,dict):continue
        reason=row.get('reason')
        if not reason:
            d=row.get('days')
            reason='Доставка не указана или больше 2 рабочих дней' if d is None or (isinstance(d,(int,float)) and not 0<=d<=2) else 'Характеристики совпадают; закупка не подтверждена'
        key=(row.get('supplier'),row.get('name'),reason)
        if key in seen:continue
        seen.add(key)
        examples.append(dict(supplier=str(row.get('supplier') or '')[:100],name=str(row.get('name') or '')[:250],
            price=str(row.get('price') or '')[:32],currency=str(row.get('currency') or '')[:8],
            days=row.get('days'),reason=str(reason)[:180]))
        if len(examples)>=4:break
    return dict(summary=summary,stage=stage,counts={k:counts[k] for k in ('model','confirmed','fast','eligible') if type(counts.get(k)) is int},
                reasons=reasons,examples=examples,facts=evidence)
