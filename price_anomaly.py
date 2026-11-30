"""Conservative price warnings; never modify supplier prices."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from statistics import median
from datetime import timedelta
from price_history import product_identity

def positive(value):
    try:
        n = Decimal(str(value))
        return n if n.is_finite() and n > 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None

def discount(value, peers):
    value = positive(value)
    peers = [n for p in peers if (n := positive(p)) is not None]
    if value is None or len(peers) < 2:
        return None
    reference = median(peers)
    if value <= reference / 2:
        return float((1-value/reference)*100)
    return None

def mark_search(offers, rate):
    """One lowest retail price per distinct supplier, across the full result set."""
    groups = defaultdict(list)
    rate = positive(rate)
    for offer in offers:
        offer.pop('suspect_discount', None)
        ident = product_identity(offer)
        price = positive(offer.get('price'))
        currency = str(offer.get('currency') or '').upper()
        sid = offer.get('supplier_id')
        if not ident or price is None or sid is None or offer.get('is_fresh') is False:
            continue
        if currency == 'BYN' and rate:
            price /= rate
            currency = 'USD'
        if currency not in ('BYN','USD'):
            continue
        groups[(ident['key'],currency)].append((offer,sid,price))
    for group in groups.values():
        minima = {}
        for _,sid,p in group:
            minima[sid] = min(minima.get(sid,p),p)
        for offer,sid,p in group:
            d = discount(p,[v for s,v in minima.items() if s!=sid])
            if d is not None:
                offer['suspect_discount'] = d

def mark_history(events):
    """Compare only contemporaneous known prices, never future prices.

    Sparse history events carry forward until absence or 120 hours.
    A prior observation is not extended beyond its recorded evidence window.
    """
    days = defaultdict(list)
    for e in events:
        e.pop('suspect_discount',None)
        days[e['local_day']].append(e)
    states = {}
    for day,rows in sorted(days.items()):
        for e in rows:
            states[e['supplier_id']] = e
        for e in rows:
            if e['status'] != 'present':
                continue
            # Use original currency when no historical conversion is available.
            currency = 'USD' if positive(e.get('price_usd')) is not None else e.get('currency')
            if currency not in ('USD','BYN'):
                continue
            field = 'price_usd' if currency=='USD' else 'price_byn'
            value = positive(e.get(field))
            peers=[]
            for sid,p in states.items():
                if sid==e['supplier_id'] or p['status']!='present':
                    continue
                # Only prices actually observed on this date; sparse data does
                # not establish that an older quote was still fresh then.
                if p['local_day'] != day:
                    continue
                v=positive(p.get(field))
                if v is not None:
                    peers.append(v)
            d=discount(value,peers)
            if d is not None:
                e['suspect_discount']=d
    return events
