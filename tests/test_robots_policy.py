import unittest
from unittest.mock import patch, MagicMock
from urllib.error import URLError, HTTPError
from scrapers.core import load_robots, RobotsUnavailable, RobotsRestricted, PublicFetcher

DOMAIN='shop.mts.by'
URL='https://shop.mts.by/robots.txt'

def response(text, url=URL, content_type='text/plain'):
    mock=MagicMock()
    mock.__enter__.return_value=mock
    mock.geturl.return_value=url
    mock.headers={'Content-Type':content_type}
    mock.read.return_value=text.encode()
    return mock

class RobotsTests(unittest.TestCase):
    def test_allowed_and_disallowed_paths(self):
        with patch('urllib.request.urlopen',return_value=response('User-agent: *\nDisallow: /private\nCrawl-delay: 5')) as op:
            p=load_robots(DOMAIN,'MobiPriceFinder/0.1')
            self.assertTrue(p.can_fetch('MobiPriceFinder/0.1','https://shop.mts.by/phones/'))
            self.assertFalse(p.can_fetch('MobiPriceFinder/0.1','https://shop.mts.by/private/x'))
            self.assertEqual(p.crawl_delay('MobiPriceFinder/0.1'),5)
            self.assertEqual(op.call_args.kwargs['timeout'],12)
            self.assertEqual(op.call_args.args[0].get_header('User-agent'),'MobiPriceFinder/0.1')
    def test_transient_retry_bounded_and_fail_closed(self):
        with patch('urllib.request.urlopen',side_effect=URLError('timeout')) as op,patch('time.sleep'):
            with self.assertRaises(RobotsUnavailable):
                load_robots(DOMAIN,'MobiPriceFinder/0.1')
            self.assertEqual(op.call_count,2)
    def test_transient_recovers_without_policy_bypass(self):
        with patch('urllib.request.urlopen',side_effect=[URLError('timeout'),response('User-agent: *\nDisallow: /')]),patch('time.sleep'):
            p=load_robots(DOMAIN,'MobiPriceFinder/0.1')
            self.assertFalse(p.can_fetch('MobiPriceFinder/0.1','https://shop.mts.by/phones/'))
    def test_http_deny_and_rate_limit_no_retry(self):
        for code in (401,403,429):
            with patch('urllib.request.urlopen',side_effect=HTTPError(URL,code,'error',None,None)) as op:
                with self.assertRaises(RobotsRestricted):
                    load_robots(DOMAIN,'MobiPriceFinder/0.1')
                self.assertEqual(op.call_count,1)
    def test_html_or_unexpected_redirect_denied(self):
        for r in (response('<html>error</html>',content_type='text/html'),response('User-agent: *\nDisallow:',url='https://other.invalid/robots.txt')):
            with patch('urllib.request.urlopen',return_value=r):
                with self.assertRaises(RobotsRestricted):
                    load_robots(DOMAIN,'MobiPriceFinder/0.1')
    def test_fetcher_respects_crawl_delay(self):
        with patch('urllib.request.urlopen',return_value=response('User-agent: *\nDisallow: /private\nCrawl-delay: 5')) as op:
            f=PublicFetcher(DOMAIN,delay=2)
            self.assertEqual(f.delay,5)
            with self.assertRaises(PermissionError):f.get('https://shop.mts.by/private/x')
            self.assertEqual(op.call_count,1)

if __name__=='__main__':unittest.main()
