Reviewer: ollama-cloud/glm-5.2:cloud

# pi review: cross-check-abstracts in the pipeline verify stage (2026-12-09)

Disposition: skeptic. Files: diff of src/cite_hustle/cli/commands.py, tests; repository
queries get_abstracts_for_pdf_check / get_abstracts_for_source_check attached.
Verdict: MAJOR ISSUES, score 75.

## Findings and triage

1. MAJOR: unattended --apply without a backup can leave partial writes. PARTLY AGREED,
   FIXED: all API lookups (and their 429s) finish before the first write, so a rate limit
   cannot interrupt the writes; a DB error mid-loop could. The write loop now runs in one
   transaction (rollback on any exception); test added. The backup stays off in the
   pipeline: no other writing stage backs up, and a 422 MB copy per run (twice a week)
   would accumulate in the unpruned .db-backups/.
2. MAJOR: the ordering comment misstates the mechanism. FIXED: it now says a *current* PDF
   check excludes the abstract from the cross-check.
3. MINOR: verify_pdfs runs before the cross-check. FALSE POSITIVE: verify_pdfs checks PDFs
   against article metadata and never writes abstract_checks; verify-abstracts needs its
   verified PDFs, so it must run first.
4. MINOR: wiring test does not exercise the real command. ACCEPTED as a wiring test; the
   real command's --no-backup path is covered by the new rollback test.
5. MINOR: help text implies the CSV replaces a backup. FIXED: "the CSV is an audit, not a
   rollback".
