# Folio Architecture

Folio is a Windows desktop app built with Python and PySide6. This page
describes what exists after Phase 4 and how the parts fit together.

## Layers (top to bottom)

1. **UI** (`app/ui/`) — PySide6 screens, theme, and all user-facing text.
   The UI calls services and never runs database queries or background work.
2. **Services** (`app/services/`) — application logic that takes and returns
   plain data objects, checks the actor's permission, writes audit rows, and
   raises typed errors with plain-language messages.
3. **Engines** (`app/pipeline/` now holds intake hashing, verified copy,
   page probing, 300 dpi page rendering, enhancement and OCR; `app/connectors/`,
   `app/automation/`, `app/letters/`, `app/ai/` come in later phases).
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
  main.py              entry point: build_context() and main(); hands
                       `rebuild-index` to app/cli.py before Qt starts
  cli.py               `folio rebuild-index --user NAME` (PIN via getpass)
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
                         resume, verify original, duplicate detection,
                         enhance and read stages
    reading_service.py   open_document: page images, both OCR texts,
                         confidence, chosen variant, low-confidence flag
    review_service.py    Review Studio: item, edit fields, choose OCR text,
                         reject; approve delegates to ArchiveService
    archive_service.py   approve: verify original, rebuild searchable PDF,
                         copy into the folder tree, write archive rows and
                         the page search index in one transaction
    search_index.py      FTS5 helpers: query words and MATCH expression,
                         snippet markers, per-page index rows, rebuild
    search_service.py    search, list_filters, get_document (viewer pages,
                         history, read audit), rebuild_index
  pipeline/
    receive.py           file kinds, SHA-256, verified copy, read-only,
                         verify_original
    probe.py             page count and readability (PyMuPDF, Pillow)
    render.py            300 dpi page renders (PyMuPDF, Pillow), atomic write
    enhance.py           deskew, denoise, lighting correction, contrast boost
    ocr.py               Tesseract page OCR, confidence, chosen variant,
                         searchable PDF (Tesseract PDF + PyMuPDF)
  workers/
    runner.py          thread-pool job runner (StageResult, JobRunner)
    tasks.py           BackgroundTasks pool for UI service calls
    watcher.py         IncomingWatcher: watchdog + settle wait + import
  ui/
    strings.py         re-exports app.strings
    theme.py           ThemeManager: text size and high contrast
    main_window.py     QStackedWidget: home, scan, pages and text, review,
                       find, viewer, placeholders
    screens/
      signin.py        name and PIN sign-in with lockout
      home.py          four big buttons + recent activity
      scan.py          Scan or Add Papers: drag and drop, jobs, cancel,
                       See Pages, Review Document
      reading.py       original and cleaned page with the text and confidence
      review.py        Review Studio: suggestions, OCR choice, approve/reject
      find.py          Find a Document: query, filters, result previews
      viewer.py        document viewer: page image, text, history, folder
      letters.py       Letters and Forms: templates, field editor, generate
      placeholders.py  "not ready yet" screens with Back to Home
      first_run.py     two-step first-run setup wizard
tests/
  unit/                migration, security, jobs, ingest, watcher, layering,
                       reading, OCR quality, UI tests
  fixtures/            degraded scan generator, CER measurement,
                       ocr_baseline.json, baseline script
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
not created yet; each phase adds its own migration. Phase 1 and Phase 2 add
no new table and no new migration.

## Request flow

1. `app.main.main()` creates the `QApplication`, calls `build_context()` and
   applies the theme.
2. `build_context()` creates the folders, starts logging, opens and migrates
   the database, and wires the services, the job runner, the tasks pool and
   the theme.
3. If no user exists, `FirstRunWizard` runs: text size, supervisor name and
   PIN, archive folder, scan folder. Finishing creates the supervisor and the
   folders and shows the sign-in screen.
4. `SignInScreen` takes name and PIN (`UserService.sign_in`, with lockout). A
   good sign-in opens `MainWindow` with that actor; the home screen shows the
   four buttons. Scan or Add Papers opens the scan screen; the other three
   open placeholder screens with Back to Home.
5. The `JobRunner` runs a stage on a worker thread, records stage data and
   one `job_events` row, and returns a `StageResult` to the caller.

## Intake flow (Phase 1)

1. `app/main.py` opens the main window after sign-in, resumes unfinished jobs
   as the system actor, and starts `IncomingWatcher` on the scan folder.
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

## Clean and read flow (Phase 2)

After the `record` stage, the same job runs two more stages:

1. `enhance`: render every page at 300 dpi in `derivatives/<sha256>/`
   (`pNNNN-original.png`, parent = source file), then write the cleaned page
   (`pNNNN-enhanced.png`, parent = page render) with deskew, denoise, lighting
   correction and contrast boost. Each file row is committed with its hash as
   soon as the file is written. Status becomes `ENHANCED`.
2. `read`: OCR the enhanced page first and the original page only when the
   enhanced confidence is missing or below `ocr_confidence_threshold`. Store
   each read result in `page_ocr_results`, choose the higher mean word
   confidence and write it to `pages.selected_ocr`. Build `searchable.pdf`
   from the chosen page images with Tesseract PDF output overlaid in PyMuPDF.
   Status becomes `READ`.
3. On a crash, `resume_unfinished_jobs` checks the verified files and hashes
   and continues from the last verified stage; fixed derivative names mean a
   second run makes no duplicate files.
4. On the Scan screen, See Pages opens the Pages and text screen
   (`ReadingService.open_document`): original and cleaned page side by side,
   the text read from each, the confidences, which text was chosen and the
   low-confidence warning. Opening writes a `read` audit row.
5. The OCR quality gate lives in `tests/fixtures` and
   `tests/unit/test_ocr_quality.py`: generated degraded scans, CER with
   rapidfuzz, and a baseline that may not worsen by more than 2 percentage
   points.

## Suggest, review and archive flow (Phase 3)

1. `suggest` (in `app/pipeline/suggest.py`): joins the chosen OCR text,
   finds a date and looks up document-type and department keywords from
   `<data root>/settings/doc_types.json` (created with defaults when
   missing). If an AI provider is configured (`app/ai/providers.py`), its
   reply is checked strictly with pydantic (`app/ai/validation.py`) and used
   when valid; otherwise rule suggestions are used. `app/pipeline/naming.py`
   computes the folder `Department/Year/Document Type` and the file name
   `Department_DocType_YYYYMMDD_ShortDescription.pdf`. Fields are saved,
   status becomes `SUGGESTED`, a `suggested` provenance row is written and
   the job is done.
2. Review Studio (`app/ui/screens/review.py`, opened from the Review
   Document button on Scan): `ReviewService` (`app/services/review_service.py`)
   reads the item (status `AWAITING_REVIEW`, `open_review` audit row), saves
   corrected fields, switches the chosen OCR text per page, and rejects with
   a reason (`REJECTED`).
3. Approve (supervisor only): `ArchiveService`
   (`app/services/archive_service.py`) re-verifies the stored original, rebuilds
   the searchable PDF from the chosen OCR text, copies it into the archive
   root under the folder tree (adding `_2`, `_3`, ... on a name clash, never
   overwriting), then in one transaction writes the `ARCHIVED` status, the
   searchable PDF hash, the `archived` provenance row and the
   `approve_document` audit row. If the transaction fails the copied file is
   removed.
4. `archive_root` is a setting; when empty, `<data root>/archive` is used.

## Search and viewing flow (Phase 4)

1. Approving a document (`ArchiveService._write_records`) also replaces the
   `pages_fts` row of every page inside the same transaction: rowid is the
   page id and the text is the chosen OCR text. No new table or migration.
2. Find a Document (`app/ui/screens/find.py`) calls
   `SearchService.list_filters` for the filter choices and
   `SearchService.search` for words typed in the box. `search_index`
   turns the query into quoted words joined with AND; SQLite `snippet()`
   gives the preview text with the matches marked. Only `ARCHIVED`
   documents are returned, with optional department, year and type filters.
   Search writes no audit row and the query is not logged.
3. Clicking a hit calls `SearchService.get_document`: the archived PDF (or
   the derivative `searchable.pdf` if the archive copy is gone) is rendered
   page by page to PNG bytes with PyMuPDF, the chosen OCR text and the
   provenance history are read, and one `read` audit row `open_document` is
   written. The viewer (`app/ui/screens/viewer.py`) opens on the hit page and
   offers Previous/Next page, Open Folder, history with plain stage labels
   and Back to Results.
4. `SearchService.rebuild_index` (supervisor only) clears `pages_fts` and
   refills it from all archived documents; it writes a `change` audit row
   `rebuild_search_index`. `folio rebuild-index --user NAME` signs the
   supervisor in with a PIN from `getpass` and runs it.

## Letters and forms flow (Phase 5)

1. A supervisor registers a Word template (`.docx` with Jinja placeholders) on
   `LettersScreen` (`app/ui/screens/letters.py`). `LetterService.register_template`
   (`app/services/letter_service.py`) copies it into `templates/`, detects the
   placeholders with `DocxTemplate.get_undeclared_template_variables()` and
   stores one field per placeholder in `templates.fields_json`.
2. The supervisor edits each field's type (text, number or date) and label in
   the field editor (`LettersScreen` field editor page). `save_fields`
   validates that the fields match the placeholders exactly.
3. Any signed-in user opens a template, fills the generated form, and chooses
   Make Letter. `LetterService.generate` checks every value, formats dates as
   `12 March 2026`, renders the Word file under `letters/` with
   `autoescape=True`, and tries `docx2pdf` then LibreOffice headless for a
   PDF. When neither is available it offers the Word file and the plain
   `error_letter_pdf_unavailable` message.
4. Generating a letter writes one `read` audit row `generate_letter`.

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
