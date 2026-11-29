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


def inspect_unparsed_catalogue_page(html, page_url, max_candidates=8):
    """Collect compact DOM evidence when a catalogue page has no parsed cards.

    This is diagnostic only: it never promotes links to products or prices.
    Candidate URLs are restricted to the MTS host and product-like paths.
    """
    from urllib.parse import urlsplit

    raw = html if isinstance(html, str) else str(html or "")
    soup = BeautifulSoup(raw, "lxml")
    main = soup.select_one("main") or soup.select_one('[role="main"]') or soup
    preorder_re = re.compile(r"предзаказ|предзаказать|ожидается|скоро в продаже", re.I)
    purchase_re = re.compile(r"купить|в корзину|добавить|заказать", re.I)

    candidates = []
    product_like_link_count = 0
    for anchor in main.select("a[href]"):
        href = anchor.get("href", "")
        absolute = urljoin(page_url, href)
        parsed = urlsplit(absolute)
        root = urlsplit(page_url)
        parts = [part for part in parsed.path.split("/") if part]
        if (parsed.scheme != "https" or parsed.hostname != "shop.mts.by"
                or parsed.hostname != root.hostname or parsed.query or parsed.fragment
                or len(parts) < 3):
            continue

        product_like_link_count += 1
        anchor_label = " ".join(anchor.get_text(" ", strip=True).split())
        if len(anchor_label) > 180:
            anchor_label = anchor_label[:177] + "..."
        chain = []
        node = anchor
        for _ in range(6):
            if node is None or node is main or node.name in ("body", "html"):
                break
            node_text = " ".join(node.get_text(" ", strip=True).split())
            attrs = {}
            for key in ("class", "id", "role", "aria-label", "title",
                        "data-testid", "data-availability", "data-status",
                        "data-action"):
                value = node.get(key)
                if value:
                    attrs[key] = value if isinstance(value, str) else " ".join(value)
            chain.append({
                "tag": node.name,
                "attrs": attrs,
                "text": node_text[:240],
                "preorder_marker": bool(preorder_re.search(node_text + " " + " ".join(map(str, attrs.values())))),
                "purchase_marker": bool(purchase_re.search(node_text + " " + " ".join(map(str, attrs.values())))),
            })
            node = node.parent

        candidates.append({
            "url": absolute,
            "anchor_text": anchor_label,
            "anchor_title": (anchor.get("title") or anchor.get("aria-label") or "")[:160],
            "ancestor_chain": chain,
        })
        if len(candidates) >= max_candidates:
            break

    preorder_nodes = []
    for node in main.find_all(["button", "a", "span", "div", "p", "strong"]):
        attrs = " ".join(str(node.get(key, "")) for key in (
            "aria-label", "title", "data-availability", "data-status", "data-action"
        ))
        label = " ".join(node.get_text(" ", strip=True).split())
        if preorder_re.search(label + " " + attrs):
            preorder_nodes.append({
                "tag": node.name,
                "class": " ".join(node.get("class", []))[:160],
                "label": (label or attrs)[:180],
            })
            if len(preorder_nodes) >= 8:
                break

    json_scripts = []
    for script in soup.find_all("script"):
        script_type = str(script.get("type", "")).lower()
        script_id = str(script.get("id", ""))
        if "json" in script_type or "state" in script_id.lower() or "product" in script_id.lower():
            body = script.string or script.get_text(" ", strip=True)
            if body:
                json_scripts.append({
                    "type": script_type[:80],
                    "id": script_id[:80],
                    "bytes": len(body.encode("utf-8", errors="replace")),
                    "mentions_product": bool(re.search(r"product|товар|sku|offer", body, re.I)),
                    "mentions_preorder": bool(preorder_re.search(body)),
                })
            if len(json_scripts) >= 8:
                break

    title = soup.title.get_text(" ", strip=True)[:160] if soup.title else ""
    main_text = " ".join(main.stripped_strings)
    return {
        "title": title,
        "main_text_excerpt": main_text[:500],
        "anchor_count": len(main.select("a[href]")),
        "product_like_link_count": product_like_link_count,
        "product_like_links": candidates,
        "preorder_marker_nodes": preorder_nodes,
        "json_state_scripts": json_scripts,
    }
