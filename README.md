# Mobi Price Finder — web catalog integration (experimental foundation)

This is an **additive prototype**, not a claim that four complete catalogue scrapers are working.

## Tested scope
- JSON-LD `Product` / `Offer` extractor and unit tests.
- Separate PostgreSQL tables (`web_offers`, `web_price_history`, `web_scrape_runs`).
- No changes to the current `suppliers` / `offers` tables or bot.
- No deletion of prices due to partial crawls.
- Known category entry points for A1 and MTS; DNS/NSV require verification.

## Run
Copy `scrapers/` and `scrape_cli.py` alongside `bot.py`. Your project's existing psycopg dependency is sufficient.

```bash
python -m unittest discover -s tests -v
python scrape_cli.py --shop mts --category smartphones --dry-run
DATABASE_URL=... python scrape_cli.py --shop mts --category smartphones
```

**Important:** The CLI reads only the first catalogue page; if there is no JSON-LD with complete full-purchase BYN price it exits without writing. It does not infer prices from installment amounts. The script deliberately does not paginate, classify promotional conditions, or merge into Telegram search until site-specific extraction can be validated. Never schedule it as a reliable two-daily full catalogue updater in its current state.

## Next integration tasks
1. Validate current `robots.txt`, category URLs, site terms and actual HTML responses on deployment host.
2. Implement site-specific extractors (including full buy-now prices, promotional conditions, availability and product variants).
3. Discover and exhaust safe pagination; check count/completeness before replacing any catalogue snapshot.
4. Extend the bot search layer to join normalized online prices with supplier offers (distinguish public retail / B2B-verified).
5. Add bounded scheduler (twice daily), failed-run logging and monitoring.
6. DNS and NSV category routes need concrete confirmation before enablement.

## Onlíner review: MobiStore REST API source

The Onlíner comparison worker now uses the MobiStore REST API by default instead of browser-based catalog scraping.

Set these variables on the **Worker service** (never commit the API key):

```env
MOBISTORE_API_KEY=<API key issued by MobiStore>
MOBISTORE_SOURCE=api
```

The importer requests `https://mobistore.by/rest/products` with `count=100`, `visible=1`, and sequential `page` values, using the `X-Api-Key` header. It exhausts every advertised page and checks the final unique product count against the API pagination metadata before returning a catalog.

Only positive `variants[].priceNal` values are used. `priceBeznal` is intentionally ignored; `0.00`, `null`, and invalid cash prices are excluded. Each priced variant becomes a legacy-compatible comparison row with its product/variant IDs recorded in the price provenance. The existing Onlíner matching, review workflow, and publication-disabled behavior remain unchanged.

Failures, duplicate product IDs, inconsistent pagination, missing required product fields, or conflicting prices fail the job closed; an incomplete snapshot is not sent to administrator review.

The previous browser parser remains available only as an explicit temporary fallback with `MOBISTORE_SOURCE=web`. API mode is the default; a missing/invalid API key does not silently fall back to scraping.

Run importer unit tests with:

```bash
python -m unittest onliner.test_mobistore_api -v
```

### Onliner review queue lifecycle

Each new Onliner sync starts a fresh review session. When a new job is successfully enqueued, the previous session's pending candidates and decision records are cleared in the same database transaction. The review queue therefore contains only positions from the current sync; candidate totals are not cumulative across sessions. The completion notification reports Onliner position count, MobiStore product-card count, priced MobiStore variants, and current-session candidate/review counts.
