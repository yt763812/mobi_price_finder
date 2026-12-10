"""Read-only MobiStore REST API importer for the Onliner comparison pipeline.

The API is the default source. It returns one row per priced product variant,
using priceNal (cash price) only. A partial or inconsistent pagination snapshot
fails closed and is never passed to the approval queue.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import requests

log = logging.getLogger(__name__)

API_URL = "https://mobistore.by/rest/products"
DEFAULT_COUNT = 100
REQUEST_TIMEOUT = (10, 45)
MAX_ATTEMPTS = 3
HEADERS = {"Accept": "application/json"}


def _positive_price(value: Any) -> float | None:
    """Return a positive cash price; zero, null, malformed and negative values are unavailable."""
    if value is None or isinstance(value, bool):
        return None
    try:
        price = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not price.is_finite() or price <= 0:
        return None
    return float(price)


def _as_int(value: Any, field: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise RuntimeError(f"MobiStore API: некорректное поле pagination.{field}: {value!r}")
    if result < 0:
        raise RuntimeError(f"MobiStore API: отрицательное поле pagination.{field}: {value!r}")
    return result


def product_rows(product: dict[str, Any], fetched_at: str) -> tuple[list[list[Any]], int, int]:
    """Convert one API product to legacy comparison rows.

    Legacy row shape: category, model, color, price, price provenance, export time.
    Returns rows, priced variant count, skipped-unpriced variant count.
    """
    product_id = str(product.get("id") or "").strip()
    name = str(product.get("name") or "").strip()
    brand = str(product.get("brand_name") or "").strip()
    # API product names sometimes omit the brand. Preserve known Xiaomi sub-brands.
    if brand and not name.casefold().startswith(brand.casefold() + " "):
        is_xiaomi_subbrand = brand.casefold() == "xiaomi" and name.casefold().startswith(
            ("amazfit ", "poco ", "redmi ")
        )
        if not is_xiaomi_subbrand:
            name = f"{brand} {name}"
    category = str(product.get("category_name") or "").strip()
    if not product_id or not name or not category:
        raise RuntimeError(
            "MobiStore API: товар без обязательного id/name/category_name "
            f"(product key={product.get('_api_key')!r})"
        )

    variants = product.get("variants")
    if not isinstance(variants, dict):
        raise RuntimeError(f"MobiStore API: variants товара {product_id} имеет неверный формат")

    rows: list[list[Any]] = []
    priced_variants = 0
    skipped_unpriced = 0
    for variant_key, variant in variants.items():
        if not isinstance(variant, dict):
            raise RuntimeError(f"MobiStore API: вариант {variant_key} товара {product_id} имеет неверный формат")
        variant_id = str(variant.get("id") or variant_key).strip()
        variant_product_id = str(variant.get("productId") or product_id).strip()
        if variant_product_id != product_id:
            raise RuntimeError(
                f"MobiStore API: variant {variant_id} привязан к productId={variant_product_id}, "
                f"ожидался {product_id}"
            )

        price = _positive_price(variant.get("priceNal"))
        if price is None:
            skipped_unpriced += 1
            continue

        color = str(variant.get("name") or "").strip()
        provenance = f"API MobiStore priceNal (наличными); productId={product_id}; variantId={variant_id}"
        rows.append([category, name, color, price, provenance, fetched_at])
        priced_variants += 1

    return rows, priced_variants, skipped_unpriced


def _request_page(session: requests.Session, api_key: str, page: int, count: int, deadline=None) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        remaining=deadline-time.monotonic() if deadline is not None else None
        if remaining is not None and remaining<=0:
            raise RuntimeError(f"MobiStore API: превышен лимит времени загрузки (страница {page})")
        timeout=REQUEST_TIMEOUT if remaining is None else tuple(min(t,max(0.1,remaining/2)) for t in REQUEST_TIMEOUT)
        log.info("MobiStore API requesting page %s, attempt %s/%s",page,attempt,MAX_ATTEMPTS)
        try:
            response = session.get(
                API_URL,
                params={"count": count, "page": page, "visible": 1},
                headers={**HEADERS, "X-Api-Key": api_key},
                timeout=timeout,
            )
            if response.status_code == 429 or response.status_code >= 500:
                response.raise_for_status()
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise RuntimeError(f"MobiStore API: страница {page} вернула не JSON-объект")
            return payload
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt < MAX_ATTEMPTS:
                delay = min(2 ** (attempt - 1), 4)
                log.warning(
                    "MobiStore API page %s failed (attempt %s/%s): %s; retry in %ss",
                    page, attempt, MAX_ATTEMPTS, str(exc)[:200], delay,
                )
                time.sleep(delay)
    raise RuntimeError(
        f"MobiStore API: не удалось получить страницу {page} после {MAX_ATTEMPTS} попыток: "
        f"{str(last_error)[:300]}"
    )


def deduplicate_rows(rows):
    """Keep the lowest observed cash price for identical comparison keys."""
    unique = {}
    duplicate_rows = 0
    price_conflicts = 0
    for row in rows:
        key = tuple(str(value or "").casefold().strip() for value in row[:3])
        previous = unique.get(key)
        if previous is None:
            unique[key] = row
            continue
        duplicate_rows += 1
        if previous[3] != row[3]:
            price_conflicts += 1
            log.warning(
                "MOBISTORE_DUPLICATE_PRICE category=%s model=%s color=%s "
                "price_a=%s source_a=%s price_b=%s source_b=%s selected=%s",
                *row[:3], previous[3], previous[4], row[3], row[4],
                min(previous[3], row[3]),
            )
        if row[3] < previous[3]:
            unique[key] = row
    return list(unique.values()), duplicate_rows, price_conflicts


def collect_catalog(*, count: int = DEFAULT_COUNT, progress=None, max_seconds=600) -> dict[str, Any]:
    """Fetch and validate every visible API page; return the legacy catalog contract."""
    api_key = os.getenv("MOBISTORE_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "Не задан MOBISTORE_API_KEY. Добавь API key MobiStore в переменные окружения сервиса Worker."
        )
    if count < 1 or count > 100:
        raise ValueError("MobiStore API: count должен быть от 1 до 100")

    fetched_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    products_by_id: dict[str, dict[str, Any]] = {}
    expected_pages: int | None = None
    expected_products: int | None = None

    deadline=time.monotonic()+max_seconds
    with requests.Session() as session:
        page = 1
        while True:
            if progress:progress(page,expected_pages)
            payload = _request_page(session, api_key, page, count, deadline)
            if time.monotonic()>deadline:
                raise RuntimeError(f'MobiStore API: превышен лимит времени загрузки (страница {page})')
            pagination = payload.get("pagination")
            products = payload.get("products")
            if not isinstance(pagination, dict) or not isinstance(products, dict):
                raise RuntimeError(f"MobiStore API: страница {page} не содержит pagination/products объектов")

            response_page = _as_int(pagination.get("page"), "page")
            pages_count = _as_int(pagination.get("pages_count"), "pages_count")
            products_count = _as_int(pagination.get("producs_count", pagination.get("products_count")), "producs_count")
            if response_page != page:
                raise RuntimeError(
                    f"MobiStore API: запрошена страница {page}, API вернул страницу {response_page}"
                )
            if pages_count < 1:
                raise RuntimeError("MobiStore API: pages_count должен быть не меньше 1")

            if expected_pages is None:
                expected_pages, expected_products = pages_count, products_count
                log.info(
                    "MobiStore API pagination: %s pages, %s advertised products, count=%s",
                    expected_pages, expected_products, count,
                )
            elif pages_count != expected_pages or products_count != expected_products:
                raise RuntimeError(
                    "MobiStore API: метаданные пагинации изменились во время выгрузки "
                    f"(page {page}: pages={pages_count}, products={products_count}; "
                    f"initial: pages={expected_pages}, products={expected_products})"
                )

            if not products and expected_products:
                raise RuntimeError(f"MobiStore API: пустая страница {page} из {expected_pages}")

            for api_key_id, product in products.items():
                if not isinstance(product, dict):
                    raise RuntimeError(f"MobiStore API: карточка {api_key_id} имеет неверный формат")
                product_id = str(product.get("id") or api_key_id).strip()
                if not product_id:
                    raise RuntimeError(f"MobiStore API: карточка без ID на странице {page}")
                if product_id in products_by_id:
                    raise RuntimeError(f"MobiStore API: дублирующийся productId {product_id} в пагинации")
                normalized = dict(product)
                normalized["_api_key"] = str(api_key_id)
                products_by_id[product_id] = normalized

            log.info(
                "MobiStore API page %s/%s: %s products (total fetched %s/%s)",
                page, expected_pages, len(products), len(products_by_id), expected_products,
            )
            if page >= expected_pages:
                break
            page += 1

    actual_products = len(products_by_id)
    if expected_products is None or actual_products != expected_products:
        raise RuntimeError(
            f"MobiStore API: неполная выгрузка — получено {actual_products}, "
            f"API объявил {expected_products}"
        )

    from reference_catalog import mobistore_records
    reference_records = []
    rows: list[list[Any]] = []
    priced_products = 0
    priced_variants = 0
    skipped_unpriced_variants = 0
    for product in products_by_id.values():
        product_result, priced_count, skipped_count = product_rows(product, fetched_at)
        # Reference data is independent of price and comparison deduplication.
        try:
            reference_records.extend(mobistore_records(product))
        except (ValueError,TypeError,KeyError) as exc:
            log.warning('Reference observation skipped: %s',type(exc).__name__)
        rows.extend(product_result)
        priced_variants += priced_count
        skipped_unpriced_variants += skipped_count
        if priced_count:
            priced_products += 1

    # Preserve the legacy worker contract: only products that yielded at least one
    # positive, explicitly supplied price count as priced and processed.
    final_rows, duplicate_rows, price_conflicts = deduplicate_rows(rows)
    if not final_rows or priced_products == 0:
        raise RuntimeError("MobiStore API: не найдено ни одного варианта с положительной priceNal")

    log.info(
        "MobiStore API complete: products=%s priced_products=%s variants_priced=%s "
        "variants_without_cash_price=%s output_rows=%s",
        actual_products, priced_products, priced_variants, skipped_unpriced_variants, len(final_rows),
    )
    log.info("MOBISTORE_DUPLICATE_SUMMARY duplicate_rows=%s price_conflicts=%s", duplicate_rows, price_conflicts)
    return {
        "rows": final_rows,
        "reference_records": reference_records,
        "products_discovered": actual_products,
        "products_priced": priced_products,
        "products_processed": priced_products,
        "problems": 0,
        "api_pages": expected_pages,
        "api_variants_priced": priced_variants,
        "api_variants_skipped_no_price": skipped_unpriced_variants,
        "api_duplicate_rows": duplicate_rows,
        "api_duplicate_price_conflicts": price_conflicts,
        "source": "mobistore_rest_api",
    }
