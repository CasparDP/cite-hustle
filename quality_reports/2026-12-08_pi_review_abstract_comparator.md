Reviewer: ollama-cloud/glm-5.2:cloud

# pi review: usable_comparator rejects paper text (2026-12-08)

Disposition: skeptic. Files: src/cite_hustle/abstract_check.py, tests/test_abstract_check.py (diff).
Verdict: MINOR ISSUES, score 85.

## Findings and triage

1. MAJOR: acknowledgment markers matched anywhere ("remaining errors", "research assistance")
   can hit real abstracts. FIXED: narrowed to "remaining errors are", "excellent research
   assistance", "helpful comments", "helpful discussions"; test added that a real abstract
   with "remaining errors ... research assistance" stays usable.
2. MINOR: lowercase check ran on raw text, so markup/entities hid it. FIXED: checks the text
   after unescaping and stripping tags; test added. Defensive: raw CrossRef abstracts are JATS
   markup, but crossref_abstract() already cleans them before this check.
3. MINOR: acknowledgment coverage is narrow ("we thank", "we are grateful" not covered).
   NOT CHANGED: replies and comments without an abstract open with "We thank ..." followed
   by text of the right paper, which beats the false-friend SSRN abstract they would keep.
4. MINOR: folding straight double quotes in _loose affects other callers. NO CHANGE NEEDED:
   _loose is used only by is_citation_header and usable_comparator in this module.
5. MINOR: test gaps for markers. FIXED with the tests in 1 and 2.

## Later changes (after the review, same day)

- Acknowledgment markers are matched only in the first 300 characters: on full text, four
  real introductions with an acknowledgment footnote further down were rejected, three of
  them leaving a false-friend SSRN abstract in place.
- Two rules added from a 30-row sample and the full-text dry run: affiliation lines
  ("Name: Department of ...") and publisher page headers ("Volume 29, Issue 2",
  "Get access", "Search for more papers by this author").

Effect on the 2026-12-08 dry-run replacement list (4,213): 32 comparators rejected
(31 OpenAlex, 1 CrossRef), all acknowledgments, mid-word body text, citation headers,
affiliations, page headers or the Management Science editorial note.
