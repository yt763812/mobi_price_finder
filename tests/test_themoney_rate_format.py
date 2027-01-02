import unittest
from datetime import datetime, timezone
from decimal import Decimal
from myfin_rate import parse_themoney_bsb_usd_sale

NOW=datetime(2027,1,2,8,2,tzinfo=timezone.utc)
# Minimal reproduction of the visible cash table observed on 2 Jan 2027.
HEADER='<h1>БСБ Банк</h1>'
CAPTION='<caption class="sr-only">В кассе<!-- --> · <!-- -->BYN</caption>'
HEAD='<thead><tr><th scope="col">Валюта</th><th scope="col"><span>Банк покупает</span><small>Покупка</small></th><th scope="col"><span>Банк продаёт</span><small>Продажа</small></th><th scope="col" aria-label="Подробнее"></th></tr></thead>'
ROW='<tr data-bk-row="USD" class="bk-selected"><th scope="row"><a aria-label="Доллар США · Открыть подробную страницу" href="/banks/bsb-bank/usd/#channel=cash&amp;direction=buy"><span class="bk-coin bk-mint" aria-hidden="true">$</span><b>USD</b><span class="bk-uname">Доллар США</span></a></th><td title="10:10">3,036</td><td title="10:10">3,069</td><td><time class="sr-only" datetime="2027-01-02T07:10:33.172Z">Обновлено<!-- --> <!-- -->10:10</time></td></tr>'
def page(row=ROW,head=HEAD,caption=CAPTION,channel='cash'):
    return HEADER+f'<table data-bank-today="{channel}">'+caption+head+'<tbody>'+row+'</tbody></table>'

class TheMoneyFormatTests(unittest.TestCase):
    def test_new_cash_table(self):
        quote=parse_themoney_bsb_usd_sale(page(),now=NOW)
        self.assertEqual(quote.rate,Decimal('3.069'))
        self.assertEqual(quote.observed_at,datetime(2027,1,2,7,10,33,172000,tzinfo=timezone.utc))
        self.assertIn('касса',quote.source)

    def test_reject_stale_future_or_missing_timestamp(self):
        for stamp in ('2027-01-01T20:59:59Z','2027-01-02T09:00:00Z','2027-01-02T07:10:33',''):
            with self.subTest(stamp=stamp),self.assertRaises(ValueError):
                parse_themoney_bsb_usd_sale(page(ROW.replace('2027-01-02T07:10:33.172Z',stamp)),now=NOW)

    def test_minsk_midnight_not_utc(self):
        quote=parse_themoney_bsb_usd_sale(page(ROW.replace('2027-01-02T07:10:33.172Z','2027-01-01T21:00:00Z')),now=NOW)
        self.assertEqual(quote.rate,Decimal('3.069'))

    def test_reject_wrong_bank_channel_currency_headers_or_ambiguity(self):
        for html in (
            page().replace(HEADER,'<h1>Другой банк</h1>'),
            page(channel='app'),
            page(caption='<caption>В приложении · BYN</caption>'),
            page(head=HEAD.replace('Банк продаёт','Банк покупает')),
            page(head=HEAD.replace('<small>Продажа</small>','<small>Покупка</small>')),
            page(ROW.replace('data-bk-row="USD"','data-bk-row="EUR"')),
            page(ROW.replace('<b>USD</b>','<b>EUR</b>')),
            page(ROW+ROW.replace('3,069','3,070')),
            page(ROW.replace('3,069','3,001')),
        ):
            with self.subTest(html=html[:100]),self.assertRaises(ValueError):
                parse_themoney_bsb_usd_sale(html,now=NOW)

    def test_old_cash_table_remains_supported(self):
        legacy=HEADER+'''<table data-bank-today="cash"><caption>БСБ Банк · В кассе</caption>
        <thead><tr><th>Валюта</th><th>Банк покупает, BYN</th><th>Банк продаёт, BYN</th><th>Обновлено</th></tr></thead>
        <tr><td>USD Доллар США</td><td>3,036</td><td>3,069</td><td><time datetime="2027-01-02T07:10:33Z">10:10</time></td></tr></table>'''
        self.assertEqual(parse_themoney_bsb_usd_sale(legacy,now=NOW).rate,Decimal('3.069'))
