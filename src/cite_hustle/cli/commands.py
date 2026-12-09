"""Command-line interface for cite-hustle"""

import sys
from pathlib import Path

import click

from cite_hustle.collectors.journals import JournalRegistry
from cite_hustle.collectors.metadata import MetadataCollector
from cite_hustle.collectors.openalex_enricher import OpenAlexEnricher
from cite_hustle.collectors.selenium_pdf_downloader import SeleniumPDFDownloader
from cite_hustle.collectors.ssrn_scraper import SSRNScraper
from cite_hustle.config import settings
from cite_hustle.database.models import DatabaseManager
from cite_hustle.database.repository import ArticleRepository


# Commands that only read the database. These open it read-only so they can run
# alongside other readers (e.g. the rainer MCP server) without a lock conflict.
READ_ONLY_COMMANDS = {
    "status",
    "dashboard",
    "journals",
    "search",
    "sample",
    "wiki-index",
    "export-pdfgrabba",
}

# Commands that never touch the database (usable on any machine, any time).
NO_DB_COMMANDS = {"request", "login", "wiki-work"}

# Seconds a write command waits for another process to release the DB file.
WRITE_LOCK_WAIT_SECONDS = 120


@click.group()
@click.pass_context
def main(ctx):
    """
    Cite-Hustle: Academic Literature Research Tool

    A tool to automate the collection of academic papers from top journals.
    """
    ctx.ensure_object(dict)

    # Help text and bare invocation don't touch the database.
    if ctx.invoked_subcommand is None or "--help" in sys.argv or "-h" in sys.argv:
        return

    if ctx.invoked_subcommand in NO_DB_COMMANDS:
        return

    read_only = ctx.invoked_subcommand in READ_ONLY_COMMANDS

    # Pipeline runs unattended: refuse to grab the write lock in states that
    # risk corrupting the Dropbox-synced database.
    if ctx.invoked_subcommand == "pipeline":
        from cite_hustle.pipeline import preflight_guards

        preflight_guards(settings.db_path)

    db_manager = DatabaseManager(settings.db_path)
    db_manager.connect(
        read_only=read_only,
        max_wait=0 if read_only else WRITE_LOCK_WAIT_SECONDS,
    )

    ctx.obj["db"] = db_manager
    ctx.obj["repo"] = ArticleRepository(db_manager)


@main.command()
@click.pass_context
def init(ctx):
    """Initialize the database schema"""
    db = ctx.obj["db"]

    click.echo(f"📁 Database location: {settings.db_path}")
    click.echo(f"📁 Data directory: {settings.data_dir}")
    click.echo(f"📁 PDF storage: {settings.pdf_storage_dir}")
    click.echo(f"📁 HTML storage: {settings.html_storage_dir}")
    click.echo(f"📁 Cache directory: {settings.cache_dir}")

    click.echo("\nInitializing database schema...")
    db.initialize_schema()
    db.create_fts_indexes()

    click.echo("\n✓ Database initialized successfully!")


@main.command()
@click.option(
    "--field",
    type=click.Choice(["accounting", "finance", "economics", "management", "all"]),
    default="all",
    help="Research field",
)
def journals(field):
    """List journals in the registry"""
    journals_list = JournalRegistry.get_by_field(field)

    click.echo(f"\n📚 {field.upper()} JOURNALS ({len(journals_list)} total)\n")

    for j in journals_list:
        click.echo(f"  • {j.name}")
        click.echo(f"    ISSN: {j.issn} | Publisher: {j.publisher}")

    click.echo()


@main.command()
@click.option(
    "--field",
    type=click.Choice(["accounting", "finance", "economics", "management", "all"]),
    default="all",
    help="Research field to collect",
)
@click.option("--year-start", default=2004, type=int, help="Start year")
@click.option("--year-end", default=2025, type=int, help="End year")
@click.option(
    "--parallel/--sequential", default=False, help="Use parallel processing (may hit rate limits)"
)
@click.option(
    "--skip-fts-rebuild", is_flag=True, help="Skip rebuilding FTS indexes after collection"
)
@click.option(
    "--force",
    is_flag=True,
    help="Force re-fetch by clearing cache and bypassing DB checks for specified years",
)
@click.pass_context
def collect(ctx, field, year_start, year_end, parallel, skip_fts_rebuild, force):
    """
    Collect article metadata from CrossRef

    This command fetches article metadata (title, authors, DOI, etc.)
    from the CrossRef API for the specified journals and year range.

    After collection completes, FTS indexes are automatically rebuilt
    to make the new articles searchable (use --skip-fts-rebuild to disable).

    Use --force to refresh metadata for years that were previously collected.
    This clears the cache files and fetches fresh data from CrossRef.

    Examples:
        cite-hustle collect --field accounting --year-start 2020 --year-end 2024
        cite-hustle collect --field all --year-start 2023
        cite-hustle collect --field all --year-start 2024 --year-end 2025 --force
    """
    repo = ctx.obj["repo"]
    db = ctx.obj["db"]

    # Get journals for the field
    journals_list = JournalRegistry.get_by_field(field)
    years = list(range(year_start, year_end + 1))

    click.echo(f"\n{'=' * 60}")
    click.echo(f"📚 COLLECTING METADATA")
    click.echo(f"{'=' * 60}")
    click.echo(f"Field: {field}")
    click.echo(f"Journals: {len(journals_list)}")
    click.echo(f"Years: {year_start}-{year_end} ({len(years)} years)")
    click.echo(f"Database: {settings.db_path}")
    click.echo(f"Cache: {settings.cache_dir}")
    click.echo(f"Mode: {'Parallel' if parallel else 'Sequential'}")
    click.echo(f"Force refresh: {'Yes' if force else 'No'}")
    click.echo(f"{'=' * 60}\n")

    # Initialize collector
    collector = MetadataCollector(repo)

    # If force flag is set, clear cache files for the specified years
    if force:
        click.echo("🗑️  Clearing cache files for specified years...")
        cache_cleared = 0
        for journal in journals_list:
            for year in years:
                cache_file = settings.cache_dir / f"cache_{journal.issn}_{year}.json"
                if cache_file.exists():
                    cache_file.unlink()
                    cache_cleared += 1
        click.echo(f"   Deleted {cache_cleared} cache files\n")

    # Collect metadata
    if parallel:
        results = collector.collect_parallel(journals_list, years, force=force)
    else:
        results = collector.collect_for_journals(journals_list, years, force=force)

    # Summary
    total_collected = sum(results.values())

    click.echo(f"\n{'=' * 60}")
    click.echo(f"✓ COLLECTION COMPLETE")
    click.echo(f"{'=' * 60}")
    click.echo(f"Total articles collected: {total_collected:,}")

    if results:
        click.echo(f"\nBreakdown by journal:")
        for journal_name, count in sorted(results.items(), key=lambda x: x[1], reverse=True):
            if count > 0:
                click.echo(f"  • {journal_name}: {count:,} articles")

    # Rebuild FTS indexes if new articles were collected
    if total_collected > 0 and not skip_fts_rebuild:
        click.echo(f"\n{'=' * 60}")
        click.echo("🔍 REBUILDING SEARCH INDEXES")
        click.echo(f"{'=' * 60}")
        click.echo("Updating full-text search indexes for new articles...")

        try:
            db.create_fts_indexes()
            click.echo("✓ Search indexes updated successfully!")
            click.echo("\nNew articles are now searchable via:")
            click.echo("  poetry run cite-hustle search 'your query'")
        except Exception as e:
            click.echo(f"⚠️  Warning: Failed to rebuild FTS indexes: {e}")
            click.echo("   You can rebuild manually with:")
            click.echo("   poetry run cite-hustle rebuild-fts")

    click.echo(f"\n{'=' * 60}\n")


@main.command()
@click.option("--limit", default=None, type=int, help="Limit number of articles to scrape")
@click.option(
    "--delay",
    default=20,
    type=int,
    help="Delay between requests (seconds); default raised from 5 to reduce Cloudflare challenges",
)
@click.option("--threshold", default=85, type=int, help="Minimum similarity threshold (0-100)")
@click.option(
    "--headless/--no-headless",
    default=True,
    help="Compatibility flag; SSRN currently forces visible SeleniumBase UC mode.",
)
@click.pass_context
def scrape(ctx, limit, delay, threshold, headless):
    """
    Scrape SSRN for article pages and abstracts

    This command searches SSRN for articles in the database that haven't
    been scraped yet, extracts abstracts, and saves HTML content.

    Examples:
        cite-hustle scrape --limit 10
        cite-hustle scrape --delay 3 --threshold 90
        cite-hustle scrape --no-headless  # Show browser (for debugging)
    """
    repo = ctx.obj["repo"]

    # Get pending articles
    pending = repo.get_pending_ssrn_scrapes(limit=limit)

    if pending.empty:
        click.echo("✓ No articles pending SSRN scrape")
        return

    click.echo(f"\n{'=' * 60}")
    click.echo(f"🌐 SCRAPING SSRN")
    click.echo(f"{'=' * 60}")
    click.echo(f"Articles to scrape: {len(pending)}")
    click.echo(f"Crawl delay: {delay} seconds")
    click.echo(f"Similarity threshold: {threshold}")
    click.echo(f"Headless mode: {'Yes' if headless else 'No'}")
    click.echo(f"HTML storage: {settings.html_storage_dir}")
    click.echo(f"{'=' * 60}\n")

    # Initialize scraper
    scraper = SSRNScraper(
        repo=repo, crawl_delay=delay, similarity_threshold=threshold, headless=headless
    )

    # Scrape articles
    try:
        stats = scraper.scrape_articles(pending, show_progress=True)

        # Summary
        click.echo(f"\n{'=' * 60}")
        if stats.get("aborted"):
            click.echo("✗ SCRAPING ABORTED (Cloudflare block suspected)")
        else:
            click.echo("✓ SCRAPING COMPLETE")
        click.echo(f"{'=' * 60}")
        click.echo(f"Total processed: {stats['total']}")
        click.echo(f"✓ Successful: {stats['success']}")
        click.echo(f"⚠️  No match: {stats['no_match']}")
        click.echo(f"✗ Failed: {stats['failed']}")

        if stats["success"] > 0:
            click.echo(f"\nAbstracts saved to database and searchable via:")
            click.echo(f"  poetry run cite-hustle search 'your query'")

        click.echo(f"\n{'=' * 60}\n")

    except KeyboardInterrupt:
        click.echo("\n\n⚠️  Scraping interrupted by user")
        click.echo("Progress has been saved. Run the command again to continue.")
        ctx.exit(1)
    except Exception as e:
        click.echo(f"\n❌ Error during scraping: {e}")
        import traceback

        traceback.print_exc()
        ctx.exit(1)

    # Non-zero exit stops chained runs (make pdfs) from hitting SSRN again
    if stats.get("aborted"):
        ctx.exit(1)


@main.command(name="enrich-openalex")
@click.option("--limit", default=None, type=int, help="Limit number of articles to enrich")
@click.option("--year-start", default=None, type=int, help="Start year filter")
@click.option("--year-end", default=None, type=int, help="End year filter")
@click.option("--concurrency", default=3, type=int, hidden=True, help="Ignored (batched now)")
@click.option("--delay", default=1.0, type=float, help="Seconds between batches of 50 DOIs")
@click.option("--force", is_flag=True, help="Overwrite existing abstracts")
@click.option(
    "--print-abstracts", default=0, type=int, help="Print the most recent enriched abstracts"
)
@click.option(
    "--skip-fts-rebuild", is_flag=True, help="Skip rebuilding FTS indexes after enrichment"
)
@click.pass_context
def enrich_openalex(
    ctx,
    limit,
    year_start,
    year_end,
    concurrency,
    delay,
    force,
    print_abstracts,
    skip_fts_rebuild,
):
    """
    Enrich missing abstracts using OpenAlex (50 DOIs per request).

    Articles OpenAlex answered within 90 days are skipped unless --force. The run
    stops after 3 batches in a row are rate-limited; Ctrl-C stops it at once.

    Examples:
        cite-hustle enrich-openalex --limit 200
        cite-hustle enrich-openalex --year-start 2020 --year-end 2024
        cite-hustle enrich-openalex --force --skip-fts-rebuild
    """
    repo = ctx.obj["repo"]
    db = ctx.obj["db"]

    pending = repo.get_articles_missing_abstract(
        limit=limit,
        year_start=year_start,
        year_end=year_end,
        skip_stage=None if force else "enrich_openalex",
    )

    if pending.empty:
        click.echo("✓ No articles missing abstracts")
        return

    click.echo(f"\n{'=' * 60}")
    click.echo("📚 ENRICHING ABSTRACTS (OPENALEX)")
    click.echo(f"{'=' * 60}")
    click.echo(f"Candidates: {len(pending):,} ({(len(pending) + 49) // 50:,} requests)")
    click.echo(f"Delay: {delay} seconds between requests")
    click.echo(f"Force overwrite: {'Yes' if force else 'No'}")
    click.echo(f"{'=' * 60}\n")

    enricher = OpenAlexEnricher(repo, delay_s=delay, log=click.echo)
    stats = enricher.enrich_missing_abstracts(pending.to_dict("records"), force=force)

    click.echo(f"\n{'=' * 60}")
    click.echo("✓ ENRICHMENT COMPLETE")
    click.echo(f"{'=' * 60}")
    click.echo(f"Total candidates: {stats['total']}")
    click.echo(f"✓ Updated: {stats['updated']}")
    click.echo(f"⚠️  No (usable) abstract in OpenAlex: {stats['no_abstract']}")
    click.echo(f"⚠️  Invalid DOIs: {stats['invalid_doi']}")
    click.echo(f"✗ Failed (retried next run): {stats['failed']}")

    if print_abstracts and stats["updated"] > 0:
        abstracts = repo.get_recent_openalex_abstracts(limit=print_abstracts)
        if abstracts:
            click.echo("\nRecent OpenAlex abstracts:\n")
            for idx, row in enumerate(abstracts, 1):
                click.echo(f"{idx}. DOI: {row['doi']}")
                click.echo(f"   Title: {row['title']}")
                click.echo(f"   Abstract: {row['abstract']}\n")

    if stats["updated"] > 0 and not skip_fts_rebuild:
        click.echo("\nRebuilding FTS indexes...")
        try:
            db.create_fts_indexes()
            click.echo("✓ Search indexes updated successfully!")
        except Exception as e:
            click.echo(f"⚠️  Warning: Failed to rebuild FTS indexes: {e}")
            click.echo("   You can rebuild manually with:")
            click.echo("   poetry run cite-hustle rebuild-fts")

    click.echo(f"\n{'=' * 60}\n")


@main.command(name="enrich-abstracts")
@click.option(
    "--source",
    "sources",
    type=click.Choice(["crossref", "s2", "nber"]),
    multiple=True,
    default=("crossref", "s2", "nber"),
    help="Abstract source(s), in order (repeatable; default: all three)",
)
@click.option("--limit", default=None, type=int, help="Max articles per API source")
@click.option("--year-start", default=None, type=int, help="Start year filter")
@click.option("--year-end", default=None, type=int, help="End year filter")
@click.option(
    "--recheck-days", default=90, type=int, help="Skip articles a source already tried recently"
)
@click.option("--delay", default=2.0, type=float, help="Seconds between API requests")
@click.option(
    "--skip-fts-rebuild", is_flag=True, help="Skip rebuilding FTS indexes after enrichment"
)
@click.pass_context
def enrich_abstracts(
    ctx, sources, limit, year_start, year_end, recheck_days, delay, skip_fts_rebuild
):
    """
    Fill missing abstracts from CrossRef (cached responses), Semantic Scholar, and NBER.

    Never overwrites an existing abstract. Set CITE_HUSTLE_S2_API_KEY for a higher
    Semantic Scholar rate limit.

    Examples:
        cite-hustle enrich-abstracts
        cite-hustle enrich-abstracts --source s2 --year-start 2020
        cite-hustle enrich-abstracts --source nber --limit 500 --delay 3
    """
    from cite_hustle.collectors import abstract_sources

    repo = ctx.obj["repo"]
    db = ctx.obj["db"]
    total_updated = 0

    for source in sources:
        click.echo(f"\n📚 ABSTRACTS: {source}")
        if source == "crossref":
            stats = abstract_sources.backfill_from_crossref_cache(repo, settings.cache_dir)
        else:
            pending = repo.get_articles_missing_abstract(
                limit=limit,
                year_start=year_start,
                year_end=year_end,
                skip_stage=abstract_sources.stage_for(source),
                recheck_days=recheck_days,
            ).to_dict("records")
            if source == "s2":
                stats = abstract_sources.enrich_from_s2(repo, pending, delay_s=delay)
            else:
                stats = abstract_sources.enrich_from_nber(repo, pending, delay_s=delay)
        total_updated += stats["updated"]
        click.echo(
            f"   candidates {stats['candidates']:,} | updated {stats['updated']:,}"
            f" | no match {stats['no_match']:,} | failed {stats['failed']:,}"
        )

    if total_updated > 0 and not skip_fts_rebuild:
        click.echo("\nRebuilding FTS indexes...")
        db.create_fts_indexes()
    click.echo(f"\n✓ {total_updated:,} abstracts added")


@main.command()
@click.option("--limit", default=None, type=int, help="Limit number of PDFs (default: all pending)")
@click.option(
    "--delay", default=3, type=int, help="Base delay between downloads in seconds (jittered)"
)
@click.option(
    "--headless/--no-headless",
    default=False,
    help="Run browser headless. NOTE: headless is blocked by SSRN's Cloudflare; leave it off.",
)
@click.option(
    "--use-selenium/--no-use-selenium",
    default=True,
    help="Deprecated: SSRN downloads always use the browser path.",
)
@click.option(
    "--retry-unavailable",
    is_flag=True,
    help="Also re-try papers previously marked 'not available for download'.",
)
@click.pass_context
def download(ctx, limit, delay, headless, use_selenium, retry_unavailable):
    """
    Download SSRN PDFs into the storage directory.

    Uses visible SeleniumBase UC Chrome to pass SSRN's Cloudflare protection,
    then clicks the paper's download button. Papers with no posted full text are
    marked unavailable and skipped on later runs.

    Progress is saved after every paper, so the run resumes where it left off
    and is safe to leave on the awake, logged-in, unlocked runner (e.g. overnight):

        caffeinate -i poetry run cite-hustle download   # macOS: prevent sleep

    Examples:
        cite-hustle download                      # all pending papers
        cite-hustle download --limit 50
        cite-hustle download --no-headless --limit 5   # watch the browser
    """
    repo = ctx.obj["repo"]

    if not use_selenium:
        click.echo("ℹ️  The HTTP download path was removed; using the browser downloader.\n")

    articles = repo.get_articles_with_ssrn_urls(
        limit=limit, downloaded=False, include_unavailable=retry_unavailable
    )
    if articles.empty:
        click.echo("✓ No papers pending PDF download")
        return

    download_list = [
        {"doi": row["doi"], "ssrn_url": row["ssrn_url"]}
        for _, row in articles.iterrows()
        if row.get("ssrn_url")
    ]
    if not download_list:
        click.echo("✗ No valid SSRN URLs found")
        return

    click.echo(f"📄 Downloading {len(download_list)} PDFs from SSRN")
    click.echo(f"Storage: {settings.pdf_storage_dir}")
    click.echo(
        f"Browser: {'Headless (not recommended)' if headless else 'Visible'} | "
        f"base delay: {delay}s\n"
    )

    downloader = SeleniumPDFDownloader(
        storage_dir=settings.pdf_storage_dir, delay=delay, headless=headless
    )

    ssrn_urls = {item["doi"]: item["ssrn_url"] for item in download_list}

    def persist(result):
        """Update the DB after each paper so progress survives interruptions."""
        doi = result["doi"]
        if result["success"]:
            repo.update_pdf_info(
                doi=doi, pdf_url=None, pdf_file_path=result.get("filepath"), downloaded=True
            )
            repo.upsert_pdf_file(
                doi=doi,
                source="ssrn",
                source_url=ssrn_urls.get(doi),
                pdf_url=None,
                pdf_file_path=result.get("filepath"),
            )
            repo.log_processing(doi, "download_pdf", "success")
        elif result["status"] == "unavailable":
            repo.mark_pdf_unavailable(doi)
        else:
            repo.log_processing(doi, "download_pdf", "failed", result.get("error"))

    downloader.download_batch(download_list, on_result=persist)
    click.echo("\n✓ Download process complete")


@main.command("resolve-fallbacks")
@click.option("--limit", default=None, type=int, help="Limit number of articles to resolve")
@click.option(
    "--sources",
    default="oa,nber,arxiv",
    help="Comma-separated source order (oa, nber, arxiv)",
)
@click.option(
    "--recheck-days",
    default=90,
    type=int,
    help="Re-check a (article, source) pair after this many days",
)
@click.option("--delay", default=3, type=int, help="Seconds between articles")
@click.option(
    "--max-rate-limited",
    default=3,
    show_default=True,
    type=int,
    help="Stop after this many articles in a row whose lookup a source rate-limited",
)
@click.pass_context
def resolve_fallbacks(ctx, limit, sources, recheck_days, delay, max_rate_limited):
    """
    Find PDFs for papers SSRN could not provide.

    Tries open-access sources in order: OpenAlex OA locations (DOI-exact),
    NBER working papers, arXiv. Downloads go straight over HTTP (no browser).
    Misses are memoized in pdf_candidates so reruns skip known failures.
    """
    import time as time_module
    from datetime import datetime, timedelta

    import httpx

    from cite_hustle import acquire
    from cite_hustle.collectors.fallback_resolvers import RESOLVERS

    repo = ctx.obj["repo"]

    source_order = [s.strip() for s in sources.split(",") if s.strip()]
    unknown = [s for s in source_order if s not in RESOLVERS]
    if unknown:
        raise click.BadParameter(f"Unknown sources: {unknown}. Choose from {list(RESOLVERS)}")

    cutoff = datetime.now() - timedelta(days=recheck_days)
    error_cutoff = datetime.now() - timedelta(days=settings.error_recheck_days)
    already_checked = repo.get_recent_candidate_checks(cutoff, error_cutoff)
    # Skip articles whose sources were all checked recently before applying the limit,
    # so every batch makes progress and no time is spent sleeping on them
    articles = repo.get_articles_without_pdf()
    todo = articles["doi"].map(lambda d: any((d, s) not in already_checked for s in source_order))
    articles = articles[todo]
    pending_total = len(articles)
    if limit:
        articles = articles.head(limit)
    if articles.empty:
        click.echo("✓ No articles pending fallback resolution")
        return
    resolvers = {
        name: RESOLVERS[name](threshold=settings.similarity_threshold) for name in source_order
    }

    click.echo(
        f"🔎 Resolving {len(articles):,} of {pending_total:,} pending articles via "
        f"{', '.join(source_order)} (prints hits, and progress every 50)\n"
    )
    found, misses = 0, 0

    with httpx.Client(
        timeout=30.0, headers={"User-Agent": "cite-hustle/0.1"}, follow_redirects=True
    ) as client:
        for _, row in articles.iterrows():
            article = row.to_dict()
            doi = article["doi"]

            won = acquire.try_sources_for_article(
                repo, article, source_order, resolvers, client, already_checked
            )
            if won:
                click.echo(f"  ✓ {doi}: {won}")
                found += 1
            else:
                misses += 1
            done = found + misses
            if done % 50 == 0:
                click.echo(f"  … {done:,}/{len(articles):,} checked, {found} PDFs found")
            limited = [n for n, r in resolvers.items() if r.rate_limited_streak >= max_rate_limited]
            if limited:
                click.echo(
                    f"\n⚠️  Stopped: {', '.join(limited)} rate-limited {max_rate_limited} "
                    "articles in a row. Try again later (an OpenAlex API key in .env, "
                    "CITE_HUSTLE_OPENALEX_API_KEY, raises the limit)."
                )
                break
            # arXiv asks for ~3s between requests; --delay covers all sources
            time_module.sleep(delay)

    click.echo(f"\n✓ Fallback resolution done: {found} PDFs found, {misses} without a source")
    if found:
        click.echo("  Run 'cite-hustle verify-pdfs' to verify the new downloads")


@main.command("verify-pdfs")
@click.option("--limit", default=None, type=int, help="Limit number of PDFs to verify")
@click.option("--model", default=None, help="Ollama model for gray-zone cases")
@click.option("--no-llm", is_flag=True, help="Deterministic checks only (no LLM calls)")
@click.option("--rerun-uncertain", is_flag=True, help="Also re-check uncertain/unreadable PDFs")
@click.pass_context
def verify_pdfs(ctx, limit, model, no_llm, rerun_uncertain):
    """
    Verify downloaded PDFs against article metadata (title + authors).

    Deterministic fuzzy matching first; only ambiguous cases go to a small
    Ollama Cloud model. Mismatched PDFs are moved to pdfs/quarantine/ and the
    article becomes eligible for re-scraping or fallback resolution.
    """
    import os

    from cite_hustle.verifier import PDFVerifier

    repo = ctx.obj["repo"]

    statuses = ("pending", "uncertain", "unreadable") if rerun_uncertain else ("pending",)
    pending = repo.get_pdfs_pending_verification(limit=limit, statuses=statuses)
    if pending.empty:
        click.echo("✓ No PDFs pending verification")
        return

    use_llm = not no_llm
    if use_llm and not os.environ.get("OLLAMA_API_KEY"):
        click.echo("⚠️  OLLAMA_API_KEY not set; gray-zone PDFs will be left uncertain")

    verifier = PDFVerifier(
        repo=repo,
        quarantine_dir=settings.quarantine_dir,
        model=model or settings.pdf_verifier_model,
        gray_low=settings.verify_gray_zone_low,
        gray_high=settings.verify_gray_zone_high,
        use_llm=use_llm,
    )

    click.echo(f"🔍 Verifying {len(pending)} PDFs against article metadata\n")
    counts = verifier.verify_batch(pending)

    click.echo(
        f"\n✓ Verification complete: {counts['match']} match, "
        f"{counts['mismatch']} mismatch (quarantined), "
        f"{counts['uncertain']} uncertain, {counts['unreadable']} unreadable"
    )


@main.command("verify-abstracts")
@click.option("--limit", default=None, type=int, help="Limit number of abstracts to check")
@click.option("--rerun", is_flag=True, help="Re-check abstracts that already have a check")
@click.option(
    "--report",
    type=click.Path(path_type=Path),
    default=None,
    help="CSV of flagged abstracts (default: reports dir)",
)
@click.pass_context
def verify_abstracts(ctx, limit, rerun, report):
    """
    Check that each abstract belongs to its paper, against the verified PDF.

    Share of the abstract's content words found in the PDF's first pages, ignoring
    spaces (abstract_check.py). Below the threshold the abstract is flagged and listed;
    it is never changed. Only new or changed abstracts are checked unless --rerun.
    """
    from collections import Counter
    from datetime import datetime

    import pandas as pd

    from cite_hustle import abstract_check as ac
    from cite_hustle.paths import expand
    from cite_hustle.verifier import PDFVerifier

    repo = ctx.obj["repo"]
    rows = repo.get_abstracts_for_pdf_check(rerun=rerun, limit=limit)
    click.echo(f"Checking {len(rows):,} abstracts against their verified PDFs")
    counts = Counter()
    for row in rows.itertuples():
        score = None
        if ac.is_junk(row.abstract):
            status = "junk"
        else:
            text = PDFVerifier.extract_head_text(expand(row.pdf_file_path), pages=ac.PDF_PAGES)
            score = ac.overlap(row.abstract, text)
            if text is None:
                status = "no_pdf_text"
            elif score is None:
                status = "too_short"
            else:
                status = "match" if score >= ac.MATCH_THRESHOLD else "mismatch"
        repo.record_abstract_check(row.doi, status, score, "pdf")
        counts[status] += 1
    click.echo("  " + ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items())))

    flagged = repo.get_flagged_abstracts()
    if flagged.empty:
        click.echo("✓ No flagged abstracts")
        return
    report = report or settings.reports_dir / f"abstract-checks-{datetime.now():%Y%m%d-%H%M%S}.csv"
    flagged.to_csv(report, index=False)
    click.echo(f"⚠️  {len(flagged):,} flagged abstracts (all checks so far): {report}")
    for row in flagged.head(20).itertuples():
        score = "" if pd.isna(row.score) else f"{row.score:.2f}"
        click.echo(f"  {row.status:11} {score:>4}  {row.doi}  {str(row.title)[:60]}")


@main.command("cross-check-abstracts")
@click.option(
    "--apply", is_flag=True, help="Record checks and replace mismatches (default: dry run)"
)
@click.option(
    "--sources",
    default="crossref,openalex,s2",
    show_default=True,
    help="DOI-exact abstract sources to compare against, in order",
)
@click.option("--limit", default=None, type=int, help="Limit number of abstracts to check")
@click.option("--rerun", is_flag=True, help="Re-check abstracts that already have a check")
@click.option(
    "--backup-dir",
    type=click.Path(path_type=Path),
    default=Path(".db-backups"),
    show_default=True,
    help="Where the pre-apply DB copy goes",
)
@click.option(
    "--backup/--no-backup",
    default=True,
    show_default=True,
    help="Copy the DB before --apply (the pipeline skips it; the CSV is an audit, not a rollback)",
)
@click.option(
    "--cache-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="CrossRef response cache (default: settings cache dir)",
)
@click.option(
    "--report",
    type=click.Path(path_type=Path),
    default=None,
    help="CSV of replacements (default: reports dir)",
)
@click.pass_context
def cross_check_abstracts(ctx, apply, sources, limit, rerun, backup_dir, backup, cache_dir, report):
    """
    Compare abstracts from fuzzy-matched sources (SSRN, NBER) with a DOI-exact abstract.

    A title match can attach another paper's abstract. Each such abstract is compared
    with the paper's DOI-exact abstract (CrossRef cache, then OpenAlex, then Semantic
    Scholar); below the threshold it is replaced by the DOI-exact one. The API lookups
    run in the dry run too; only --apply writes.
    """
    import shutil
    import time
    from collections import Counter
    from datetime import datetime

    import pandas as pd

    from cite_hustle import abstract_check as ac
    from cite_hustle.collectors.abstract_sources import (
        OpenAlexBatchSource,
        SemanticScholarSource,
        crossref_abstracts_from_cache,
    )
    from cite_hustle.collectors.fallback_resolvers import ResolverError

    repo = ctx.obj["repo"]
    db = ctx.obj["db"]
    rows = repo.get_abstracts_for_source_check(rerun=rerun, limit=limit)
    click.echo(f"Abstracts from fuzzy-matched sources to check: {len(rows):,}")

    comparators = {}  # lowercased DOI -> (source, DOI-exact abstract)
    complete = True  # every source answered for every DOI
    titles = dict(zip(rows["doi"].str.lower(), rows["title"]))
    for source in [s.strip() for s in sources.split(",") if s.strip()]:
        missing = [d for d in rows["doi"] if d.lower() not in comparators]
        if not missing:
            break
        found = {}
        if source == "crossref":
            found = crossref_abstracts_from_cache(cache_dir or settings.cache_dir, missing)
        elif source in ("openalex", "s2"):
            fetcher = OpenAlexBatchSource() if source == "openalex" else SemanticScholarSource()
            size = fetcher.BATCH_SIZE
            for start in range(0, len(missing), size):
                try:
                    found.update(fetcher.fetch(missing[start : start + size]))
                except ResolverError as exc:
                    click.echo(f"  {source} stopped at {start:,}/{len(missing):,}: {exc}")
                    complete = False
                    break
                time.sleep(1.0)
        else:
            raise click.BadParameter(f"Unknown source: {source}")
        for doi, abstract in found.items():
            # An unusable abstract from one source leaves room for the next source
            title = titles.get(doi.lower())
            if abstract and ac.usable_comparator(title, abstract, strict=source != "crossref"):
                comparators.setdefault(doi.lower(), (source, abstract))
        click.echo(f"  {source}: {sum(1 for a in found.values() if a):,} DOI-exact abstracts")

    decisions = []
    for row in rows.itertuples():
        source, exact = comparators.get(row.doi.lower(), (None, None))
        score = ac.overlap(row.abstract, exact) if exact else None
        if not exact:
            status = "no_comparator"
        elif score is None:
            status = "too_short"
        else:
            status = "match" if score >= ac.SOURCE_MATCH_THRESHOLD else "replaced"
        decisions.append((row.doi, status, score, source, row.abstract, exact))
    counts = Counter(d[1] for d in decisions)
    click.echo("  " + ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items())))

    replaced = [d for d in decisions if d[1] == "replaced"]
    if replaced:
        report = report or (
            settings.reports_dir / f"abstract-replacements-{datetime.now():%Y%m%d-%H%M%S}.csv"
        )
        pd.DataFrame(
            [(d, round(sc, 3), src, old[:300], new[:300]) for d, _, sc, src, old, new in replaced],
            columns=["doi", "score", "source", "old_abstract", "new_abstract"],
        ).to_csv(report, index=False)
        click.echo(f"Replacements ({len(replaced):,}): {report}")

    if not apply:
        click.echo("\nDry run: nothing written. Re-run with --apply.")
        return
    if not decisions:
        return

    if backup:
        db.conn.execute("CHECKPOINT")
        db_file = Path(db.db_path)  # the file this connection opened
        target = backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(db_file, target / db_file.name)
        click.echo(f"\nBackup: {target / db_file.name}")

    db.conn.begin()  # all or nothing: the pipeline runs this without a backup
    try:
        for doi, status, score, source, _, exact in decisions:
            if status == "no_comparator" and not complete:
                continue  # a source failed: try these again next run
            if status == "replaced":
                repo.set_abstract(doi, exact)
                repo.log_processing(doi, "cross_check_abstract", "replaced", source)
            repo.record_abstract_check(doi, status, score, source or "none")
    except Exception:
        db.conn.rollback()
        raise
    db.conn.commit()
    click.echo(f"Recorded {len(decisions):,} checks, replaced {len(replaced):,} abstracts")
    if replaced:
        db.create_fts_indexes()
        click.echo("✓ FTS indexes rebuilt")


@main.command("repair-abstracts")
@click.option("--apply", is_flag=True, help="Replace the abstracts (default: dry run)")
@click.option(
    "--backup-dir",
    type=click.Path(path_type=Path),
    default=Path(".db-backups"),
    show_default=True,
    help="Where the pre-repair DB copy goes",
)
@click.option(
    "--cache-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="CrossRef response cache (default: settings cache dir)",
)
@click.pass_context
def repair_abstracts(ctx, apply, backup_dir, cache_dir):
    """
    Replace SSRN page text and publisher placeholders stored as abstracts.

    Takes the DOI-exact CrossRef abstract from the local cache; else, for SSRN page
    text, the abstract cut out of it; else clears it so `make abstracts` (DOI-exact
    sources) can fill it.
    """
    import shutil
    from collections import Counter
    from datetime import datetime

    from cite_hustle import abstract_check as ac
    from cite_hustle.collectors.abstract_sources import crossref_abstracts_from_cache

    repo = ctx.obj["repo"]
    db = ctx.obj["db"]
    junk = repo.get_junk_abstracts()
    crossref = crossref_abstracts_from_cache(cache_dir or settings.cache_dir, junk["doi"])
    plan = []
    for row in junk.itertuples():
        new, action = crossref.get(row.doi.lower()), "crossref"
        if not new and ac.is_ssrn_page_text(row.abstract):
            new, action = ac.cut_abstract_from_page_text(row.abstract), "cut_from_page_text"
        if not new:
            action = "clear"
        plan.append((row.doi, action, new, row.abstract))
    counts = Counter(action for _, action, _, _ in plan)
    click.echo(
        f"Junk abstracts: {len(plan):,} ("
        + ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items()))
        + ")"
    )
    for doi, action, new, old in plan[:10]:
        click.echo(f"  {action:18} {doi}: {old[:50]!r} -> {(new or '')[:60]!r}")

    if not apply:
        click.echo("\nDry run: nothing changed. Re-run with --apply.")
        return
    if not plan:
        return

    db.conn.execute("CHECKPOINT")
    db_file = Path(db.db_path)  # the file this connection opened
    backup = backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_file, backup / db_file.name)
    click.echo(f"\nBackup: {backup / db_file.name}")

    for doi, action, new, _ in plan:
        repo.set_abstract(doi, new)
        repo.log_processing(doi, "repair_abstract", action)
    click.echo(f"Repaired {len(plan):,} abstracts. Then: make abstracts (fills the cleared ones)")
    db.create_fts_indexes()
    click.echo("✓ FTS indexes rebuilt")


@main.command("wiki-ingest")
@click.option(
    "--limit", default=None, type=int, help="Papers per run (default: config wiki_ingest_batch)"
)
@click.option("--dry-run", is_flag=True, help="Show the batch without running process-paper")
@click.option(
    "--refresh", is_flag=True, help="Rebuild existing source pages (preserves free-text notes)"
)
@click.option(
    "--keys", multiple=True, help="Re-ingest only these bib_keys (implies --refresh candidates)"
)
@click.option(
    "--handoff",
    is_flag=True,
    help="Leave process-paper to the worker (wiki-work); default from wiki_remote_worker",
)
@click.pass_context
def wiki_ingest(ctx, limit, dry_run, refresh, keys, handoff):
    """
    Summarize verified PDFs into the research wiki via process-paper.

    Selects verified-but-not-ingested PDFs, assigns stable bib_keys, writes the
    ingestion manifest, and runs process-paper (deep extraction + verifier LLM)
    in its own venv. Source pages land in wiki/sources/; indexes are rebuilt.

    With --handoff (or CITE_HUSTLE_WIKI_REMOTE_WORKER=true), process-paper runs
    on another machine instead: this records the pages the worker has written
    and writes the manifest of all remaining papers for its next wiki-work run.
    """
    import os

    from cite_hustle.wiki.bridge import WikiBridge
    from cite_hustle.wiki.indexes import generate_indexes

    repo = ctx.obj["repo"]
    handoff = handoff or settings.wiki_remote_worker

    if handoff:
        if refresh or keys:
            click.echo("✗ --refresh/--keys run process-paper; in handoff mode use the worker.")
            sys.exit(1)
        bridge = WikiBridge(
            repo=repo,
            wiki_dir=settings.wiki_dir,
            pdf_dir=settings.pdf_storage_dir,
            process_paper_dir=settings.process_paper_dir,
            analyst_model=settings.analyst_model,
            verifier_model=settings.wiki_verifier_model,
        )
        batch = repo.get_verified_pdfs_not_ingested(limit=limit)
        if dry_run:
            click.echo(f"{len(batch)} verified PDFs not yet ingested (dry run; nothing written)")
            return
        outcomes, n_handed = bridge.handoff(batch)
        counts = {s: sum(1 for v in outcomes.values() if v == s) for s in set(outcomes.values())}
        click.echo(f"✓ Recorded worker pages: {counts or 'none new'}")
        click.echo(f"✓ Handed {n_handed} papers to the worker (wiki/ingest_manifest.json)")
        pages = repo.get_ingested_wiki_pages()
        written = generate_indexes(pages, settings.wiki_dir)
        click.echo(f"✓ Index pages regenerated: {', '.join(p.name for p in written)}")
        return

    if not os.environ.get("OLLAMA_API_KEY"):
        click.echo("✗ OLLAMA_API_KEY not set; process-paper needs it. Aborting.")
        sys.exit(1)
    if not (settings.process_paper_dir / "pyproject.toml").exists():
        click.echo(f"✗ process-paper not found at {settings.process_paper_dir}")
        sys.exit(1)

    bridge = WikiBridge(
        repo=repo,
        wiki_dir=settings.wiki_dir,
        pdf_dir=settings.pdf_storage_dir,
        process_paper_dir=settings.process_paper_dir,
        analyst_model=settings.analyst_model,
        verifier_model=settings.wiki_verifier_model,
    )

    batch = repo.get_verified_pdfs_not_ingested(limit=limit or settings.wiki_ingest_batch)
    if batch.empty:
        click.echo("✓ No verified PDFs pending wiki ingestion")
        pages = repo.get_ingested_wiki_pages()
        generate_indexes(pages, settings.wiki_dir)
        return

    bib_keys = bridge.assign_bib_keys(batch)
    if keys:
        keyset = set(keys)
        bib_keys = {doi: k for doi, k in bib_keys.items() if k in keyset}
        batch = batch[batch["doi"].isin(bib_keys.keys())]

    click.echo(f"📖 Ingesting {len(batch)} papers into {settings.wiki_dir}")
    for doi, key in bib_keys.items():
        click.echo(f"  {key}  ({doi})")
    if dry_run:
        click.echo("\n(dry run; nothing executed)")
        return

    manifest_path = bridge.write_manifest(batch, bib_keys)
    exit_code = bridge.run_process_paper(manifest_path, list(bib_keys.values()), refresh=refresh)
    if exit_code != 0:
        click.echo(f"⚠️  process-paper exited with code {exit_code}; reconciling anyway")

    outcomes = bridge.reconcile(bib_keys)
    counts = {s: sum(1 for v in outcomes.values() if v == s) for s in set(outcomes.values())}
    click.echo(f"\n✓ Wiki ingestion complete: {counts}")

    pages = repo.get_ingested_wiki_pages()
    written = generate_indexes(pages, settings.wiki_dir)
    click.echo(f"✓ Index pages regenerated: {', '.join(p.name for p in written)}")


@main.command("wiki-work")
def wiki_work():
    """
    Worker side of the split: run process-paper over the handed-over manifest.

    Never opens the database, so it runs on any machine with process-paper and
    the Dropbox wiki and pdfs folders. Papers that already have a source page
    are skipped, so an interrupted run resumes where it stopped. The runner
    records the new pages on its next wiki-ingest.
    """
    import os

    from cite_hustle.wiki.bridge import MANIFEST_NAME, WikiBridge

    manifest_path = settings.wiki_dir / MANIFEST_NAME
    if not os.environ.get("OLLAMA_API_KEY"):
        click.echo("✗ OLLAMA_API_KEY not set; process-paper needs it. Aborting.")
        sys.exit(1)
    if not (settings.process_paper_dir / "pyproject.toml").exists():
        click.echo(f"✗ process-paper not found at {settings.process_paper_dir}")
        sys.exit(1)
    if not manifest_path.exists():
        click.echo(f"✗ No manifest at {manifest_path}; run wiki-ingest --handoff on the runner")
        sys.exit(1)

    bridge = WikiBridge(
        repo=None,
        wiki_dir=settings.wiki_dir,
        pdf_dir=settings.pdf_storage_dir,
        process_paper_dir=settings.process_paper_dir,
        analyst_model=settings.analyst_model,
        verifier_model=settings.wiki_verifier_model,
    )
    sys.exit(bridge.run_process_paper(manifest_path, keys=[]))


@main.command("pipeline")
@click.option(
    "--profile",
    type=click.Choice(["monthly", "incremental"]),
    default="incremental",
    help="monthly = full refresh incl. collect/enrich; incremental = scrape onwards",
)
@click.option(
    "--stages",
    "stages_csv",
    default=None,
    help="Comma-separated stage subset (requests,collect,scrape,enrich,download,"
    "fallbacks,institutional,verify,ingest,index,fts)",
)
@click.option("--year", default=None, type=int, help="Target year (default: current year)")
@click.option("--report/--no-report", default=True, help="Write a markdown run report")
@click.pass_context
def pipeline(ctx, profile, stages_csv, year, report):
    """
    Run the full pipeline unattended (used by the scheduled jobs).

    Chains the individual commands in-process with per-stage bookkeeping in
    pipeline_runs. A failing stage is recorded and the run continues (except
    collect). A markdown report lands in the Dropbox reports/ folder.
    """
    from datetime import datetime

    from cite_hustle import pipeline as pl

    repo = ctx.obj["repo"]
    target_year = year or datetime.now().year

    stage_list = (
        [s.strip() for s in stages_csv.split(",") if s.strip()]
        if stages_csv
        else pl.PROFILES[profile]
    )
    unknown = [s for s in stage_list if s not in pl.PROFILES["monthly"]]
    if unknown:
        raise click.BadParameter(f"Unknown stages: {unknown}")

    stage_invokes = {
        "requests": lambda: ctx.invoke(process_requests),
        "collect": lambda: ctx.invoke(
            collect,
            field="all",
            year_start=target_year,
            year_end=target_year,
            force=True,
            skip_fts_rebuild=True,
        ),
        "scrape": lambda: ctx.invoke(scrape, delay=settings.crawl_delay),
        "enrich": lambda: ctx.invoke(enrich_openalex, year_start=target_year, year_end=target_year),
        "download": lambda: ctx.invoke(download),
        "fallbacks": lambda: ctx.invoke(resolve_fallbacks, limit=settings.fallback_batch),
        "institutional": lambda: ctx.invoke(institutional, limit=settings.institutional_batch),
        # Cross-check before verify-abstracts: a current PDF check of an abstract excludes
        # it from the cross-check, and the PDF check only flags while the cross-check replaces
        "verify": lambda: (
            ctx.invoke(verify_pdfs),
            ctx.invoke(cross_check_abstracts, apply=True, backup=False),
            ctx.invoke(verify_abstracts),
        ),
        "ingest": lambda: ctx.invoke(wiki_ingest),
        "index": lambda: ctx.invoke(wiki_index),
        "fts": lambda: ctx.invoke(rebuild_fts),
    }

    lock = pl.acquire_pipeline_lock()
    run_id = pl.make_run_id(profile)
    click.echo(f"🚀 Pipeline run {run_id}: {' → '.join(stage_list)}\n")

    try:
        for stage in stage_list:
            stage_id = repo.start_pipeline_stage(run_id, stage)
            click.echo(f"\n{'=' * 60}\n▶ STAGE: {stage}\n{'=' * 60}")
            try:
                stage_invokes[stage]()
                repo.finish_pipeline_stage(stage_id, "success")
            except SystemExit as exc:
                status = "failed" if exc.code else "success"
                repo.finish_pipeline_stage(stage_id, status, pl.stage_detail(exit_code=exc.code))
                if status == "failed" and stage in pl.ABORT_ON_FAILURE:
                    click.echo(f"✗ Stage '{stage}' failed; aborting run")
                    break
            except Exception as exc:
                repo.finish_pipeline_stage(stage_id, "failed", pl.stage_detail(error=str(exc)))
                click.echo(f"✗ Stage '{stage}' failed: {exc}")
                if stage in pl.ABORT_ON_FAILURE:
                    click.echo("  Aborting run (later stages depend on it)")
                    break
    finally:
        if report:
            path = pl.write_run_report(repo, settings.reports_dir, run_id)
            click.echo(f"\n📋 Run report: {path}")
        lock.close()

    click.echo(f"\n✓ Pipeline run {run_id} finished")


@main.command("wiki-index")
@click.pass_context
def wiki_index(ctx):
    """Regenerate the wiki index pages (by journal, by year, topics)."""
    from cite_hustle.wiki.indexes import generate_indexes

    repo = ctx.obj["repo"]
    pages = repo.get_ingested_wiki_pages()
    written = generate_indexes(pages, settings.wiki_dir)
    click.echo(f"✓ Regenerated: {', '.join(str(p) for p in written)}")


@main.command("export-pdfgrabba")
@click.option(
    "--manifest",
    "manifest_path",
    required=True,
    type=click.Path(path_type=Path, dir_okay=False),
    help="Existing pdfgrabba download_manifest.json to merge into.",
)
@click.option("--dry-run", is_flag=True, help="Report the merge without writing the manifest.")
@click.option(
    "--limit",
    default=None,
    type=click.IntRange(min=1),
    help="Deterministic maximum number of eligible residuals.",
)
@click.option(
    "--create",
    is_flag=True,
    help="Allow creation when the supplied manifest does not exist.",
)
@click.pass_context
def export_pdfgrabba(ctx, manifest_path, dry_run, limit, create):
    """Append terminal Elsevier residuals to a pdfgrabba manifest.

    This command reads DuckDB without mutation and never invokes pdfgrabba,
    a browser, a downloader, or an API. Existing manifest entries always win.
    Do not run it while pdfgrabba is actively rewriting the same manifest.
    """
    from cite_hustle.pdfgrabba_export import PdfgrabbaExportError, export_to_pdfgrabba

    repo = ctx.obj["repo"]
    residuals = repo.get_terminal_elsevier_residuals(limit=limit)

    click.echo("⚠️  Do not run this exporter while pdfgrabba is rewriting the same manifest.")
    try:
        summary = export_to_pdfgrabba(
            manifest_path,
            residuals.to_dict("records"),
            create=create,
            dry_run=dry_run,
        )
    except PdfgrabbaExportError as exc:
        raise click.ClickException(str(exc)) from exc

    action = "Would append" if dry_run else "Appended"
    click.echo(f"Eligible terminal Elsevier residuals: {summary.eligible}")
    click.echo(f"Existing manifest entries: {summary.existing}")
    click.echo(f"Already present by normalized DOI: {summary.already_present}")
    click.echo(f"{action}: {summary.added}")
    click.echo(f"Final manifest entries: {summary.final}")
    if dry_run:
        click.echo("Dry run: manifest left unchanged.")


@main.command("import-pdfgrabba")
@click.option(
    "--manifest",
    "manifest_path",
    required=True,
    type=click.Path(path_type=Path, dir_okay=False),
    help="pdfgrabba download_manifest.json whose completed files should be imported.",
)
@click.option("--dry-run", is_flag=True, help="Report import outcomes without writing DuckDB.")
@click.option(
    "--limit",
    default=None,
    type=click.IntRange(min=1),
    help="Deterministic maximum number of ready PDFs to import.",
)
@click.pass_context
def import_pdfgrabba(ctx, manifest_path, dry_run, limit):
    """Register completed pdfgrabba files for verification and wiki ingestion."""
    from cite_hustle.pdfgrabba_import import PdfgrabbaImportError, import_from_pdfgrabba

    repo = ctx.obj["repo"]
    try:
        summary = import_from_pdfgrabba(
            repo,
            manifest_path,
            dry_run=dry_run,
            limit=limit,
        )
    except PdfgrabbaImportError as exc:
        raise click.ClickException(str(exc)) from exc

    action = "Would import" if dry_run else "Imported"
    click.echo(f"Manifest entries: {summary.manifest_entries}")
    click.echo(f"Completed pdfgrabba entries: {summary.terminal_entries}")
    click.echo(f"Ignored non-terminal entries: {summary.ignored_status}")
    click.echo(f"Already present in DuckDB: {summary.already_present}")
    click.echo(f"Missing DOI: {summary.empty_doi}")
    click.echo(f"DOI absent from DuckDB: {summary.unresolved_doi}")
    click.echo(f"Missing file: {summary.missing_file}")
    click.echo(f"Invalid PDF: {summary.invalid_pdf}")
    click.echo(f"Ready files: {summary.ready}")
    click.echo(f"{action}: {summary.selected if dry_run else summary.imported}")
    if summary.ready > summary.selected:
        click.echo(f"Deferred by --limit: {summary.ready - summary.selected}")
    if not dry_run and summary.imported:
        click.echo("Next: run 'poetry run cite-hustle verify-pdfs', then 'wiki-ingest'.")


@main.command()
@click.option("--top-journals", default=10, type=int, help="Number of top journals to show")
@click.option("--recent", default=10, type=int, help="Recent processing entries to show")
@click.option("--missing-by-journal", default=0, type=int, help="Show missing-abstracts bar chart")
@click.option("--bar-width", default=30, type=int, help="Width of missing-abstracts bars")
@click.option(
    "--html/--no-html",
    default=True,
    help="Also write the self-contained HTML dashboard (default: reports/dashboard.html)",
)
@click.option("--out", "out_path", type=click.Path(path_type=Path), help="HTML output path")
@click.option("--open", "open_html", is_flag=True, help="Open the HTML dashboard afterwards")
@click.pass_context
def dashboard(ctx, top_journals, recent, missing_by_journal, bar_width, html, out_path, open_html):
    """Show a dashboard-style overview of database contents."""
    repo = ctx.obj["repo"]
    if html:
        from cite_hustle.dashboard_html import write_dashboard

        out_path = write_dashboard(
            repo, settings.db_path, out_path or settings.reports_dir / "dashboard.html"
        )
        click.echo(f"📊 HTML dashboard: {out_path}")
        if open_html:
            import subprocess
            import webbrowser

            if sys.platform == "darwin":
                subprocess.run(["open", "-a", "Safari", str(out_path)], check=False)
            else:
                webbrowser.open(out_path.resolve().as_uri())
    stats = repo.get_statistics()
    missing_abstracts = repo.get_missing_abstract_count()
    openalex_enriched = repo.get_openalex_enriched_count()
    top = repo.get_top_journals(limit=top_journals)
    recent_rows = repo.get_recent_processing(limit=recent)
    missing_chart = None
    if missing_by_journal:
        missing_chart = repo.get_missing_abstracts_by_journal(limit=missing_by_journal)

    click.echo("\n" + "=" * 60)
    click.echo("📊 CITE-HUSTLE DASHBOARD")
    click.echo("=" * 60)

    click.echo(f"\n📚 Articles: {stats['total_articles']:,}")
    click.echo(f"🌐 SSRN abstracts: {stats['ssrn_scraped']:,}")
    click.echo(f"🧩 Missing abstracts: {missing_abstracts:,}")
    click.echo(f"🧠 OpenAlex enriched: {openalex_enriched:,}")
    click.echo(f"📄 PDFs downloaded: {stats['pdfs_downloaded']:,}")

    if stats["pending_ssrn_scrapes"] > 0:
        click.echo(f"\n⏳ Pending SSRN scrapes: {stats['pending_ssrn_scrapes']:,}")
    if stats["pending_pdf_downloads"] > 0:
        click.echo(f"⏳ Pending PDF downloads: {stats['pending_pdf_downloads']:,}")

    if top:
        click.echo("\n🏷️  Top journals:")
        for row in top:
            click.echo(f"  • {row['journal_name']}: {row['count']:,}")

    if missing_chart:
        click.echo("\n🧱 Missing abstracts by journal:")
        max_count = max(row["missing_count"] for row in missing_chart) if missing_chart else 0
        for row in missing_chart:
            journal = row["journal_name"]
            missing_count = row["missing_count"]
            total_count = row.get("total_count") or 0
            missing_pct = row.get("missing_pct") or 0.0
            bar_len = int((missing_count / max_count) * bar_width) if max_count else 0
            bar = "█" * bar_len
            click.echo(
                f"  • {journal}: {missing_count:,}/{total_count:,} ({missing_pct:.1%}) {bar}"
            )

    if recent_rows:
        click.echo("\n🕒 Recent processing:")
        for row in recent_rows:
            error = f" | {row['error_message']}" if row["error_message"] else ""
            click.echo(
                f"  • {row['processed_at']} | {row['stage']} | {row['status']} | {row['doi']}{error}"
            )

    click.echo("\n" + "=" * 60 + "\n")


@main.command()
@click.pass_context
def status(ctx):
    """Show database statistics and progress"""
    repo = ctx.obj["repo"]

    stats = repo.get_statistics()

    click.echo("\n" + "=" * 50)
    click.echo("📊 CITE-HUSTLE STATUS")
    click.echo("=" * 50)

    click.echo(f"\n📁 Database: {settings.db_path}")
    db_size = settings.db_path.stat().st_size / 1024 / 1024 if settings.db_path.exists() else 0
    click.echo(f"   Size: {db_size:.2f} MB")

    click.echo(f"\n📚 Articles: {stats['total_articles']:,}")

    if stats["by_year"]:
        click.echo("\n   Recent years:")
        for year_stat in stats["by_year"][:5]:
            click.echo(f"     {year_stat['year']}: {year_stat['count']:,} articles")

    click.echo(f"\n🌐 SSRN pages scraped: {stats['ssrn_scraped']:,}")
    click.echo(f"📄 PDFs downloaded: {stats['pdfs_downloaded']:,}")

    # Pending tasks
    if stats["pending_ssrn_scrapes"] > 0:
        click.echo(f"\n⏳ Pending SSRN scrapes: {stats['pending_ssrn_scrapes']:,}")

    if stats["pending_pdf_downloads"] > 0:
        click.echo(f"⏳ Pending PDF downloads: {stats['pending_pdf_downloads']:,}")

    if stats["pending_ssrn_scrapes"] == 0 and stats["pending_pdf_downloads"] == 0:
        click.echo("\n✓ All tasks complete!")

    click.echo("\n" + "=" * 50 + "\n")


@main.command()
@click.option("--limit", default=10, type=int, help="Number of articles to show")
@click.pass_context
def sample(ctx, limit):
    """Show a sample of articles in the database"""
    repo = ctx.obj["repo"]

    articles = repo.get_sample_articles(limit)

    if articles.empty:
        click.echo("\n⚠️  No articles in database. Run 'cite-hustle collect' first.")
        return

    click.echo(f"\n📚 Sample of {len(articles)} most recent articles:\n")

    for idx, row in articles.iterrows():
        click.echo(f"{idx + 1}. {row['title']}")
        click.echo(f"   Authors: {row['authors']}")
        click.echo(f"   Journal: {row['journal_name']} ({row['year']})")
        click.echo(f"   DOI: {row['doi']}")
        click.echo()


@main.command()
@click.argument("query")
@click.option("--limit", default=20, type=int, help="Number of results")
@click.option("--author", is_flag=True, help="Search by author instead of title")
@click.pass_context
def search(ctx, query, limit, author):
    """
    Search articles by title or author using full-text search

    Examples:
        cite-hustle search "earnings management"
        cite-hustle search "Smith" --author
        cite-hustle search "accounting" --limit 50
    """
    repo = ctx.obj["repo"]

    if author:
        click.echo(f"\n🔍 Searching authors for: '{query}'")
        results = repo.search_by_author(query, limit)
    else:
        click.echo(f"\n🔍 Searching titles for: '{query}'")
        results = repo.search_by_title(query, limit)

    if not results:
        click.echo(f"\n❌ No results found for '{query}'")
        click.echo("\nTips:")
        click.echo("  • Try different keywords or shorter terms")
        click.echo("  • Search uses full-text indexing with relevance ranking")
        click.echo("  • Use --author flag to search by author name")
        click.echo("  • Use 'cite-hustle sample' to see what's in the database")
        click.echo("\nIf you just added articles, the search index may need rebuilding:")
        click.echo("  poetry run cite-hustle rebuild-fts")
        return

    click.echo(f"\n✓ Found {len(results)} result{'s' if len(results) != 1 else ''}:\n")

    for i, result in enumerate(results, 1):
        click.echo(f"{i}. {result['title']}")
        click.echo(f"   Authors: {result['authors']}")
        click.echo(f"   Journal: {result['journal']} ({result['year']})")
        click.echo(f"   DOI: {result['doi']}")
        if "score" in result and result["score"]:
            click.echo(f"   Relevance: {result['score']:.2f}")
        click.echo()


@main.command("cleanup-non-articles")
@click.option("--apply", is_flag=True, help="Delete the records (default: dry run)")
@click.option(
    "--backup-dir",
    type=click.Path(path_type=Path),
    default=Path(".db-backups"),
    show_default=True,
    help="Where the pre-delete DB copy goes",
)
@click.pass_context
def cleanup_non_articles(ctx, apply, backup_dir):
    """
    Remove front matter (mastheads, reports, calls for papers, issue-level DOIs).

    Uses the same rule set as the collector filter (front_matter.py). Records with
    a PDF or wiki page are listed for review and never deleted.
    """
    import shutil
    from datetime import datetime

    repo = ctx.obj["repo"]
    db = ctx.obj["db"]
    df = repo.get_front_matter_candidates()
    protected = df[df["has_pdf"] | df["has_wiki"]]
    deletable = df[~(df["has_pdf"] | df["has_wiki"])]

    click.echo(f"Front-matter records: {len(df):,} ({len(deletable):,} deletable)")
    titles = deletable["title"].fillna("").str.strip().str.lower().str[:60].value_counts()
    for title, n in titles.head(30).items():
        click.echo(f"  {n:5,}  {title or '(empty title)'}")
    if len(titles) > 30:
        click.echo(f"  ... and {len(titles) - 30} more distinct titles")
    for row in protected.itertuples():
        click.echo(f"  kept (has PDF/wiki, review by hand): {row.doi}  {row.title}")

    if not apply:
        click.echo("\nDry run: nothing deleted. Re-run with --apply.")
        return
    if deletable.empty:
        return

    db.conn.execute("CHECKPOINT")
    db_file = Path(db.db_path)  # the file this connection opened
    backup = backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_file, backup / db_file.name)
    click.echo(f"\nBackup: {backup / db_file.name}")

    counts = repo.delete_articles(list(deletable["doi"]))
    click.echo("Deleted: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()))
    db.create_fts_indexes()
    click.echo("✓ FTS indexes rebuilt")


@main.command("merge-duplicates")
@click.option("--apply", is_flag=True, help="Merge the duplicates (default: dry run)")
@click.option(
    "--backup-dir",
    type=click.Path(path_type=Path),
    default=Path(".db-backups"),
    show_default=True,
    help="Where the pre-merge DB copy goes",
)
@click.option(
    "--cache-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="CrossRef response cache with page numbers (default: settings cache dir)",
)
@click.option(
    "--report",
    type=click.Path(path_type=Path),
    default=None,
    help="CSV of every proposed merge and held pair (default: reports dir)",
)
@click.pass_context
def merge_duplicates(ctx, apply, backup_dir, cache_dir, report):
    """
    Merge papers stored under two DOIs onto one DOI (rule in duplicates.py).

    Same journal and title, compatible authors, years at most one apart, and the same
    CrossRef start page. JSTOR DOIs never win. Pairs without page data are listed, not
    merged. Run after refresh-metadata, so the CrossRef cache is complete.
    """
    import shutil
    from datetime import datetime

    import pandas as pd

    from cite_hustle import duplicates as dup

    repo = ctx.obj["repo"]
    db = ctx.obj["db"]
    articles = repo.get_articles_for_dedup()
    records = [
        dup.Record(
            r.doi, r.title, r.authors, None if pd.isna(r.year) else int(r.year), r.journal_issn
        )
        for r in articles.itertuples()
    ]
    candidates = dup.same_title_groups(records)
    crossref = dup.load_crossref_pages(
        cache_dir or settings.cache_dir, [r.doi for g in candidates for r in g]
    )
    for group in candidates:
        for r in group:
            r.page, r.cites = crossref.get(r.doi.lower(), (None, 0))
    current = dup.current_prefixes(records)
    scan = dup.find_duplicates(candidates, current)
    # DOIs CrossRef has turned into aliases are no longer listed, so they have no page:
    # ask CrossRef about those (answers cached for the next run)
    aliases = dup.resolve_aliases(
        dup.dois_to_check_for_alias(scan, crossref),
        cache_dir or settings.cache_dir,
        mailto=settings.crossref_email,
        log=click.echo,
    )
    if any(aliases.values()):
        for group in candidates:
            for r in group:
                r.alias_of = aliases.get(r.doi.lower()) or None
                if r.alias_of and r.page is None:  # the target's record is the work itself
                    r.page = crossref.get(r.alias_of, (None, 0))[0]
        scan = dup.find_duplicates(candidates, current)
    by_doi = {r.doi: r for g in candidates for r in g}

    n_drop = sum(len(g.drop) for g in scan.groups)
    click.echo(
        f"Same-title groups: {len(candidates):,}; merge groups: {len(scan.groups):,} "
        f"({n_drop:,} articles to remove); held without page data: "
        f"{len(scan.held_no_pages):,} pairs; conflicting clusters skipped: {len(scan.conflicted)}; "
        f"CrossRef aliases among checked DOIs: {sum(bool(v) for v in aliases.values()):,}"
    )

    def row(action, x, y):
        return [
            action,
            x.doi,
            y.doi,
            x.year,
            y.year,
            x.page,
            y.page,
            x.cites,
            y.cites,
            y.alias_of or "",
            x.authors,
            y.authors,
            x.title,
        ]

    rows = [row("merge", by_doi[g.keep], by_doi[d]) for g in scan.groups for d in g.drop]
    rows += [row("held", by_doi[a], by_doi[b]) for a, b in scan.held_no_pages]
    rows += [row("conflict", by_doi[m[0]], by_doi[d]) for m in scan.conflicted for d in m[1:]]
    df = pd.DataFrame(
        rows,
        columns=[
            "action",
            "keep",
            "drop",
            "year_keep",
            "year_drop",
            "page_keep",
            "page_drop",
            "cites_keep",
            "cites_drop",
            "drop_alias_of",
            "authors_keep",
            "authors_drop",
            "title",
        ],
    )
    report = report or settings.reports_dir / f"merge-duplicates-{datetime.now():%Y%m%d-%H%M%S}.csv"
    df.to_csv(report, index=False)
    click.echo(f"Full list: {report}")

    merges = df[df.action == "merge"]
    combos = merges["keep"].str.split("/").str[0] + " < " + merges["drop"].str.split("/").str[0]
    for combo, n in combos.value_counts().head(20).items():
        click.echo(f"  {n:5,}  {combo}")
    for row in df[df.action != "merge"].itertuples():
        click.echo(f"  {row.action}: {row.keep} / {row.drop}  {str(row.title)[:60]}")

    dup_keys = repo.find_duplicate_keys()
    for table, keys in dup_keys.items():
        for k in keys:
            kind = "identical rows" if k["n_distinct"] == 1 else "DIFFERENT rows"
            click.echo(f"  duplicate key in {table}: {k} ({kind})")

    if not apply:
        click.echo("\nDry run: nothing merged. Re-run with --apply.")
        return
    if any(k["n_distinct"] != 1 for keys in dup_keys.values() for k in keys):
        raise click.ClickException("Duplicate primary keys with differing rows; fix by hand first.")
    if not scan.groups:
        return

    db.conn.execute("CHECKPOINT")
    db_file = Path(db.db_path)  # the file this connection opened
    backup = backup_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_file, backup / db_file.name)
    click.echo(f"\nBackup: {backup / db_file.name}")

    if dup_keys:
        click.echo(f"Repaired duplicate keys: {repo.repair_identical_duplicate_rows()}")
    counts = repo.merge_duplicate_articles([(g.keep, g.drop) for g in scan.groups])
    skipped = counts.pop("skipped_wiki")
    click.echo("Merged: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()))
    for keep in skipped:
        click.echo(f"  skipped (dropped DOI has a wiki page, review by hand): {keep}")
    db.create_fts_indexes()
    click.echo("✓ FTS indexes rebuilt")


@main.command(name="rebuild-fts")
@click.pass_context
def rebuild_fts(ctx):
    """
    Rebuild full-text search indexes

    Use this command if search is not returning expected results.
    This rebuilds the FTS indexes to include all articles in the database.
    """
    db = ctx.obj["db"]
    repo = ctx.obj["repo"]

    click.echo("\n" + "=" * 60)
    click.echo("🔍 REBUILDING FULL-TEXT SEARCH INDEXES")
    click.echo("=" * 60)

    # Check article count
    count = repo.get_article_count()
    click.echo(f"\nArticles in database: {count:,}")

    if count == 0:
        click.echo("\n⚠️  No articles to index!")
        click.echo("Run: poetry run cite-hustle collect --field accounting --year-start 2023")
        return

    click.echo("\nRebuilding indexes...")
    try:
        db.create_fts_indexes()
        click.echo("✓ FTS indexes rebuilt successfully!")

        # Test search
        click.echo("\nTesting search...")
        results = repo.search_by_title("accounting", limit=3)
        if results:
            click.echo(f"✓ Search working! Found {len(results)} results for 'accounting'")
        else:
            click.echo("⚠️  Search returned no results (may be normal)")

    except Exception as e:
        click.echo(f"❌ Error rebuilding indexes: {e}")
        return

    click.echo("\n" + "=" * 60)
    click.echo("✓ REBUILD COMPLETE")
    click.echo("=" * 60)
    click.echo("\nYou can now search with: poetry run cite-hustle search 'your query'\n")


@main.command("request")
@click.argument("doi")
@click.option("--note", default=None, help="Why you want this paper (lands in the queue entry)")
def request_paper(doi, note):
    """Queue a DOI for acquisition by the runner (works on any machine).

    Appends to <dropbox_base>/requests.jsonl; the runner's pipeline drains the
    queue as its first stage, or run 'cite-hustle process-requests' manually.
    """
    from cite_hustle.requests_queue import append_request, queue_path

    if append_request(doi, note=note):
        click.echo(f"✓ Queued {doi} in {queue_path()}")
    else:
        click.echo(f"ℹ️  {doi} is already queued")


@main.command("login")
def login():
    """One-time EZproxy/ERNA login for institutional PDF downloads.

    Opens a visible Chrome on the persistent profile and navigates through
    EZproxy. Complete the ERNA login (incl. MFA) in the browser, then press
    Enter here. The session cookie persists in the profile, so scheduled
    institutional runs work unattended until it expires.
    """
    from cite_hustle.collectors.institutional import InstitutionalDownloader
    from cite_hustle.collectors.publisher_pdf import is_login_page

    downloader = InstitutionalDownloader(
        storage_dir=settings.pdf_storage_dir,
        profile_dir=settings.chrome_profile_dir,
        ezproxy_prefix=settings.ezproxy_prefix,
        headless=False,
    )
    downloader.setup_webdriver()
    try:
        downloader.driver.get(settings.ezproxy_prefix + settings.login_probe_url)
        click.echo("🌐 Complete the ERNA login in the browser window (incl. MFA).")
        click.pause("   Press any key here once the publisher page has loaded...")
        html, current = downloader.driver.page_source, downloader.driver.current_url
        if is_login_page(html, current):
            click.echo("✗ Still on the login page; session NOT established. Try again.")
            sys.exit(1)
        click.echo(f"✓ Session established (landed on {current.split('?')[0]})")
    finally:
        downloader.quit()


@main.command("institutional")
@click.option(
    "--limit",
    default=None,
    type=int,
    help="Limit number of articles (default: institutional_batch setting (50))",
)
@click.option("--delay", default=None, type=int, help="Seconds between articles")
@click.option("--recheck-days", default=90, type=int, help="Re-try no_match pairs after N days")
@click.option(
    "--headless/--no-headless",
    default=False,
    help="EZproxy usually works headful; keep visible on the runner",
)
@click.pass_context
def institutional(ctx, limit, delay, recheck_days, headless):
    """Fetch publisher PDFs through EUR's EZproxy (after fallbacks failed).

    Needs a live login session in the persistent Chrome profile; run
    'cite-hustle login' once (and again whenever runs abort with
    session_expired).
    """
    from datetime import datetime, timedelta

    from cite_hustle import acquire
    from cite_hustle.collectors.institutional import InstitutionalDownloader

    repo = ctx.obj["repo"]
    limit = limit if limit is not None else settings.institutional_batch
    articles = repo.get_articles_for_institutional(limit=limit)
    if articles.empty:
        click.echo("✓ No articles pending institutional resolution")
        return

    cutoff = datetime.now() - timedelta(days=recheck_days)
    error_cutoff = datetime.now() - timedelta(days=settings.error_recheck_days)
    already_checked = repo.get_recent_candidate_checks(cutoff, error_cutoff)

    downloader = InstitutionalDownloader(
        storage_dir=settings.pdf_storage_dir,
        profile_dir=settings.chrome_profile_dir,
        ezproxy_prefix=settings.ezproxy_prefix,
        headless=headless,
    )
    click.echo(f"🏛  Resolving {len(articles)} articles via EZproxy\n")
    downloader.setup_webdriver()
    try:
        counts = acquire.run_institutional_batch(
            repo,
            downloader,
            articles,
            delay=delay if delay is not None else settings.institutional_delay,
            already_checked=already_checked,
        )
    finally:
        downloader.quit()

    click.echo(
        f"\n✓ Institutional resolution: {counts['downloaded']} downloaded, "
        f"{counts['no_match']} without a PDF link, {counts['error']} errors"
    )
    if counts["aborted"]:
        if counts["abort_reason"] == "session_expired":
            click.echo("✗ Session expired: run 'poetry run cite-hustle login' and re-run")
        else:
            click.echo(
                "✗ Browser died and could not be rebuilt; check Chrome/chromedriver "
                "on this machine and re-run"
            )


@main.command("get")
@click.argument("doi")
@click.option("--no-institutional", is_flag=True, help="Skip the EZproxy browser stage")
@click.option("--no-verify", is_flag=True, help="Skip immediate PDF verification")
@click.pass_context
def get_paper(ctx, doi, no_institutional, no_verify):
    """Get one paper end-to-end: metadata -> OA fallbacks -> EZproxy -> verify.

    Runner-only (takes the DB write lock). From other machines use
    'cite-hustle request DOI' instead.
    """
    from cite_hustle import acquire

    repo = ctx.obj["repo"]
    out = acquire.acquire_one(
        repo, doi, use_institutional=not no_institutional, run_verify=not no_verify
    )
    icon = {"already_have": "✓", "downloaded": "✓"}.get(out["status"], "✗")
    click.echo(f"{icon} {doi}: {out['status']}")
    for key in ("source", "path", "verify_status", "detail"):
        if out.get(key):
            click.echo(f"   {key}: {out[key]}")
    if out["status"] == "session_expired":
        click.echo("   Run 'poetry run cite-hustle login' and retry.")
    elif out["status"] == "browser_error":
        click.echo(
            "   Browser failed to start or died; check Chrome/chromedriver on this "
            "machine and re-run"
        )


@main.command("process-requests")
@click.pass_context
def process_requests(ctx):
    """Drain the requests queue, acquiring each queued DOI end-to-end.

    Runner-only (takes the DB write lock). Resolved and metadata_not_found
    DOIs are dropped from the queue; other failures stay queued with an
    incremented attempt count and are dropped after 3 failed attempts.
    """
    from cite_hustle import acquire

    def acquire_and_echo(repo_, doi):
        out = acquire.acquire_one(repo_, doi)
        icon = {"already_have": "✓", "downloaded": "✓"}.get(out["status"], "✗")
        click.echo(f"{icon} {doi}: {out['status']}")
        return out

    repo = ctx.obj["repo"]
    counts = acquire.drain_requests(repo, acquire_fn=acquire_and_echo)
    click.echo(
        f"\n✓ Processed requests: {counts['resolved']} resolved, "
        f"{counts['kept']} kept, {counts['dropped']} dropped"
    )
    halted_reason = counts["halted_reason"]
    if halted_reason == "session_expired":
        click.echo("✗ Session expired: run 'poetry run cite-hustle login' and re-run")
    elif halted_reason == "browser_error":
        click.echo(
            "✗ Browser failed to start or died; check Chrome/chromedriver on this "
            "machine and re-run"
        )
    elif halted_reason and halted_reason.startswith("error:"):
        click.echo(
            f"✗ Drain halted on an unexpected error: {halted_reason}; "
            "queue preserved, re-run later"
        )


if __name__ == "__main__":
    main(obj={})
