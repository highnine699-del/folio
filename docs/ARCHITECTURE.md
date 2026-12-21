# Folio Architecture

Folio is a Windows desktop app built with Python and PySide6. This page
describes what exists after Phase 1 and how the parts fit together.

## Layers (top to bottom)

1. **UI** (`app/ui/`) — PySide6 screens, theme, and all user-facing text.
   The UI calls services and never runs database queries or background work.
2. **Services** (`app/services/`) — application logic that takes and returns
   plain data objects, checks the actor's permission, writes audit rows, and
   raises typed errors with plain-language messages.
3. **Engines** (`app/pipeline/` now holds intake hashing, verified copy and
   page probing; `app/connectors/`, `app/automation/`, `app/letters/`,
   `app/ai/` come in later phases).
4. **Storage** (`app/db/`, `app/config.py`, later the keyring) — SQLite through
   SQLAlchemy 2.x, Alembic migrations, and files under one data root.

Background work runs in `app/workers/` on a thread pool. The UI thread never
waits for a stage to finish.

The layering rule is checked by `tests/unit/test_layering.py`: `app/services`,
`app/db`, `app/security` and `app/workers` must not import PySide6 or `app.ui`;
`app/ui` must not import SQLAlchemy or `app.db`.

## Folder layout

```
app/
  main.py              entry point: build_context() and main()
  config.py            AppConfig, data folders, default settings
  logging_setup.py     rotating log file at <data root>/logs/folio.log
  errors.py            typed errors with a plain message and retryable flag
  strings.py           all user-facing text (plain data)
  db/
    models.py          SQLAlchemy models for the Phase 0 tables
    session.py         engine, pragmas, migration runner, Database
    migrations/        Alembic environment and 0001_initial
  security/
    permissions.py     ActorContext, PERMISSIONS matrix, @authorize
    roles.py           operator and supervisor roles
    pins.py            Argon2id hash and verify
  services/
    settings_service.py  typed app_settings access
    audit_service.py     audit_log insert and list
    user_service.py      first supervisor, sign-in with lockout, user admin
    job_service.py       ingest_jobs and job_events records
    ingest_service.py    import_file, import_folder, get/list jobs, cancel,
                         resume, verify original, duplicate detection
  pipeline/
    receive.py           file kinds, SHA-256, verified copy, read-only,
                         verify_original
    probe.py             page count and readability (PyMuPDF, Pillow)
  workers/
    runner.py          thread-pool job runner (StageResult, JobRunner)
    tasks.py           BackgroundTasks pool for UI service calls
    watcher.py         IncomingWatcher: watchdog + settle wait + import
  ui/
    strings.py         re-exports app.strings
    theme.py           ThemeManager: text size and high contrast
    main_window.py     QStackedWidget: home + placeholder screens
    screens/
      home.py          four big buttons + recent activity
      scan.py          Scan or Add Papers: drag and drop, jobs, cancel
      placeholders.py  "not ready yet" screens with Back to Home
      first_run.py     two-step first-run setup wizard
tests/
  unit/                migration, security, jobs, ingest, watcher, layering,
                       UI tests
docs/                  DECISIONS, ASSUMPTIONS, ARCHITECTURE, SECURITY
data/                  local data folder (contents are gitignored)
```

## Data root

`platformdirs` gives the per-user data folder; `FOLIO_DATA_DIR` overrides it
(tests and portable use). Under it:

```
originals/  derivatives/  archive/  incoming/  templates/  logs/  db/folio.db
```

Every connection sets `PRAGMA foreign_keys=ON` and `PRAGMA journal_mode=WAL`.

## Phase 0 schema

Created by `0001_initial`, exactly as in specification 16.5:

`users`, `source_files`, `documents`, `document_source_ranges`, `pages`,
`page_ocr_results`, `document_files`, `ingest_jobs`, `job_documents`,
`job_events`, `provenance_log`, `audit_log`, `app_settings`, and the FTS5
table `pages_fts` (a regular FTS5 table that stores its text).

Default settings are inserted by the same migration. Later-phase tables are
not created yet; each phase adds its own migration. Phase 1 adds no new
table and no new migration.

## Request flow (Phase 0)

1. `app.main.main()` creates the `QApplication`, calls `build_context()` and
   applies the theme.
2. `build_context()` creates the folders, starts logging, opens and migrates
   the database, and wires the services, the job runner and the theme.
3. If no user exists, `FirstRunWizard` runs: text size, supervisor name and
   PIN, archive folder, scan folder. Finishing creates the supervisor and the
   folders, then opens `MainWindow`.
4. `MainWindow` shows the home screen with four buttons. Scan or Add Papers
   opens the scan screen; the other three open placeholder screens with
   Back to Home.
5. The `JobRunner` runs a stage on a worker thread, records stage data and
   one `job_events` row, and returns a `StageResult` to the caller.

## Intake flow (Phase 1)

1. `app/main.py` opens the local session actor
   (`UserService.start_local_session`), resumes unfinished jobs as the system
   actor, and starts `IncomingWatcher` on the chosen scan folder.
2. A file arrives by drag and drop, the Add Files button, Import Scan Folder,
   or the watcher. The watcher waits until the file size and modified time
   stop changing (settle time 1.0 s) before it imports.
3. `IngestService.import_file` creates a job and runs four stages:
   - `copy`: copy the source to a `.part` file in `originals/` and check its
     SHA-256 against the source.
   - `hash`: look up the SHA-256 in `source_files`. A match records a
     `DUPLICATE` document and the message that points to the first copy.
   - `probe`: read the page count with PyMuPDF (PDF) or Pillow (images,
     multi-page TIFF).
   - `record`: one transaction writes `source_files`, the provisional
     `RECEIVED` document, its range, its pages, `job_documents` and the
     provenance row. The verified copy moves to `originals/<sha256><ext>`
     and is made read-only.
4. The scan screen refreshes the live job list every 500 ms through
   `IngestService.list_jobs`. Cancel Job calls `IngestService.cancel_job`;
   a cancelled import discards only its own unfinished copy.
5. A failed file (damaged or password-protected) leaves a failed job with a
   plain message and no partial rows. Re-verification of stored originals is
   available through `IngestService.verify_source_file` for review and
   export in later phases.

## Error handling

Every error shown to a user is plain English and gives a next step. Services
raise `FolioError` subclasses with `message` and `retryable`. Technical detail
goes to the log file only. No document text, email body or secret is logged.

## Running

- Windows: create a virtual environment, run `pip install -e .[dev]`, then
  `folio` (or `python -m app.main`). Tesseract is needed from Phase 2.
- Tests: `python -m pytest`.
- This Linux build machine: see `docs/DECISIONS.md` D-011 for the headless Qt
  library path.
