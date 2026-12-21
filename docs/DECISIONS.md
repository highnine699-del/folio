# Folio Decisions

Decisions taken while building Folio. The architecture is frozen by the master
specification (v1.3); these notes record how the fixed decisions were applied
and any new dependency.

## Phase 0 — Foundation

### D-001 Database access: SQLAlchemy 2.x, SQLite, Alembic
- One SQLite file in `<data root>/db/folio.db`. Every connection sets
  `PRAGMA foreign_keys=ON` and `PRAGMA journal_mode=WAL` (section 16.4).
- The first migration (`0001_initial`) is written with raw DDL so the table
  definitions match section 16.5 exactly.

### D-002 Only foundational tables in Phase 0 (v1.3, 16.5A)
- `0001_initial` creates only the tables in section 16.5 plus `pages_fts`.
- `pages_fts` is a regular FTS5 table (`USING fts5(text, tokenize='porter unicode61')`)
  that stores its text, so snippets and highlighting work.
- Tables for templates, connectors, automations, automation events, automation
  runs, usage ledger and page embeddings are **not** created in Phase 0. Each is
  added by its own migration in the phase that introduces it (5, 6, 7, 9).
- SQLAlchemy models in `app/db/models.py` mirror the foundational tables only.

### D-003 Default settings are seeded by the migration
- `0001_initial` inserts the defaults from section 16.4 (`font_scale` 1.25,
  `high_contrast` off, `ocr_language` eng, `ocr_confidence_threshold` 70,
  `ai_provider` none, `lock_after_minutes` 15, `pin_max_attempts` 5,
  `pin_lockout_minutes` 10) plus empty `archive_root` and `incoming_folder`.

### D-004 PIN storage: Argon2id (argon2-cffi)
- PINs are hashed with Argon2id (salted, slow). The plain PIN is never stored
  or logged.
- Lockout limits are read from `app_settings`, not hard-coded.

### D-005 Authorization: one matrix and one decorator (v1.3, 16.6)
- `app/security/permissions.py` holds `ActorContext`, the `PERMISSIONS` table
  and the `@authorize(action)` decorator. Every public service method carries
  the decorator.
- The matrix rows from section 16.6 are copied as given.
- Actions the matrix does not name (`view_jobs`, `read_settings`,
  `change_settings`, `record_audit`, `sign_in`, `check_first_run`,
  `complete_first_run`) are listed in the same table. See `ASSUMPTIONS.md`.
- Tests walk every action and role, check key rows from the matrix, and fail if
  any public service method lacks `@authorize`.

### D-006 Shared plain-language strings
- `app/ui/strings.py` is the single strings file named in the specification.
- So that services do not import UI code, the text dictionary lives in
  `app/strings.py` (plain data, no Qt) and `app/ui/strings.py` re-exports
  `TEXT` and `t`. UI modules import from `app/ui/strings.py`.

### D-007 Background job runner
- `app/workers/runner.py` uses a `ThreadPoolExecutor` and records every stage
  in `ingest_jobs` / `job_events` through `JobService`.
- Stage callables raise `FolioError` with a plain message and `retryable`
  flag. Any other exception is logged and shown as a generic plain message.
- Cancelling only changes the job status and adds a `cancelled` event. Nothing
  is deleted.
- `submit_stage(..., final=True)` marks the job `done` when the last stage
  succeeds.

### D-008 Error types
- `app/errors.py` holds typed errors (`FolioError`, `ValidationError`,
  `PermissionDenied`, `AuthenticationError`, `AccountLocked`,
  `NotFoundError`, `JobCancelled`). Each carries `message` (plain English with
  a next step) and `retryable`.

### D-009 UI theme
- Base text size is 16 pt. `font_scale` runs from 1.0 to 1.5 and maps to
  16–24 pt. Text size and high contrast are applied through the Qt application
  font and one application-wide stylesheet (`app/ui/theme.py`).
- The first-run wizard applies text size live through a slider.

### D-010 Dependencies
- No dependency outside section 16.3 was added.
- Dev tools used: pytest, pytest-qt, ruff.
- `requirements.lock` records the exact installed versions (see the file).

### D-011 VM-only Qt workaround
- On this Linux build machine Qt needs `LD_LIBRARY_PATH` pointing at
  `.qtlibs/...` and `QT_QPA_PLATFORM=offscreen` for headless tests. `.qtlibs/`
  is gitignored and is not part of the project.

## Phase 1 — Intake

### D-012 Intake pipeline: copy, verify, hash, probe, record
- `IngestService.import_file` runs the stages `copy`, `hash`, `probe`, `record`
  for one job and records a `job_events` row for each finished stage.
- The copy goes to a temporary `.part` file in `originals/`. Its SHA-256 is
  checked against the source before anything else happens. The verified file
  is moved to `originals/<sha256><ext>` and made read-only (mode 0o444) only
  after the page probe succeeds and inside the record step.
- Duplicate detection uses `source_files.sha256` after the copy is verified.
  A duplicate stops before the copy is moved into place. No new source file
  or original is stored.
- The provisional document (status RECEIVED), its source range, its page rows,
  the `job_documents` link, the `source_files` row and the `provenance_log`
  row are written in one transaction. The page rows use page numbers starting
  at 1 with the same source page number.
- `verify_source_file` re-checks a stored original against its recorded hash
  and updates `last_verified_at`. Phases 3 (review) and 4 (export) call it
  again before acting.

### D-013 File type and page count probing
- PDF files are opened with PyMuPDF; a password-protected or damaged PDF
  gives the plain message from specification 16.9. A PDF with no pages is
  treated as unreadable.
- JPG, PNG, single-page TIFF and multi-page TIFF are opened with Pillow and
  checked frame by frame; the frame count is the page count.
- Both libraries are already in section 16.3. No new dependency was added.

### D-014 Scan folder watcher
- `app/workers/watcher.py` uses the watchdog `Observer`. Each supported file
  is polled until its size and modified time stay unchanged for the settle
  time (default 1.0 s, poll 0.2 s). Then it calls
  `IngestService.import_file` as the system actor with `source="folder"`.
- Supported files already in the scan folder when watching starts are also
  imported. Hidden files, Office temp files (`~$`) and unsupported suffixes
  are ignored.
- Stopping the watcher joins the observer and watcher threads; files still
  settling are not imported.

### D-015 Scan or Add Papers screen wiring
- `app/ui/screens/scan.py` replaces the scan placeholder. It has drag and
  drop, Add Files, Import Scan Folder, Cancel Job, Back to Home, the scan
  folder path, the watching state, a live job list and a message line.
- The screen calls services only. Background runs use a `tasks` callable
  injected by `app/main.py` from `app/workers/tasks.py`. A 500 ms timer
  refreshes the job list from `IngestService.list_jobs`.
- `MainWindow` receives `ingest`, `tasks`, `actor`, `scan_folder` and
  `watching` from the composition root. With no services (for example in the
  plain home-screen test) the screen renders but leaves its buttons disabled.
- `app/main.py` starts the watcher on the chosen scan folder, resumes
  unfinished jobs as the system actor, and stops the watcher on exit.

### D-016 Local session actor until a sign-in screen exists
- There is still no sign-in screen. `app/main.py` opens the main window with
  `UserService.start_local_session()`, which returns the first supervisor as
  the `ActorContext`.
- `start_local_session` is allowed only without a signed-in actor (an
  anonymous action). Any signed-in actor is refused. The choice is recorded
  in `ASSUMPTIONS.md` as A-015 and in `SECURITY.md`.

### D-017 No new tables or migration in Phase 1
- Intake uses only the foundational tables from `0001_initial`; no new
  migration is added. `requirements.lock` is unchanged.

## Later phases
(none yet)
