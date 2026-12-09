import itertools
import re
import unittest
from unittest.mock import patch

from onliner.scan_performance import ModelPrefixIndex, ScanProgress
from onliner import pricing
from product_parser import _contains


class ScanPerformanceTests(unittest.TestCase):
    def test_prefix_index_equivalent_to_old_discovery(self):
        prefixes=['samsung galaxy a56','samsung a56','samsung galaxy a56 pro',
                  'apple iphone 17','apple iphone 17 pro','apple iphone 17 pro max',
                  'poco f9 ultra','acme nova 42','acme nova nova']
        idx=ModelPrefixIndex()
        for i,prefix in enumerate(prefixes):
            idx.add(prefix,i)
        names=['samsung galaxy 5g a56 8/256 black','apple iphone 17 pro max',
               'samsung a56','apple iphone pro 17','case apple iphone 17',
               'acme nova 42','acme nova','acme nova nova','poco f9 ultra','']
        names += ['acme '+' '.join(words) for words in itertools.product(('nova','42','pro'),repeat=3)]
        for name in names:
            expected=set()
            for i,prefix in enumerate(prefixes):
                if not name or prefix.split()[0]!=name.split()[0]:continue
                tokens=iter(name.split())
                if all(any(token==part for token in tokens) for part in prefix.split()):
                    expected.add(i)
            self.assertEqual(idx.find(name),expected,name)

    def test_contains_preserves_unicode_boundaries(self):
        for text in ('черный','черный_цвет','черный цвет','blackberry','black-128','黑black','(black)',''):
            for term in ('черный','black','ca',''):
                self.assertEqual(_contains(text,term),bool(re.search(r'(?<!\w)'+re.escape(term)+r'(?!\w)',text)))

    def test_attrs_cache_does_not_leak_mutation(self):
        pricing._attrs_cached.cache_clear()
        with patch.object(pricing.cat,'attrs',return_value={'base':'acme','sim':None}) as parse:
            a=pricing._attrs('Acme','smartphone')
            a['sim']='physical'
            self.assertIsNone(pricing._attrs('Acme','smartphone')['sim'])
            parse.assert_called_once()
        pricing._attrs_cached.cache_clear()

    def test_progress(self):
        with patch('onliner.scan_performance.time.monotonic',return_value=10):
            p=ScanProgress('PRICING')
            for _ in range(10):p.tick()
            p.matched=3
            with self.assertLogs('onliner.scan_performance',level='INFO') as logs:
                p.report(now=12,done=True)
            self.assertIn('rows=10 matched_rows=3 rate=5.0',logs.output[0])
