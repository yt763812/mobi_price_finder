"""Safe, preview-only XLSX inspection. No database writes."""
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from collections import Counter
from openpyxl import load_workbook

class _XlsSheet:
    def __init__(self, sheet):
        self._sheet = sheet
        self.title = sheet.name
        self.max_row = sheet.nrows
        self.max_column = sheet.ncols

    def iter_rows(self, min_row=1, max_row=None, values_only=True):
        stop = min(self.max_row, max_row if max_row is not None else self.max_row)
        for i in range(max(0, min_row - 1), stop):
            yield tuple(self._sheet.row_values(i))

class _XlsBook:
    def __init__(self, data):
        try:
            import xlrd
        except ImportError as exc:
            raise RuntimeError("Для чтения XLS установи зависимость xlrd") from exc
        self._book = xlrd.open_workbook(file_contents=data, on_demand=True)
        self.worksheets = [_XlsSheet(self._book.sheet_by_index(i)) for i in range(self._book.nsheets)]

    def __getitem__(self, name):
        return next(s for s in self.worksheets if s.title == name)

    def close(self):
        self._book.release_resources()

def _open_price_book(data):
    if data[:8] == bytes.fromhex("D0CF11E0A1B11AE1"):
        return _XlsBook(data)
    return load_workbook(io.BytesIO(data), read_only=True, data_only=True)
from product_parser import parse_product, section_brand, contextual_name
from stock_quantity import STOCK_HEADERS, parse_stock_quantity, stock_quantity_text

NAME_HEADERS = ('модель', 'номенклатура', 'наименование', 'название', 'название товара', 'раздел / наименование', 'товар', 'product', 'model', 'item', 'description', 'описание', 'продукт')
PRICE_HEADERS = ('цена', 'закупочная цена', 'опт', 'оптовая цена', 'price', 'wholesale', 'dealer price', 'цена $ usd', 'цена usd', 'цена $', 'цена rub', 'цена руб', 'цена без ндс', 'цена с ндс', 'цена розничная', 'цена прайса с ндс', 'алтерн-цена без ндс', 'алтерн-цена с ндс', 'предоплата byn c ндс', 'предоплата byn с ндс', 'предоплата с ндс', 'кредит byn с ндс')
WHOLESALE_HEADERS = ('опт', 'оптовая цена', 'цена опт', 'цена оптовая', 'оптовая', 'wholesale', 'wholesale price', 'dealer price', 'опт. цена', 'цена для опта')
RETAIL_HEADERS = ('розничная цена', 'цена розничная', 'розница', 'retail', 'retail price', 'цена', 'price')
BRAND_HEADERS = ('бренд', 'брэнд', 'brand', 'производитель')
COLOR_HEADERS = ('цвет', 'color', 'colour')
REGION_HEADERS = ('происхождение', 'регион', 'страна', 'region')
CATEGORY_HEADERS = ('категория', 'category')
BAD_PRICE = ('итого', 'total', 'сумма', 'розница', 'retail', 'ррц')
MAX_FILE_BYTES = 12 * 1024 * 1024
MAX_ROWS = 150000


def _clean(value):
    return str(value).strip() if value is not None else ''


def _header(value):
    return re.sub(r'\s+', ' ', _clean(value).casefold())


def vat_columns(labels):
    """Recognize explicit single-unit VAT price labels, not wholesale or RRP."""
    result = {'without_vat': [], 'with_vat': []}
    for i, raw in enumerate(labels):
        h = _header(raw).replace(' c ндс', ' с ндс')
        if any(x in h for x in ('опт', 'wholesale', 'dealer', 'ррц', 'rrp', 'справоч', 'кредит', 'предоплат', 'алтерн')):
            continue
        if not any(x in h for x in ('цен', 'розниц', 'стоимост', 'price', 'retail')) and h not in ('без ндс', 'с ндс'):
            continue
        if re.search(r'без\s+ндс|excl\.?\s*vat|without\s+vat', h):
            result['without_vat'].append(i)
        elif re.search(r'с\s+ндс|в\s*т\.?\s*ч\.?\s*ндс|incl\.?\s*vat|with\s+vat', h):
            result['with_vat'].append(i)
    return result


def _vat_mapping(ws):
    """Recognize flat and grouped retail headers before legacy price selection."""
    top = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 25, 25), values_only=True))
    for i, row in enumerate(top):
        # Supplier assortment exports may label the actual purchase price as
        # 'ОПТ ЦЕНА С НДС', alongside a separate recommended retail price.
        # Recognize this explicit pair; do not reinterpret generic dual-price lists.
        assortment = _indices(row, ('ассортимент',))
        purchase = _indices(row, ('опт цена с ндс',))
        if assortment and purchase:
            stock = _indices(row, ('остаток',))
            if len(assortment) != 1 or len(purchase) != 1 or len(stock) != 1:
                return {'status': 'unknown'}
            def first(aliases):
                found = _indices(row, aliases)
                return found[0] if len(found) == 1 else None
            return {'status': 'ok', 'header_row': i + 1,
                    'price_header': _clean(row[purchase[0]]),
                    'mapping': {'name': assortment[0], 'price': purchase[0],
                                'tax_status': 'with_vat', 'stock': stock[0], 'brand': first(BRAND_HEADERS),
                                'category': first(CATEGORY_HEADERS), 'color': first(COLOR_HEADERS),
                                'region': first(REGION_HEADERS)}}
        names = _indices(row, NAME_HEADERS)
        if not names:
            continue
        labels = list(row)
        cols = vat_columns(labels)
        end = i + 1
        if not any(cols.values()) and i + 1 < len(top):
            parent = ''
            labels = []
            for j, sub in enumerate(top[i + 1]):
                if j < len(row) and _clean(row[j]):
                    parent = _header(row[j])
                labels.append(parent + ' ' + _header(sub))
            cols = vat_columns(labels)
            end = i + 2
        if not any(cols.values()):
            continue
        net, gross = cols['without_vat'], cols['with_vat']
        if len(net) > 1 or len(gross) > 1:
            return {'status': 'unknown'}
        def first(aliases):
            found = _indices(row, aliases)
            return found[0] if found else None
        primary = net[0] if net else gross[0]
        return {'status': 'ok', 'header_row': end, 'price_header': str(labels[primary]),
                'mapping': {'name': names[0], 'price': primary,
                            'price_with_vat': gross[0] if net and gross else None,
                            'price_without_vat': net[0] if net else None,
                            'tax_status': 'without_vat' if net else 'with_vat',
                            'brand': first(BRAND_HEADERS), 'category': first(CATEGORY_HEADERS),
                            'color': first(COLOR_HEADERS), 'region': first(REGION_HEADERS)}}
    return None


def _preferred_price(row, tax_status="with_vat"):
    """Prefer explicit purchase prices; VAT inclusive where the file offers it."""
    indices = _indices(row, PRICE_HEADERS)
    def rank(i):
        value = _header(row[i])
        # Supplier promotional wholesale prices outrank list prices and RRP.
        # Never silently substitute an opposite VAT column for a labelled one.
        if tax_status == 'with_vat':
            priorities = {'алтерн-цена с ндс': 0, 'цена с ндс': 1,
                          'цена прайса с ндс': 2, 'алтерн-цена без ндс': 8,
                          'цена без ндс': 8}
        else:
            priorities = {'алтерн-цена без ндс': 0, 'цена без ндс': 1,
                          'алтерн-цена с ндс': 8, 'цена с ндс': 8,
                          'цена прайса с ндс': 8}
        if value in priorities: return (priorities[value], i)
        if any(x in value for x in ('ррц', 'розничная')): return (10, i)
        if 'предоплата' in value: return (2, i)
        if 'кредит' in value: return (6, i)
        if 'usd' in value or '$' in value: return (3, i)
        return (4, i)
    return sorted(indices, key=rank)


def _price_header_is_identifier(ws, mapping, header_row):
    """Never interpret EAN/SKU/tariff-code columns as money, even if saved in a profile."""
    idx = mapping.get('price')
    if idx is None: return True
    if header_row:
        header = next(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True), ())
        label = _header(header[idx] if idx < len(header) else None)
        if any(x in label for x in ('ean', 'штрихкод', 'артикул', 'код тнвэд', 'номенклатура.код', 'barcode', 'sku')):
            return True
    return False


def _indices(row, aliases):
    return [i for i, v in enumerate(row) if _header(v) in aliases]


def _price(value):
    """Read numeric Excel prices without mistaking float precision for invalid prices."""
    if isinstance(value, bool) or value is None:
        return None
    raw = _clean(value).replace('\u00a0', '').replace(' ', '').replace(',', '.')
    if not re.fullmatch(r'\d+(?:\.\d+)?', raw):
        return None
    try:
        result = Decimal(raw)
        if not result.is_finite() or result <= 0 or result >= Decimal('1000000000'):
            return None
        return result.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None


def _assortment_stock_column(ws):
    """Apply the stock rule even to saved mappings made before stock filtering."""
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row or 25, 25), values_only=True):
        if _indices(row, ('ассортимент',)) and _indices(row, ('опт цена с ндс',)):
            stock = _indices(row, ('остаток',))
            if len(stock) != 1:
                raise ValueError('В прайсе с ассортиментом нужна одна колонка «Остаток».')
            return stock[0]
    return None


def _stock_policy(ws, mapping, header_row):
    """Resolve stock for old profiles, auto mapping and explicit manual mapping."""
    strict_column = _assortment_stock_column(ws)
    if strict_column is not None:
        column, strict = strict_column, True
    else:
        column, strict = mapping.get('stock'), False
        if column is None and header_row:
            header = next(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True), ())
            columns = _indices(header, STOCK_HEADERS)
            if len(columns) > 1:
                raise ValueError('Несколько колонок остатка — выбери одну вручную.')
            if columns:
                column = columns[0]
    if column is not None and (type(column) is not int or column < 0 or
            column in [mapping.get(k) for k in ('name', 'price', 'price_with_vat', 'wholesale_price', 'brand', 'category', 'region', 'color')]):
        raise ValueError('Укажи отдельный столбец остатка.')
    return column, strict


def _row_stock(row, stock_column):
    return parse_stock_quantity(row[stock_column]) if stock_column is not None and stock_column < len(row) else None


def _stock_allowed(quantity, strict):
    return (not strict) if quantity is None else quantity > 0


def _price_column_is_suspicious(values):
    """A date copied down a column must not be accepted as a price column."""
    if len(values) < 8:
        return False
    normalized = [str(x) for x in values]
    common = Counter(normalized).most_common(1)[0][1]
    return common / len(normalized) >= 0.95 and len(set(normalized)) <= 2


def _column_price_quality(ws, mapping, header_row, max_sample=150):
    prices = []
    names = 0
    for row in ws.iter_rows(min_row=header_row + 1, max_row=min(ws.max_row or max_sample, header_row + max_sample), values_only=True):
        n = mapping.get('name'); p = mapping.get('price')
        name = _clean(row[n]) if n is not None and n < len(row) else ''
        if len(name) < 5 or not re.search(r'[a-zа-я]', name, re.I):
            continue
        names += 1
        val = _price(row[p]) if p is not None and p < len(row) else None
        if val is not None:
            prices.append(val)
    return names, prices


def _positional_mapping(ws):
    """Detect price columns by validity AND variation; repeated dates are rejected."""
    rows = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 120, 120), values_only=True))
    if not rows:
        return None
    scores = []
    for name_idx in range(min(ws.max_column or 0, 12)):
        for price_idx in range(min(ws.max_column or 0, 12)):
            if name_idx == price_idx:
                continue
            prices = []
            for row in rows:
                name = _clean(row[name_idx]) if name_idx < len(row) else ''
                val = row[price_idx] if price_idx < len(row) else None
                if len(name) >= 9 and re.search(r'[A-Za-zА-Яа-я]', name):
                    price = _price(val)
                    if price is not None:
                        prices.append(price)
            if len(prices) < 4 or _price_column_is_suspicious(prices):
                continue
            diversity = len(set(prices)) / len(prices)
            scores.append((len(prices), diversity, name_idx, price_idx))
    if not scores:
        return None
    scores.sort(key=lambda x: (x[0], x[1]), reverse=True)
    good, diversity, name, price = scores[0]
    if len(scores) > 1:
        second = scores[1]
        if second[0] >= good * 0.9 and abs(second[1] - diversity) < 0.08:
            return None  # Equally plausible columns require manual confirmation.
    return {'name': name, 'price': price, 'brand': None,
            'category': None, 'color': None, 'region': None}



def _multirow_price_mapping(ws, tax_status='with_vat'):
    """Read two-tier headers: Цена -> Без НДС / С НДС / РРЦ.

    Treat the second header row as the final header. Never select EAN/RRP.
    """
    top = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 1, 30), values_only=True))
    for i in range(len(top) - 1):
        row, sub = top[i], top[i + 1]
        names = _indices(row, NAME_HEADERS)
        if not names:
            continue
        base = [j for j, cell in enumerate(row) if _header(cell) == 'цена']
        if not base:
            continue
        starts = base[0]
        candidates = []
        for j in range(starts, min(len(sub), starts + 5)):
            h = _header(sub[j])
            if h in ('без ндс', 'с ндс'):
                candidates.append((j, h))
        if not candidates:
            continue
        preferred = ('с ндс' if tax_status == 'with_vat' else 'без ндс')
        selected = next((j for j, h in candidates if h == preferred), None)
        if selected is None:
            # Tax status is explicit: do not silently import the opposite VAT price.
            return {'status': 'tax_column_missing', 'sheet': ws.title}
        brands = _indices(row, BRAND_HEADERS)
        colors = _indices(row, COLOR_HEADERS)
        regions = _indices(row, REGION_HEADERS)
        categories = _indices(row, CATEGORY_HEADERS)
        return {'status': 'ok', 'mapping': {'name': names[0], 'price': selected,
                'brand': brands[0] if brands else None,
                'category': categories[0] if categories else None,
                'color': colors[0] if colors else None,
                'region': regions[0] if regions else None},
                'header_row': i + 2, 'price_header': f'Цена — {preferred}'}
    return None

# Administrative tabs in CP_Stock are not price lists. Keep the three
# product tabs (including discounted goods) eligible for normal detection.
CP_STOCK_ADMIN_SHEETS = frozenset({
    'заголовок', 'акции', 'заказ', 'инструкция',
    'услуги по ремонту', 'сервисный центр',
})

def _skip_administrative_sheet(sheet_name, workbook_sheets):
    names = {_header(name) for name in workbook_sheets}
    cp_stock_layout = {'складцены', 'уцененные товары', 'конфигуратор ноутбуков'}
    return (cp_stock_layout.issubset(names)
            and _header(sheet_name) in CP_STOCK_ADMIN_SHEETS)


def inspect_xlsx(data, tax_status='with_vat'):
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('Файл больше 12 МБ. Пришли файл поменьше.')
    wb = _open_price_book(data)
    try:
        sheets = []
        workbook_sheet_names = [ws.title for ws in wb.worksheets]
        for ws in wb.worksheets:
            if _skip_administrative_sheet(ws.title, workbook_sheet_names):
                continue
            if _header(ws.title) in ('информация', 'инфо', 'сервис'):
                continue
            multi = _vat_mapping(ws) or _multirow_price_mapping(ws, tax_status)
            if multi and multi['status'] != 'ok':
                sheets.append({'sheet': ws.title, 'status': 'unknown'})
                continue
            header_row = multi['header_row'] if multi else None
            mapping = multi['mapping'] if multi else None
            price_header = multi['price_header'] if multi else None
            ambiguous = False
            for row_num, row in enumerate(ws.iter_rows(min_row=1, max_row=25, values_only=True), 1):
                names = _indices(row, NAME_HEADERS)
                # Prefer descriptive product names over SKU-like 'Продукт' columns.
                names.sort(key=lambda i: (0 if _header(row[i]) in ('описание', 'наименование', 'название товара', 'название') else 1, i))
                prices = _preferred_price(row, tax_status)
                wholesale = _indices(row, WHOLESALE_HEADERS)
                retail = _indices(row, RETAIL_HEADERS)
                if wholesale and retail:
                    prices = retail + [i for i in prices if i not in retail]
                elif wholesale and not prices:
                    prices = wholesale
                brands = _indices(row, BRAND_HEADERS)
                categories = _indices(row, CATEGORY_HEADERS)
                colors = _indices(row, COLOR_HEADERS)
                regions = _indices(row, REGION_HEADERS)
                if mapping is None and names and prices:
                    header_row = row_num
                    mapping = {'name': names[0], 'price': prices[0],
                               'wholesale_price': wholesale[0] if len(wholesale) == 1 and wholesale[0] != prices[0] else None,
                               'brand': brands[0] if brands else None,
                               'category': categories[0] if categories else None,
                               'color': colors[0] if colors else None,
                               'region': regions[0] if regions else None}
                    price_header = _clean(row[prices[0]])
                    # Multiple name columns are safe when a clear descriptive column wins
                    # over an auxiliary product code / short product label.
                    names.sort(key=lambda i: ({'наименование': 0, 'название товара': 1, 'название': 2, 'описание': 3, 'модель': 4, 'продукт': 5}.get(_header(row[i]), 6), i))
                    mapping['name'] = names[0]
                    chosen_label = _header(row[names[0]])
                    descriptive = {'описание', 'наименование', 'название товара', 'название'}
                    preferred = {'наименование', 'название товара', 'название'}
                    name_ambiguous = len(names) > 1 and not (
                        chosen_label in descriptive
                        and all(_header(row[i]) not in preferred for i in names[1:])
                    )
                    ambiguous = name_ambiguous or (len(wholesale) > 1) or (len(retail) > 1 and bool(wholesale)) or (
                        len(prices) > 1 and _header(row[prices[0]]) == _header(row[prices[1]])
                    )
                    break
            if mapping is None:
                mapping = _positional_mapping(ws)
                if mapping is not None:
                    header_row = 0
                    price_header = 'Без заголовка (определено по содержимому)'
            if mapping is None:
                sheets.append({'sheet': ws.title, 'status': 'unknown'})
                continue
            _, price_probe = _column_price_quality(ws, mapping, header_row)
            if _price_column_is_suspicious(price_probe) or _price_header_is_identifier(ws, mapping, header_row):
                sheets.append({'sheet': ws.title, 'status': 'unknown'})
                continue
            try:
                stock_column, strict_stock = _stock_policy(ws, mapping, header_row)
            except ValueError:
                sheets.append({'sheet': ws.title, 'status': 'unknown'})
                continue
            if stock_column is not None:
                mapping['stock'] = stock_column
            count = valid = no_price = no_stock = known_stock = 0
            samples = []
            parsed_samples = []
            uncertain = 0
            for row in ws.iter_rows(min_row=header_row + 1, max_row=min(ws.max_row or MAX_ROWS, MAX_ROWS), values_only=True):
                def val(idx):
                    return row[idx] if idx is not None and idx < len(row) else None
                name = _clean(val(mapping['name']))
                if not name or len(name) < 5:
                    continue
                count += 1
                price = _price(val(mapping['price']))
                if price is None:
                    no_price += 1
                    continue
                quantity = _row_stock(row, stock_column)
                if not _stock_allowed(quantity, strict_stock):
                    no_stock += 1
                    continue
                if quantity is not None:
                    known_stock += 1
                valid += 1
                brand = _clean(val(mapping['brand']))
                full_name = (brand + " " + name).strip() if brand else name
                for field in ("color", "region"):
                    extra = _clean(val(mapping.get(field)))
                    if extra and extra.casefold() not in full_name.casefold():
                        full_name += " " + extra
                if len(samples) < 4:
                    bulk = _price(val(mapping.get('wholesale_price')))
                    gross = _price(val(mapping.get('price_with_vat')))
                    samples.append(f'{full_name[:85]} — {price}' + (f' без НДС / {gross} с НДС' if gross is not None else '') + (f' / опт {bulk}' if bulk is not None else '') + (f' · остаток {stock_quantity_text(quantity)} шт.' if quantity is not None else ''))
                    parsed = parse_product(full_name)
                    parsed_samples.append({
                        'model': parsed.get('model') or 'По исходному названию',
                        'storage': parsed.get('storage_gb'),
                        'color': parsed.get('color'),
                        'region': parsed.get('region'),
                        'sim': parsed.get('sim'),
                        'warnings': parsed.get('warnings', []),
                    })
                if valid <= 100 and parse_product(full_name).get('warnings'):
                    uncertain += 1
            sheets.append({'sheet': ws.title, 'status': 'preview', 'header_row': header_row,
                           'mapping': mapping, 'ambiguous': ambiguous,
                           'price_header': price_header,
                           'named': count, 'valid': valid, 'no_price': no_price, 'no_stock': no_stock, 'known_stock': known_stock,
                           'samples': samples, 'parsed_samples': parsed_samples,
                           'uncertain': uncertain, 'uncertain_sampled': valid > 100,
                           'truncated': bool(ws.max_row and ws.max_row > MAX_ROWS)})
        return sheets
    finally:
        wb.close()


def extract_xlsx(data, sheet_name, mapping, header_row, default_brand=None):
    """Extract all validated rows from one explicitly selected sheet."""
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('Файл слишком большой')
    wb = _open_price_book(data)
    try:
        ws = wb[sheet_name]
        if ws.max_row and ws.max_row > MAX_ROWS:
            raise ValueError(f'Превышен лимит {MAX_ROWS} строк')
        _, price_probe = _column_price_quality(ws, mapping, header_row)
        if _price_column_is_suspicious(price_probe) or _price_header_is_identifier(ws, mapping, header_row):
            raise ValueError('Столбец цены содержит почти одинаковые значения (возможно, дату прайса). Выбери правильный столбец.')
        stock_column, strict_stock = _stock_policy(ws, mapping, header_row)
        rows = []
        skipped = 0
        active_brand = default_brand
        for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
            def val(key):
                i = mapping.get(key)
                return row[i] if i is not None and i < len(row) else None
            name = _clean(val('name'))
            heading = section_brand(name)
            if heading and _price(val('price')) is None:
                active_brand = heading
                continue
            if not name or len(name) < 5:
                continue
            amount = _price(val('price'))
            if amount is None:
                skipped += 1
                continue
            quantity = _row_stock(row, stock_column)
            if not _stock_allowed(quantity, strict_stock):
                continue
            brand = _clean(val('brand'))
            full_name = (brand + ' ' + name).strip() if brand and not name.casefold().startswith(brand.casefold() + ' ') else contextual_name(name, active_brand)
            # Keep extra attributes in the searchable name: database schema remains unchanged.
            for key in ('color', 'region'):
                extra = _clean(val(key))
                if extra and extra.casefold() not in full_name.casefold():
                    full_name += ' ' + extra
            wholesale = _price(val('wholesale_price')) if mapping.get('wholesale_price') not in (None, mapping.get('price'), mapping.get('name')) else None
            gross = _price(val('price_with_vat'))
            row_tax = 'without_vat' if mapping.get('price_with_vat') is not None else mapping.get('tax_status')
            if quantity is not None:
                rows.append((full_name, amount, wholesale, gross, row_tax, quantity))
            elif row_tax in ('with_vat', 'without_vat') or mapping.get('price_with_vat') is not None:
                rows.append((full_name, amount, wholesale, gross, row_tax))
            else:
                rows.append((full_name, amount, wholesale) if wholesale is not None else (full_name, amount))
        return rows, skipped
    finally:
        wb.close()


def sheet_columns(data, sheet_name, max_columns=40):
    """Candidate columns and small excerpts for interactive manual selection."""
    wb = _open_price_book(data)
    try:
        ws = wb[sheet_name]
        head = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row or 12, 12), values_only=True))
        width = min(ws.max_column or max(map(len, head), default=0), max_columns)
        columns = []
        for idx in range(width):
            snippets = []
            for row in head:
                val = _clean(row[idx] if idx < len(row) else None)
                if val and val not in snippets:
                    snippets.append(val[:35])
                if len(snippets) == 2:
                    break
            columns.append({'index': idx, 'letter': __import__('openpyxl').utils.get_column_letter(idx+1), 'examples': snippets})
        return columns
    finally:
        wb.close()


def inspect_mapping(data, sheet_name, mapping, header_row):
    """Score a proposed mapping using actual priced product rows."""
    wb = _open_price_book(data)
    try:
        ws = wb[sheet_name]
        if ws.max_row and ws.max_row > MAX_ROWS:
            return {'valid': 0, 'named': 0, 'no_price': 0, 'samples': [], 'truncated': True}
        if mapping.get('name') is None or mapping.get('price') is None or mapping['name'] == mapping['price']:
            return {'valid': 0, 'named': 0, 'no_price': 0, 'samples': [], 'truncated': False}
        _, price_probe = _column_price_quality(ws, mapping, header_row)
        if _price_column_is_suspicious(price_probe) or _price_header_is_identifier(ws, mapping, header_row):
            return {'valid': 0, 'named': 0, 'no_price': 0, 'samples': [], 'truncated': False, 'warning': 'Подозрительный столбец цены: одинаковые значения, возможно дата'}
        try:
            stock_column, strict_stock = _stock_policy(ws, mapping, header_row)
        except ValueError as exc:
            return {'valid': 0, 'named': 0, 'no_price': 0, 'samples': [], 'truncated': False, 'warning': str(exc)}
        valid = named = no_price = no_stock = known_stock = 0
        samples = []
        for row in ws.iter_rows(min_row=header_row+1, values_only=True):
            def v(key):
                i = mapping.get(key)
                return row[i] if i is not None and i < len(row) else None
            name = _clean(v('name'))
            if len(name) < 5 or not re.search('[a-zа-я]', name, re.I):
                continue
            named += 1
            price = _price(v('price'))
            if price is None:
                no_price += 1
                continue
            quantity = _row_stock(row, stock_column)
            if not _stock_allowed(quantity, strict_stock):
                no_stock += 1
                continue
            if quantity is not None:
                known_stock += 1
            valid += 1
            if len(samples) < 3:
                bulk = _price(v('wholesale_price'))
                samples.append(f'{name[:65]} — {price}' + (f' / опт {bulk}' if bulk is not None else '') + (f' · остаток {stock_quantity_text(quantity)} шт.' if quantity is not None else ''))
        return {'valid': valid, 'named': named, 'no_price': no_price, 'no_stock': no_stock, 'known_stock': known_stock, 'samples': samples, 'truncated': False}
    finally:
        wb.close()


def sheet_fingerprint(data, sheet_name, header_row, mapping):
    """A light column signature; do not reuse a profile on a shifted/changed sheet."""
    wb = _open_price_book(data)
    try:
        ws = wb[sheet_name]
        if header_row:
            row = next(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True), ())
            return {'width': ws.max_column or len(row), 'headers': [_header(x) for x in row[:40]]}
        # Headerless profile: column alignment cannot be verified by headers;
        # later inspect_mapping validates that name and price still hold real data.
        return {'width': ws.max_column, 'headers': []}
    finally:
        wb.close()
