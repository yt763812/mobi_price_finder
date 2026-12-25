"""Literal bilingual finish names seen in the supplier review. Scope by full base."""
from .comparison import nrm

# Do not infer e.g. Gray = Silver or Obsidian = Black.
TRANSLATIONS = {
    'google pixel 9': {'porcelain':'фарфор', 'wintergreen':'винтергрин'},
    'google pixel 9 pro xl': {'porcelain':'фарфор', 'rose quartz':'розовый кварц',
                              'hazel':'лесной орех'},
    'google pixel 10': {'lemongrass':'лемонграсс'},
    'google pixel 10a': {'lavender':'лаванда', 'berry':'ягода'},
    'google pixel 10 pro': {'moonstone':'лунный камень'},
    'google pixel 10 pro xl': {'moonstone':'лунный камень'},
    'google pixel 11': {'hibiscus':'гибискус', 'pistachio':'фисташковый'},
    'google pixel 11 pro': {'olive':'оливковый'},
    'google pixel 11 pro xl': {'olive':'оливковый', 'canyon':'каньон'},
    'google pixel 11 pro fold': {'olive':'оливковый'},
    'google fitbit air': {'berry':'ягодный', 'lavender':'лаванда'},
    'samsung galaxy z fold8': {'pistachio':'фисташка'},
    'apple airpods max 2': {'midnight':'полуночный', 'starlight':'звездный свет'},
    'xiaomi redmi note 14s': {'midnight black':'полуночный черный'},
    'xiaomi redmi note 15 pro plus': {'brown':'коричневый'},
}


def synonyms(base, color):
    key = nrm(color)
    for first, second in TRANSLATIONS.get(base, {}).items():
        if key in (first, second):
            return {first, second}
    return set()
