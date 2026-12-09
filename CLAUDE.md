# CLAUDE.md - Project Instructions for Claude Code

> **Purpose**: Make AI agents productive fast in this Python/Poetry project that collects metadata, acquires and verifies PDFs through ordered fallbacks, stores state in DuckDB, and builds a searchable research wiki.

## Quick Start Commands

```bash
# Common workflow (see Makefile for full target list)
make update           # collect --force for current year (fast, detects new papers)
make enrich-year      # enrich missing abstracts for current year (run after update)
make update YEAR=2024 # target a specific year

# Install dependencies
poetry install

# Initialize database and FTS indexes
poetry run cite-hustle init

# Check project status
poetry run cite-hustle status

# Run tests
poetry run pytest

# Lint/format
poetry run black src/
poetry run ruff check src/
```

## Project Architecture

```
cite-hustle/
├── src/cite_hustle/
│   ├── cli/commands.py        # CLI entrypoint (Click) - all subcommands here
│   ├── config.py              # Settings (pydantic-settings), env vars CITE_HUSTLE_*
│   ├── matching.py            # Shared fuzzy title/author matching helpers
│   ├── front_matter.py        # Front-matter rule set (collector filter, cleanup, dashboard)
│   ├── duplicates.py          # Duplicate-DOI rule (merge-duplicates): pages, authors, CrossRef aliases
│   ├── abstract_check.py      # Abstract-vs-PDF check and junk-abstract rules (verify/repair-abstracts)
│   ├── dashboard_html.py      # Self-contained HTML dashboard (reports/dashboard.html)
│   ├── paths.py               # Portable $HOME/... path conversion for DB-stored paths
│   ├── acquire.py             # Ordered fallback/institutional acquisition orchestration
│   ├── pdfgrabba_export.py    # One-way terminal Elsevier manifest bridge
│   ├── pdfgrabba_import.py    # Completed pdfgrabba files -> pending pdf_files rows
│   ├── verifier.py            # PDFVerifier: checks PDFs match article metadata
│   ├── pipeline.py            # Pipeline profiles, preflight guards, run reports
│   ├── database/
│   │   ├── models.py          # DatabaseManager, schema, FTS index creation
│   │   └── repository.py      # ArticleRepository - single gateway for all DB I/O
│   ├── wiki/
│   │   ├── bridge.py          # DuckDB -> manifest -> process-paper subprocess -> reconcile
│   │   └── indexes.py         # Auto-generated wiki index pages (journal/year/topics)
│   └── collectors/
│       ├── journals.py        # Journal registry (source of truth; run `cite-hustle journals`)
│       ├── metadata.py        # CrossRef API collector
│       ├── ssrn_scraper.py    # Visible SeleniumBase-UC SSRN search + abstracts
│       ├── selenium_pdf_downloader.py  # Visible SeleniumBase-UC SSRN downloads
│       ├── openalex_enricher.py        # OpenAlex API enricher (async, fetches missing abstracts)
│       ├── abstract_sources.py         # CrossRef cache / Semantic Scholar / NBER abstract sources
│       ├── fallback_resolvers.py       # OA/NBER/arXiv PDF resolvers (post-SSRN fallback)
│       ├── http_pdf_downloader.py      # Plain HTTP PDF download for fallback sources
│       ├── institutional.py            # Plain-Selenium authenticated EZproxy downloads
│       ├── publisher_pdf.py            # Publisher URL/PDF-link extraction helpers
│       └── pdf_downloader.py  # Legacy HTTP downloader (usually blocked by Cloudflare)
├── deploy/                    # Runner deployment (doctor.sh, Linux + macOS checklists, launchd)
├── scripts/
│   ├── reset_failed_scrapes.py      # Reset failed SSRN scrapes for retry
│   ├── cleanup_bad_ssrn_html.py     # Remove Cloudflare challenge HTML artifacts
├── pyproject.toml             # Poetry config, dependencies, scripts
├── CLI-CHEATSHEET.md          # Complete CLI reference
└── README.md                  # User documentation
```

### Key Components

| Component | Location | Purpose |
|-----------|----------|---------|
| CLI | `cli/commands.py` | Click-based CLI; creates `DatabaseManager`, passes `ArticleRepository` to collectors |
| Config | `config.py` | `Settings` class from pydantic-settings; storage at `$HOME/Dropbox/Github Data/cite-hustle/` |
| Schema | `database/models.py` | Core, PDF, wiki, pipeline-run, and FTS schema |
| Repository | `database/repository.py` | All DB operations: `insert_article`, `insert_ssrn_page`, `update_pdf_info`, `log_processing` |
| CrossRef | `collectors/metadata.py` | `MetadataCollector` fetches article metadata from the CrossRef REST API (httpx, cursor paging) |
| SSRN Scraper | `collectors/ssrn_scraper.py` | `SSRNScraper` searches SSRN and extracts abstracts with visible SeleniumBase UC |
| PDF Download | `collectors/selenium_pdf_downloader.py` | `SeleniumPDFDownloader` downloads SSRN PDFs with visible SeleniumBase UC |
| OpenAlex | `collectors/openalex_enricher.py` | `OpenAlexEnricher` fetches missing abstracts via OpenAlex API (async) |
| Fallback PDFs | `collectors/fallback_resolvers.py` | `OAResolver`/`NBERResolver`/`ArXivResolver` find PDFs when SSRN fails |
| PDF Verifier | `verifier.py` | `PDFVerifier` checks PDF matches metadata; quarantines mismatches |
| Wiki Bridge | `wiki/bridge.py` | `WikiBridge` runs verified PDFs through the process-paper skill (subprocess), or hands them to a wiki worker (`handoff`) |
| Pipeline | `pipeline.py` | Profiles, Dropbox/DB preflight guards, lockfile, markdown run reports |

## Storage Conventions

**Default paths** (relative to `Settings.dropbox_base` = `$HOME/Dropbox/Github Data/cite-hustle/`):

| Type | Path | Notes |
|------|------|-------|
| Database | `DB/articles.duckdb` | DuckDB with FTS extension |
| PDFs | `pdfs/` | Downloaded PDF files |
| HTML | `ssrn_html/` | Saved SSRN page HTML |
| Cache | `cache/` | CrossRef API response cache |

**Path portability**: Paths stored in DB use `$HOME/...` format (see `SSRNScraper._convert_to_portable_path`). Never store machine-specific absolute paths.

**Large blobs**: HTML content is saved to disk; DB stores only the file path + status flags.

## CLI Commands Reference

```bash
# Database initialization
poetry run cite-hustle init

# Collect metadata from CrossRef
poetry run cite-hustle collect --field accounting --year-start 2023 --year-end 2024
poetry run cite-hustle collect --field all --year-start 2024 --skip-fts-rebuild

# Force re-fetch (clears cache and bypasses "already in DB" check)
poetry run cite-hustle collect --field all --year-start 2024 --year-end 2025 --force

# Parallel fetch (faster but risks CrossRef rate limits)
poetry run cite-hustle collect --field all --year-start 2024 --parallel

# Scrape SSRN for abstracts
poetry run cite-hustle scrape --limit 50 --threshold 85
poetry run cite-hustle scrape --no-headless  # Show browser for debugging

# Download SSRN PDFs (visible SeleniumBase UC; HTTP is blocked by Cloudflare)
poetry run cite-hustle download --limit 20
poetry run cite-hustle download --no-headless --limit 5  # Watch a smoke batch

# Search articles (uses BM25 full-text search)
poetry run cite-hustle search "earnings management"
poetry run cite-hustle search "Smith" --author

# Enrich missing abstracts from OpenAlex (async, no browser needed)
poetry run cite-hustle enrich-openalex --limit 200
poetry run cite-hustle enrich-openalex --year-start 2020 --year-end 2024   # 50 DOIs per request
poetry run cite-hustle enrich-openalex --force --skip-fts-rebuild

# More abstract sources: CrossRef cache (no API), Semantic Scholar batch, NBER landing pages
poetry run cite-hustle enrich-abstracts
poetry run cite-hustle enrich-abstracts --source s2 --year-start 2020

# Fallback PDF resolution (after SSRN fails: OpenAlex OA -> NBER -> arXiv)
poetry run cite-hustle resolve-fallbacks --limit 200
poetry run cite-hustle resolve-fallbacks --sources oa --recheck-days 90
# --recheck-days governs no_match/downloaded rows only; status='error' rows
# (e.g. transient failures) re-enter the pool after CITE_HUSTLE_ERROR_RECHECK_DAYS (2) instead

# Verify downloaded PDFs match their article metadata (quarantines mismatches)
poetry run cite-hustle verify-pdfs
poetry run cite-hustle verify-pdfs --no-llm          # deterministic only
poetry run cite-hustle verify-pdfs --rerun-uncertain # re-check gray-zone PDFs

# Does each abstract belong to its paper? Compared with the verified PDF; flags, never changes
poetry run cite-hustle verify-abstracts            # part of make verify and the pipeline verify stage
poetry run cite-hustle repair-abstracts            # SSRN page text/placeholders: dry run, then --apply
poetry run cite-hustle cross-check-abstracts       # SSRN/NBER abstracts vs DOI-exact ones; mismatches replaced on --apply
                                                   # the pipeline verify stage runs it with --apply --no-backup, before verify-abstracts

# Wiki ingestion (deep summaries via process-paper; needs OLLAMA_API_KEY)
poetry run cite-hustle wiki-ingest --limit 10
poetry run cite-hustle wiki-ingest --dry-run
poetry run cite-hustle wiki-index                    # regenerate index pages only
poetry run cite-hustle wiki-ingest --handoff         # split mode: record worker pages, hand over the rest
poetry run cite-hustle wiki-work                     # on the worker (no DB): process-paper over the manifest

# Unattended pipeline (used by launchd on the runner laptop; see deploy/README.md)
poetry run cite-hustle pipeline --profile monthly
poetry run cite-hustle pipeline --profile incremental
poetry run cite-hustle pipeline --stages verify,ingest,index,fts

# Per-DOI acquisition (metadata -> OA/NBER/arXiv fallbacks -> EZproxy institutional -> verify)
poetry run cite-hustle get 10.1234/example.doi              # runner-only, takes the write lock
poetry run cite-hustle get 10.1234/example.doi --no-institutional --no-verify

# Queue a DOI from any machine (never opens the DB); runner drains it via the pipeline
poetry run cite-hustle request 10.1234/example.doi --note "for lit review"
poetry run cite-hustle process-requests   # runner-only: drain requests.jsonl manually

# EZproxy institutional PDF resolution (after SSRN + OA/NBER/arXiv fallbacks failed)
poetry run cite-hustle institutional --limit 50 --delay 10
poetry run cite-hustle login              # one-time headful ERNA/EZproxy login; rerun on session_expired

# Read-only handoff of terminal Elsevier residuals to pdfgrabba
poetry run cite-hustle export-pdfgrabba \
  --manifest /absolute/path/to/download_manifest.json --dry-run

# Runner-only return of completed pdfgrabba files into verification/wiki ingestion
poetry run cite-hustle import-pdfgrabba \
  --manifest "$HOME/Dropbox/Github Data/cite-hustle/pdfs/download_manifest.json" --dry-run

# Utilities
poetry run cite-hustle status          # Database statistics
poetry run cite-hustle dashboard       # Dashboard overview (journals, coverage, recent activity)
poetry run cite-hustle journals        # List supported journals
poetry run cite-hustle sample          # Show sample articles
poetry run cite-hustle rebuild-fts     # Rebuild FTS indexes
```

## Project-Specific Patterns

### Database Access Pattern
Always use `ArticleRepository` for DB I/O - never execute raw SQL outside the repository:

```python
from cite_hustle.database.models import DatabaseManager
from cite_hustle.database.repository import ArticleRepository
from cite_hustle.config import settings

db = DatabaseManager(settings.db_path)
db.connect()
repo = ArticleRepository(db)

# Insert/update operations
repo.insert_article(doi, title, authors, year, journal_issn, journal_name, publisher)
repo.insert_ssrn_page(doi, ssrn_url, html_content, html_file_path, abstract, match_score, error_message)
repo.update_pdf_info(doi, pdf_url, pdf_file_path, downloaded=True)
repo.log_processing(doi, stage='scrape_ssrn', status='success', error_message=None)

# Query operations
pending = repo.get_pending_ssrn_scrapes(limit=50)
articles = repo.get_articles_with_ssrn_urls(limit=20, downloaded=False)
results = repo.search_by_title("earnings management", limit=20)
stats = repo.get_statistics()
```

### SSRN Matching Algorithm
Results are scored using combined similarity:
- **70%** fuzzy match (`rapidfuzz.partial_ratio`)
- **30%** title-length similarity

Accept match if score ≥ threshold (default 85). See `SSRNScraper._calculate_combined_similarity`.

Note: two independent defaults exist; the `scrape` command's `--threshold` flag defaults to 85, while `Settings.similarity_threshold` (used by `resolve-fallbacks`, set via `CITE_HUSTLE_SIMILARITY_THRESHOLD`) defaults to 90.

### Anti-Detection (Selenium)
The browser stack is intentionally split:

- **SSRN scrape and download:** SeleniumBase `Driver(uc=True)`, always visible.
  Navigate with `uc_open_with_reconnect(url)`, never `.get()`; `.get()` can leave UC
  with `no such window` on Chrome 151. The scraper accepts the legacy headless CLI
  flag but forces visible mode; the downloader rejects `headless=True` before launch.
- **EZproxy/publishers:** plain Selenium with Selenium Manager and the persistent
  profile at `~/.cache/cite-hustle/chrome-profile`. This route is live-verified for
  Wiley and OUP. Never open another Chrome against that profile while it is in use.
- `undetected-chromedriver` 3.5.5 remains in the dependency file for now but no
  current cite-hustle collector imports it; it is incompatible with Chrome 151.

Cloudflare handling in `ssrn_scraper.py` (since 2026-08): challenges are detected by content markers unique to challenge pages (never `data-cfasync`/`__cf_bm`, which appear on every Cloudflare-served page); "passed" means the challenge page actually went away, never cookie presence. Interactive Turnstile checkboxes prompt the operator in headful mode. Block-type failures skip per-article retries and trip a run-level circuit breaker (abort after 3 consecutive). A 45s page-load timeout replaces opaque 120s client hangs. See `tests/test_ssrn_blocking.py` for the pinned behavior.

Terminal browser errors (`no such window`, invalid session, renderer disconnects,
and related failures) must stop before persisting the current scrape as an
article-level miss. Implementation details differ between the scraper and downloader,
so verify both when changing browser lifecycle behavior.

### OpenAlex Enrichment Pattern
Use `enrich-openalex` to fill missing abstracts without browser automation:

```python
# Key repo methods for OpenAlex enrichment
pending = repo.get_articles_missing_abstract(limit=200, year_start=2020, year_end=2024)
repo.upsert_abstract(doi, abstract, force=False)   # idempotent; won't overwrite unless force=True
count = repo.get_openalex_enriched_count()         # tracks via processing_log stage='enrich_openalex'
```

Abstracts from any enricher live in `ssrn_pages.abstract` on a row with no
`ssrn_url`/`html_file_path`/`error_message`. `get_pending_ssrn_scrapes` treats such rows
as never searched (`ArticleRepository._SSRN_NOT_SEARCHED`), and `insert_ssrn_page` keeps
the existing abstract when SSRN finds none. Never key "SSRN tried" on row existence.

### HTML Storage Pattern
```python
# Save HTML to disk, store only path in DB
html_path = scraper.save_html(doi, html_content)
repo.insert_ssrn_page(doi, ssrn_url, html_content=None, html_file_path=html_path, ...)
```

### PDF Download
- **SSRN**: `SeleniumPDFDownloader` is the only supported path; `--use-selenium` is a deprecated compatibility flag
- **Legacy**: HTTP downloader in `pdf_downloader.py` is usually blocked by Cloudflare (kept for testing)

## Key Dependencies

| Package | Purpose |
|---------|---------|
| `click` | CLI framework |
| `duckdb` | Database with FTS extension |
| `pydantic-settings` | Configuration management |
| `seleniumbase` | SeleniumBase UC mode for visible SSRN scrape/download on current Chrome |
| `selenium` | Plain Selenium/Selenium Manager for authenticated EZproxy publisher access |
| `undetected-chromedriver` + `selenium-stealth` | Legacy dependencies; current collectors do not import them |
| `rapidfuzz` | Fuzzy string matching for SSRN results |
| `beautifulsoup4` + `lxml` | HTML parsing |
| `tqdm` | Progress bars |
| `tenacity` | Retry logic with backoff |

## Extending the Project

### Add a New Journal
Update `collectors/journals.py`:
```python
# In appropriate list (ACCOUNTING, FINANCE, ECONOMICS, or MANAGEMENT)
Journal("Journal Name", "ISSN-CODE", "field", "Publisher"),
```

### Add New Database Fields
1. Update schema in `database/models.py` (`initialize_schema` method)
2. Update corresponding repository methods in `database/repository.py`
3. Run `poetry run cite-hustle init` to apply changes
4. Consider adding indexes for query performance

### Add a New Collector
1. Create new file in `collectors/` directory
2. Persist data via `ArticleRepository` methods
3. Save large artifacts (HTML, etc.) to disk with portable paths
4. Call `repo.log_processing()` for each processing step
5. Add CLI command in `cli/commands.py`

## Database Schema

```sql
-- Core tables
journals (issn PK, name, field, publisher, created_at)
articles (doi PK, title, authors, year, journal_issn, journal_name, publisher, created_at, updated_at)
ssrn_pages (doi PK/FK, ssrn_url, ssrn_id, html_content, html_file_path, abstract, pdf_url, 
            pdf_downloaded, pdf_file_path, match_score, scraped_at, error_message)
processing_log (id PK, doi, stage, status, error_message, processed_at)

-- Any-source PDF pipeline (added 2026-07)
pdf_files (doi PK/FK, source VARCHAR -- observed: ssrn/nber/arxiv/oa/ezproxy/elsevier_manual/pdfgrabba,
           source_url, pdf_url, pdf_file_path,
           match_score, downloaded_at, verify_status 'pending'|'match'|'mismatch'|'uncertain'|'unreadable',
           verify_method, verify_score, verify_model, verify_reason, verified_at)
pdf_candidates (doi+source PK, candidate_url, pdf_url, match_score, status, error_message, checked_at)
wiki_pages (doi PK/FK, bib_key UNIQUE, source_page_path, extraction_depth, analyst_model,
            verifier_model, status 'pending'|'ingested'|'flagged'|'failed', error_message, ingested_at)
pipeline_runs (id PK, run_id, stage, status, detail JSON, started_at, finished_at)
abstract_checks (doi PK, abstract_md5, status 'match'|'mismatch'|'junk'|'too_short'|'no_pdf_text'
                 |'replaced'|'no_comparator', score, compared_with 'pdf'|'crossref'|'openalex'|'s2'|'none',
                 checked_at)  -- valid while abstract_md5 = md5(abstract)

-- FTS indexes (BM25 ranking)
fts_main_articles (on title)
fts_main_ssrn_pages (on abstract)
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Search returns empty results | `poetry run cite-hustle rebuild-fts` |
| Cloudflare blocks SSRN downloads | Confirm the current SeleniumBase UC code is installed and run visibly; headless is unsupported |
| Scrape aborts with "Cloudflare block suspected" | The IP is challenge-flagged. Stop the run, keep a high `--delay`, and wait; if unrelated scrapers share the IP, do not hammer retries or change IP underneath them. In visible mode the operator may click Turnstile when prompted |
| Paths wrong across machines | Check `$HOME/Dropbox/Github Data/cite-hustle` exists or set `CITE_HUSTLE_*` env vars |
| ChromeDriver not found | Install/update Chrome and run `poetry install`. SeleniumBase manages the SSRN UC driver; Selenium Manager resolves the plain institutional driver. Do not pin a driver unless diagnosing a specific failure |
| DuckDB lock error | Close other DuckDB connections (CLI tools, notebooks) |
| `Your Mac needs Rosetta 2 to use UC Mode!` / `Bad CPU type in executable` | SeleniumBase UC fetches an x86 `uc_driver` on Apple Silicon; install Rosetta (`softwareupdate --install-rosetta`) |
| `collect` fails with `Violates foreign key constraint` on `articles` | An old `idx_articles_year` makes DuckDB apply year updates as delete+insert. Write connections drop it automatically since 2026-10; pull and rerun |
| `collect` logs `KeyError 'next-cursor'` | Stale checkout still using `crossref-commons`; pull and `poetry install` (fixed 2026-10) |
| Collect shows "already in database" but missing new papers | Use `--force` flag to clear cache and re-fetch |
| Running collect without `--force` skips the year silently | Two independent blocks: (1) DB year-count check, (2) `cache_{issn}_{year}.json` file -- both bypassed by `--force` |
| `resolve-fallbacks` looks stuck, or stops with "rate-limited 3 articles in a row" | It prints only hits plus progress every 50. Run it in batches (`make pdfs` uses `FALLBACK_BATCH=200`); unlimited, it covers every article without a PDF (57k after the 2026-10 backfill). OpenAlex rate-limited the anonymous pool after ~2,000 lookups (2026-10-06), and each article then cost 12 min of retries; the run now stops on a streak. Wait, or set `CITE_HUSTLE_OPENALEX_API_KEY` |
| `make abstracts` / `enrich-openalex` hangs or cannot be stopped | Fixed 2026-10-06: it sent one OpenAlex request per article (~20k) and retried every rate-limited one for minutes inside one async job. Now 50 DOIs per request, a stop after 3 rate-limited batches in a row, a plain loop (Ctrl-C works), and DOIs OpenAlex answered skipped for 90 days. A stuck old run: `pkill -9 -f "cite-hustle enrich"`, then `make recover-db` |
| `enrich-openalex` shows thousands of candidates unexpectedly | Candidates = ALL articles for that year missing abstracts, not just newly added ones -- use `make enrich-year` separately, not inline with collect |
| Elsevier/ScienceDirect institutional downloads fail (`cra_js_challenge`, `download_timeout`, or `no_pdf_link`) | Known limitation (2026-08): a human-assisted SB-UC run downloaded via `/pdfft`, but a fresh unattended run with the same profile was challenged again. The API also requires an Elsevier-issued key; eduVPN alone is insufficient. No autonomous Elsevier implementation is retained. Wiley/OUP remain working; use `export-pdfgrabba --dry-run` and pdfgrabba's semi-interactive workflow for terminal residuals |
| `export-pdfgrabba` refuses a manifest | The exporter intentionally rejects invalid/non-list JSON, duplicate normalized DOIs, absent parent directories, and missing manifests without `--create`. It opens DuckDB read-only and must not run while pdfgrabba is rewriting the same manifest |
| `import-pdfgrabba` imports nothing | Only `downloaded`/`skipped` entries with a uniquely known DOI, safe filename, and valid PDF beside the manifest are ready. Use `--dry-run` for exact counts; existing `pdf_files` rows are intentionally preserved |
| A source=`pdfgrabba` PDF verifies as mismatch | Verification quarantines it but the importer intentionally leaves manifest state untouched. Inspect first, then manually reset the pdfgrabba entry to `failed` only when a retry is wanted |
| SSRN scrape/download fails with `session not created: cannot connect to chrome` | A stale checkout/venv is probably still using raw `undetected-chromedriver`, which is broken on Chrome 151. The current two SSRN collectors use SeleniumBase `Driver(uc=True)` plus `uc_open_with_reconnect`; run `poetry install` and verify those imports before changing Chrome or the institutional path |

## Environment Variables

Set in `.env` file with `CITE_HUSTLE_` prefix:

```bash
CITE_HUSTLE_CROSSREF_EMAIL=your.email@example.com  # Polite pool for CrossRef API
CITE_HUSTLE_DROPBOX_BASE=/custom/path              # Override default storage location
CITE_HUSTLE_CRAWL_DELAY=10                         # Seconds between SSRN requests
CITE_HUSTLE_SIMILARITY_THRESHOLD=90                # SSRN match threshold
CITE_HUSTLE_EZPROXY_PREFIX=https://eur.idm.oclc.org/login?url=  # EZproxy URL prefix for institutional access
CITE_HUSTLE_CHROME_PROFILE_DIR=/custom/path        # Persistent Chrome profile for the EZproxy session (default ~/.cache/cite-hustle/chrome-profile)
CITE_HUSTLE_INSTITUTIONAL_BATCH=50                 # Articles per institutional resolution batch
CITE_HUSTLE_INSTITUTIONAL_DELAY=10                 # Seconds between institutional article requests
CITE_HUSTLE_ERROR_RECHECK_DAYS=2                   # Days before retrying an 'error'-status pdf_candidates row
```

## Code Style

- **Formatter**: Black (line-length 100)
- **Linter**: Ruff (line-length 100)
- **Python**: 3.11+ (the Poetry constraint is `^3.11`)
- **Type hints**: Use throughout, especially in public APIs

## Utility Scripts

### Reset Failed Scrapes (`scripts/reset_failed_scrapes.py`)

Resets failed SSRN scrapes so they can be retried. Deletes `ssrn_pages` entries for articles that failed with "No search results found" or "Failed to search SSRN" errors.

```bash
# Dry run - see what would be reset
poetry run python scripts/reset_failed_scrapes.py --dry-run

# Reset failures from 2000 onwards (default)
poetry run python scripts/reset_failed_scrapes.py --year-cutoff 2000

# Reset failures from 2015 onwards
poetry run python scripts/reset_failed_scrapes.py --year-cutoff 2015

# Also include "No match above threshold" failures
poetry run python scripts/reset_failed_scrapes.py --include-low-match

# Then run scrape to retry
poetry run cite-hustle scrape --limit 100
```

**Why this exists**: The `get_pending_ssrn_scrapes()` method only returns articles with NO entry in `ssrn_pages`. Failed scrapes have entries (with error messages), so they won't be retried automatically. This script deletes those failed entries, making them "pending" again.

### Remove front matter (`cleanup-non-articles`)

Mastheads, reports, calls for papers, indexes and issue-level DOIs that CrossRef labels
`journal-article`. Same rule set (`front_matter.py`) as the collector filter and the
dashboard flag. Dry run by default; `--apply` checkpoints, copies the DB to
`.db-backups/<timestamp>/`, deletes, and rebuilds FTS. Records with a PDF or wiki page are
only listed. Runner only.

```bash
make cleanup-non-articles         # dry run
make cleanup-non-articles-apply
```

### Merge papers stored under two DOIs (`merge-duplicates`)

Rule in `duplicates.py`: same ISSN and normalized title, compatible authors (typo-tolerant),
years at most one apart, and the same CrossRef start page from the cache (±2 across DOI
prefixes). Within one prefix, comments/replies/discussions/errata never merge. DOIs missing
from the cache are checked against CrossRef (one GET per DOI, redirects not followed, 2/s):
a 301 to the partner DOI, or of both to the same DOI, proves the duplicate; chains are
followed, and an alias takes its target's page. Answers are cached in
`cache/crossref_aliases.json`. Kept DOI: the alias target, never JSTOR, then the journal's
current prefix, then CrossRef citations. Child rows move to the kept DOI (best
`ssrn_pages`/`pdf_files` row wins, a missing abstract is filled); groups whose dropped DOI
has a wiki page are skipped. Dry run writes the full list to `reports/`; `--apply` backs up
first and repairs identical duplicate-key rows. Run after `refresh-metadata`. Runner only.

```bash
make merge-duplicates             # dry run (makes the CrossRef alias lookups)
make merge-duplicates-apply
```

### Cleanup Bad SSRN HTML (`scripts/cleanup_bad_ssrn_html.py`)

Removes Cloudflare "are you human" HTML artifacts (~20,800 bytes) and resets those DOIs for re-scraping.

```bash
poetry run python scripts/cleanup_bad_ssrn_html.py [--size-bytes 20833] [--tolerance-bytes 500]
```

### Re-extract Abstracts from HTML (`extract_abstracts_from_html.py`)

Re-processes saved SSRN HTML files for papers where abstract extraction failed during scraping.

```bash
poetry run python extract_abstracts_from_html.py
```

## Decisions Log

- **Dropbox base path** is universal across dev machines: `$HOME/Dropbox/Github Data/cite-hustle`
- **Legacy HTTP PDF downloader** remains disabled; always use Selenium path (SSRN only; fallback sources use plain HTTP)
- **HTML content** stored on disk, not in DB (reduces DB size, enables external analysis)
- **Portable paths** use `$HOME/...` format for cross-machine compatibility
- **Single writer** (2026-07): the dedicated runner is the only machine that writes to the DB; other machines use read-only commands. See `deploy/README.md`.
- **Runner is the M2 MacBook Pro** (2026-12-04, `m2.local`; before that the Ubuntu desktop VM `ubuntu-vm`, 2026-10 to 2026-11): it runs every database write, including verify and the wiki state, with `CITE_HUSTLE_WIKI_REMOTE_WORKER=true`; the M4 and the mini never write. Setup is machine-agnostic (`make doctor`, Linux/macOS checklists in `deploy/README.md`).
- **Wiki summaries run on a wiki worker** (2026-10, an Intel Mac at home with docling-serve in Colima): with `wiki_remote_worker=true` on the runner, `wiki-ingest` records the pages the worker wrote and rewrites `wiki/ingest_manifest.json` with the rest (bib keys stored as `pending` first, so they stay stable); the worker's `wiki-work` runs process-paper over the manifest and never opens the DB (`NO_DB_COMMANDS`). Missing pages stay `pending`, never `failed`. See `deploy/README.md` "Wiki worker".
- **Verification precedes wiki ingestion**: only `pdf_files.verify_status = 'match'` PDFs are ingested; mismatches are quarantined to `pdfs/quarantine/` and the SSRN path marked unavailable so fallbacks take over.
- **Wiki lives at** `$HOME/Dropbox/Github Data/cite-hustle/wiki/` in process-paper format (`sources/`, `concepts/`, auto-generated `indexes/`); summaries are produced by the external process-paper skill (deep depth), never by reimplementing it here.
- **Fallback order** is `oa -> nber -> arxiv` (OA first because it is DOI-exact). The authenticated publisher stage runs last, only after the SSRN/free-source path; do not add unauthenticated paywall scraping.
- **PDF downloads need a visible browser on an unlocked screen** (SSRN Cloudflare/Turnstile): headless is blocked; headful clears only on an active, unlocked display. Run ad-hoc downloads manually (`caffeinate -i ... download --limit N`, resumable). Fully unattended scheduling works only on the dedicated runner laptop, which stays awake, logged in, and never locks. An overnight scheduler on a locked screen was tried and removed (2026-06); the runner-laptop design (2026-07) re-enabled it under those conditions. See `deploy/README.md`.
- **EZproxy-first institutional access** (2026-08): BrowZine/LibKey deferred from v1 -- the Third Iron API returns 401 without a library-issued key, and libkey.io is a JS-only SPA whose robots.txt disallows everything. EUR's LibKey/BrowZine library ID (2163) is recorded for later reference in case a key becomes available.
- **Chrome profile for the EZproxy session** lives on local disk (`~/.cache/cite-hustle/chrome-profile` by default), never Dropbox -- authenticated cookies must not sync or be shared across machines.
- **`requests.jsonl` queue is the only cross-machine write channel**: any machine can append a DOI request without opening the DB; only the runner (via `process-requests` or the pipeline's `requests` stage) reads and resolves it.
- **Skill-only interface; MCP server deferred** (2026-08): the CLI is the service layer, documented by a `cite-hustle` skill in the dot-files repo. No long-running server or extra DuckDB connection.
- **SSRN uses SeleniumBase UC** (2026-08): raw `undetected-chromedriver` died against Chrome 151. Both SSRN modules now use visible `Driver(uc=True)` and `uc_open_with_reconnect`; the live scrape/download smoke passed for `10.1016/j.jacceco.2026.101901`, and the current 106-test suite is green.
- **Verifier backlog is drained** (2026-08): 1,050 pending rows became 996 matches, 48 quarantined mismatches, 3 uncertain, and 3 unreadable; exact pending is 0. `idx_pdf_files_verify` was rebuilt after an ART-index inconsistency (indexed 811 versus full-scan 1,050), with no row-data rewrite.
- **Elsevier remains manual** (2026-08): VPN entitlement plus a human CAPTCHA click can yield the `/pdfft` PDF, but saved browser state did not make the next run unattended. The API is not usable without a key. No experimental route is retained.
- **pdfgrabba export is implemented** (2026-08): `export-pdfgrabba` opens DuckDB read-only and appends only terminal Elsevier residuals (no PDF; SSRN exhausted; `oa`, `nber`, and `arxiv` all exact `no_match`) to an explicitly supplied manifest. Existing state wins, DOI deduplication is normalized, writes are atomic, missing manifests require `--create`, and the command is not scheduled. The live dry-run selected the 48-row baseline; the six retryable error rows stayed excluded. Never run it during an active pdfgrabba manifest rewrite.
- **pdfgrabba return path is implemented** (2026-08): the paper-agnostic manifest is `$HOME/Dropbox/Github Data/cite-hustle/pdfs/download_manifest.json`. Runner-only `import-pdfgrabba` reads completed `downloaded`/`skipped` entries, validates known DOI + safe filename + PDF magic, preserves existing PDF state, and inserts source=`pdfgrabba` rows as verification `pending`. It never edits the manifest and is not scheduled; follow with `verify-pdfs` and `wiki-ingest`.
- **CrossRef is paged directly with httpx** (2026-10): `crossref-commons` 0.0.7 crashed on the final page (`KeyError 'next-cursor'`) and never backed off on 429. `collect` now also stores CrossRef's own abstract.
- **Abstract sources** (2026-10): CrossRef (collect + cache backfill), OpenAlex (optional free key), Semantic Scholar (DOI-exact batch), NBER landing pages (near-exact title plus shared author surname, because abstracts get no downstream verification). Extracting abstracts from PDFs was deferred: every verified PDF already had one. Enrichment rows must not hide an article from the SSRN queue; 1,234 articles had been skipped this way before the fix.
- **`articles.year` is the citation (print) year** (2026-10): `published-print`, else the issue's print date, else CrossRef's `issued` (online-first) date. Re-collecting updates the year (`ON CONFLICT ... year = EXCLUDED.year`). CrossRef's date filter matches the earliest date, so a paper is found under its online year: `make update` covers three years, and `make refresh-metadata` re-fetches everything. `idx_articles_year` was dropped because DuckDB rejected year updates on referenced rows.
- **Front matter is filtered and removed** (2026-10): one anchored whole-title rule set in `front_matter.py` (plus issue-level DOIs) drives the collector filter, `cleanup-non-articles`, and the dashboard. "Discussion", "Comment", "Reply", "Dialogue", "Correspondence", "Introduction" are kept. The earlier "title repeated >= 3 times" heuristic was rejected: it also matched real papers stored under several DOIs.
- **Duplicate DOIs are merged, not deleted blindly** (2026-10): papers under two DOIs (JSTOR beside the publisher DOI for Journal of Finance; old/new DOI formats for AMR, AEA, Econometrica, JoM; Elsevier beside SAGE for JoM; MIT beside OUP for QJE) are merged by `merge-duplicates`. Start pages separate a paper from its corrigendum or the authors' reply, which share title and authors. CrossRef moved DOI ownership with the journals, so "publisher DOI" means the journal's current prefix, not the prefix's registrant. CrossRef itself has made many JSTOR (JF) and Elsevier (JoM) DOIs aliases of the publisher DOI (301) and no longer lists them; those pairs are proven by the redirect. Pairs without page data or alias proof are listed, never merged. Snapshot test (pre-refresh copy, after front-matter cleanup, partly refreshed cache): 2,141 groups merged, 2,162 articles removed, none with a PDF or wiki page, 6,418 `processing_log` rows re-pointed, 579 CrossRef aliases, no new orphans, 9 s. CrossRef changes aliases over time (a JEL DOI that was primary in the morning redirected by the afternoon), so chains are followed.
- **Abstracts are checked against the paper** (2026-10): `verify-abstracts` compares each abstract with its verified PDF (first 5 pages, since working-paper PDFs open with cover sheets; spaces removed, since pypdf sometimes drops them). Threshold 0.65 share of content words: on 1,021 verified pairs no wrong-paper pair from the same journal reached it (max 0.62), and 1,015 true pairs passed; the 6 below were published abstracts versus NBER/arXiv working-paper versions. Flagged abstracts are listed, never changed. No false friend was found. The real problem was junk: 262 SSRN page-text abstracts ("Download This PaperOpen PDF...", from the BeautifulSoup fallbacks in `extract_abstracts_from_html.py`) and publisher placeholders (Cambridge previews, JSTOR terms of use). `repair-abstracts` replaces them (CrossRef's DOI-exact abstract, else the abstract cut out of the page text, else cleared for `make abstracts`); the repository refuses such text from any source. NBER abstracts ending in NBER's "may download this paper without additional charge" sentence are valid and left alone.
- **SSRN title matches attach false friends; abstracts are cross-checked** (2026-10): the SSRN scrape matches on title alone, so a same-title paper's abstract can land on an article (e.g. *The Seven Percent Solution*, JF 2000, had a fiscal-policy abstract). `cross-check-abstracts` compares SSRN/NBER abstracts with a DOI-exact one (CrossRef cache, then OpenAlex in batches of 50, then Semantic Scholar) and replaces those below 0.45: on 15,621 SSRN/CrossRef pairs no same-journal wrong pair reached 0.45 (max 0.40). Below it are false friends and reworded working-paper versions; the DOI-exact abstract is right for both. Snapshot: 1,848 replaced, 13,258 confirmed, ~14,700 without a CrossRef abstract (OpenAlex/S2 cover ~60% of those). OpenAlex/S2 abstracts are used only when not junk, not a citation header ("Authors, Title, Journal..." or "Title by Authors") and mentioning a title word (author biographies and OCR garbage occur); CrossRef abstracts need only the first two. No source may supply paper text instead of an abstract (2026-12): text starting mid-word, acknowledgments, affiliations, page headers, or the publisher's editorial note. OpenAlex serves such text for papers without an abstract (AER Papers and Proceedings, comments, replies, editorial announcements); 32 of the 4,213 replacements in the first live dry run used it. `no_comparator` is recorded only when every source answered (a rate-limited run retries the rest) and is re-checked after 30 days. Since 2026-12 the pipeline's verify stage runs it with `--apply --no-backup` (a 422 MB copy per run would pile up in `.db-backups/`; the replacement CSV lists each change), before `verify-abstracts`: a current PDF check excludes an abstract from the cross-check, and only the cross-check replaces. First live apply (2026-12-08, OpenAlex rate-limited): 2,116 CrossRef and 88 Semantic Scholar replacements.
