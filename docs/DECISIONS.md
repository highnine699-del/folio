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

## Later phases
(none yet)
