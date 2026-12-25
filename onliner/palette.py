"""Palette evidence is informational. Only named, scoped pairs can affect a quote."""
import json
from pathlib import Path
from .comparison import nrm

PALETTES = json.loads(Path(__file__).with_name('palettes.json').read_text(encoding='utf-8'))
# Catalog labels checked against the exact product family, never generic color rules.
VERIFIED = {
    ('apple iphone 17 pro', 'orange'): 'космический оранжевый',
    ('apple iphone 17 pro max', 'orange'): 'космический оранжевый',
    ('apple iphone 18 pro max', 'glacier'): 'голубой',
}
GRAY = {'gray','grey','серый','silver','серебристый'}
TERMS = {'серый':'gray','серебристый':'silver','grey':'gray','черный':'black',
         'белый':'white','голубой':'light blue','синий':'blue','розовый':'pink',
         'зеленый':'green','сиреневый':'lilac','лавандовый':'lavender',
         'фиолетовый':'purple','бежевый':'beige','золотистый':'gold'}


def advice(model, alt, color):
    base = nrm(model)
    card = PALETTES.get(base, {})
    finishes = {nrm(x).replace('grey','gray') for x in card.get('colors',())}
    a, b = nrm(alt), nrm(color)
    left, right = TERMS.get(a,a), TERMS.get(b,b)
    if left != right and left in finishes and right in finishes:
        return 'conflict','Производитель перечисляет эти цвета отдельно.'
    if base == 'samsung galaxy s25 ultra' and left == 'black':
        return 'ambiguous','Есть Titanium Black и Titanium Jetblack. Нужен точный оттенок.'
    if base == 'honor x9d' and a=='gold' and b=='бежевый':
        return 'ambiguous','У HONOR есть Sunrise Gold. В местном каталоге бежевым указан вариант 8/256 ГБ. Сверьте артикул поставщика.'
    if VERIFIED.get((base,a)) == b:
        return 'verified', ('Orange — сокращение Cosmic Orange в этой палитре.' if a=='orange'
                            else 'Glacier обозначают как ледяной голубой. См. также местный каталог.')
    if left!=right and a in GRAY and b in GRAY:
        return 'ambiguous','Серый и серебристый могут отличаться. Уточните заводское название.'
    if not finishes:
        return 'check','Нет проверенной палитры этой модели. Сверьте артикул и обозначение цвета.'
    return 'check','Список может отличаться для разных рынков. Проверьте оттенок по артикулу.'


# Illustrative UI samples only. Never used to infer a match.
_TONES = {
    'glacier':'#bbd5e5','cosmic orange':'#ed702d','moonstone':'#888da2',
    'navy':'#243555','midnight':'#232939','deep blue':'#283854',
    'graphite':'#53565b','obsidian':'#333438','cream':'#f3e7d0',
    'mint':'#addfcc','burgundy':'#762f43','lavender':'#c6b8eb',
    'lilac':'#cfaedc','violet':'#8870b4','purple':'#9572b2',
    'black':'#28282b','white':'#f4f4f0','silver':'#d6d8dd',
    'gray':'#888a8f','grey':'#888a8f','gold':'#dec38e','pink':'#efb1c2',
    'light blue':'#bddcf2','icyblue':'#c4ddf3','blue':'#638ab7',
    'green':'#649477','orange':'#ea843c','brown':'#835f4b','red':'#b73f47',
    'yellow':'#f4d45c','teal':'#399694','jade':'#85a895','indigo':'#525789',
}
for _profile in PALETTES.values():
    _profile['swatches'] = {
        name: next((hex_value for term, hex_value in _TONES.items() if term in name.lower()), None)
        for name in _profile['colors']
    }
