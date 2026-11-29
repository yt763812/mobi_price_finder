"""Adaptive response inspection and bounded recovery for MTS HTML pages."""
import hashlib
import re
import time
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from scrapers.mts_crawl import PaginationLinks, page_number


_BLOCK_MARKERS = (
    "captcha", "cloudflare", "access denied", "verify you are human",
    "checking your browser", "доступ ограничен", "проверка браузера",
    "подтвердите, что вы не робот",
)


def inspect_catalogue_response(html, page_url, catalogue_url):
    """Inspect a response without inferring products or prices from arbitrary text."""
    raw = html if isinstance(html, str) else str(html or "")
    soup = BeautifulSoup(raw, "lxml")
    text = " ".join(soup.stripped_strings)
    lowered = text.casefold()
    blocked_marker = next((marker for marker in _BLOCK_MARKERS if marker in lowered), None)

    match = re.search(
        r"Показано\s*1\s*[–—-]\s*(\d+)\s*из\s*(\d+)",
        text,
        re.IGNORECASE,
    )
    advertised_range = None
    if match:
        page_size, total = map(int, match.groups())
        if page_size > 0 and total >= page_size:
            advertised_range = (page_size, total)

    links = PaginationLinks()
    links.feed(raw)
    linked_pages = sorted({
        number
        for href in links.hrefs
        if (number := page_number(urljoin(page_url, href), catalogue_url))
    })
    encoded = raw.encode("utf-8", errors="replace")
    return {
        "html_bytes": len(encoded),
        "fingerprint": hashlib.sha256(encoded).hexdigest()[:16],
        "title": soup.title.get_text(" ", strip=True)[:160] if soup.title else "",
        "advertised_range": advertised_range,
        "linked_pages": linked_pages,
        "blocked": blocked_marker is not None,
        "blocked_marker": blocked_marker,
        "has_html_document": bool(soup.find("html")),
    }


def fetch_catalogue_page(fetcher, url, catalogue_url, retries=2, backoff=1.5):
    """Retry HTTP-200 challenge/error pages; never parse them as an empty catalogue."""
    last_diagnostics = None
    for attempt in range(retries + 1):
        html = fetcher.get(url)
        diagnostics = inspect_catalogue_response(html, url, catalogue_url)
        if not diagnostics["blocked"]:
            return html, diagnostics
        last_diagnostics = diagnostics
        if attempt < retries:
            pause = min(12.0, backoff * (2 ** attempt))
            print(
                f"MTS_ADAPTIVE_RETRY url={url} attempt={attempt + 1}/{retries} "
                f"marker={diagnostics['blocked_marker']} sleep={pause:g}s",
                flush=True,
            )
            time.sleep(pause)
    raise RuntimeError(
        "MTS returned an anti-bot/challenge page after adaptive retries "
        f"(marker={last_diagnostics['blocked_marker']}, "
        f"fingerprint={last_diagnostics['fingerprint']}, "
        f"title={last_diagnostics['title']!r})"
    )
