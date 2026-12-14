"""Bounded alternative technical hypotheses, never accepted automatically."""
import re
import manufacturer_facts as mf
from . import pricing, fact_procurement as fp
from .sim_types import split_sim

YEAR=re.compile(r'(?<!\w)20[0-4]\d(?!\w)')
CHIP=re.compile(r'(?<!\w)[a-z]{1,3}\d{1,2}(?:\s+(?:pro|max|ultra))?(?!\w)',re.I)
CODE=re.compile(r'(?<![\w/-])[a-zа-я]{1,4}[-]?\d{3,5}[a-z0-9]{0,5}(?![\w/-])',re.I)


def drafts(t,offer):
    """Only literal, local transformations. Never infer storage or color."""
    raw=offer['original_name']
    kind=pricing.cmp.category({'cat':t['category']})
    base=pricing._attrs(pricing.cat.strip_color(t['model'],t['color']),kind)['base']
    if kind not in ('smartphone','tablet','headphones','watch') or not base:return
    norm=pricing.cmp.nrm(raw)
    anchors=[base]
    # The normalized parser already identifies these unambiguous product
    # prefixes. Brand omission is only discovery, not proof.
    if base.startswith(('apple iphone ','apple ipad ','apple airpods ','apple watch ')):
        anchors.append(base.split(' ',1)[1])
    anchor=next((x for x in anchors if mf.pattern(x).search(norm)),None)
    def row(field,value,mode,selector,replacement='',source_model=None):
        return dict(kind=kind,model=t['model'],source_model=source_model or anchor,
                    selectors=[selector],field=field,value=value,mode=mode,replacement=replacement)
    expected=fp.explicit(t['model'],t['category'])
    official=fp.explicit(t['lookup'].get('title') or '',t['category'])
    wanted=dict(official,**expected)
    actual=fp.explicit(raw,t['category'])
    if anchor and kind=='smartphone':
        # No guessing SIM from country or from the model family alone.
        if wanted.get('sim') in ('physical','esim') and not split_sim(raw)[0]:
            for code in list(dict.fromkeys(CODE.findall(raw)))[:4]:
                yield row('sim',wanted['sim'],'append',code)
        if wanted.get('radio')=='5g' and 'radio' not in actual:
            # Require the literal full source model (including suffix) in
            # raw spelling; punctuation mismatch leaves this for review.
            matches=list(mf.pattern(anchor).finditer(raw))
            if len(matches)==1:
                yield row('radio','5g','append',matches[0].group())
    # One explicit year in the expected model, one different chip marker
    # immediately after the common model prefix in the supplier name.
    years=list(YEAR.finditer(base))
    if kind in ('tablet','headphones','watch') and len(years)==1:
        year=years[0]
        if not base[year.end():].strip() and not YEAR.search(raw):
            prefix=base[:year.start()].strip()
            prefixes=[prefix]
            if prefix.startswith(('apple ipad ','apple airpods ','apple watch ')):
                prefixes.append(prefix.split(' ',1)[1])
            for pre in prefixes:
                if len(pre.split())<2:continue
                # Preserve all model prefix words/size; tolerate literal
                # inch punctuation between model number and chip.
                pat=re.compile(r'(?<!\w)'+r'\s+'.join(re.escape(x) for x in pre.split())+
                               r'[\s"”″()]+('+CHIP.pattern+r')',re.I)
                m=pat.search(raw)
                if m:
                    yield row('generation',year.group(),'replace',m.group(1),year.group(),pre)
                    break
    # Explicit connector in target, year alternative in supplier title.
    # Do not strip any unknown words or replace an explicit connector.
    if kind=='headphones' and wanted.get('connector')=='usb-c' and not actual.get('connector'):
        stem=re.sub(r'\b(?:с разъемом|с разъёмом|usb type c|usb c|type c)\b',' ',base)
        stem=' '.join(stem.split())
        prefixes=[stem]
        if stem.startswith('apple airpods '):prefixes.append(stem.split(' ',1)[1])
        for pre in prefixes:
            if len(pre.split())<2:continue
            m=re.search(r'(?<!\w)'+r'\s+'.join(re.escape(x) for x in pre.split())+r'\s*(?:\(\s*(20[0-4]\d)\s*\)|(20[0-4]\d))(?!\w)',raw,re.I)
            if m:
                yield row('connector','usb-c','replace',m.group(),pre+' с разъёмом USB Type-C',pre)
                break


def proposals(t,offer,facts):
    """Each candidate must independently fix the rejection, with active facts."""
    for draft in list(drafts(t,offer))[:6]:
        if not draft.get('source_model'):continue
        if any(f['field']==draft['field'] and
               any(mf.pattern(s).search(offer['original_name']) for s in f['selectors'])
               for f in facts.scoped(t)):continue
        try:
            trial=mf.validate(dict(draft,source_url='https://example.invalid/unverified',
                                   evidence='Hypothesis only; manufacturer verification required.'))
            merged=mf.Facts([r for group in facts.by_model.values() for r in group]+[dict(trial,id=-1)])
            if any(f['id']==-1 for f in fp.verify(t,offer,merged)):
                yield draft,[],0
        except ValueError:
            continue
