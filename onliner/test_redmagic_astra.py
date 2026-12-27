import unittest
from . import pricing, palette
from .redmagic_astra import attrs

CATEGORY='Планшеты'
def target(mem='12/256GB', color='серебристый'):
    model='Nubia RedMagic Astra 2 '+mem
    lookup=dict(status='exact',section_id=284,product_id='5377399',
                title='RedMagic Astra 2 '+mem+' международная версия ('+color+')')
    return model,color,lookup

def check(name,*args):
    model,color,lookup=target(*args)
    return pricing.offer_mismatch({'original_name':name},model,color,CATEGORY,lookup)

class AstraTests(unittest.TestCase):
    def test_actual_supplier_rows(self):
        for name,mem,color in (
            ('Redmagic Astra 2 WiFi 256GB 12GB Eclipse Global','12/256GB','черный'),
            ('Redmagic Astra 2 WiFi 256GB 12GB Starfrost Global','12/256GB','серебристый'),
            ('RedMagic Astra 2 WiFi 512GB 16GB Starfrost Global','16/512GB','серебристый')):
            self.assertIsNone(check(name,mem,color),name)
    def test_reject_other_variants(self):
        for name in ('Redmagic Astra 2 WiFi 256GB 12GB Eclipse Global',
                     'RedMagic Astra 2 WiFi 512GB 16GB Starfrost Global',
                     'RedMagic Astra 2 5G 256GB 12GB Starfrost Global',
                     'RedMagic Astra 2 WiFi 256GB 12GB Starfrost CN',
                     'RedMagic Astra WiFi 256GB 12GB Starfrost Global',
                     'Чехол RedMagic Astra 2 WiFi 256GB 12GB Starfrost Global',
                     'RedMagic Astra 2 WiFi 256GB Starfrost Global',
                     'RedMagic Astra 2 WiFi 256GB 12GB Starfrost Eclipse Global'):
            self.assertIsNotNone(check(name),name)
    def test_discovery_and_selection(self):
        from .test_combined_scan import CombinedScanTests,sheets,offers
        from decimal import Decimal
        report=sheets()
        for _,lines in report:del lines[1:]
        model,color,lookup=target()
        report[0][1].append([CATEGORY,model,color,3000,'test',lookup])
        template=offers()[0]
        suppliers=[dict(template,supplier_id=i,original_name=name,price=price,delivery_workdays=days)
                   for i,name,price,days in [
                    (1,'Redmagic Astra 2 WiFi 256GB 12GB Eclipse Global',700,1),
                    (2,'RedMagic Astra 2 WiFi 512GB 16GB Starfrost Global',600,1),
                    (3,'Redmagic Astra 2 WiFi 256GB 12GB Starfrost Global',890,1)]]
        CombinedScanTests().run_scan(report,True,Decimal('3'),suppliers)
        row=next(row for _,lines in report for row in lines[1:])
        self.assertEqual(row[-1]['status'],'ok')
        self.assertEqual(row[-1]['supplier_id'],3)

class PaletteAuditTests(unittest.TestCase):
    def test_scoped_palette(self):
        for base,a,b in [('apple iphone 17 pro max','blue','глубокий синий'),
                         ('apple iphone 18 pro','glacier','голубой'),
                         ('honor 400 pro','blue','голубой')]:
            self.assertEqual(palette.relation(base,a,b),'verified')
        for base,a,b in [('apple iphone 17 pro max','orange','глубокий синий'),
                         ('apple iphone 18 pro max','blue','черный'),
                         ('apple iphone 18 pro max','blue','серебристый'),
                         ('xiaomi redmi note 14s','black','светло-сиреневый'),
                         ('honor 400','midnight black','desert gold')]:
            self.assertFalse(palette.suggestion_allowed(base,a,b),(base,a,b))
        self.assertTrue(palette.suggestion_allowed('unknown','blue','голубой'))
    def test_scoped_aliases_in_procurement(self):
        from .learning import aliases_for
        for model,color,article,alt in [
            ('Apple iPhone 17 Pro Max nano-SIM 512GB','глубокий синий','Apple iPhone 17 Pro Max nano-SIM 512GB (глубокий синий)','blue'),
            ('Apple iPhone 18 Pro eSIM 256GB','голубой','Apple iPhone 18 Pro eSIM 256GB (голубой)','glacier'),
            ('HONOR 400 Pro 12/512GB','голубой','HONOR 400 Pro 12GB/512GB (голубой)','blue')]:
            lookup=dict(status='exact',section_id=1,product_id='123',title=article)
            self.assertIn(alt,aliases_for({},lookup,'Мобильные телефоны',model,color,42),model)
