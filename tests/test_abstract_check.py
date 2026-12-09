"""Abstract-vs-PDF check, junk abstracts, and the verify/repair commands."""

import json

from click.testing import CliRunner

from cite_hustle import abstract_check as ac
from conftest import add_article

ABSTRACT = (
    "We propose a model in which arbitrageurs act strategically in markets with entry "
    "costs. In a repeated game, arbitrageurs choose to specialize in some markets, which "
    "leads to the highest combined profits. We present evidence from the options market."
)
OTHER = (
    "This paper studies the spillovers of monetary policy and the mitigating role of "
    "foreign exchange interventions by combining deviations from a daily policy rule with "
    "high-frequency monetary policy shocks and daily exchange rate responses worldwide."
)
PAGE_TEXT = (
    "Download This PaperOpen PDF in BrowserAdd Paper to My LibraryShare:PermalinkUsing these "
    "links will ensure access to this page indefinitelyCopy URLCopy DOISupply Chain Shocks "
    "71 PagesPosted: 4 Jan 2024See all articles by Philip G. BergerDate Written: September "
    "13, 2025We examine the role of reporting quality in firms' responses to a supply chain "
    "shock. Our setting is the 1999 Taiwan earthquake, which disrupted supply chains for "
    "certain manufacturers.Keywords: reporting quality, supply chains"
)


def test_overlap_ignores_spaces_and_separates_wrong_abstracts():
    pdf_without_spaces = "Cover sheet Working Paper " + ABSTRACT.replace(" ", "")
    assert ac.overlap(ABSTRACT, pdf_without_spaces) == 1.0
    assert ac.overlap(OTHER, "Title page " + ABSTRACT) < ac.MATCH_THRESHOLD
    assert ac.overlap("Too short to judge.", ABSTRACT) is None
    assert ac.overlap(ABSTRACT, None) is None


def test_junk_detection_and_cut_out():
    assert ac.is_ssrn_page_text(PAGE_TEXT) and ac.is_junk(PAGE_TEXT)
    assert ac.is_placeholder(
        "An abstract is not available for this content so a preview has been provided."
    )
    assert not ac.is_junk(ABSTRACT)
    cut = ac.cut_abstract_from_page_text(PAGE_TEXT)
    assert cut.startswith("We examine the role of reporting quality")
    assert cut.endswith("certain manufacturers.")


def test_repository_never_stores_junk(repo):
    add_article(repo, "10.1/a")
    repo.upsert_abstract("10.1/a", "Your use of the JSTOR archive indicates your acceptance of")
    assert repo.get_ssrn_page_by_doi("10.1/a") is None
    repo.insert_ssrn_page("10.1/a", "https://ssrn.com/abstract=1", None, "a.html", PAGE_TEXT, 95)
    assert repo.get_ssrn_page_by_doi("10.1/a")["abstract"].startswith("We examine the role")


def _verified_pdf(repo, doi, abstract):
    add_article(repo, doi)
    repo.upsert_abstract(doi, abstract)
    repo.upsert_pdf_file(
        doi=doi,
        source="oa",
        source_url=None,
        pdf_url=None,
        pdf_file_path=f"/tmp/{doi.replace('/', '_')}.pdf",
    )
    repo.conn.execute("UPDATE pdf_files SET verify_status = 'match' WHERE doi = ?", [doi])


def test_verify_abstracts_flags_mismatch_and_rechecks_only_changes(repo, tmp_path, monkeypatch):
    from cite_hustle.cli import commands
    from cite_hustle.verifier import PDFVerifier

    _verified_pdf(repo, "10.1/ok", ABSTRACT)
    _verified_pdf(repo, "10.1/wrong", OTHER)  # its PDF is the ABSTRACT paper
    monkeypatch.setattr(PDFVerifier, "extract_head_text", staticmethod(lambda p, pages=2: ABSTRACT))

    def run(*args):
        return CliRunner().invoke(
            commands.verify_abstracts,
            ["--report", str(tmp_path / "r.csv"), *args],
            obj={"repo": repo},
        )

    first = run()
    assert first.exit_code == 0, first.output
    assert "match 1, mismatch 1" in first.output
    assert "10.1/wrong" in (tmp_path / "r.csv").read_text()
    assert "Checking 0 abstracts" in run().output  # nothing changed since
    repo.set_abstract("10.1/wrong", ABSTRACT)  # a corrected abstract is checked again
    again = run()
    assert "Checking 1 abstracts" in again.output and "✓ No flagged abstracts" in again.output


def test_repair_abstracts_prefers_crossref_then_cut_then_clear(repo, tmp_path):
    from cite_hustle.cli import commands

    for doi in ("10.1/cr", "10.1/cut", "10.1/clear"):
        add_article(repo, doi)
    # Stored as they were before the guards existed
    repo.conn.execute(
        "INSERT INTO ssrn_pages (doi, abstract) VALUES (?, ?), (?, ?), (?, ?)",
        [
            "10.1/cr",
            PAGE_TEXT,
            "10.1/cut",
            PAGE_TEXT,
            "10.1/clear",
            "An abstract is not available for this content so a preview has been provided.",
        ],
    )
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "cache_0000-0000_2024.json").write_text(
        json.dumps([{"DOI": "10.1/CR", "abstract": "<jats:p>" + OTHER + "</jats:p>"}])
    )

    def run(*args):
        return CliRunner().invoke(
            commands.repair_abstracts,
            ["--cache-dir", str(cache), *args],
            obj={"repo": repo, "db": repo.db},
        )

    dry = run()
    assert dry.exit_code == 0, dry.output
    assert "clear 1, crossref 1, cut_from_page_text 1" in dry.output
    assert repo.get_ssrn_page_by_doi("10.1/cut")["abstract"] == PAGE_TEXT

    applied = run("--apply", "--backup-dir", str(tmp_path / "bk"))
    assert applied.exit_code == 0, applied.output
    assert repo.get_ssrn_page_by_doi("10.1/cr")["abstract"] == OTHER
    assert repo.get_ssrn_page_by_doi("10.1/cut")["abstract"].startswith("We examine")
    assert repo.get_ssrn_page_by_doi("10.1/clear")["abstract"] is None
    assert repo.get_junk_abstracts().empty
    assert list((tmp_path / "bk").glob("*/test.duckdb"))


def test_cleanup_and_merge_remove_abstract_checks(repo):
    for doi in ("10.1/keep", "10.2307/drop", "10.1/gone"):
        add_article(repo, doi, title="Same Title")
        repo.upsert_abstract(doi, ABSTRACT)
        repo.record_abstract_check(doi, "match", 1.0, "pdf")
    repo.delete_articles(["10.1/gone"])
    repo.merge_duplicate_articles([("10.1/keep", ["10.2307/drop"])])
    assert repo.conn.execute("SELECT COUNT(*) FROM abstract_checks").fetchone()[0] == 0


def test_openalex_batch_source_reconstructs_and_backs_off(monkeypatch):
    import httpx

    from cite_hustle.collectors import abstract_sources as srcs

    monkeypatch.setattr(srcs.time, "sleep", lambda s: None)
    words = {}
    for i, w in enumerate(OTHER.split()):
        words.setdefault(w, []).append(i)
    calls = []

    def handler(request):
        calls.append(request.url.params["filter"])
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "results": [
                    {"doi": "https://doi.org/10.1/a", "abstract_inverted_index": words},
                    {"doi": "https://doi.org/10.1/b", "abstract_inverted_index": None},
                ]
            },
        )

    source = srcs.OpenAlexBatchSource(httpx.Client(transport=httpx.MockTransport(handler)))
    got = source.fetch(["10.1/A", "10.1/b", "10.1/x|y"])
    assert got == {"10.1/a": OTHER, "10.1/b": None}
    assert calls[-1] == "doi:10.1/a|10.1/b"


def test_cross_check_replaces_wrong_ssrn_abstract_with_doi_exact(repo, tmp_path):
    from cite_hustle.cli import commands

    rows = {"10.1/same": ABSTRACT, "10.1/friend": OTHER, "10.1/none": ABSTRACT, "10.1/pdf": OTHER}
    for doi, abstract in rows.items():
        add_article(repo, doi, title="Strategic Arbitrage in Segmented Markets")
        repo.insert_ssrn_page(doi, f"https://ssrn.com/{doi}", None, None, abstract, 90)
    repo.record_abstract_check("10.1/pdf", "match", 0.9, "pdf")  # a PDF check takes precedence
    cache = tmp_path / "cache"
    cache.mkdir()
    exact = [
        {"DOI": "10.1/same", "abstract": ABSTRACT},
        {"DOI": "10.1/friend", "abstract": ABSTRACT},
    ]
    (cache / "cache_0000-0000_2024.json").write_text(json.dumps(exact))

    def run(*args):
        return CliRunner().invoke(
            commands.cross_check_abstracts,
            [
                "--sources",
                "crossref",
                "--cache-dir",
                str(cache),
                "--report",
                str(tmp_path / "r.csv"),
                *args,
            ],
            obj={"repo": repo, "db": repo.db},
        )

    dry = run()
    assert dry.exit_code == 0, dry.output
    assert "to check: 3" in dry.output and "match 1, no_comparator 1, replaced 1" in dry.output
    assert repo.get_ssrn_page_by_doi("10.1/friend")["abstract"] == OTHER  # dry run
    applied = run("--apply", "--backup-dir", str(tmp_path / "bk"))
    assert applied.exit_code == 0, applied.output
    assert repo.get_ssrn_page_by_doi("10.1/friend")["abstract"] == ABSTRACT
    statuses = dict(repo.conn.execute("SELECT doi, status FROM abstract_checks").fetchall())
    assert statuses == {
        "10.1/same": "match",
        "10.1/friend": "replaced",
        "10.1/none": "no_comparator",
        "10.1/pdf": "match",
    }
    assert "to check: 0" in run().output
    assert repo.get_flagged_abstracts().empty
    repo.conn.execute(
        "UPDATE abstract_checks SET checked_at = now() - INTERVAL 31 DAY WHERE doi = '10.1/none'"
    )
    assert "to check: 1" in run().output  # no comparator a month ago: look again


def test_unusable_comparators_are_rejected():
    title = "Workfare and Human Capital Investment"
    assert not ac.usable_comparator(title, "Manisha Shah is a Professor of Public Policy at UCLA.")
    assert not ac.usable_comparator(
        title, "Jane Doe, Workfare and Human Capital Investment, Journal of Human Resources 56"
    )
    assert ac.usable_comparator(title, "We study how workfare programs shift human capital.")
    # Publisher (CrossRef) abstracts need not repeat a title word
    assert not ac.usable_comparator("Truncating Optimism", "Consensus estimates matter.")
    assert ac.usable_comparator("Truncating Optimism", "Consensus estimates matter.", strict=False)


def test_paper_text_is_not_a_comparator():
    title = "The Economics of Copyright \u201cFair Use\u201d in a Networked World"
    real = "We study how fair use rules shape copyright incentives in networked markets."
    assert ac.usable_comparator(title, real)
    # Citation header with straight quotes against a title with curly quotes
    assert not ac.usable_comparator(
        title, 'The Economics of Copyright "Fair Use" in a Networked World by Benjamin Klein.'
    )
    # Body text cut mid-word, acknowledgments, the publisher's editorial note
    assert not ac.usable_comparator(title, "dard regression techniques on copyright fair use data")
    assert not ac.usable_comparator(
        title, "<jats:p>dard regression techniques on copyright fair use</jats:p>", strict=False
    )
    assert not ac.usable_comparator(
        title, "Generous referee; remaining errors are my own. Fair use."
    )
    assert not ac.usable_comparator(
        title, "Garfinkel: Department of Economics, University of California. Fair use."
    )
    assert not ac.usable_comparator(
        title,
        "Contemporary Accounting ResearchVolume 29, Issue 2 p. 621-654 Fair Use. "
        "JANE DOE Rutgers UniversitySearch for more papers by this author",
    )
    # An acknowledgment footnote after a real opening does not reject it
    intro = "We study fair use and copyright in networked markets. " * 6
    assert ac.usable_comparator(title, intro + "We thank Jane Doe for helpful comments.")
    # The same words in a real abstract do not reject it
    assert ac.usable_comparator(
        title, "We study remaining errors in copyright fair use rulings and research assistance."
    )
    assert not ac.usable_comparator(
        title, "We thank the editor for very helpful comments on copyright and fair use."
    )
    assert not ac.usable_comparator(
        title,
        "This paper was accepted by Jane Doe, copyright. Conflict of Interest Statement: none.",
        strict=False,
    )
    # A real abstract that mentions acceptance or a conflict of interest stays usable
    assert ac.usable_comparator(
        title,
        "We matched students accepted by similar colleges; fair use of copyright data.",
    )


def test_cross_check_apply_is_all_or_nothing(repo, tmp_path, monkeypatch):
    from cite_hustle.cli import commands

    for doi in ("10.1/f1", "10.1/f2"):
        add_article(repo, doi, title="Strategic Arbitrage in Segmented Markets")
        repo.insert_ssrn_page(doi, f"https://ssrn.com/{doi}", None, None, OTHER, 90)
    cache = tmp_path / "cache"
    cache.mkdir()
    exact = [{"DOI": d, "abstract": ABSTRACT} for d in ("10.1/f1", "10.1/f2")]
    (cache / "cache_0000-0000_2024.json").write_text(json.dumps(exact))

    real = repo.record_abstract_check

    def fail_second(doi, *args):
        if doi == "10.1/f2":
            raise RuntimeError("disk full")
        real(doi, *args)

    monkeypatch.setattr(repo, "record_abstract_check", fail_second)
    result = CliRunner().invoke(
        commands.cross_check_abstracts,
        [
            "--sources",
            "crossref",
            "--cache-dir",
            str(cache),
            "--report",
            str(tmp_path / "r.csv"),
            "--apply",
            "--no-backup",
            "--backup-dir",
            str(tmp_path / "bk"),
        ],
        obj={"repo": repo, "db": repo.db},
    )
    assert isinstance(result.exception, RuntimeError)
    assert not (tmp_path / "bk").exists()
    assert repo.get_ssrn_page_by_doi("10.1/f1")["abstract"] == OTHER  # rolled back
    assert repo.conn.execute("SELECT count(*) FROM abstract_checks").fetchone() == (0,)
