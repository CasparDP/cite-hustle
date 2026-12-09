"""Pin profile contents so --stages validation covers every stage."""

from cite_hustle import pipeline as pl


def test_new_stages_in_profiles():
    for stage in ("requests", "institutional"):
        assert stage in pl.PROFILES["monthly"]
        assert stage in pl.PROFILES["incremental"]
    assert pl.PROFILES["incremental"][0] == "requests"  # user requests run first
    m = pl.PROFILES["monthly"]
    assert m.index("institutional") > m.index("fallbacks")  # browser path runs last


def test_verify_stage_cross_checks_before_pdf_check(repo, tmp_path, monkeypatch):
    import click
    from click.testing import CliRunner

    from cite_hustle.cli import commands

    calls = []

    def recorder(name):
        @click.command()
        def fake(**kwargs):
            calls.append((name, kwargs))

        return fake

    monkeypatch.setattr(pl, "LOCK_PATH", tmp_path / "pipeline.lock")
    for name in ("verify_pdfs", "cross_check_abstracts", "verify_abstracts"):
        monkeypatch.setattr(commands, name, recorder(name))
    result = CliRunner().invoke(
        commands.pipeline,
        ["--stages", "verify", "--no-report"],
        obj={"repo": repo, "db": repo.db},
    )
    assert result.exit_code == 0, result.output
    assert [name for name, _ in calls] == [
        "verify_pdfs",
        "cross_check_abstracts",
        "verify_abstracts",
    ]
    assert calls[1][1] == {"apply": True, "backup": False}
    assert repo.conn.execute("SELECT status FROM pipeline_runs").fetchall() == [("success",)]
