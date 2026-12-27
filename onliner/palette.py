"""Palette evidence is informational. Only named, scoped pairs can affect a quote."""
import json
from functools import lru_cache
import re
from pathlib import Path
from .comparison import nrm
from .finish_names import TRANSLATIONS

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


# Literal translations only. A model may have two similar finishes, so an
# alias mapping to multiple entries is never used as positive evidence.
_NAMES = {
    'mint green': ('мятный','мятно зеленый','mint'),
    'navy': ('темно синий','темно-синий','dark blue'),
    'jetblack': ('jet black','глубокий черный'),
    'icyblue': ('icy blue','ice blue','ледяной голубой'),
    'white': ('wht',), 'red': ('красный',), 'yellow': ('желтый',),
    'orange': ('оранжевый',), 'brown': ('коричневый',),
    'beige': ('бежевый',), 'graphite': ('графит','графитовый'),
}
# These shorter terms are safe only for the listed model.
_SHORT = {
    'apple iphone 17 pro': {'deep blue':('blue','синий','глубокий синий'), 'cosmic orange':('orange','космический оранжевый')},
    'apple iphone 17 pro max': {'deep blue':('blue','синий','глубокий синий'), 'cosmic orange':('orange','космический оранжевый')},
    'apple iphone 18 pro': {'glacier':('голубой','ледяной голубой','blue','синий')},
    'apple iphone 18 pro max': {'glacier':('голубой','ледяной голубой','blue','синий')},
    'honor 400': {'tidal blue':('blue','голубой','синий')},
    'honor 400 pro': {'tidal blue':('blue','голубой','синий')},
    'samsung galaxy s25 fe': {'jetblack':('black','черный'), 'icyblue':('голубой',)},
    'samsung galaxy s25 ultra': {
        'titanium gray':('gray','grey','серый титан','серый'),
        'titanium black':('черный титан',),
        'titanium silverblue':('серебристо голубой титан',),
        'titanium whitesilver':('бело серебристый титан',),
    },
    'samsung galaxy s25': {'mint':('мятный',),'icyblue':('голубой',)},
    'samsung galaxy a57': {'icyblue':('голубой',)},
    'samsung galaxy a18': {'light blue':('голубой',)},
    'xiaomi 17 ultra': {'starlit green':('звездно зеленый','green','зеленый')},
    'xiaomi redmi a5': {'midnight black':('полуночный черный','black','черный'),
                       'lake green':('зеленое озеро',)},
    'xiaomi redmi note 14s': {'midnight black':('black','черный','полуночный черный'),
                              'ocean blue':('blue','океанический синий')},
    'xiaomi redmi note 15 pro': {'titanium':('титановый',)},
    'xiaomi redmi note 15 pro plus': {'mocha brown':('brown','коричневый')},
    'xiaomi 15t pro': {'mocha gold':('золотистый мокко',)},
    'poco f8 ultra': {'denim blue':('синий джинс','blue')},
    'honor 600 lite': {'velvet gray':('вельветовый серый','серый','gray','grey'),
                       'velvet black':('вельветовый черный','черный','black'),
                       'desert gold':('пустынное золото',)},
    'honor 600': {'golden white':('белое золото',)},
    'honor magic8 pro': {'sunrise gold':('золотой рассвет',)},
    'google pixel 11': {'frost':('морозный',)},
    'google pixel 10': {'frost':('фрост',),'indigo':('индиго',)},
    'google pixel 10 pro xl': {'porcelain':('фарфор',)},
    'google pixel 10 pro': {'porcelain':('фарфор',)},
    'google pixel 9': {'peony':('пион',)},
    'google pixel 10a': {'fog':('туман',)},
    'google pixel 11 pro': {'canyon':('каньон',),'fog':('туман',)},
    'google pixel 11 pro xl': {'fog':('туман',)},
    'xiaomi redmi pad 2': {'graphite gray':('графитовый серый','графитовый','graphite','gray','grey','серый')},
    'xiaomi redmi pad 2 pro': {'graphite gray':('графитовый серый','серый','gray','grey'),
                               'lavender purple':('лавандовый пурпур','purple')},
    'samsung galaxy tab s10 lite': {'coralred':('коралловый','coral red')},
}
# A catalog term may rule out specific finishes without identifying a SKU.
# Never turn this evidence into a matching alias.
_DISTINCT = {
    'samsung galaxy s25 ultra': {
        'серебряный титан': {'titanium gray','titanium black','titanium jetblack','black','черный'},
        'серый титан': {'black','черный','blue','white','синий титан'},
    },
    'samsung galaxy a16': {'мятный':{'black','черный'}},
    'samsung galaxy s25': {'серый':{'navy','blueblack','mint'}},
    'xiaomi 15 ultra': {'серебристый/черный':{'white'}},
    'honor x9d': {'терракотовый':{'gold','sunrise gold','green','forest green'}},
    'samsung galaxy a57': {'фиолетовый':{'awesome navy','awesome gray','awesome icyblue'}},
    'xiaomi redmi note 14s': {'перламутровый фиолетовый':{'midnight black','ocean blue'}},
    'xiaomi redmi pad 2': {'темно серый':{'mint green','lavender purple','green','зеленый','purple','фиолетовый'}},
}
for _model in ('samsung galaxy s26','samsung galaxy s26 plus','samsung galaxy s26 ultra'):
    _DISTINCT[_model]={'лавандовый':{'black','white','sky blue','pink gold','голубой'}}
for _model in ('poco x8 pro max','poco x8s','poco m7','poco f8 pro','xiaomi 17t','xiaomi pad 7',
               'samsung galaxy tab s10 fe'):
    _SHORT[_model]={'blue':('голубой',)}


def validate_colors(colors):
    if not isinstance(colors,list) or len(colors)>24:
        raise ValueError('Укажите до 24 заводских цветов.')
    result=[]
    for color in colors:
        if not isinstance(color,str) or not re.fullmatch(r'[^\W\d_][^\W_]*(?:[ -][^\W_]+)*',color) or len(color)>48:
            raise ValueError('Введите названия цветов через запятую, без артикулов и спецсимволов.')
        if nrm(color) in {nrm(x) for x in result}:
            raise ValueError('Цвет повторяется.')
        result.append(color)
    return tuple(result)


@lru_cache(maxsize=1024)
def index(base, extra=()):
    names={}
    for name in (*PALETTES.get(base,{}).get('colors',()),*extra):
        shade=nrm(name).replace('grey','gray')
        short=shade.removeprefix('awesome ')
        terms={shade,short,*_NAMES.get(short,()),*_SHORT.get(base,{}).get(short,())}
        terms.update(a for a,b in TERMS.items() if b==short)
        translated=TRANSLATIONS.get(base,{}).get(shade)
        if translated:
            terms.add(translated)
        if shade=='obsidian':
            terms.add('обсидиан')
        for term in terms:
            names.setdefault(nrm(term),set()).add(shade)
    return names


def relation(base, a, b, extra=()):
    names=index(base,extra)
    left,right=names.get(a),names.get(b)
    if left and right:
        if left.isdisjoint(right):
            return 'conflict'
        if len(left)==len(right)==1:
            return 'verified'
        return 'ambiguous'
    distinct=_DISTINCT.get(base,{})
    for target,source in ((a,b),(b,a)):
        if target in distinct:
            options=names.get(source,{source})
            if options <= distinct[target]:
                return 'conflict'
    return 'check'


def suggestion_allowed(base, source, target, extra=()):
    # A rejected factory-color pair is not an educational opportunity.
    # This guard only affects suggestions, never permits a supplier quote.
    from .comparison import root_color
    from .learning import obvious_conflict
    a,b=nrm(source),nrm(target)
    result=relation(base,a,b,extra)
    if result=='conflict':
        return False
    if result=='verified':
        return True
    return not obvious_conflict(a,b) and not obvious_conflict(root_color(a),root_color(b))


def advice(model, alt, color, extra=()):
    base = nrm(model)
    a, b = nrm(alt), nrm(color)
    left=TERMS.get(a,a)
    result=relation(base,a,b,extra)
    if result=='conflict':
        return 'conflict','В палитре модели это разные цвета. Предложение исключено.'
    if result=='ambiguous':
        return 'ambiguous','Обозначение подходит нескольким оттенкам. Проверьте артикул.'
    if base=='samsung galaxy a57' and a in ('lilac','awesome lilac') and b=='фиолетовый':
        return 'likely','Вероятно, это Awesome Lilac (сиреневый). Сверьте цвет карточки перед подтверждением.'
    if base == 'samsung galaxy s25 ultra' and left == 'black':
        return 'ambiguous','Есть Titanium Black и Titanium Jetblack. Нужен точный оттенок.'
    if base == 'honor x9d' and a=='gold' and b=='бежевый':
        return 'ambiguous','У HONOR есть Sunrise Gold. В местном каталоге бежевым указан вариант 8/256 ГБ. Сверьте артикул поставщика.'
    if VERIFIED.get((base,a)) == b:
        return 'verified', ('Orange — сокращение Cosmic Orange в этой палитре.' if a=='orange'
                            else 'Glacier обозначают как ледяной голубой. См. также местный каталог.')
    if result=='verified':
        return 'verified','Оба обозначения соответствуют одному цвету в палитре модели.'
    if left!=TERMS.get(b,b) and a in GRAY and b in GRAY:
        return 'ambiguous','Серый и серебристый могут отличаться. Уточните заводское название.'
    if not index(base,extra):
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
def profile(base,extra=()):
    original=PALETTES.get(base,{})
    colors=list(original.get('colors',()))
    colors.extend(extra)
    return dict(original,colors=colors,added=extra,swatches={
        name: next((tone for term,tone in _TONES.items() if term in name.lower()),None)
        for name in colors
    })

