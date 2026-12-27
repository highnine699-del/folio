# Folio

Folio is a desktop app for small offices. It brings paper and email attachments in, cleans and reads them, and helps a person name, review and file each document. It also fills Word letter templates and runs simple scheduled automations.

It is built with Python and PySide6. It has no server. All data stays on one computer.

> Status: Phases 0 to 11 of the master specification are built. Phase 12 backup and restore are built and tested (see `docs/BACKUP.md`). Encryption at rest and key recovery are not built (see `docs/ENCRYPTION.md`). The Windows installer has not been run on a real Windows PC yet (see `docs/RELEASE.md`). Folio is for demos and test data only until the security gate is met.

## What works today

- **First-run setup and sign-in.** Create the first supervisor with a PIN, choose folders, set text size and high contrast. PINs are hashed with Argon2. Repeated wrong tries lock the account.
- **Scan or Add Papers (Phase 1).** Add PDF, JPG, PNG and TIFF files, or use a watched scan folder. Originals are copied, hash-verified (SHA-256), set read-only, and never changed. Exact duplicates are detected.
- **Clean and read (Phase 2).** Pages are rendered, cleaned and read with Tesseract. OCR runs on the original and the cleaned page; both results and confidence scores are stored. The better result is chosen and can be changed by the reviewer.
- **Suggest, review, archive (Phase 3).** Rule-based names and folders, then optional AI suggestions. A supervisor approves into the archive. Archive writes audit and provenance rows in one transaction.
- **Find a Document (Phase 4).** Full-text search with SQLite FTS5, filters, highlighted snippets and a document viewer with history.
- **Letters and Forms (Phase 5).** Register Word templates, detect placeholders, fill the form and make Word and PDF letters.
- **Connections (Phase 6).** Connect Google with the installed-app OAuth flow. Tokens go in the operating system keyring. Gmail intake uses `gmail.readonly` only. Attachments are saved to the incoming folder and enter the pipeline once per message.
- **Automations (Phase 7).** A pydantic workflow schema, an action registry, an execution lock, event keys, an APScheduler schedule, one missed-run catch-up, run history, an on/off switch, a small wizard and a templates tab.
- **Sign-out and idle lock.** A Sign Out button on Home, and Folio locks to the sign-in screen after `lock_after_minutes` with no use (0 turns it off).
- **Retention (supervisor).** Remove Document Files in the viewer moves the archive copy, derivatives and stored original (when no other document uses it) to the recycle folder, clears the identifying fields and keeps the history with an audit row that names only the document id.
- **Splitting and reorganising (Phase 10).** Review Studio proposes page ranges for a pile of pages (blank separator pages, separator sheets, layout changes) and applies the split in one transaction. Reorganise a Folder previews where each file will be filed, imports one job per file, archives the files and never changes the chosen folder.
- **Crash recovery.** Unfinished jobs resume at sign-in; interrupted automation runs are marked stopped; stale `.part` files are removed at startup.
- **Backup and restore (supervisor).** Settings → Backup makes one verified zip with the database, originals, working files, archive and letter templates. `restore` puts a backup into an empty data folder after checking every hash. Logs, the recycle folder and keyring secrets are not in a backup.

## Requirements

- Python 3.11 or newer
- Tesseract OCR (with English data)
- For PDF letters: Microsoft Word or LibreOffice (optional)
- For Google: a Google Cloud project with the Gmail API enabled and the `gmail.readonly` scope

## Install

### Windows one-click setup

On Windows 10 or 11, download `install_windows.bat` from this repo and run it. It uses `winget` to install Git, Python 3.12 and Tesseract OCR, clones the repo to `%LOCALAPPDATA%\Folio\app`, creates `.venv`, installs the pinned packages from `requirements.lock`, and adds Desktop and Start menu shortcuts.

From a Command Prompt you can also run:

```bat
curl -L -o install_windows.bat https://raw.githubusercontent.com/highnine699-del/folio/main/install_windows.bat
install_windows.bat
```

The script is safe to run again to update Folio. Your documents and database stay in the Folio data folder.

### Manual install (any system)

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e .[dev]
```

Dependencies are pinned in `requirements.lock`. The app uses `opencv-python-headless`, never `opencv-python`.

## Run

```bash
python -m app.main
```

On first run, Folio creates its data folders under the user data folder (or `FOLIO_DATA_DIR` if set) and shows the setup wizard. Data folders: `originals`, `derivatives`, `archive`, `incoming`, `templates`, `letters`, `logs`, `db`, `settings`, `recycle`.

Show the version:

```bash
python -m app.main --version
```

Rebuild the search index:

```bash
python -m app.main rebuild-index --user "Supervisor Name"
```

Make a backup and restore it into an empty data folder:

```bash
python -m app.main backup --user "Supervisor Name" --dest "D:\FolioBackups"
python -m app.main restore --source "D:\FolioBackups\folio-backup-<stamp>.zip" --target "C:\FolioRestored"
```

Run the self-test on Windows (or any machine):

```bash
python -m app.main selftest
```

## Test

```bash
pytest
```

The suite runs headless Qt on Linux with `QT_QPA_PLATFORM=offscreen`. On a machine without system Qt libraries, set `LD_LIBRARY_PATH` for the bundled Qt libraries. Tests use a temporary data folder and database.

## Security and privacy

- Originals are immutable. The app has no code path that edits an original.
- The SHA-256 hash of a source file is stored once, in `source_files`.
- Two roles: Operator and Supervisor. Every service method checks the permission matrix through `@authorize`.
- Audit and provenance rows are insert-only in application code.
- Secrets live in the keyring only. Tokens are never written to the database or the logs.
- Document text, email bodies and tokens are not written to logs. A test checks this.
- Gmail uses an allowlist wrapper. No send call is implemented and no Send button exists.
- A local PIN does not protect against someone with administrator access to the Windows computer. See `docs/SECURITY.md`.
- Version 1 supports one Windows computer. A shared network folder for the database or archive is unsupported.

## Project layout

```
app/
  automation/    # workflow schema, action registry, runner, scheduler
  connectors/    # Google allowlist client and OAuth helpers
  db/            # models and Alembic migrations
  letters/       # template store and filler
  pipeline/      # receive, probe, render, enhance, ocr, suggest, naming
  security/      # permissions matrix, roles, PIN hashing
  services/      # ingest, review, archive, search, letters, connectors, automations
  ui/            # PySide6 screens, theme and strings
  workers/       # watcher and background runner
docs/            # master specification, architecture, decisions, assumptions, security
tests/           # unit tests and fixtures
```

All user-facing text lives in `app/strings.py`. Services never import UI code.

## Documentation

- [Master specification](docs/MASTER_SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Decisions](docs/DECISIONS.md)
- [Assumptions](docs/ASSUMPTIONS.md)
- [Security](docs/SECURITY.md)
- [Backup evaluation note](docs/BACKUP.md)
- [Encryption decision note](docs/ENCRYPTION.md)
- [Release notes and checklist](docs/RELEASE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Windows packaging](packaging/README.md)

## License

All rights reserved. See [LICENSE](LICENSE).
