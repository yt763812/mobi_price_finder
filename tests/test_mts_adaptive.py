import unittest
from unittest.mock import patch

from scrapers.mts_adaptive import (\n    inspect_catalogue_response, fetch_catalogue_page,\n    inspect_unparsed_catalogue_page,\n)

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


    def test_forensic_diagnostics_capture_product_links_and_preorder_dom(self):
        html = """<html><head><title>For home</title></head><body><main>
          <section class="catalog-tile" data-status="preorder">
            <a href="/for-home/kitchen/device-model-x/">
              <img src="/x.jpg" alt="Умное устройство модель X">
            </a>
            <div class="availability"><span aria-label="Оформить предзаказ">
              Предзаказ
            </span></div>
          </section>
          <script type="application/ld+json">{"@type":"Product","name":"Device X"}</script>
          <a href="?page=18">18</a>
        </main></body></html>"""
        result = inspect_unparsed_catalogue_page(html, "https://shop.mts.by/for-home/?page=17")
        self.assertEqual(result["title"], "For home")
        self.assertEqual(result["product_like_link_count"], 1)
        self.assertIn("/for-home/kitchen/device-model-x/", result["product_like_links"][0]["url"])
        self.assertTrue(result["product_like_links"][0]["ancestor_chain"][0]["preorder_marker"]
                        or any(x["preorder_marker"]
                               for x in result["product_like_links"][0]["ancestor_chain"]))
        self.assertTrue(result["preorder_marker_nodes"])
        self.assertTrue(result["json_state_scripts"])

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
