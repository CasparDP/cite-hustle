# Runner deployment

One dedicated runner is the **only machine that writes the database**; every other
machine stays read-only. Current runner (2026-12-04): the M2 MacBook Pro (`m2.local`),
which took over from the Ubuntu desktop VM (`ubuntu-vm`, 2026-10 to 2026-11). Nothing
is machine-specific: all state
(DB, PDFs, wiki, CrossRef cache, reports) lives in Dropbox, and a runner holds only
the repo checkout, the Poetry venvs, `.env`, and the local EZproxy Chrome profile.

SSRN's Cloudflare protection requires a **visible** SeleniumBase UC Chrome window on
an unlocked desktop, so browser stages run inside the GUI session, never over SSH or
as a system service.

Wiki summaries (Docling plus two LLM passes, several minutes per paper) can run on a
second machine, the **wiki worker**, which never opens the database. See
[Wiki worker (split mode)](#wiki-worker-split-mode).

## Linux runner (Ubuntu desktop)

1. Install Google Chrome (the `.deb` from google.com/chrome; not the chromium snap),
   Dropbox (wait until `~/Dropbox/Github Data/cite-hustle/` is fully synced), git,
   make, and Poetry (`pipx install poetry`).
2. Clone both repos and install:
   ```bash
   git clone <cite-hustle remote> ~/Github/cite-hustle
   git clone <dot-files remote>   ~/Github/dot-files
   cd ~/Github/cite-hustle && poetry install
   cd ~/Github/dot-files/claude/skills/process-paper && poetry install
   ```
3. Configuration: copy `.env.example` to `.env` and set at least
   `CITE_HUSTLE_CROSSREF_EMAIL` (CrossRef answers 429 without it); optionally
   `CITE_HUSTLE_OPENALEX_API_KEY` and `CITE_HUSTLE_S2_API_KEY`. Export
   `OLLAMA_API_KEY` in `~/.profile`.
4. Keep the desktop unlocked and the display on:
   ```bash
   gsettings set org.gnome.desktop.session idle-delay 0
   gsettings set org.gnome.desktop.screensaver lock-enabled false
   ```
5. From a terminal **inside the desktop session**:
   ```bash
   make doctor       # must end with "Ready."
   make smoke-ssrn   # visible Cloudflare test on a throwaway DB; check PDFs appear
   ```
6. Regular runs (all resumable; rerun until nothing is pending):
   ```bash
   make update && make abstracts      # new issues + abstracts (no browser)
   make pdfs                          # slow SSRN batch + free fallbacks (visible browser)
   make process                       # verify PDFs, wiki ingestion, indexes
   ```
   With a wiki worker, `make process` hands the papers over instead of summarizing
   them here.
   Stop runs with Ctrl+C (or run them in `tmux` started from the desktop terminal);
   closing the window kills the process and leaves a WAL for `make recover-db`.
   Pace SSRN with `BATCH`, `SCRAPE_DELAY`, `DOWNLOAD_DELAY`. `scrape` exits non-zero
   on a suspected Cloudflare block, which stops `make pdfs` before the download step;
   wait (hours) before retrying.

The launchd schedule below is macOS-only; no Linux scheduler is set up yet.

## Wiki worker (split mode)

The runner keeps every database write; the worker only reads PDFs and writes wiki
pages, both through Dropbox. Each `wiki-ingest` on the runner (and the pipeline's
`ingest` stage) then:

1. records the source pages the worker has written since the last run
   (`ingested`, `flagged`, or `failed` in `wiki_pages`);
2. writes `wiki/ingest_manifest.json` with every verified paper that still has no
   page; their stable bib keys are stored as `pending` first.

The worker runs `cite-hustle wiki-work` (`make wiki-work`): process-paper over that
manifest, with the models from cite-hustle's config. It skips papers that already
have a page, so a stopped run resumes where it left off. Papers it has not reached
stay `pending`, never `failed`.

**Runner:** set `CITE_HUSTLE_WIKI_REMOTE_WORKER=true` in `.env`. The runner then
no longer needs process-paper (`verify-pdfs` still needs `OLLAMA_API_KEY`).
`--refresh` and `--keys` are refused in this mode: rebuild pages on the worker with
process-paper directly.

**Worker (macOS):**

1. Dropbox with `Github Data/cite-hustle/pdfs` and `wiki` synced (about 3 GB of PDFs
   plus a Docling cache of about 1 MB per paper written next to each PDF; the
   database folder is not needed).
2. Clone both repos, `poetry install` in each (see the macOS checklist), and export
   `OLLAMA_API_KEY` in `~/.zshenv.local` or `~/.config/cite-hustle/env`.
3. Intel Macs cannot install Docling (no PyTorch wheels): run docling-serve in a
   container (e.g. Colima) and set `PROCESS_PAPER_DOCLING_URL`; see process-paper's
   README. Apple Silicon runs Docling natively.
4. Automatic login for the worker's user, so the LaunchAgents (and a container VM
   started by `brew services`) come back after a power cut. No unlocked screen is
   needed; nothing runs in a browser.
5. Install the LaunchAgent:
   ```bash
   cd ~/Github/cite-hustle && ./deploy/install_worker.sh
   ```
   `com.citehustle.wikiwork` runs at login and daily at 03:00; launchd never starts
   a second copy while a run is going, so a multi-day first pass is fine. The
   wrapper waits up to 10 minutes for docling-serve after a reboot.

Progress: `tail -f ~/Library/Logs/cite-hustle/wikiwork.log` on the worker;
`cite-hustle status` anywhere once the runner has recorded the pages.

## Moving to a new runner

1. Stop all runs on the old runner and let Dropbox finish syncing (no
   `articles.duckdb.wal`, no conflicted copies).
2. Provision the new machine with the checklist for its OS, then `make doctor`.
3. Run `cite-hustle login` once if the institutional stage is needed (the EZproxy
   session lives in the local Chrome profile, never in Dropbox).
4. Record the new runner here and in `CLAUDE.md`.

## macOS runner

UC mode on Apple Silicon needs Rosetta 2 (`softwareupdate --install-rosetta`):
SeleniumBase fetches an x86 `uc_driver`.

### Provisioning checklist (macOS)

1. Install: Google Chrome, Dropbox (sign in, wait until
   `~/Dropbox/Github Data/cite-hustle/` is fully synced), Homebrew, Poetry.
2. Clone both repos:
   ```bash
   git clone <cite-hustle remote> ~/Github/cite-hustle
   git clone <dot-files remote>   ~/Github/dot-files
   cd ~/Github/cite-hustle && poetry install
   cd ~/Github/dot-files/claude/skills/process-paper && poetry install
   ```
3. Keep the machine awake and the session unlocked (this was the failure mode
   when downloads were scheduled on a locked screen):
   ```bash
   sudo pmset -a sleep 0 displaysleep 10
   ```
   System Settings → Lock Screen → require password: **Never**.
4. Run the installer:
   ```bash
   cd ~/Github/cite-hustle && ./deploy/install.sh
   ```
5. Put the Ollama Cloud key in `~/.config/cite-hustle/env`.
6. Warm the docling model cache (first run downloads ~1 GB):
   ```bash
   poetry run cite-hustle wiki-ingest --limit 1
   ```
7. One-time EZproxy/ERNA login for institutional PDF downloads (needed before
   the `institutional` stage can run unattended):
   ```bash
   poetry run cite-hustle login
   ```
   Opens a visible Chrome window on a persistent profile; complete the ERNA
   login (incl. MFA) manually, then press Enter. The session cookie persists
   in the profile until it expires.

## Schedule

| Job | When | Profile |
|---|---|---|
| `com.citehustle.monthly` | 2nd of the month, 09:00 | requests → collect → scrape → enrich → download → fallbacks → institutional → verify → ingest → index → fts |
| `com.citehustle.weekly` | Mon + Thu, 20:00 | requests → scrape → download → fallbacks → institutional → verify → ingest → index → fts |

Manual trigger and logs:

```bash
launchctl kickstart gui/$UID/com.citehustle.weekly
tail -f ~/Library/Logs/cite-hustle/weekly.log
```

Run reports (per-stage outcomes, quarantined PDFs, flagged wiki pages) are
written to `~/Dropbox/Github Data/cite-hustle/reports/` and sync to every
machine.

The institutional stage is live-verified for Wiley and OUP. It is **not** an
autonomous Elsevier/ScienceDirect route: a human-assisted UC diagnostic worked
after the user cleared **I am not a robot**, but the same persistent profile was
challenged again on the next fresh unattended run. The Elsevier API also needs
an issued API key; VPN entitlement alone is insufficient. No experimental
Elsevier route is retained. Terminal Elsevier residuals go to pdfgrabba via the manual
`export-pdfgrabba` / `import-pdfgrabba` commands (not scheduled), so current
schedules may still log retryable ScienceDirect institutional failures.

## Single-writer discipline (DuckDB on Dropbox)

**The runner is the only machine that writes to the database.** Other
machines should stick to read-only commands (`status`, `dashboard`, `journals`,
`search`, `sample`, `wiki-index`, `export-pdfgrabba`). While a pipeline run holds the write lock, read-only
commands on other machines will wait/fail with the standard lock message; the
schedule above tells you when runs happen.

The pipeline refuses to start when it detects:
- a Dropbox *conflicted copy* of the database (single-writer violation), or
- a leftover `articles.duckdb.wal` (crashed writer or another machine
  mid-write). If no other machine is writing, run
  `make recover-db` on the machine that crashed: it backs up the DB and WAL to
  `.db-backups/` in the repo (or `BACKUP_DIR`), merges the WAL with a read-write
  checkpoint, and keeps the newest 3 backups. Read-only commands such as `status`
  see the WAL's data but never merge it.

A concurrent second pipeline run is blocked by a local lockfile at
`~/.cache/cite-hustle/pipeline.lock`.

## Session expiry (EZproxy)

**Symptom:** the `institutional` stage (or `get`/`process-requests`) aborts
with `session_expired` in the run report (`~/Dropbox/Github Data/cite-hustle/reports/`).

**Fix:** run the login command headful on the runner and re-run:

```bash
poetry run cite-hustle login
```

The session cookie lives in the local Chrome profile
(`~/.cache/cite-hustle/chrome-profile` by default) and is not synced via
Dropbox, so this must be run on the runner machine itself.

Never start `login`, `institutional`, or another Chrome process against this
profile while it is already open; Chrome profiles are single-process resources.

## What runs where

| Concern | Machine |
|---|---|
| All writes (collect, scrape, download, abstracts, verify, wiki state) | Runner (M2 MacBook Pro) |
| Wiki summaries (Docling + LLM passes, no database) | Wiki worker (Intel Mac at home, docling-serve in Colima) |
| Ad-hoc queries, wiki reading, deep-writer | Any machine (read-only) |
| Manual maintenance scripts | Runner, outside run windows |
