"""Supplier-reported stock. Missing and zero are different states."""
from decimal import Decimal
import re


# Restrict auto-detection to explicit inventory headers. Generic quantity
# can mean minimum order or packaging units.
STOCK_HEADERS = ('остаток', 'остаток, шт', 'остаток, шт.', 'остаток (шт)', 'остаток на складе',
                 'складской остаток', 'остаток шт', 'остаток шт.', 'остаток (шт.)', 'остаток товара',
                 'доступный остаток', 'количество в наличии', 'количество на складе', 'наличие, шт', 'наличие, шт.',
                 'stock', 'stock qty', 'stock quantity', 'available quantity', 'quantity in stock')


def parse_stock_quantity(value):
    """Return an exact numeric quantity, or None for unknown/ambiguous values.

    Do not guess from 'in stock', 'on request', '>10', booleans or unit labels.
    Negative numeric balances are known nonpositive, not purchasable.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        raw = value.strip().replace(',', '.')
        if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', raw):
            return None
    else:
        raw = str(value)
    try:
        result = Decimal(raw)
        if not result.is_finite() or abs(result) > Decimal('1000000000'):
            return None
        # Avoid unbounded decimal scale in supplier-controlled cells. Never round
        # a nonzero amount to zero or manufacture a positive quantity.
        bounded = result.quantize(Decimal('0.000001'))
        return bounded if bounded == result else None
    except (ArithmeticError, ValueError, TypeError):
        return None


def stock_quantity_text(value):
    number = parse_stock_quantity(value)
    if number is None:
        return None
    result = format(number, 'f')
    return result.rstrip('0').rstrip('.') if '.' in result else result


def stock_label(value):
    number = parse_stock_quantity(value)
    if number is None:
        return 'Количество не указано'
    if number <= 0:
        return 'Нет в наличии'
    return f'Остаток: {stock_quantity_text(number)} шт.' + (' — мало' if number <= 2 else '')
