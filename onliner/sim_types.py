"""SIM vocabulary for supplier availability and official catalog matching."""
import re
from .comparison import nrm

PATTERNS=(
    ('mixed',r'(?:nano\s*sim|physical\s*sim|sim)\s*(?:plus\s*|and\s*|и\s*|/\s*|\+\s*)?esim|esim\s*(?:plus\s*|and\s*|и\s*|/\s*|\+\s*)?(?:nano\s*sim|physical\s*sim|sim)'),
    ('dual_physical',r'(?:dual|2|две)\s*(?:nano\s*sim|physical\s*sim)'),
    ('esim',r'(?:(?:dual|2|две)\s*)?esim'),
    ('dual',r'(?:dual|2|две)\s*sim'),
    ('physical',r'nano\s*sim|physical\s*sim|sim\s*card'),
)

def split_sim(name):
    s=nrm(name)
    for kind,pattern in PATTERNS:
        pat=r'(?<!\w)(?:'+pattern+r')(?!\w)'
        if re.search(pat,s):
            return kind,' '.join(re.sub(pat,' ',s).split())
    return None,s

def compatible(a,b):
    if a is None or b is None or a==b:return True
    # Dual SIM without further detail is not evidence of dual physical SIM.
    return False
