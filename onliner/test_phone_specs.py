import unittest
from unittest.mock import Mock,MagicMock,patch
from . import phone_specs as s, pricing, catalog_lookup as cat
from .procurement_diagnostics import view

POCO='POCO X8 12/256GB'
REDMI='Xiaomi Redmi A7 Pro 4/128GB без NFC'
P={'status':'exact','title':'X8 12GB/256GB международная версия (оранжевый)','product_id':'5348408','manufacturer_id':'19030','section_id':'181','manufacturer_name':'POCO'}
R={'status':'exact','title':'Redmi A7 Pro 4GB/128GB без NFC международная версия (черный)','product_id':'5099788','manufacturer_id':'4285','section_id':'181','manufacturer_name':'Xiaomi'}
PURL='https://catalog.onliner.by/mobile/poco/pocox812256or'
RURL='https://catalog.onliner.by/mobile/xiaomi/redmia7pro4128bk'
def proof(lookup,url,**facts):
    return dict(lookup,phone_specs=dict(facts,product_id=lookup['product_id'],manufacturer_id=lookup['manufacturer_id'],title=lookup['title'],source=url))
def html(url,rows):
    return '<link rel="canonical" href="'+url+'"><table>'+rows+'</table>'
BANDS='<tr><td>Поддерживаемые частоты и полосы</td><td><span class="value__text">4G LTE: B1/B3<br>5G: n1/2/3/78</span></td></tr>'
YES='<tr><td>NFC <span></span></td><td><span class="i-tip"></span></td></tr>'
NO='<tr><td>NFC <span></span></td><td><span class="i-x"></span></td></tr>'
class PhoneSpecsTests(unittest.TestCase):
    def test_exact_card_html(self):
        self.assertEqual(s.parse_page(html(PURL,BANDS+YES),PURL),{'radio':'5g','nfc':True})
        self.assertEqual(s.parse_page(html(RURL,NO),RURL),{'nfc':False})
        self.assertEqual(s.parse_page(html(RURL,BANDS),PURL),{})
        self.assertEqual(s.parse_page(html(PURL,YES+NO),PURL),{})
        self.assertEqual(s.parse_page(html(PURL,'<tr><td>Поддержка 4G (LTE)</td><td><span class="i-tip"></span></td></tr>'),PURL),{})
    def test_5g_absence_is_not_4g(self):
        rows='<tr><td>Поддержка 5G</td><td><span class="i-x"></span></td></tr><tr><td>Поддержка 4G (LTE)</td><td><span class="i-tip"></span></td></tr>'
        self.assertEqual(s.parse_page(html(PURL,rows),PURL),{'radio':'4g'})
        self.assertEqual(s.parse_page(html(PURL,rows+BANDS),PURL),{})
    def test_search_exact_identity_and_no_redirect(self):
        session=Mock()
        row={'id':5348408,'name':P['title'],'manufacturer':{'id':19030},'schema':{'id':181},'html_url':PURL}
        search=Mock(status_code=200,json=Mock(return_value={'products':[row]}))
        page=Mock(status_code=200,text=html(PURL,BANDS),content=b'page')
        session.get.side_effect=[search,page]
        d=s.Details(session)
        self.assertEqual(d.get('poco x8',P)['radio'],'5g')
        self.assertEqual(session.get.call_count,2)
        self.assertTrue(all(not call.kwargs['allow_redirects'] for call in session.get.call_args_list))
        self.assertEqual(d.get('poco x8',dict(P,manufacturer_id='111')),{})
        self.assertEqual(session.get.call_count,2)
    def test_poco_actual_suppliers(self):
        l=proof(P,PURL,radio='5g',nfc=True)
        def reason(name,lookup=l):return pricing.offer_mismatch({'original_name':name},POCO,'оранжевый','Мобильные телефоны',lookup)
        self.assertIsNone(reason('Poco X8 5G 12/256 Orange 🇪🇺'))
        self.assertIsNone(reason('Poco X8 5G 12/256 Orange 🇰🇿'))
        self.assertIsNone(reason('Xiaomi Poco X8 5G 12Gb 256Gb (Fiery Orange) EU'))
        self.assertEqual(reason('Xiaomi Poco X8 12Gb 256Gb (Fiery Orange) EU'),'4G/5G не указано')
        self.assertIsNotNone(reason('Poco X8 4G 12/256 Orange'))
        self.assertIsNotNone(reason('Poco X8 Pro 5G 12/256 Orange'))
        self.assertIsNotNone(reason('Poco X8 5G 8/256 Orange'))
        self.assertIsNotNone(reason('Poco X8 5G 12/256 Black'))
        self.assertIsNotNone(reason('Poco X8 5G 12/256 Orange',dict(l,product_id='1')))
        self.assertEqual(reason('Poco X8 4G 12/256 Orange',dict(P,phone_radio_check=True)),'4G/5G карточки не подтверждено')
    def test_nfc_never_inferred_from_unlabelled_supplier(self):
        l=proof(R,RURL,nfc=False)
        def reason(name):return pricing.offer_mismatch({'original_name':name},REDMI,'черный','Мобильные телефоны',l)
        self.assertEqual(reason('Xiaomi Redmi A7 Pro 4GB/128GB, черный'),'NFC не указано у поставщика')
        self.assertEqual(reason('Xiaomi Redmi A7 Pro 4Gb 128Gb (Black) RU'),'NFC не указано у поставщика')
        self.assertEqual(reason('Xiaomi Redmi A7 Pro 4/128 Black NFC'),'NFC: другая версия')
        self.assertIsNone(reason('Xiaomi Redmi A7 Pro 4/128 Black без NFC RU'))
        self.assertIsNotNone(reason('Xiaomi Redmi A7 Pro 4/128 Black без NFC NFC'))
        self.assertFalse(s.split_nfc('Redmi без-NFC')[0])
        self.assertFalse(s.split_nfc('Redmi NFC: нет')[0])
        result=cat.resolve_products('Мобильные телефоны',REDMI,'черный','Xiaomi',{'1':'Redmi A7 Pro 4GB/128GB (черный)','2':R['title']})
        self.assertEqual(result['product_id'],'2')
        result=cat.resolve_products('Мобильные телефоны',REDMI,'черный','Xiaomi',{'1':'Redmi A7 Pro 4GB/128GB (черный)'})
        self.assertEqual(result['status'],'not_found')
    def test_display_rejections_and_slow_match(self):
        p={'status':'no_offer','failure_stage':'delivery','supplier_counts':{'model':15,'confirmed':1,'fast':0},
           'confirmed_examples':[{'name':'POCO X8','supplier':'ТоргМаксВектор','days':3,'price':'1430','currency':'BYN'}],
           'fast_rejection_examples':[{'name':'POCO X8 5G','supplier':'USA','days':1,'price':'360','currency':'USD','reason':'4G/5G'}]}
        v=view(p,P)
        self.assertIn('доставка',v['summary'])
        self.assertEqual(v['examples'][0]['supplier'],'ТоргМаксВектор')
        self.assertEqual(v['examples'][1]['reason'],'4G/5G')
        self.assertEqual(view({'status':'ok'},proof(P,PURL,radio='5g')),{'facts':{'radio':'5g'}})
    def test_enrichment_priority_and_bounds(self):
        conn=MagicMock()
        conn.return_value.__enter__.return_value.execute.return_value.fetchall.return_value=[]
        rows=[['Мобильные телефоны',POCO,'оранжевый'],['Мобильные телефоны',REDMI,'черный']]
        lookups=[dict(P),dict(R)]
        with patch('requests.Session'),patch.object(s.Details,'get',side_effect=lambda base,lookup:proof(P,PURL,radio='5g')['phone_specs'] if lookup['product_id']==P['product_id'] else proof(R,RURL,nfc=False)['phone_specs']) as get:
            result=s.enrich(rows,lookups,conn)
        self.assertEqual(result['confirmed'],2)
        self.assertEqual(get.call_count,2)
        self.assertEqual(s.facts(lookups[0])['radio'],'5g')
        self.assertTrue(lookups[0]['phone_radio_check'])
