import copy
import sys
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import onliner
from onliner import availability, pricing


def sheets():
    headers=['Категория магазина','Модель магазина','Цвет магазина','Цена, BYN','Причина','Результат поиска в каталоге']
    def row(storage, color, lookup):
        return ['Мобильные телефоны',f'Apple iPhone 16 Pro nano-SIM {storage}GB',color,2500,'test',lookup]
    def lookup(pid,storage,color,section='181'):
        return {'status':'exact','product_id':pid,'section_id':section,
                'title':f'iPhone 16 Pro {storage}GB ({color})'}
    return [('Можно добавить',[headers[:],
             row(256,'пустынный титан',lookup('1',256,'пустынный титан')),
             row(128,'черный',lookup('2',128,'черный','999999'))]),
            ('Проверить',[headers[:],row(512,'черный',{'status':'not_found'})]),
            ('Уже на Onliner',[headers[:]])]


def offers():
    def offer(sid,name,price,days):
        return dict(supplier_id=sid,supplier_name=str(sid),original_name=name,
                    price=price,currency='USD',tax_status='with_vat',
                    delivery_workdays=days,condition_tags=[])
    return [offer(1,'iPhone 16 Pro 256 Desert SIM+eSIM',500,2),
            offer(1,'iPhone 16 Pro 256 Desert Titanium SIM+eSIM',520,2),
            offer(2,'iPhone 16 Pro 256 Desert SIM+eSIM',450,3),
            offer(3,'iPhone 16 Pro 256 Black SIM+eSIM',400,1),
            offer(4,'iPhone 16 Pro 512 Black SIM+eSIM',600,1),
            offer(5,'iPhone 16 Pro 128 Black SIM+eSIM',400,1),
            dict(offer(6,'iPhone 16 Pro 256 Desert SIM+eSIM',100,1),condition_tags=['used'])]


class CombinedScanTests(unittest.TestCase):
    def run_scan(self, report, combined, rate, suppliers=None):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        cursor=conn.cursor.return_value.__enter__.return_value
        cursor.__iter__.side_effect=lambda:iter(offers() if suppliers is None else suppliers)
        fake_store=SimpleNamespace(connect=connect,learned_colors=lambda:[])
        with patch.dict(sys.modules,{'onliner.store':fake_store,
                        'price_history':SimpleNamespace(get_bsb_usd_sale_rate=lambda:rate)}), \
             patch.object(onliner,'store',fake_store,create=True):
            if combined:
                result=pricing.annotate(report,combined=True)
            else:
                result={'availability':availability.filter_candidates(report,True),
                        'pricing':pricing.annotate(report)}
        return result,cursor.execute.call_count

    def test_one_scan_same_result_as_two(self):
        for rate in (Decimal('3'),None):
            with self.subTest(rate=rate):
                legacy=sheets()
                unified=copy.deepcopy(legacy)
                before,n=self.run_scan(legacy,False,rate)
                after,m=self.run_scan(unified,True,rate)
                self.assertEqual(m,1)
                self.assertEqual(n,2 if rate else 1)
                self.assertEqual(after['availability'],before['availability'])
                self.assertEqual(after['pricing'],before['pricing'])
                self.assertEqual(after['supplier_scan']['rows'],len(offers()))
                for _,lines in unified:
                    for row in lines[1:]:
                        if isinstance(row[-1],dict):
                            row[-1].get('supplier_counts',{}).pop('preliminary',None)
                self.assertEqual(unified,legacy)
                if rate:
                    row=next(row for _,lines in unified for row in lines[1:] if row[2]=='пустынный титан')
                    self.assertEqual(row[-1]['status'],'ok')
                    self.assertEqual(row[-1]['supplier_id'],1)
                    self.assertEqual(row[-1]['supplier_counts']['confirmed'],2)

    def test_unresolved_id_still_counts_availability(self):
        report=sheets()
        report[0][1][:]=report[0][1][:1]
        result,queries=self.run_scan(report,True,Decimal('3'))
        self.assertEqual(queries,1)
        self.assertEqual(result['pricing'],{})
        row=report[1][1][1]
        self.assertEqual(row[-1]['status'],'unresolved_id')
        self.assertEqual(row[-3],1)


    def test_macbook_combined_scan_selects_exact_configuration(self):
        from .test_macbook import model, PRODUCTS, facts
        from .macbook import resolve
        lookup=resolve(model(),'серебристый',PRODUCTS,facts())
        lookup['section_id']='193'
        report=sheets()
        for _,lines in report:del lines[1:]
        report[0][1].append(['Ноутбуки',model(),'серебристый',5000,'test',lookup])
        template=offers()[0]
        suppliers=[dict(template,supplier_id=i,original_name=name,price=price)
                   for i,name,price in [(1,'MacBook Air 13 M5 16/512 Silver',900),
                                      (2,'MacBook Air 13 M5 24/512 Silver',100),
                                      (3,'MacBook Air MDH74LL/A',800),
                                      (4,'MacBook Air 13 M5 16/512 Silver Z1L000009',50)]]
        self.run_scan(report,True,Decimal('3'),suppliers)
        row=next(row for _,lines in report for row in lines[1:])
        self.assertEqual(row[-1]['status'],'ok')
        self.assertEqual(row[-1]['supplier_id'],3)
        self.assertEqual(row[-1]['supplier_counts']['confirmed'],2)

    def test_macbook_article_discovery_retains_abbreviations_and_bare_sku(self):
        from .test_macbook import model, PRODUCTS, facts
        from .macbook import resolve
        lookup=resolve(model('15'),'темно-серый',PRODUCTS,facts())
        lookup['section_id']='193'
        report=sheets()
        for _,lines in report:del lines[1:]
        report[0][1].append(['Ноутбуки',model('15'),'темно-серый',5000,'test',lookup])
        template=offers()[0]
        suppliers=[dict(template,supplier_id=i,original_name=name,price=price)
                   for i,name,price in [(1,'MB Air 15 2026 M5 16/512 midnight (MDVH4)',1450),
                                      (2,'MacBook Air 15 M5 16/512 Midnight MDVH4',1460),
                                      (3,'MDVH4 MacBook Air 15 2026 M5 16Gb 512Gb Midnight US',1460),
                                      (4,'Apple MacBook Air 15 M5 16/512 Midnight (MDVH4)',1477),
                                      (5,'MDVH4LL/A',1440),
                                      (6,'MB Air 15 M5 24/512 Midnight MDVH4',100),
                                      (7,'Чехол для MB Air MDVH4',10),
                                      (8,'MB Air 15 M5 16/512 Silver MDV94',90)]]
        self.run_scan(report,True,Decimal('3'),suppliers)
        row=next(row for _,lines in report for row in lines[1:])
        self.assertEqual(row[-1]['status'],'ok')
        self.assertEqual(row[-1]['supplier_id'],5)
        self.assertEqual(row[-1]['supplier_counts']['confirmed'],5)

    def test_phone_catalog_facts_and_procurement_reason_in_single_scan(self):
        from .test_phone_specs import POCO, REDMI, P, R, PURL, RURL, proof
        p=proof(P,PURL,radio='5g',nfc=True)
        r=proof(R,RURL,nfc=False)
        report=sheets()
        for _,lines in report:del lines[1:]
        report[0][1].extend([['Мобильные телефоны',POCO,'оранжевый',1500,'test',p],
                              ['Мобильные телефоны',REDMI,'черный',500,'test',r]])
        template=offers()[0]
        suppliers=[dict(template,supplier_id=i,original_name=name,price=price)
                   for i,name,price in [(1,'Xiaomi Poco X8 12Gb 256Gb (Fiery Orange) EU',350.12),
                                        (2,'Poco X8 5G 12/256 Orange 🇪🇺',360),
                                        (3,'Poco X8 5G 12/256 Orange 🇰🇿',360),
                                        (4,'Poco X8 4G 12/256 Orange',100),
                                        (5,'Xiaomi Redmi A7 Pro 4GB/128GB, черный',130),
                                        (6,'Xiaomi Redmi A7 Pro 4Gb 128Gb (Black) RU',156.18)]]
        self.run_scan(report,True,Decimal('3.035'),suppliers)
        by_model={row[1]:row[-1] for _,lines in report for row in lines[1:]}
        self.assertEqual(by_model[POCO]['status'],'ok')
        self.assertEqual(by_model[POCO]['supplier_id'],2)
        self.assertEqual(by_model[POCO]['supplier_counts']['confirmed'],2)
        self.assertEqual(by_model[REDMI]['status'],'no_offer')
        self.assertEqual(by_model[REDMI]['rejection_reasons']['NFC не указано у поставщика'],2)
