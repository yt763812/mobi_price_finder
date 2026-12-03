"""Internal Apple approval workbook. Never writes to Onliner."""
from decimal import Decimal, InvalidOperation
import io
import re

def parse_price(value):
    s=str(value).strip().replace(',','.')
    if not re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,2})?',s):
        raise ValueError('Цена должна быть положительным числом BYN с точностью до двух знаков.')
    n=Decimal(s)
    if n<=0:raise ValueError('Цена должна быть больше нуля.')
    return n.quantize(Decimal('.01'))

def final_price(item):
    override=item.get('manager_price_byn')
    return parse_price(override if override is not None else item['pricing']['recommended_byn'])

def draft_workbook(items):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb=Workbook()
    ws=wb.active
    ws.title='Черновик Apple'
    ws.append(['productId','Модель','Цвет','Цена бота BYN','Цена менеджера BYN','Итоговая цена BYN','Себестоимость с НДС BYN','Поставщик','Доставка рабочих дней','Сверка','Согласовал'])
    seen=set()
    for item in items:
        lookup=item['catalog_lookup']; p=item['pricing']
        if item['status']!='approved' or lookup.get('status')!='exact' or p.get('status')!='ok' or str(lookup.get('manufacturer_name','')).lower()!='apple':
            raise ValueError('Черновик содержит несогласованную позицию или товар не Apple.')
        pid=str(lookup['product_id'])
        if pid in seen:raise ValueError('Повторяющийся productId в согласованном черновике: '+pid)
        seen.add(pid)
        ws.append([pid,item['model'],item['color'],parse_price(p['recommended_byn']),item.get('manager_price_byn'),final_price(item),
                   parse_price(p['cost_byn']),p['supplier_name'],p['delivery_workdays'],item['last_job_id'],item['decision_by']])
        for cell in ws[ws.max_row]:
            if isinstance(cell.value,str):cell.data_type='s'
    for cell in ws[1]:cell.font=Font(bold=True)
    for col,w in zip('ABCDEFGHIJK',[17,45,22,20,20,20,25,30,22,12,20]):
        ws.column_dimensions[col].width=w
    ws.freeze_panes='A2'
    ws.auto_filter.ref=ws.dimensions
    out=io.BytesIO();wb.save(out)
    return out.getvalue()
