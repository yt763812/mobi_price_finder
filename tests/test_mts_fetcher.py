import unittest
from unittest.mock import patch

from mts_store_audit_v4 import InvalidHTMLResponse, RetryingFetcher, validate_html_response


class SequenceFetcher:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, url):
        self.calls += 1
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class RetryingFetcherTests(unittest.TestCase):
    URL = 'https://shop.mts.by/phones/'

    def test_accepts_normal_html(self):
        html = '<html><main><article>catalogue</article></main></html>'
        self.assertEqual(validate_html_response(html, self.URL), html)

    def test_rejects_empty_soft_200(self):
        with self.assertRaises(InvalidHTMLResponse):
            validate_html_response('  ', self.URL)

    def test_rejects_verification_interstitial(self):
        with self.assertRaises(InvalidHTMLResponse):
            validate_html_response(
                '<html><title>Just a moment...</title><div id="challenge-platform"></div></html>',
                self.URL,
            )

    def test_retries_empty_response_then_recovers(self):
        good = '<html><main><article>catalogue</article></main></html>'
        base = SequenceFetcher(['', good])
        fetcher = RetryingFetcher(base, retries=1, backoff=0)
        with patch('mts_store_audit_v4.time.sleep'):
            self.assertEqual(fetcher.get(self.URL), good)
        self.assertEqual(base.calls, 2)
        self.assertEqual(fetcher.retries_used, 1)

    def test_retries_interstitial_then_recovers(self):
        blocked = '<html><title>Access denied</title></html>'
        good = '<html><main>ok</main></html>'
        base = SequenceFetcher([blocked, good])
        fetcher = RetryingFetcher(base, retries=1, backoff=0)
        with patch('mts_store_audit_v4.time.sleep'):
            self.assertEqual(fetcher.get(self.URL), good)
        self.assertEqual(base.calls, 2)

    def test_exhausted_empty_response_fails_closed(self):
        base = SequenceFetcher(['', ''])
        fetcher = RetryingFetcher(base, retries=1, backoff=0)
        with patch('mts_store_audit_v4.time.sleep'):
            with self.assertRaises(InvalidHTMLResponse):
                fetcher.get(self.URL)
        self.assertEqual(base.calls, 2)


if __name__ == '__main__':
    unittest.main()
