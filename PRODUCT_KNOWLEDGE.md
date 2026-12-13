# Product knowledge base — stage 1

## Invariants

- Source observations are not canonical products, approved aliases, or procurement matches.
- Preserve source identity, original category/brand/title, explicit variant labels and last observation time.
- Onliner IDs are scoped by section and manufacturer. MobiStore variant IDs are scoped by product ID.
- No category or model allowlist. Tokens use generic Unicode normalization and letter/digit splitting.
- Discovery is literal token containment only, bounded to 100 results. It cannot certify identity.
- No price data in the knowledge table. Do not treat old observations as current offers.
- No deletion based on a partially loaded directory or a missing shop product.
- No additional Onliner HTTP requests. Only directories already requested during the regular sync.
- Existing legacy lookup, Telegram search, procurement and publication remain authoritative and unchanged.
- The separate reference transaction rolls back on failure; worker records the error and continues.

## Deployment and diagnostics

Default enabled on Onliner worker; set `PRODUCT_REFERENCE_ENABLED=0` to skip persistence.
The table and its GIN index are created on the first enabled sync, not bot startup.
`REFERENCE_CATALOG` log and the persisted job summary report per-source observation counts
and duration. Counts represent observations processed in that job, not total distinct global products.
MobiStore data includes unpriced variants. Onliner coverage is limited to already fetched directories.
No independent crawling or supplier parsing at this stage.

## Next stages

1. Category attribute definitions with units, required evidence and source-specific policies.
2. Canonical models and variants linked to observations only after validated evidence.
3. Catalog-driven supplier candidate retrieval in shadow mode; compare against legacy.
4. Scoped and auditable model/attribute aliases, conflict protection and grouped review.
5. Versioned persisted supplier parsing, incremental reprocessing and integration after regression testing.

## Stage 2: browse and draft evidence profiles

- /catalog (private owner/manager): stored counts, source category and brand pages, /catalog query discovery. /menu also links to the catalogue. No supplier pricing or automatic identity decisions.
- /catalog_schema Category: show versioned draft attribute profile. Owner-only replacement syntax: /catalog_schema Category | JSON array of {key,label,kind,unit,required}. kinds: text, number, code, boolean. unit optional for number. Seed profiles are examples, not validated procurement policies; owner overrides are preserved. Unknown categories have no profile by default.
- Schema and seed rows initialized lazily on opening profiles, with an advisory transaction lock and rollback on failure. Every revision is recorded in product_category_profile_history.
- compare_evidence only checks already normalized typed attributes. Extraction, canonical model linking, source-specific evidence policies and actual supplier matching are not connected yet. No changes to existing search behavior or pricing.

## Stage 3 — draft models and variants

Owner opens /catalog → Models and variants → Build. No new Onliner sync or supplier scan. /catalog_models query searches groups, /catalog_model ID shows draft variants. Worker rebuilds automatically after successful reference import unless PRODUCT_DRAFT_ENABLED=0. Rebuild manually after profile edits. Worker stores counts and elapsed time in the job summary; failures do not change legacy matching.

Stable model and variant keys preserve ordered literal model text, brand, category and candidate evidence. Only a single explicit unpaired GB/TB capacity and known literal color in a source label or final parenthesis are extracted when enabled by the category profile. Missing brand/category prevents cross-source grouping. Unknown qualifiers, generations, connectors, codes and labels are preserved. Source links retain observation job and profile revision. Historical groups remain stored; counts use current source links. Identical draft signatures never authorize procurement. Six user examples are diagnostic tests, not approved alias rules. No production search changes.

## Stage 4 — supplier recognition diagnostics

- /catalog_match original supplier title: load active draft model groups into a bounded inverted index once per diagnostic. Rank by model token overlap; preserve missing and additional tokens. Rare words or intersections of common words discover candidates, never numbers alone. No model-specific exceptions. Maximum 600 models scored and eight returned; display up to five. Variant evaluation uses up to 12 stored variants per model, three suggestions, two displayed. Explicit capacity and literal colors are evidence; bare capacity is a hint, unknown SIM, generation, connector and supplier terms require review. No exact or purchase status.
- /catalog → Supplier recognition → Test latest sync (owner only) reads saved rejection/confirmation examples from exact-ID no-price cards, samples up to 120 across category/reason, compares target draft model retrieval in top 1/top 8, persists sample and summary. No supplier scan, no network requests. Targets are legacy catalogue IDs, not ground truth supplier matches; scores are retrieval coverage only. No-model cases without examples are not represented. No production matching, pricing or publication changes.

## Stage 4.1 — recognition v2 and fixed-sample comparison

Weighted corpus-dependent token and adjacent-pair evidence replaces the short-title-biased coverage ranking. Common word postings intersect with all query tokens, not only the four rarest. Two independent model words or a matching compound code can retrieve a longer title for review. Explicit brands are soft ranking evidence only. All candidates still require review; no supplier match or procurement decision changes. Trace records whether the target was absent from postings, filtered, outside the pool, or below top eight; output limitation is separated from pool limitation. Target ID is never used in ranking.

/catalog → Supplier recognition → Replay original v1 test selects the earliest saved version-1 run and reuses its exact case list, even after subsequent Onliner jobs. Paired metrics exclude changed or missing target IDs. The active catalogue is current, not a frozen historic copy; same-case comparison is diagnostic, not a controlled guarantee of model quality or a ground-truth identity benchmark. No full price-list scan.

## Stage 5 — scoped knowledge (diagnostic only)

Owner-only /catalog_rule model_alias | model ID | supplier ID | literal phrase | evidence. Supplier ID 0 explicitly means global. /catalog_rule attribute | model ID | supplier ID | field | literal phrase | canonical value | evidence stores a model-scoped fact. Attribute facts are displayed in diagnostic results; they do not yet alter verification. Model aliases rank an active draft model ahead of lexical candidates only when the exact bounded phrase matches in the authorized supplier scope; multiple distinct learned targets suppress the boost. No variant approval, no price or publication changes. Overlapping exact alias/attribute rules are rejected. Revocation keeps audit history. /catalog_match supplier ID | original name enables supplier-specific knowledge; unscoped commands apply global rules only. Model IDs that are no longer active are ignored.

The learning UI groups saved diagnostic examples by target model and supplier, with source names and original strings. These are hypotheses, never automatically accepted rules. Owner reviews and records evidence, can inspect rules/history or revoke via /catalog_revoke ID. Normal v1 replay stays untrained. Separate test with learning replays the same cases with applicable approved rules; it is not an independent holdout benchmark. v3 ranking reduces allocation of Counter objects and explanations, unions postings instead of counting unused hits. Rounding score to 9 decimals stabilizes ties. Real speed and ranking require another replay; no guarantee of target accuracy.

## Stage 5.1 — Telegram learning Mini App

Uses existing HTTPS domain and server (PRICE_HISTORY_WEBAPP_URL or RAILWAY_PUBLIC_DOMAIN). /catalog opens the learning Web App. Every API verifies Telegram initData with bot token and configured owner/manager access. Managers can label exact saved pairs; only owner can create/revoke rules. Queue is the latest persisted diagnostic run (up to 120 examples), not all procurement failures. Decisions are keyed by supplier, original name, target source ID/title/color/model ID/category; saved atomically with history and optimistic revision check. Pending restores a card without deleting audit. Decisions never create aliases automatically. Owner may separately create a supplier-scoped rule from a positive reviewed pair with explicit evidence; existing conflict checks apply. No bulk approval, pricing, supplier data or publication changes.

## Stage 5.2 — reviewed-pair analytics and proposed aliases

Analytics uses latest decisions (not audit events), with counts by label/category/supplier/legacy reason. Retrieval metrics distinguish human-confirmed same-model pairs from different models; presence in top eight is not exact acceptance. All stored decision counts are shown; detailed analysis is bounded to 5,000 recent decisions, and proposals are disabled above this limit rather than silently ignoring contradictions. Proposed model aliases require at least two distinct reviewed positive supplier strings for the same active draft model and supplier, a shared literal phrase, no conflicting reviewed evidence or overlapping existing rule within the relevant scope. Different draft IDs are conservatively treated as possible ambiguity. Proposals are hypotheses, not manufacturer facts. Owner must verify the phrase and provide evidence; server recomputes proposal under review and rule locks, records supporting exact pairs/revisions in product_knowledge_proposal_history, creates a supplier-scoped diagnostic rule and normal audit atomically. No automatic approval, no variant/color inference or price changes. Revocation of rules remains separate from editing review labels. No new supplier scan or queue expansion yet.

## Stage 5.3 — semantic proposals

Replace longest shared title fragments with a single local difference anchored to the stored model title. Reject literal known titles, missing-only/extra-only fragments, explicit capacities, known colors, generic category/region/technical terms and ambiguous bare numbers in model aliases. Year versus another explicit year/compound label is a model-scoped generation hypothesis, not a processor inference. Color hypotheses require at least two distinct same_variant supplier strings with one explicit known source color and a different known target color; same_model alone, multiple colors, ordinary translations and contradictory labels do not establish color equivalence. Attributes remain diagnostic facts; no price verification changes. Unknown shades, regions, RAM, factory codes and other fields require explicit evidence/manual rules rather than inferred mappings. Proposals grouped by type in Web App, evidence presets with optional comment, owner-only persistent dismissal by versioned proposal ID. Approval still revalidates current support and conflicts under transaction locks, records exact support revisions. No old decisions or rules modified. No mass approval or automatic rule activation.

## Stage 5.4 — human review quality control

Compare explicit, category-aware memory, tablet connectivity, mobile radio, known Samsung factory codes and explicit region labels. Year mismatch is a warning, not proof of differing hardware. Missing and ambiguous values never prove a conflict. Color discrepancy intentionally remains an alias-review question. Read the stored Onliner title for new diagnostic examples; for older ones use current source observation only if the exact scoped ID still links to the same draft model, otherwise use the saved shop title. Current reference is explicitly labeled, not a historical snapshot. Queue shows warnings; server prevents new same_variant labels with detected hard discrepancies, existing labels remain untouched and can be corrected. Such pairs do not support new proposed rules. Analytics separates human same_variant labels into conflict, identity review, delivery >2 days, delivery unknown, commercial stage, and unknown reason, using stored examples only. Counts are pairs, not unique purchase opportunities. No live price/tax verification or full supplier scan. Existing rules not automatically revoked. No production search/pricing changes.

## Stage 6.1 — persistent supplier name discovery index

Opt in on the Onliner worker using SUPPLIER_DISCOVERY_INDEX=1 (default 0). The combined scan uses a versioned literal-name index storing only the exact existing availability.variant output and normalized model-discovery strings. Identical name text can reuse this data across suppliers and CSV replacement; freshness, price, VAT, delivery, learned rules and strict offer_mismatch still use the current offer. The SQL join requires exact original name plus hash and parser fingerprint, never hash alone. Parser implementation changes invalidate previous versions. Missing entries use the existing derivation and are saved in independent transactions of at most 1,000 names; first run is a warm-up, no separate pass. SUPPLIER_INDEX_WRITE_LIMIT defaults to 250,000 new-name attempts per scan (0 disables writes); SUPPLIER_INDEX_MAX_ENTRIES defaults to 2,000,000 total stored names including old versions. A conservative ceiling counts old entries, so rebuilding after saturation may require separate maintenance. Cached data is disposable; do not delete offers to rebuild. No automatic large purge, no changes to import/search paths. Setup and write errors fall back; read setup retries on a fresh connection; the streaming transaction stays open until the cursor is consumed, and real mid-stream database errors still fail a job. Summary records hits, misses, parsed, queued, written, version, setup/write time and errors. A warm index avoids repeated discovery parsing but still streams all fresh offers and runs strict verifier for candidates. Candidate-only SQL and incremental CSV parse reuse remain later stages. Real Railway speed and disk usage need measurement before enabling by default.

### Cursor lifecycle regression (#69)
On a fresh psycopg connection, entering and exiting conn.transaction() around DECLARE commits the transaction and destroys a non-holdable server cursor. Keep the connection context open across DECLARE and FETCH. Only setup errors may fall back on a new connection. CI now runs the same streaming helper on disposable PostgreSQL 16 for cold/warm/legacy scans, setup failure and mid-stream exceptions.

## Stage 6.2 / 7.1 — conservative SQL transport prefilter and live procurement shadow

The existing parser fingerprint and cached names remain unchanged. When the discovery index is active, SUPPLIER_INDEX_SQL_FILTER=1 (default) retains all missing/stale/structurally questionable cache entries, exact availability/pricing model keys, and names whose first normalized token is a necessary prefix-discovery token. Python still checks complete ordered subsequences and strict identity. No offer freshness, price or eligibility policy changes. Set SUPPLIER_INDEX_SQL_FILTER=0 to compare full indexed transport; SUPPLIER_INDEX_WRITE_LIMIT=0 isolates read performance from filling. Filtered hit_pct is measured only among transported eligible rows, not coverage of all offers. No hard claim about elapsed-time improvement before production measurement.

PROCUREMENT_SHADOW_ENABLED=1 (default) evaluates bounded live exact supplier/name pairs from same_variant decisions linked to a current exact catalog card, and scoped active knowledge rules against current no_offer cards. It rejects explicit technical contradictions, unsuitable condition, delivery >2 days and invalid commercial inputs; checks the unchanged strict verifier; optionally tests explicit color-only normalization and reruns the strict verifier. Model/generation aliases remain discovery hints, not authority to replace arbitrary technical tokens. Human-reviewed quotes are separate manual review hypotheses, not exact matches. Results stored in job summary only, never modify legacy rows, supplier counts, publication or pricing. Max 500 reviewed pairs, 20 relevant rules, 50 offers per query, 35s soft deadline with 4s per query timeout. Old missing/current mismatched pairs are counted; no stale prices reused. Summary includes unique target cards and bounded 20 examples, separate from ordinary candidate counts.

## Stage 7.2 — manufacturer technical evidence

Data-driven registry manufacturer_facts + immutable history. Initial documented records in manufacturer_facts_seed.json are inserted once by stable seed key; revocation survives restart. Owner-only /catalog_fact JSON and /catalog_fact_revoke ID; /catalog -> Технические факты производителей displays source links. MANUFACTURER_FACTS_ENABLED=1 by default, 0 bypasses this layer. Facts are scoped to exact parsed category/model base, explicit literal supplier model and selector. Modes: evidence (no rewrite), append (only missing SIM/radio), replace (one exact technical phrase), palette (distinct manufacturer colors). Conflicting alternative rewrites abstain. Original offer price/name never changed. For transformations strict verifier and condition checks run again. manufacturer_verified is shadow only; manufacturer_review is unresolved; explicit palette conflict blocks even previously reviewed pairs. No shortened part number treated as a full SKU. Bounded separate queries across current no_offer cards: up to 24 literal selectors, 50 offers each, 25s soft budget, 4s per query. No index fingerprint changes and no automatic publication. Source URLs are verified for initial seed records; future owner inputs require manual verification, not automatic web trust. Not a complete manufacturer catalogue; other facts/fields can be stored as evidence without changing pricing logic.

## Stage 7.3 — controlled live manufacturer-assisted pricing

MANUFACTURER_FACTS_LIVE=1 by default, 0 retains diagnostics without new prices. Existing shadow discovery budgets still apply, no extra supplier scan. Only live offers that pass the independent raw and enriched checks and unchanged strict verifier WITHOUT a learned color rewrite can populate no_offer rows. Missing or contradictory explicit fields are not replaced. Full original quote + exact fact IDs, values and sources are retained. Current review groups, publication authorization, category gates and old-device rules remain unchanged. No promotion of unresolved productId, duplicate productId, existing listing or already priced rows. The new quotes are checked again using the identical verifier at administrator approval and publication; revoked evidence, stale quote, unavailable delivery or changed price blocks. The previous manual decision states are not reset. No automated PATCH. Diagnostic unresolved variants are shown without a purchase quote. Independent conflict counts are pair counts, not unique cards. This is a bounded first live stage, not universal catalog identity.
