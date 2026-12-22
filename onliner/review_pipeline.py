"""Reconcile legacy report groups with official IDs; retain unresolved rows."""
from collections import Counter, defaultdict

GROUPS=('Можно добавить','Проверить','Уже на Onliner')
LOOKUP='Результат поиска в каталоге'

def reconcile(sheets, active_ids, *, autopilot=False):
    from .product_identity import excluded_iphone
    groups={title:rows for title,rows in sheets if title in GROUPS}
    coverage=defaultdict(Counter)
    pending={title:[] for title in GROUPS}
    for title, rows in groups.items():
        col=rows[0].index(LOOKUP)
        for row in rows[1:]:
            lookup=row[col]
            status=lookup.get('status','unknown')
            c=coverage[row[0]]
            c['total']+=1
            c[status]+=1
            if status=='exact':
                iphone=(str(lookup.get('manufacturer_name','')).casefold()=='apple'
                        and str(lookup.get('section_id'))=='181'
                        and 'iphone' in str(row[1]).casefold()
                        and not excluded_iphone(row[1]))
                if str(lookup['product_id']) in active_ids:
                    dest='Уже на Onliner'
                    row[4]='Точный productId уже присутствует в прайс-листе'
                    # The normal report deliberately excludes listed goods.
                    # Opt-in iPhone repricing uses the very same supplier scan.
                    if autopilot and iphone:
                        dest='Проверить' if title=='Проверить' else 'Можно добавить'
                        row[col]=dict(lookup,autopilot_intent='update')
                        row[4]='Проверка обновления цены: '+row[4]
                else:
                    dest='Можно добавить' if title=='Можно добавить' else 'Проверить'
                    row[4]='Точный productId отсутствует в прайс-листе; '+str(row[4])
                    if autopilot and iphone:
                        row[col]=dict(lookup,autopilot_intent='new')
            else:
                dest='Проверить'
                row[4]='productId не подтверждён; '+str(row[4])
            c['already_listed' if dest=='Уже на Onliner' else 'review_queue']+=1
            pending[dest].append(row)
    for title, rows in groups.items():
        rows[1:]=pending[title]
    return {category:dict(counts) for category,counts in coverage.items()}

def finalize(sheets):
    groups={title:rows for title,rows in sheets if title in GROUPS}
    add=groups['Можно добавить']
    review=groups['Проверить']
    col=add[0].index('Рекомендация цены')
    keep=[]
    for row in add[1:]:
        if row[col].get('status')=='ok':
            keep.append(row)
        else:
            row[4]='Закупочная цена не подтверждена; '+str(row[4])
            review.append(row)
    add[1:]=keep
