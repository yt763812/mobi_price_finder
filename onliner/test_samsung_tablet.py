import unittest
from . import pricing, samsung_tablet as st, procurement_diagnostics

CATEGORY='Планшеты'
def target(family='S10 Lite',network='Wi-Fi',mem='8/256GB',pid='4946201'):
    model=f'Samsung Galaxy Tab {family} {network} {mem}'
    color='серебристый'
    return model,color,dict(status='exact',product_id=pid,section_id='284',title=model+' ('+color+')')

def check(name, *args):
    model,color,lookup=target(*args)
    return pricing.offer_mismatch({'original_name':name},model,color,CATEGORY,lookup)

class SamsungTabletTests(unittest.TestCase):
    def test_user_sample_all_differences(self):
        reason=check('Samsung Galaxy Tab S10 Lite 5G SM-X406B 6Gb 128Gb (Gray) AE')
        self.assertEqual(set(reason.split('; ')),{'подключение Wi-Fi/5G отличается','RAM отличается','накопитель отличается','разные заводские цвета'})
        self.assertEqual(set(check('Samsung Galaxy Tab S10 Lite 5G SM-X406B 8Gb 256Gb (Gray) RU').split('; ')),{'подключение Wi-Fi/5G отличается','разные заводские цвета'})
    def test_full_verified_article_overrides_color_only(self):
        for name in ('Samsung Galaxy Tab S10 Lite SM-X400NZSPEUE Gray','SM-X400NZSPEUE','Samsung Galaxy Tab S10 Lite 8Gb 256Gb Gray SM-X400NZSPEUE','Samsung Galaxy Tab S10 Lite SM-X400 SM-X400NZSPEUE Gray','SM-X400NZSPEUB','SM-X400NZSECAU'):
            self.assertIsNone(check(name),name)
        for name in ('SM-X400NZAPEUE','SM-X406BZSPEUE','SM-X400NZSREUE','Samsung Galaxy Tab S10 Lite 5G SM-X400NZSPEUE Silver','Samsung Galaxy Tab S10 Lite 6/128GB SM-X400NZSPEUE','SM-X400NZSPEUE SM-X400NZAPEUE','Samsung Galaxy Tab S10+ SM-X400NZSPEUE','Чехол Samsung Galaxy Tab S10 Lite SM-X400NZSPEUE','Samsung Galaxy Tab S10 Lite SM-X400NZSPEUE ASSISST','Samsung Galaxy Tab S10 Lite SM-X400NZSPEUE Black White','Samsung Galaxy Tab S10 Lite SM-X400NZSPEUE CN'):
            self.assertIsNotNone(check(name),name)
    def test_unknown_suffix_and_platform(self):
        self.assertIsNone(check('Samsung Galaxy Tab S10 Lite SM-X400 8Gb 256Gb (Silver) RU'))
        self.assertIsNone(check('Samsung Galaxy Tab S10 Lite SM-X400NZSPCAU 8Gb 256Gb Silver'))
        for name in ('Samsung Galaxy Tab S10 Lite 8/256GB Silver','Samsung Galaxy Tab S10 Lite SM-X400 8/256GB Gray','Samsung Galaxy Tab S10 Lite SM-X400NZSPCAU 8/256GB Gray','SM-X400NZSPCAU','Samsung Galaxy Tab S10 Lite SM-X406B 8/256GB Silver','Samsung Galaxy Tab S10 Lite SM-X400 Silver'):
            self.assertIsNotNone(check(name),name)
    def test_distinct_models(self):
        for family,network,mem,code,wrong in (
            ('S10+','Wi-Fi','12/256GB','SM-X820NZSREUE','SM-X820NZAREUE'),
            ('S11','5G','12/256GB','SM-X736BZSPEUE','SM-X736BZAPEUE'),
            ('S10+','Wi-Fi','12/256GB','SM-X820NZSRCAU','SM-X820NZARCAU'),
            ('S11','5G','12/256GB','SM-X736BZSECAU','SM-X736BZAECAU')):
            self.assertIsNone(check(code,family,network,mem))
            self.assertIsNotNone(check(wrong,family,network,mem))
        self.assertIsNone(check('Samsung Galaxy Tab S10+ SM-X820 12Gb 256Gb Platinum Silver','S10+','Wi-Fi','12/256GB'))
        self.assertIsNotNone(check('Samsung Galaxy Tab S10+ SM-X820 12Gb 256Gb Moonstone Gray','S10+','Wi-Fi','12/256GB'))
    def test_short_catalog_and_supplier_platforms_real_rows(self):
        for model,color,title,name in (
            ('Samsung Galaxy Tab S11 5G 12/256GB','серебристый','Galaxy Tab S11 5G SM-X736 12GB/256GB (серебристый)','Samsung Galaxy Tab S11 SM-X736B 5G 12/256 Silver 🇷🇺'),
            ('Samsung Galaxy Tab S10 Lite 5G 6/128GB','коралловый','Galaxy Tab S10 Lite 5G SM-X406 6GB/128GB (коралловый)','SAMSUNG Планшет Samsung Galaxy Tab S10 Lite 5G SM-X406 6GB/128GB (коралловый)'),
            ('Samsung Galaxy Tab S10+ 5G 12/256GB','серебристый','Galaxy Tab S10+ 5G SM-X826 12GB/256GB (серебристый)','SM-X826BZSREUE')):
            lookup=dict(status='exact',product_id='123',section_id='284',title=title)
            self.assertIsNone(pricing.offer_mismatch({'original_name':name},model,color,CATEGORY,lookup),name)
            self.assertIsNotNone(pricing.offer_mismatch({'original_name':name},model,color,CATEGORY,dict(lookup,title=title.replace('5G','Wi-Fi'))),name)
        self.assertEqual(st.code_families('SM-X736'),{'s11'})
        self.assertFalse(st.code_families('SM-X736ZZZ'))
        self.assertIsNotNone(check('SM-X406 8/256 Silver'))
        self.assertIsNone(check('SM-X406BZSPEUE SM-X406','S10 Lite','5G','8/256GB'))

    def test_card_contradiction(self):
        model,color,lookup=target()
        lookup['title']='Samsung Galaxy Tab S10 Lite 5G 8/256GB (серебристый)'
        self.assertIn('противоречие карточки',pricing.offer_mismatch({'original_name':'SM-X400NZSPEUE'},model,color,CATEGORY,lookup))
    def test_platform_discovery(self):
        self.assertEqual(st.code_families('SM-X736BZSPEUE'),{'s11'})
        self.assertEqual(st.required_platforms({'s10 lite'}),{'X400','X406','X406B'})
        self.assertFalse(st.code_families('SM-X4000NZSPEUE'))
    def test_warm_sql_prefilter_retains_articles(self):
        from . import supplier_prefilter as sf, supplier_index as si
        from unittest.mock import MagicMock,patch
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.side_effect=[{'n':100},{'n':100}]
        with patch.object(si,'version',return_value='v'),patch.object(sf,'memory_memo',return_value=None),patch.object(sf,'enabled',return_value=True):
            index=sf.FilteredDiscovery(connect,active=True,tablet_platforms=['X400','X406','X406B','invalid'])
        cur=MagicMock()
        index.query(cur)
        sql,params=cur.execute.call_args.args
        self.assertIn('OR o.original_name ~* %s',sql)
        self.assertIn('X400|X406|X406B',params[-1])
        self.assertNotIn('invalid',params[-1])
        self.assertEqual(sql.count('%s'),len(params))

    def test_combined_scan_article_and_delivery(self):
        from .test_combined_scan import CombinedScanTests, sheets, offers
        report=sheets()
        for _,lines in report:del lines[1:]
        model,color,lookup=target()
        report[0][1].append([CATEGORY,model,color,1500,'test',lookup])
        template=offers()[0]
        suppliers=[dict(template,supplier_id=i,original_name=name,price=price,delivery_workdays=days)
                   for i,name,price,days in [(1,'SM-X400NZSPEUE',450,3),(2,'SM-X406BZSPEUE',100,1),
                    (3,'Samsung Galaxy Tab S10 Lite 5G SM-X406B 6Gb 128Gb Gray RU',80,1),
                    (4,'SM-X400NZSPEUE',500,1)]]
        from decimal import Decimal
        CombinedScanTests().run_scan(report,True,Decimal('3'),suppliers)
        row=next(row for _,lines in report for row in lines[1:])
        self.assertEqual(row[-1]['status'],'ok')
        self.assertEqual(row[-1]['supplier_id'],4)
        self.assertEqual(row[-1]['supplier_counts']['confirmed'],2)
        self.assertEqual(row[-1]['supplier_counts']['fast'],1)
        self.assertEqual(row[-1]['rejection_reasons']['подключение Wi-Fi/5G отличается'],2)
        self.assertEqual(row[-1]['rejection_reasons']['RAM отличается'],1)
    def test_diagnostics_show_all_reasons(self):
        reason=check('Samsung Galaxy Tab S10 Lite 5G SM-X406B 6Gb 128Gb (Gray) AE')
        view=procurement_diagnostics.view({'status':'no_offer','failure_stage':'variant','fast_rejection_examples':[{'name':'sample','reason':reason}],'fast_rejection_reasons':dict.fromkeys(reason.split('; '),1)},{})
        self.assertEqual(len(view['reasons']),4)
        self.assertEqual(view['examples'][0]['reason'],reason)
