"""Read-only Excel diagnostics for unpriced exact-ID candidates."""
import io
from collections import Counter

STAGES={
    'no_model':'Поисковый индекс не нашёл модель (не доказательство отсутствия товара)',
    'variant':'Найдены похожие модели, точная модификация не подтверждена',
    'delivery':'Точная модификация найдена, но доставка не подтверждена до 2 рабочих дней',
    'tax_or_price':'Быстрая точная модификация найдена, но закупочная цена/НДС не подтверждены',
    'no_rate':'Недоступен курс БСБ',
    'no_tariff':'Не задан тариф категории',
}
def reason(p):
    code=p.get('failure_stage') if p.get('status')=='no_offer' else p.get('status')
    return code or 'unknown',STAGES.get(code,'Причина не сохранена; требуется диагностика')

def counts_text(values):
    return '; '.join(f'{k}: {v}' for k,v in sorted((values or {}).items(),key=lambda x:(-x[1],x[0])))

def workbook(job_id,items):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    wb=Workbook()
    summary=wb.active;summary.title='Сводка'
    detail=wb.create_sheet('Товары без цены')
    examples=wb.create_sheet('Примеры поставщиков')
    failures=wb.create_sheet('Причины несовпадений')
    def append(ws,values):
        ws.append(values)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value,str):cell.data_type='s'
    append(summary,['Сверка','Код причины','Причина','Количество товаров'])
    append(detail,['ID кандидата','productId','Категория','Бренд','Модель MobiStore','Цвет','Карточка Onlíner','Цена MobiStore BYN','Код причины','Основная причина','Поставщики модели','Точные поставщики','До 2 дней','Быстрые поставщики модели','Допущенные поставщики','Проверено строк','Отказы по модификации','Отказы по доставке','Отказы НДС/цена','Все причины несовпадений','Причины быстрых отказов','Статус','Приоритет','Сверка','Комментарий менеджера'])
    append(examples,['ID кандидата','productId','Модель MobiStore','Цвет','Тип примера','Поставщик','Исходное название поставщика','Причина отказа','Доставка рабочих дней','Цена','Валюта'])
    append(failures,['ID кандидата','productId','Модель MobiStore','Цвет','Группа','Причина','Количество строк'])
    totals=Counter()
    for item in items:
        p=item.get('pricing') or {};l=item.get('catalog_lookup') or {}
        code,why=reason(p);totals[(code,why)]+=1
        sc=p.get('supplier_counts') or {};d=p.get('diagnostics') or {}
        prefix=[item['id'],str(l.get('product_id') or '')]
        model=[item.get('model'),item.get('color')]
        append(detail,prefix+[item.get('category'),l.get('manufacturer_name')]+model+[l.get('title'),item.get('price_byn'),code,why,sc.get('model'),sc.get('confirmed'),sc.get('fast'),sc.get('fast_model'),sc.get('eligible'),d.get('matched_rows'),d.get('variant'),d.get('delivery'),d.get('tax_or_price'),counts_text(p.get('rejection_reasons')),counts_text(p.get('fast_rejection_reasons')),item.get('status'),item.get('assortment_priority'),job_id,None])
        for key,label in [('rejection_examples','Отклонено'),('fast_rejection_examples','Быстрый поставщик — отклонено'),('confirmed_examples','Точная модификация'),('color_suggestions','Возможный синоним цвета')]:
            for ex in p.get(key) or []:
                append(examples,prefix+model+[label,ex.get('supplier'),ex.get('name'),ex.get('reason') or ex.get('color'),ex.get('days'),ex.get('price'),ex.get('currency')])
        for key,label in [('rejection_reasons','Все'),('fast_rejection_reasons','До 2 дней')]:
            for cause,n in (p.get(key) or {}).items():
                append(failures,prefix+model+[label,cause,n])
    for (code,why),n in totals.most_common():append(summary,[job_id,code,why,n])
    append(summary,[job_id,'TOTAL','Всего товаров',len(items)])
    notes=wb.create_sheet('Пояснения')
    append(notes,['Поле','Описание'])
    for row in [
        ['Охват','Все сохранённые позиции с точным B2B productId и pricing.status не ok текущей завершённой сверки.'],
        ['no_model','Индекс не обнаружил модель среди актуальных строк с положительной ценой USD/BYN; товар может существовать в прайсе.'],
        ['Примеры','Ограниченная выборка сохранённых строк, не полный прайс. Быстрые отказы входят в общие отказы; не суммировать.'],
        ['Пустые поля','Данные не сохранены или соответствующий этап не выполнен. Пустое не равно нулю.'],
        ['Количество','Причины несовпадений считаются по строкам предложений, поставщики — уникальные.'],
        ['Комментарий менеджера','Можно указать поставщика и точное название из его прайса для разбора.'],
        ['Назначение','Только диагностика. Ничего не публикуется и не изменяется.']]:
        append(notes,row)
    for ws,widths in [(summary,[12,24,90,20]),(detail,[14,15,24,20,48,20,55,18,22,80,18,18,16,22,20,18,18,18,18,70,70,16,18,12,50]),(examples,[14,15,48,20,35,28,85,40,18,16,12]),(failures,[14,15,48,20,20,55,18]),(notes,[28,110])]:
        ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
        for cell in ws[1]:
            cell.font=Font(bold=True,color='FFFFFF')
            cell.fill=PatternFill('solid',fgColor='24476A')
            cell.alignment=Alignment(wrap_text=True,vertical='center')
        ws.row_dimensions[1].height=30
        for i,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(i)].width=width
        for row in ws.iter_rows(min_row=2):
            for cell in row:cell.alignment=Alignment(vertical='top',wrap_text=True)
    out=io.BytesIO();wb.save(out);return out.getvalue()
