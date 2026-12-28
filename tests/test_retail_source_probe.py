import unittest
from unittest.mock import patch
from retail_source_probe import Policy, inspect

class ProbeTests(unittest.TestCase):
    def test_policy_denies_pagination_and_cross_host(self):
        with patch('retail_source_probe.fetch',return_value='User-agent: *\nDisallow: /*?page=*\n'):
            p=Policy('stox.by')
        p.authorize('https://stox.by/catalogs/nausniki-i-garnitury')
        for u in ('https://stox.by/catalogs/nausniki-i-garnitury?page=2','https://other.by/'):
            with self.assertRaises(PermissionError):p.authorize(u)

    def test_probe_identifies_product_and_next(self):
        result=inspect('<h1>Наушники</h1><div class="tile"><a href="/product/test">Наушники Example</a><span class="price">100</span></div><a href="?page=2" rel="next">2</a>','https://stox.by/catalogs/test')
        self.assertEqual(result['links'],1)
        self.assertEqual(result['h1'],'Наушники')
        self.assertEqual(result['next'],['https://stox.by/catalogs/test?page=2'])
        self.assertEqual(result['price_classes'],[('price',1)])

if __name__=='__main__':unittest.main()
