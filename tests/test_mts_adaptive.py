import unittest
from unittest.mock import patch

from scrapers.mts_adaptive import inspect_catalogue_response, fetch_catalogue_page

BASE = "https://shop.mts.by/phones/"


class Fetcher:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, url):
        self.calls += 1
        response = self.responses[min(self.calls - 1, len(self.responses) - 1)]
        if isinstance(response, Exception):
            raise response
        return response


class AdaptiveMtsTests(unittest.TestCase):
    def test_extracts_count_and_same_catalogue_pagination(self):
        html = """<html><head><title>Phones</title></head><body>
        <div>Показано <b>1</b>–<span>12</span> из <strong>546</strong></div>
        <a href="?page=2">Следующая</a>
        <a href="https://evil.example/?page=99">external</a>
        </body></html>"""
        result = inspect_catalogue_response(html, BASE, BASE)
        self.assertEqual(result["advertised_range"], (12, 546))
        self.assertEqual(result["linked_pages"], [2])
        self.assertFalse(result["blocked"])
        self.assertTrue(result["fingerprint"])

    def test_detects_challenge(self):
        result = inspect_catalogue_response(
            "<html><title>Access denied</title><body>Checking your browser</body></html>",
            BASE, BASE,
        )
        self.assertTrue(result["blocked"])

    @patch("scrapers.mts_adaptive.time.sleep")
    def test_retries_challenge_then_recovers(self, sleep):
        blocked = "<html><body>Checking your browser</body></html>"
        healthy = "<html><body>Показано 1–12 из 12</body></html>"
        fetcher = Fetcher([blocked, healthy])
        html, diagnostics = fetch_catalogue_page(fetcher, BASE, BASE)
        self.assertEqual(html, healthy)
        self.assertFalse(diagnostics["blocked"])
        self.assertEqual(fetcher.calls, 2)
        sleep.assert_called_once()

    @patch("scrapers.mts_adaptive.time.sleep")
    def test_fails_closed_after_retries(self, sleep):
        fetcher = Fetcher(["<html>Access denied</html>"])
        with self.assertRaisesRegex(RuntimeError, "challenge page"):
            fetch_catalogue_page(fetcher, BASE, BASE, retries=1)
        self.assertEqual(fetcher.calls, 2)


if __name__ == "__main__":
    unittest.main()
