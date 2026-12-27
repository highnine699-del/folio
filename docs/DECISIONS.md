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

### D-016 Local session actor (removed)
- Phase 1 used `UserService.start_local_session()` as a temporary shortcut
  while there was no sign-in screen. It is now removed (see D-018).

### D-017 No new tables or migration in Phase 1
- Intake uses only the foundational tables from `0001_initial`; no new
  migration is added. `requirements.lock` is unchanged.

## Phase 1 follow-up — Sign-in screen

### D-018 Sign-in screen replaces the local session actor
- `app/ui/screens/signin.py` adds `SignInScreen`: name, PIN, a plain error
  line and a Sign In button. A good sign-in emits the `ActorContext` from
  `UserService.sign_in` (lockout, tries left and lock message come from the
  service).
- `app/main.py` shows the sign-in screen at every start, and after the
  first-run wizard finishes. Signing in opens the main window with that
  actor and starts the scan folder watcher.
- `UserService.start_local_session` and its permission row and anonymous
  action are deleted. No screen or service can open a session without a PIN.
- There is no sign-out button yet; closing Folio ends the session.

## Phase 2 — Clean and read

### D-019 Pipeline stages for Phase 2: enhance, then read
- Import jobs keep the Phase 1 stages and then run two more stages:
  - `enhance`: render every page at 300 dpi and make an enhanced copy;
    document status becomes `ENHANCED`.
  - `read`: OCR the enhanced page first in a small process pool sized to the
    CPU count minus one; OCR the original only when the enhanced confidence
    is below `ocr_confidence_threshold`. If the original is read too, choose
    the higher-confidence variant,
    build the searchable PDF; document status becomes `READ` and the job
    becomes `done`.
- `enhance` and `read` are part of the same `IngestService.import_file` run.
  `resume_unfinished_jobs` checks the document status and the verified output
  files and continues from the last verified stage (received, enhance or
  read).
- No new tables and no new migration: Phase 2 uses `document_files`,
  `page_ocr_results`, `pages.selected_ocr`, `documents.status` and
  `provenance_log` from `0001_initial` (16.5). `requirements.lock` is
  unchanged.
- Provenance rows: `enhanced` (derivative paths and hashes) and `read`
  (per-page confidences, chosen variant, searchable PDF path and the exact
  page inputs).

### D-020 Derivative files and idempotent stages
- Derivatives live under `derivatives/<source sha256>/` with fixed names:
  `pNNNN-original.png` (page render), `pNNNN-enhanced.png` (enhanced copy),
  `searchable.pdf`. Fixed names mean running a stage again replaces the same
  file and never makes a second copy.
- Every file is written to a temporary `.part` file and moved into place.
  Each `document_files` row is committed right after its file is written and
  stores the file's SHA-256. A stage is verified when its rows exist and the
  files still match those hashes; verified work is reused on resume.
- Parent links follow 16.5: a page render's parent is the source file; an
  enhanced page's parent is its page render; the searchable PDF's parent is
  the source file and its exact page inputs are in `provenance_log`.

### D-021 Enhancement method (OpenCV, Pillow already in 16.3)
- Steps per page: estimate paper brightness on a small copy (morphological
  close plus blur), divide it out to remove shadows and uneven lighting;
  median blur to remove speckle noise; deskew by a projection-profile angle
  search over ±6° (0.5° coarse, 0.1° fine) and rotate with white fill; stretch
  faded ink to dark and paper to white with a percentile stretch and a slight
  gamma. Pages with almost no ink (for example blank pages) are left
  unchanged. The original render is never edited.
- The result is deterministic: the same input image gives the same output
  bytes.

### D-022 OCR and the chosen variant
- OCR uses `pytesseract.image_to_data` (language from `ocr_language`, default
  `eng`). Page text is joined line by line. Page confidence is the mean of
  word confidences above zero; a page with no words gets confidence `None`
  and empty text, without an error (blank pages).
- Enhanced-first reading (D-055): the enhanced page is OCRed first. The
  original page is OCRed only when the enhanced confidence is missing or below
  `ocr_confidence_threshold`. A variant that was never read has no row in
  `page_ocr_results` and its text stays empty. The variant with the higher
  confidence is chosen and written to `pages.selected_ocr`; a tie or two
  `None` values choose `original`. A reviewer cannot silently choose a variant
  with no text; the archive step refuses any page whose selected variant has
  no text.
- Tesseract is found on PATH (Windows setup, 16.2) or with the
  `FOLIO_TESSERACT_CMD` environment variable. If it is missing, the read
  stage fails with a plain message and a retryable flag; the completed clean
  work is kept.

### D-023 Searchable PDF
- For each page the chosen variant image is placed on a PDF page at its
  300 dpi size, and Tesseract's PDF output for the same image is overlaid
  with PyMuPDF `show_pdf_page`, so the page looks like the chosen image and
  the text can be searched. The file is saved with `no_new_id` so re-runs
  give the same bytes.

### D-024 Pages and text screen
- `ReadingService.open_document` (action `search_documents`) returns page
  image paths, both OCR texts, both confidences, the chosen variant and a
  low-confidence flag (chosen confidence below `ocr_confidence_threshold`).
  It writes one `read` audit row `open_document` with target
  `document:<id>`.
- The Scan or Add Papers screen gets a See Pages button for a finished job
  that is not a duplicate. It opens the Pages and text screen: original and
  cleaned page images side by side, the text read from each with the
  confidence, which text Folio chose and the plain low-confidence warning.
  Switching the chosen OCR variant belongs to the Phase 3 Review Studio
  (`ReviewService.select_ocr_variant`).

### D-025 OCR quality gate and fixtures (16.8)
- `tests/fixtures/degraded_scans.py` makes two clean pages with known text at
  300 dpi and damages them: rotation up to 3°, faded ink, noise, a shadow
  gradient, a signature-like scribble and a stamp. The ground truth is saved
  as text. The generator is deterministic (fixed seeds).
- `tests/fixtures/ocr_eval.py` measures character error rate with rapidfuzz
  (whitespace collapsed, case ignored) for original, enhanced and selected.
  `tests/fixtures/ocr_baseline.json` holds the baseline: original mean CER
  0.8107, enhanced 0.0, selected 0.0 on 2 samples / 2 pages.
  `tests/fixtures/make_ocr_baseline.py` recalculates the baseline file.
- `tests/unit/test_ocr_quality.py` fails if the selected mean CER is more
  than 2 percentage points worse than the baseline, and checks that every
  output PDF opens and has findable text. Real, non-sensitive scans can be
  added to the generator later.

### D-026 Test helpers changed for the new stages
- `tests/unit/file_factory.py` `make_pdf` now uses a small 300x200 pt page so
  300 dpi OCR stays quick in tests; `make_blank_pdf` was added for blank-page
  tests.
- Phase 1 tests were updated for the new pipeline result: documents end
  `READ`, done imports carry the `read_done_message`, job events include
  `enhance done` and `read done`, and provenance has `received`, `enhanced`
  and `read` rows. The `start_local_session` tests were replaced by sign-in
  screen tests.

### D-027 Running Tesseract on the build machine (VM-only)
- The Linux build machine has no system Tesseract. Ubuntu packages were
  extracted under `.apt/tess` (ignored by git, not part of the project).
  `tests/fixtures/tesseract_env.py` adds those folders to PATH,
  LD_LIBRARY_PATH and TESSDATA_PREFIX for tests when they exist. Windows uses
  Tesseract from PATH as in 16.2. No project dependency was added.

## Phase 3 — Suggest, review, archive

### D-028 The suggest stage follows read in the same import job
- After `read`, the import job runs `suggest`: it joins the chosen OCR text
  of all pages and asks `app/pipeline/suggest.py` for rule suggestions, then
  the AI provider when one is set. The document fields `title`, `doc_type`,
  `department`, `doc_date`, `folder_path` are saved, the status becomes
  `SUGGESTED`, and a `suggested` provenance row records the fields,
  confidence and source (`rules` or `ai`). The job is then done with the
  message "Suggested name and folder. Choose Review Document to check and
  approve."
- No new tables and no new migration; `documents` already has all the fields.
  `requirements.lock` is unchanged (pydantic was already pinned).

### D-029 Rule suggestions and the editable keyword map
- Dates: day-month-year is the office convention in Nigeria, so `12/03/2026`,
  `12-03-2026` and `12.03.2026` mean 12 March 2026; a numeric date that only
  works month-first is accepted too. Written dates such as `12th March 2026`,
  `12 March 2026` and `March 12, 2026` and ISO `2026-03-12` are read. The
  first valid date in the text wins. When no date is found, today's date is
  suggested.
- Keywords: the document-type and department maps live in
  `<data root>/settings/doc_types.json`, created with defaults on first use
  and re-read on every run. A bad or missing file falls back to the built-in
  defaults. The repository ships the defaults in `app/pipeline/suggest.py`.
- Defaults when nothing matches: title from the first text line, document
  type `Other`, department `General`, title `Other` when there is no text.
- Naming (`app/pipeline/naming.py`): folder `Department/Year/Document Type`,
  file `Department_DocType_YYYYMMDD_ShortDescription.pdf`. Forbidden Windows
  characters are removed; spaces inside name parts become `_`; the short
  description is the first six words of the title.

### D-030 AI provider interface and strict JSON
- `app/ai/providers.py` defines the provider interface, `NoneProvider` (the
  default `ai_provider = none`: rules only) and `UnavailableProvider` for
  `gemini`/`ollama` until those providers are built (plain not-ready message;
  rules are used).
- `app/ai/validation.py` uses a strict pydantic model: only `title`,
  `doc_type`, `department`, `doc_date` (YYYY-MM-DD, real date) and
  `confidence` (number from 0 to 1, not text or bool); extra fields, markdown
  fences, wrong types and bad dates are refused with the plain
  `error_ai_bad_reply` message. Any AI reply is only a suggestion: an invalid
  reply falls back to the rule suggestions, and folder and file name always
  follow the section 7 rules.

### D-031 ReviewService
- `get_review_item` (action `review_suggestions`) returns the document,
  pages with both OCR texts and confidences, and the suggested folder and
  file name. It moves `SUGGESTED` to `AWAITING_REVIEW` (one
  `awaiting_review` provenance row) and writes a `read` audit row
  `open_review`.
- `update_suggestions` (action `review_suggestions`) saves corrections to
  `title`, `doc_type`, `department` and `doc_date`, recomputes the folder
  and file name, records `review_edited` provenance and a `change` audit row.
  Dates must be YYYY-MM-DD.
- `select_ocr_variant` (action `review_suggestions`) sets
  `pages.selected_ocr`, records `ocr_selected` provenance and a `change`
  audit row.
- `reject` (action `reject_documents`) needs a reason, sets status
  `REJECTED`, records `rejected` provenance and a `change` audit row. Nothing
  is deleted.
- `approve` (action `approve_document`, supervisor only) delegates to
  `ArchiveService.archive`.
- Documents already approved, archived or rejected refuse further changes
  with the plain `error_review_finished` message. No new permission rows were
  needed: the 16.6 matrix rows already list these actions.

### D-032 ArchiveService: folder tree, no overwrite, one transaction
- Order: check the review status; re-verify the stored original against
  `source_files.sha256`; rebuild the searchable PDF from the currently chosen
  OCR variant of each page; copy it into the archive root under
  `Department/Year/Document Type/Department_DocType_YYYYMMDD_ShortDescription.pdf`.
  The archive root is the `archive_root` setting, or `<data root>/archive`
  when it is empty.
- Name clashes add `_2`, `_3`, ... to the name and files are created with
  exclusive create (`open(..., "xb")`), so an existing file is never
  overwritten and no stray file stays behind on a write error.
- One database transaction writes the `ARCHIVED` status, the confirmed-by
  and confirmed-at values, the folder path, the searchable PDF row hash, the
  `archived` provenance row (archive path, hash, page inputs, approver) and
  the `change` audit row `approve_document` with the archive path as target.
  `audit_log`, `document_files`, `provenance_log`, and the document update
  are committed together. If the transaction fails, the copied archive file
  is moved to `recycle/orphans`: no archive row in the archive folder, and the
  copy is never deleted. A pending-intent journal record names the exact
  target file before the copy and is cleared after the commit.
- `documents.folder_path` stores the folder relative to the archive root; the
  full archive path is on the result, the audit row and the provenance row.

### D-033 Review Studio screen and entry
- The Scan or Add Papers screen gets a Review Document button next to See
  Pages for a finished job that is not a duplicate. It opens the Review
  Studio (`app/ui/screens/review.py`) for that document.
- The screen shows original and cleaned pages side by side, both OCR texts
  with confidences, buttons to choose the original or cleaned text for the
  page, the editable name and folder fields, and the computed folder and
  file name. Approve is enabled only for a supervisor; an operator sees the
  plain line "You need a supervisor to approve this document." Reject takes a
  reason. The screen sits in a scroll area so it fits small windows and large
  text.

### D-034 Test updates for the suggest stage
- Phase 1 and Phase 2 tests were updated for the new pipeline result:
  documents end `SUGGESTED`, the done job message is `suggest_done_message`,
  the job events include `suggest done`, provenance includes `suggested`, and
  the imported document has a suggested title. The new tests are in
  `tests/unit/test_suggest.py`, `test_review.py` and `test_review_ui.py`.

## Phase 4 — Search and viewing

### D-035 Search index: `pages_fts` filled on archive and rebuilt by command
- `pages_fts` stays the regular FTS5 table from `0001_initial` (one row per
  page, rowid = `pages.id`, text = the chosen OCR text). No new migration.
- `ArchiveService._write_records` also replaces the `pages_fts` row of every
  page of the document inside the same transaction as the `ARCHIVED` status,
  the provenance row and the audit row. A failed approval therefore leaves
  no index row either.
- `SearchService.rebuild_index` (supervisor only) clears `pages_fts` and
  refills it from every `ARCHIVED` document in one transaction, then writes
  the `change` audit row `rebuild_search_index` with target `pages_fts`.
  It returns the number of indexed pages.
- `app/cli.py` adds `folio rebuild-index --user NAME`. The PIN is read with
  `getpass` (never a flag), the user signs in through `UserService.sign_in`,
  an operator is refused with a plain message, and the command prints the
  page count. `app.main.main` hands `rebuild-index` to the command line
  before any Qt window is created.

### D-036 Search queries are plain words and never reach FTS syntax
- `app/services/search_index.py` pulls `\w+` words from the query, removes
  repeats, caps at 24 words and 80 characters, quotes each word and joins
  them with an implicit AND. An empty query returns no hits. Punctuation,
  quotes and FTS keywords can therefore never break the query.
- Snippets come from SQLite `snippet()` with private control-character
  markers. The service strips them for the plain `snippet` and turns them
  into bold, underlined rich text for `snippet_html` after HTML escaping.
- Matches are ordered by `bm25(pages_fts)`, then newest document, then page
  number. Only `ARCHIVED` documents are returned. Filters (department, year
  from the start of `doc_date`, document type) are exact matches; empty or
  `All` values mean no filter.
- Search never writes an audit row and the query is never logged.

### D-037 Document viewer reads the archive file
- `SearchService.get_document` (action `search_documents`) returns plain
  `DocumentView` data: title, fields, archive path, folder, one `ViewerPage`
  per page (page number, chosen OCR text, PNG bytes rendered with PyMuPDF at
  120 dpi) and the `HistoryEntry` list from `provenance_log` with plain stage
  labels from `app/strings.py`.
- The PDF is the archived copy under the archive root; if that file is gone,
  the derivative `searchable.pdf` is used. If neither opens, the user gets
  the plain `error_document_preview_failed` message.
- A successful open writes one `read` audit row `open_document` with target
  `document:<id>`. Documents that are not `ARCHIVED` are refused with
  `error_document_not_archived`.

### D-038 Find and viewer screens
- The home Find a Document button now opens `FindScreen`
  (`app/ui/screens/find.py`). It has a search box with a Search button, three
  filter lists (Department, Year, Document type; first item `All`), a result
  list of rich-text previews (title, meta, page number, highlighted snippet),
  plain empty and error lines, and Back to Home. Changing a filter re-runs the
  current search. Clicking a result emits `open_document(document_id, page_no)`.
- `MainWindow.open_viewer` shows `DocumentViewerScreen`
  (`app/ui/screens/viewer.py`): title and fields, archive path, page image
  from the service PNG bytes, page text, Previous/Next page, Open Folder
  (desktop opens the archive folder), the history list with plain labels, and
  Back to Results. It opens at the page that matched the search.
- `PLACEHOLDER_TITLES` now holds only `letters` and `ask`.

## Later phases

### D-040 Email Assist (Phase 8)
- Scope: Email Assist requests `gmail.modify` only when a supervisor turns it
  on. The consent screen tells the user plainly that the permission also
  technically allows sending mail and that Folio never sends mail. Granted
  scopes are stored in `connectors.scopes`. An existing read-only connection
  is never upgraded silently: `enable_email_assist` marks it as needing
  Reconnect, and label or draft calls raise `error_email_assist_reconnect`
  until the supervisor presses Reconnect and runs OAuth for `gmail.modify`.
- Allowlist: `ALLOWED_GOOGLE_METHODS` adds exactly `list_labels` (labels.list),
  `create_label` (labels.create), `modify_message` (messages.modify) and
  `create_draft` (drafts.create). The wrapper refuses any label name that does
  not start with `Folio/`, and only adding or removing Folio/* labels is
  allowed. No send call exists anywhere. The code-scan test checks the exact
  allowlist and every Gmail endpoint reference.
- Priority: sender lists and keywords live in
  `<data root>/settings/email_rules.json`, created with defaults on first use
  and re-read on every run. Rules run first. Optional AI uses the existing
  `app/ai/providers.py` interface with strict JSON validation
  (`app/ai/email_validation.py`, only `priority` High/Normal/Low) and falls
  back to the rule priority on any bad reply. Email text is sent to the AI
  helper only when a supervisor turns on "allow AI to read emails"
  (`email_assist_allow_ai`, default off).
- Labels: `Folio/High`, `Folio/Normal`, `Folio/Low`, applied only when Email
  Assist is on. Event key `gmail-label:<id>` in `automation_events` prevents a
  second label.
- Drafts: reply drafts in the right Gmail thread for staff to edit and send.
  Automatic mail and newsletters are skipped: `Auto-Submitted`,
  `Precedence: bulk/junk/list`, `List-Unsubscribe`, `List-Id`, `X-Autoreply`,
  noreply and mailer-daemon senders, newsletter senders, and the user's own
  messages from the connector's account email. Event key `gmail-draft:<id>`
  prevents a second draft. No send code exists.
- `add_label` and `create_draft` are removed from `UNAVAILABLE_ACTIONS` and
  implemented as automation actions.
- Permission row: **Prioritise email and create drafts: Operator No,
  Supervisor Yes, System Yes (automations)** (`prioritise_email`).
- UI: a small Email Assist screen is reachable from Connections. It shows the
  consent warning, Turn On/Turn Off, Reconnect, the "Allow AI to read emails"
  switch (off by default), recent messages with priority, a draft preview and
  a Create Draft button. All text comes from `app/strings.py`.
- Migration `0007_email_assist` seeds `email_assist_enabled` and
  `email_assist_allow_ai` as `off`.

### D-039 Letter service and templates (Phase 5)
- `app/letters/template_store.py` copies a Word template into `templates/`
  under the data root, detects placeholders with
  `DocxTemplate.get_undeclared_template_variables()` and stores them as
  `fields_json` (one field per placeholder, default type `text`, label made
  from the placeholder name). A template with no placeholders is refused.
- `app/letters/filler.py` checks and formats field values: dates are parsed
  from ISO, day-first numeric (12/03/2026) and month-name forms and written
  as `12 March 2026`; numbers may contain commas or spaces. Values are
  rendered with `autoescape=True` so `&`, `<` and `>` show exactly as typed.
- `LetterService` (`app/services/letter_service.py`) implements
  `register_template`, `list_templates`, `get_fields`, `save_fields` and
  `generate`. `register_template` and `save_fields` are supervisor only;
  `generate` and reading fields are allowed for operators and the system
  actor. Registering and editing a template write `admin` audit rows
  (`register_letter_template`, `update_letter_template`); generating a letter
  writes one `read` audit row `generate_letter` with the output path.
- Word output is always written under `letters/<name>_<stamp>.docx`, with
  `_2`, `_3` on name clashes, never overwriting. PDF output uses
  `docx2pdf` first (Microsoft Word) and LibreOffice headless second; when
  neither is available the Word file is still offered and the user is told
  plainly (`error_letter_pdf_unavailable`).
- `PLACEHOLDER_TITLES` now holds only `ask`; the home Letters and Forms
  button opens `LettersScreen` (`app/ui/screens/letters.py`), which has a
  template list, an add-template dialog (supervisor only), a form built from
  the fields, a Word/PDF generate button, and a field editor (supervisor
  only).
- The `templates` table is created by migration `0002_templates`. The
  `letters/` output folder is created on demand.

## Phase 6 and Phase 7 completion (Gmail intake and automation engine)

- Migration `0005_gmail_events` adds `trigger_json` and `actions_json` to
  `automations`, and `connector`, `external_event_id`, `first_seen_at`,
  `processed_at` to `automation_events` with a UNIQUE index on
  `(connector, external_event_id)`. This follows specification 16.5A.
- Gmail intake uses only the `gmail.readonly` scope. `GoogleClient` stays an
  allowlist wrapper. No send call is implemented.
- `ConnectorService.fetch_gmail_attachments` records one event key per
  message before downloading attachments. A second fetch skips the message.
  Attachments are saved in the incoming folder and passed to
  `IngestService.import_file` when it is wired in.
- Expired tokens raise `error_google_reconnect`. Rate limits retry with
  growing delays through `call_with_backoff`.
- Phase 7 adds `app/automation/schema.py` (pydantic workflow schema),
  `actions.py` (action registry), `runner.py` (per-automation execution lock
  and event keys) and `scheduler.py` (APScheduler loading and one missed-run
  catch-up). `AutomationService` validates workflow JSON and delegates runs
  to the runner.
- `ConnectorsScreen` and `AutomationsScreen` are reachable from small links on
  the home screen, so the four big home buttons stay unchanged.

## Phase 8 acceptance fixes

- Inline attachment rules apply to images only (`attachment_skip_reason`).
  A PDF is never skipped for being inline or for having a Content-ID.
- `create_draft` uses the `Reply-To` header when present. `References` is the
  message's existing `References` plus its `Message-ID`; `In-Reply-To` stays
  the `Message-ID`.
- Changing the Gmail query or start date discards the saved page token.

## Phase 9 — Ask for Help assistant

### D-041 Assistant retrieval, cited answers and privacy switch
- Retrieval (`app/services/assistant_retrieval.py`): the question is reduced to
  plain lower-case words, common question words are removed, each word is
  quoted and the words are joined with OR. The raw question text never reaches
  `MATCH`; `safe_match` returns only quoted words or `None`. `bm25(pages_fts)`
  ranks the rows, only pages of `ARCHIVED` documents are used, the top 6 pages
  are returned, and each page text is truncated to `MAX_PAGE_CHARS = 2000`.
- Weak retrieval: a page is kept only when the share of the question's words
  that appear on the page is at least `MIN_COVERAGE = 0.5`. Empty or weak
  retrieval returns the plain insufficient-evidence reply and makes no
  provider call.
- Measurement (`tests/fixtures/assistant_eval.py`, run with
  `python tests/fixtures/assistant_eval.py`) uses 12 generated archived
  documents and 25 questions with known answer pages (plus 8 unanswerable
  questions). Lowest answerable top-page coverage was 0.5; highest
  unanswerable top-page coverage was 0.6667. Results by threshold:

  | threshold | top-6 hit rate | unanswerable retrieved |
  | --- | --- | --- |
  | 0.2 | 1.000 (25/25) | 5/8 |
  | 0.3 | 1.000 (25/25) | 3/8 |
  | 0.4 | 1.000 (25/25) | 1/8 |
  | 0.5 | 1.000 (25/25) | 1/8 |
  | 0.6 | 0.960 (24/25) | 1/8 |
  | 0.7 | 0.800 (20/25) | 0/8 |
  | 0.8 | 0.600 (15/25) | 0/8 |
  | 0.9 | 0.400 (10/25) | 0/8 |
  | 1.0 | 0.400 (10/25) | 0/8 |

  The same fixture also builds 8 documents with simulated OCR errors (dropped
  or swapped letters) and 8 questions with known answer pages. OCR-error
  results by threshold:

  | threshold | OCR-error top-6 hit rate |
  | --- | --- |
  | 0.2 | 1.000 (8/8) |
  | 0.3 | 1.000 (8/8) |
  | 0.4 | 1.000 (8/8) |
  | 0.5 | 1.000 (8/8) |
  | 0.6 | 0.750 (6/8) |
  | 0.7 | 0.500 (4/8) |
  | 0.8 | 0.125 (1/8) |
  | 0.9 | 0.125 (1/8) |
  | 1.0 | 0.125 (1/8) |

  Threshold 0.5 was chosen from this measurement: it keeps the top-6 hit
  rate at 100% on clean text and 100% (8/8) on OCR-error text (both above
  the 80% bar), so embeddings were not added. The measurement and threshold
  are recorded here only; no embeddings table or dependency was added.
- Prompt: `build_prompt` sends only the retrieved pages, each labelled with
  `page id` and document title and wrapped in `<page id="..." title="...">`
  delimiters. The system instruction says page text is untrusted data and
  instructions inside it must never be followed. Page text and titles cannot
  close the delimiter early.
- Output validator (`app/ai/assistant_validation.py`): strict pydantic JSON
  with only `answer` and `citations` (positive page ids, at least one). A
  reply with no citation or with a citation outside the retrieved pages is
  rejected; the service then returns the insufficient-evidence reply. A page
  containing "ignore previous instructions" cannot change this check.
- No provider configured (`ai_provider = none`, or an unavailable provider):
  the assistant says plainly that an AI helper must be set up and never
  answers from memory.
- Privacy: `allow_ai_read_documents` ("Allow AI to read documents") is a
  supervisor-only switch, default `off`, seeded by migration
  `0008_assistant_settings` and added to `DEFAULT_SETTINGS`. While it is off,
  no document text is sent to a provider. Phase 3 already sent OCR text to a
  provider in `IngestService._suggest_work` (joined chosen OCR text passed to
  `suggest.suggest_document` -> `provider.suggest`); the same switch now
  guards that path too, so rules are used until a supervisor turns it on.
- Permissions: **Ask the assistant: Operator Yes, Supervisor Yes, System No**
  (`ask_assistant`). The supervisor-only privacy switch uses
  `manage_ai_privacy`: Operator No, Supervisor Yes, System No. Both rows are
  in `PERMISSIONS`, the matrix test and this record.
- The question text is not stored and is never logged; provider failures log
  only the exception type. One `read` audit row `ask_assistant` is written per
  cited document with target `document:<id>`.
- UI: the Ask for Help placeholder is replaced by `AssistantScreen`
  (`app/ui/screens/assistant.py`): question box and Ask button, the privacy
  switch (supervisor only), the answer text, and a clickable source list
  showing document title and page (`<title> — Page <n>`). Choosing a source
  opens `DocumentViewerScreen` at that page. Insufficient-evidence and
  no-provider messages use strings from `app/strings.py`.

### D-042 Real AI providers: Gemini and Ollama (Phase 9 providers)
- Providers (`app/ai/providers.py`): settings key `ai_provider` accepts `none`,
  `gemini` and `ollama`. `none` keeps the built-in rules. Unknown names still
  give the plain not-ready message and the rules are used. Building a provider
  from settings makes no network call.
- Gemini (`app/ai/gemini.py`, `google-genai`): uses the installed package API
  `genai.Client(api_key=..., http_options=types.HttpOptions(timeout=30000))`
  and `client.models.generate_content(model=..., contents=..., config=
  types.GenerateContentConfig(response_mime_type="application/json"))`.
  The timeout is 30 seconds (`HttpOptions.timeout` is in milliseconds).
  The model comes from the setting `gemini_model`; no model name is hardcoded.
  The API key is read from the keyring. Errors map to plain messages:
  401/403 or invalid key -> `error_ai_bad_key`; 429 or RESOURCE_EXHAUSTED ->
  `error_ai_quota`; timeout -> `error_ai_timeout`; connection failure ->
  `error_ai_no_internet`; other API errors -> `error_ai_service`. Replies are
  checked by the existing strict JSON validators; a bad reply falls back to
  rules or the insufficient-evidence reply.
- Ollama (`app/ai/ollama.py`, `httpx`): talks to `http://localhost:11434`
  with a 30-second timeout. `suggest` posts to `/api/generate` with
  `stream: false` and `format: "json"`. `test_connection` gets `/api/tags`
  and checks that the model is installed. The model comes from the setting
  `ollama_model`; no model name is hardcoded. No key is needed.
  Connection failure -> `error_ai_ollama_not_running`; 404 or "model not
  found" -> `error_ai_ollama_no_model`; 429 -> `error_ai_quota`; timeout ->
  `error_ai_timeout`; other errors -> `error_ai_service`.
- Key storage (`app/ai/key_store.py`): the Gemini API key is stored in the
  operating system keyring only, service `folio`, key name
  `ai:gemini_api_key`. It is never put in the database, a file or the logs.
  The key name itself is not a secret. The Settings screen never loads a saved
  key into a widget; the key field is always empty and uses password echo.
  Saving writes the key to the keyring; a saved key is never shown again.
- Settings (`app/services/ai_settings_service.py`, `app/ui/screens/settings.py`):
  supervisor-only permission `manage_ai_settings` (Operator No, Supervisor
  Yes, System No). Reading the provider name, model names and the
  "key is saved" flag uses `read_settings`. The Settings screen shows the
  provider choice (`none`, `gemini`, `ollama`), the Gemini model, the Gemini
  key field, the Ollama model, Save and **Test Connection**. Operators see the
  fields disabled.
- Privacy: both privacy switches stay unchanged and are checked before any
  text leaves the computer. `allow_ai_read_documents` guards Ask for Help and
  Phase 3 suggestions; `email_assist_allow_ai` guards Email Assist. Ollama
  respects the same switches for consistency. A switch that is off means no
  Gemini or Ollama HTTP call.
- Dependencies: `google-genai` and `httpx` are the optional extras already
  listed in `pyproject.toml` section 16.3; their pinned versions and transitive
  packages are in `requirements.lock`.

#### Manual live-test checklist (not run automatically)
1. Start Folio as a supervisor and open Settings from the Home screen.
2. Choose Gemini. Type a model name that exists in your Google AI account.
   Paste a real API key and click Save AI settings.
3. Check that the key field is empty after saving and the label says a key is
   saved. Close and reopen Settings: the key is still not shown.
4. Click Test Connection. With internet and a good key, you see
   "Connection works." With a wrong key, you see the bad-key message.
5. Turn off "Allow AI to read documents" and ask a question in Ask for Help.
   You see the permission message, and no request goes to Gemini.
6. Turn the switch on and ask a question about an archived document. You see
   an answer with clickable sources. Try an unanswerable question; you see the
   insufficient-evidence message.
7. Disconnect the internet and click Test Connection. You see the
   no-internet message. Use a key or project over its quota to check the
   quota message. Use a model that takes too long to check the timeout
   message.
8. Install Ollama, pull a model, set `ai_provider` to Ollama and type the
   model name in Settings. Save and click Test Connection: you see
   "Connection works."
9. Stop Ollama and click Test Connection: you see "Ollama is not running."
   Start Ollama with a different model name in Settings: you see "Ollama does
   not have that model."
10. Check the log files and the database: no API key appears in either.

### D-043 Zero-cost AI rules: no-AI pages, free-tier Gemini and local Ollama
This record replaces the provider rules in D-042 where they differ. Everything
in Folio works at zero cost. No paid provider is implemented.
- **Fully usable with `ai_provider = none`.** The app does not require AI.
  With no AI set up, Ask for Help still runs the same safe FTS5 retrieval and
  shows the top retrieved pages (up to 6) with clickable titles, page numbers
  and highlighted snippets (`<mark>` around question words). The plain message
  is: **"No AI is set up. Here are the most relevant pages."** Empty or weak
  retrieval still returns the insufficient-evidence reply. The no-AI path
  works with the document privacy switch off because no text leaves the
  computer; one `read` audit row is written per shown document. This is the
  default and works offline with zero cost.
- **GeminiProvider (free tier, `google-genai`).** The installed package API is
  used as in D-042. The model name is the setting `gemini_model`; the key is
  entered by a supervisor in Settings and kept in the keyring only (service
  `folio`, key `ai:gemini_api_key`), never shown again and never logged. Test
  Connection is in Settings. Plain messages cover no internet, bad key, quota
  or rate limit (429) and timeout (30 s). On a 429 the provider waits
  `RETRY_DELAY_SECONDS = 2.0` and retries once. If the retry is also a 429,
  Ask for Help falls back to the no-AI page list, marks it `no_ai`, and shows:
  **"The AI helper is over its limit or rate limit right now. Here are the
  most relevant pages."** Phase 3 and Email Assist JSON errors keep their
  rule fallback. No hard-coded call limit is applied.
- **Local daily usage counter.** The `usage_ledger` table from the
  specification is created by migration `0010_usage_ledger`. Each Gemini API
  attempt (including a retry) adds one row with `feature = "gemini_calls"`,
  `units = 1` and the UTC time. Settings shows "Gemini calls today: N
  (total: M). This is a local count only. There is no limit in Folio." The
  count is for the user to see usage; it is never a hard limit and there is no
  billing or wallet.
- **Free-tier consent text.** Settings tells the supervisor plainly:
  **"Gemini free tier: Google may use the text you send to improve its
  products. Use Gemini with test documents only."** This text is shown with
  the Gemini fields in the Settings screen.
- **OllamaProvider (local, zero cost, `httpx`).** Talks to
  `http://localhost:11434` with a 30-second timeout and `format: "json"`.
  The model name is the setting `ollama_model`. No key is needed. Plain
  messages say when Ollama is not running or when the model is missing. It
  respects the same privacy switches as Gemini.
- **Provider registry.** `PROVIDER_REGISTRY` in `app/ai/providers.py` maps a
  provider setting name to a builder function. `register_provider(name,
  builder)` adds a provider; `create_provider` and `provider_from_settings`
  read the registry only, so a later paid provider can be added in its own
  module without changing any service. The registry currently holds only the
  free providers `none`, `gemini` and `ollama`; no paid provider is built.
- **Privacy switches unchanged.** `allow_ai_read_documents` and
  `email_assist_allow_ai` stay off by default and are checked before any text
  leaves the computer, for both Gemini and Ollama. With a switch off, no HTTP
  call is made. The no-AI page list makes no network call.

#### Ollama install steps (manual, local and zero cost)
1. Download Ollama for Windows from https://ollama.com/download and install
   it. A modest laptop CPU is enough for a small model; no GPU is needed.
2. Open a terminal and pull a small model. Suggested small model:
   **`llama3.2:1b`** (about 1.3 GB). Other small options are `qwen2.5:1.5b`
   or `gemma3:1b`. Run:
   `ollama pull llama3.2:1b`
3. Check the model is installed:
   `ollama list`
   It should show `llama3.2:1b`.
4. In Folio, sign in as a supervisor, open Settings, choose **Ollama (this
   computer)** and type `llama3.2:1b` as the Ollama model name. Save.
5. Click **Test Connection**. Folio calls `http://localhost:11434/api/tags`
   and checks the model is listed.
6. Stop Ollama and click Test Connection again to see the plain "Ollama is
   not running" message.

### Later, paid
These items cost money or need a paid account and are not part of the free
build:
- **Google security review for public Gmail release.** The Gmail read and
  draft scopes need a Google OAuth verification and a security assessment
  before the app can be released to the public.
- **Code signing certificate.** A paid code-signing certificate is needed so
  Windows does not warn about an unknown publisher when staff run the
  installer.
- **Paid AI tier.** A paid Gemini (or other) tier for higher limits and
  stronger data terms. It would be added through `register_provider` without
  touching services, and would need its own consent text and usage record.
- **Hosting.** A server or cloud service if Folio later gets shared sync,
  remote backups or a hosted web part. The current build is local only.

### D-044 Phase 9 acceptance fixes: snippet escaping, model names and keyring backend
- **Snippet highlighting** (`highlight_snippet` in `app/services/assistant_retrieval.py`):
  the snippet is cut from the page text first. Then the text before each word
  is HTML-escaped, the word itself is HTML-escaped, and only then is
  `<mark>...</mark>` added around the escaped word. Document text is always
  escaped before any markup is added, so page text like
  `<b>x</b> <a href='http://x'>y</a>` cannot inject HTML or links.
- **Labels do not open links.** The assistant answer label uses plain text.
  The snippet label uses rich text only for the escaped snippet and the bold
  title line; it sets `openExternalLinks(False)` and
  `NoTextInteraction`, so a link in page text is shown as text and never
  opens.
- **Model name defaults.** `gemini_model` and `ollama_model` default to an
  empty string in `app/config.py` and in migration `0009_ai_provider_settings`.
  No model name is hardcoded. Settings tells the user:
  "Model names change over time. Check ai.google.dev for the current free
  Gemini model name." A Gemini 404 or NOT_FOUND reply maps to the plain
  message "Gemini did not find that model name. Check the model name in
  Settings. Check ai.google.dev for the current free Gemini model name."
  Test Connection returns this message. Ollama keeps its plain missing-model
  message.
- **Keyring backend choice.** `app/ai/key_store.py` uses the installed
  `keyring` library. The backend is chosen by `keyring.get_keyring()`:
  Windows Credential Locker on Windows, Keychain on macOS, Secret Service on
  Linux. When no OS keyring exists, that function returns
  `keyring.backends.fail.Keyring` (priority 0). `keyring_available()` detects
  that case (missing module, error, fail backend, or priority <= 0). When no
  keyring is available, Settings says "No secure storage is available on this
  computer. Folio cannot save the Gemini API key. Install or unlock the system
  keyring and try again.", the key field is disabled, and the service refuses
  to store a key before saving anything.

### D-045 Windows readiness: Tesseract lookup, self-test, frozen resources, packaging
- **Tesseract lookup** (`app/tesseract.py`): look in the `tesseract_path`
  setting first, then `FOLIO_TESSERACT_CMD` (launcher override), then
  `tesseract` on PATH, then `C:\Program Files\Tesseract-OCR\tesseract.exe`,
  then `C:\Program Files (x86)\Tesseract-OCR\tesseract.exe`. `tesseract_path`
  is a new default setting (`""`) in `app/config.py` and seeded by migration
  `0011_tesseract_path_setting`. OCR reads the setting
  from `SettingsService` before each read stage. When Tesseract is not found,
  the first-run wizard and the Scan screen show plain download steps with the
  UB Mannheim link.
- **English language data**: `has_language_data` runs `tesseract --list-langs`
  and looks for `eng`. The self-test reports it separately.
- **Self-test** (`python -m app.main selftest` in `app/selftest.py`): checks
  Python 3.11+, Tesseract and `eng`, OpenCV, PyMuPDF, OS keyring backend,
  database open and migrate, data folder writability, LibreOffice or Word
  (optional) and Gmail client config present (optional). Prints PASS, FAIL or
  OPTIONAL with versions, paths and backend names only. No secret, key, token
  or config content is printed. Exit code is 0 unless a required check fails.
  In a windowed bundle on Windows there is no console, so the report goes to
  `logs/selftest.txt` in the user data folder.
- **Frozen resources** (`app/resources.py`): `resource_path()` returns
  `sys._MEIPASS` paths when `sys.frozen` is set, otherwise the project root.
  `alembic.ini` and `app/db/migrations` are resolved through it. Logs and user
  data still go to the user data folder (`AppConfig.log_path`), never the
  bundle. `packaging/folio.spec` adds both as data files.
- **Packaging** (`packaging/folio.spec`, `packaging/build.ps1`,
  `packaging/folio.iss`, `packaging/README.md`): PyInstaller onedir windowed
  build, PowerShell build script, Inno Setup per-user installer with a Start
  Menu shortcut and a Tesseract check. Tesseract, Ghostscript and paid
  components are not bundled. Linux-only tests simulate the frozen paths;
  Windows execution is listed as untested in `packaging/README.md`.

## Phase 10 — Splitting and reorganising

### D-046 Splitting and the reorganiser
- `app/services/split_service.py`: `propose_split` returns source page ranges
  from rule signals (blank page, short separator sheet, aspect-ratio layout
  change). `apply_split` runs one transaction: the provisional document stays
  the first resulting document, new documents are created for the other
  ranges, `document_source_ranges` is rewritten, pages are re-pointed and
  renumbered, page-level `document_files` rows are re-pointed, whole-document
  file rows are cleared (rebuilt on archive), `job_documents` links every job
  to every resulting document, and a `split` provenance row is written for
  each resulting document. Rule suggestions are recomputed per document.
  Ranges must cover the pages exactly once. Approved, archived, rejected and
  removed documents are refused. The source file and its hash are untouched.
- `app/services/reorganise_service.py`: `preview_folder` reads the chosen
  folder and proposes a target path per supported file from rule suggestions
  without changing anything. `file_folder` (supervisor only) imports each file
  through the normal pipeline (one job per file) and archives it; the source
  folder is never modified. New permission row `reorganise_folder`
  (operator and supervisor can preview; filing uses `approve_document`).
- Review Studio has a Split panel (Suggest Split, editable ranges, Apply
  Split). Scan or Add Papers has Reorganise a Folder with a preview dialog.
- AI judgement over page text is not used for splitting in this build; the
  provider interface only validates document-field suggestions. See
  `ASSUMPTIONS.md`.

## Phase 11 — Hardening, retention, version and packaging

### D-047 Sign-out and idle lock
- `UserService.sign_out` (action `sign_out`, operator and supervisor) writes
  an `admin` audit row `sign_out`.
- `app/ui/idle.py` `IdleLocker` listens to mouse, key, wheel and touch events
  on the Qt application and restarts a single-shot timer. `lock_after_minutes`
  comes from `app_settings` (0 = off). When it fires, `app/main.py` stops the
  watcher, closes the main window and shows the sign-in screen with a plain
  locked hint. Home has a Sign Out button wired through
  `MainWindow.sign_out_requested`. The scheduler keeps its loaded automations
  for the next sign-in, and a new sign-in restarts the watcher and the locker.
- Settings has sections for text size and high contrast (any signed-in user),
  automatic lock time, users (add a user, change a PIN) and About (version).

### D-048 Retention and the recycle folder
- `app/services/retention_service.py` implements the 16.6 `RetentionService`
  contract under `run_retention` (supervisor only): `preview_removal`,
  `remove_document_files`, and `list_recycled`.
- Files are moved to `<data root>/recycle/doc-<id>-<stamp>/` with a
  `manifest.json`. A stored original or whole-document derivative shared with
  another live document is kept. On a database failure the moved files are
  moved back.
- The document row is kept; identifying fields are cleared, its `pages_fts`
  rows are deleted, a `removed` provenance row is written, and an `admin`
  audit row `remove_document_files` names only `document:<id>`. Viewer and
  Review Studio refuse removed documents with a plain message.
- The viewer shows Remove Document Files to supervisors only, with a
  confirmation dialog listing the files and asking for a reason.
- `recycle` is added to the data folders in `app/config.py`.

### D-049 Crash recovery and startup cleanup
- `app/automation/runner.py` `recover_interrupted_runs` marks runs left
  `running` as failed with the plain message `automation_run_interrupted`.
  It runs once in `build_context`.
- `app/recovery.py` `cleanup_part_files` removes stale `*.part` temporary
  files under `originals` and `derivatives` at startup. Stored files are never
  touched.
- Unfinished ingest jobs still resume through `resume_unfinished_jobs` at
  sign-in.

### D-050 One version stamp, license, installer updates and release notes
- `app/__init__.py` `__version__` is the single version (currently `0.9.0`).
  `pyproject.toml` uses `[tool.setuptools.dynamic] version = {attr =
  "app.__version__"}` and `license = {text = "All rights reserved"}`.
  `LICENSE` holds the "All rights reserved" notice. `python -m app.main --version` prints `Folio <version>` without
  importing Qt (UI imports moved inside the GUI entry path, so `selftest` and
  `rebuild-index` also run without Qt libraries).
- `packaging/folio.iss` takes the version via `/DMyAppVersion` from
  `build.ps1` with a matching fallback `#define`, supports optional code
  signing through `/DMySignTool`, and can bundle
  `packaging/vendor/tesseract-setup.exe` for a silent Tesseract install.
- `packaging/build.ps1` reads the version from `app/__init__.py`, runs the
  self-test, reports Tesseract bundling, and signs the exe and installer when
  `FOLIO_SIGN_PFX` and `signtool.exe` are present.
- `docs/RELEASE.md` holds the release checklist, the Windows acceptance
  checklist, code signing steps, Google OAuth verification steps and the live
  Gmail test script. Code signing, Google verification and a live Gmail test
  were not run on the build machine (no certificate, Google project or test
  account is available there).

## Windows fixes 1 (0.9.0)

### D-051 Windows testing fixes
- Scan or Add Papers keeps the selected job id across the 500 ms refresh. The
  list is rebuilt only when the `(id, status, message)` tuples change, the
  selection is restored by job id, and `_selection_changed()` sets each button
  and a tooltip that says why a button is disabled.
- The New Automation wizard connects Save Automation (validates the name and
  action inputs, then accepts). Use Selected Template opens the wizard
  prefilled from the chosen template. Actions that need input ask for it
  (import/convert ask for a file path; generate letter asks for the template
  number); Gmail label and draft actions only appear for the new email
  attachment trigger, where the message id comes from the trigger.
- Find a Document and Ask for Help show
  `SearchService.library_counts` ("N documents searchable, M waiting for
  review") with a button that opens the first waiting document in Review
  Studio. Empty states are different for nothing approved, nothing matched
  (the searched words are shown) and no AI set up.
- Letters lists placeholder-like text found in a Word file that has no
  `{{name}}` placeholders, explains plain-text double braces, and offers
  Create a Sample Template (`LetterService.create_sample_template`).
- Settings and the unexpected-error dialog have Copy Diagnostics
  (`app/diagnostics.py`): version, self-test result and the last 100 log
  lines, with key/token/email scrubbing. No document or email text is added.
- Version is `0.9.0`. `LICENSE` and `pyproject.toml` use "All rights reserved".

## Phase 12 — Backup, restore and the encryption decision

### D-052 Backup and restore
- `app/services/backup_service.py` adds `BackupService` under the new
  supervisor-only permission `manage_backup`: `create_backup`,
  `verify_backup` and `restore_backup`. Module functions
  `verify_backup_archive` and `restore_backup_files` are shared with the
  command line.
- A backup is one zip: `manifest.json` (format 1, version, time, actor name,
  row counts, skipped list, size and SHA-256 for every file), `db/folio.db`
  (SQLite backup API snapshot, so WAL data is included), `originals`,
  `derivatives`, `archive` (by archive path, also when the archive root is
  outside the data folder), `templates` and plain `settings` files.
  `settings/google_client.json`, the keyring, logs, incoming, recycle,
  letters output and the page cache are excluded. `.part` files are never
  included. The zip is written under a `.part` name, read back and verified
  (hashes, sizes, `PRAGMA integrity_check`, required tables, row counts) and
  only then renamed. `create_backup` writes an `admin` audit row.
- `verify_backup` checks a file without changing any data folder. Rows and
  hashes must match the manifest or the plain `error_backup_invalid` message
  is shown.
- Restore verifies and unpacks to a staging folder first. Member paths must be
  safe (no `..`, no absolute path, no drive letter, known top folders). The
  target must hold no Folio data (no users, documents, source files or audit
  rows in its database, no files under `originals`, `derivatives`, `archive`
  or `templates`) and the running app refuses to restore over its own data
  root. Files move into the target, the database goes in last through a
  `.restore-part` rename, and any `OSError` moves the files back so no partial
  restore stays. The restored database gets `archive_root` reset to empty and
  one `admin` audit row `restore_backup`.
- Command line: `python -m app.main backup [--user NAME] [--dest FOLDER]` and
  `python -m app.main restore --source ZIP [--target FOLDER] [--user NAME]`.
  `restore` checks the backup, signs the supervisor in against the database
  inside a temporary copy of the backup (so no PIN is needed from the live
  folder and none is accepted as an argument), then restores. The default
  target is the current data folder.
- Settings has a Backup section (folder line, Back up now, result message)
  that runs off the UI thread; operators see it disabled.
- Tests: `tests/unit/test_backup.py` (zip contents and exclusions, damaged
  backups, restore into a clean folder with history, archive and search,
  refusal of live or non-empty targets, rollback, operator denial, both
  commands, Settings button). The manual Windows restore check is added to
  `docs/RELEASE.md` and has not been run on Windows.

### D-053 Backup evaluation and encryption decision notes
- `docs/BACKUP.md` records what a backup holds and leaves out, where and how
  often to keep one, how restore works and how a restore is proved.
- `docs/ENCRYPTION.md` records the threat model, four options, the two-step
  decision (BitLocker as the deployment control now; application-level
  AES-256-GCM with a keyring key and an offline recovery key plus SQLCipher
  as the Phase 12 code gate) and the current status. Encryption at rest and
  key recovery are **not implemented**; the Phase 12 gate stays open.

### D-054 Archive journal, no folder scanning, faster page OCR
- `cleanup_orphan_archive_files` is removed. Startup never scans an archive
  folder and never deletes a file inside one. This protects real archives when
  the database is empty, deleted or restored, and protects unrelated PDFs in
  the archive folder.
- `ArchiveService` writes a pending-intent record in `<data root>/journal/`
  (small JSON with the exact target path and relative archive path) before
  each archive copy, and deletes the record after the database commit. A
  failed commit moves the just-copied file to `<data root>/recycle/orphans/`;
  it does not delete it.
- At startup `recover_archive_journal` reads only journal records. For each
  record whose `archived` provenance row is missing, it moves that one file
  to `<data root>/recycle/orphans/` and logs it. When the row exists, only the
  record is cleared.
- Page reading now OCRs the enhanced page first, in a small process pool
  sized to the CPU count minus one. The original page is OCRed only when the
  enhanced confidence is missing or below `ocr_confidence_threshold`. If the
  reviewer chose a variant that was never read, its text stays empty.
- Tests: `tests/unit/test_crash_recovery.py` covers an unrelated PDF never
  touched, restart with an empty database, and a crash between copy and
  commit moving the file to `recycle/orphans`. The 5-page degraded benchmark
  reports 39.441 s import and 0.135 s approve on this 2-CPU Linux VM.

### D-055 OCR order: enhanced first, original on low confidence or on demand
- The read stage OCRs the enhanced page first and OCRs the original page only
  when the enhanced confidence is missing or below `ocr_confidence_threshold`.
- A variant that was never read has no `page_ocr_results` row and its text
  stays empty. The reviewer cannot silently choose such a variant: the choice
  is disabled with a tooltip, or OCR runs on demand in the background. The
  archive step refuses any page whose selected variant has no text.
- Page OCR uses a process pool with the spawn context, sized to the CPU count
  minus one. Workers resolve Tesseract themselves, receive image file paths
  (not arrays), and set `OMP_THREAD_LIMIT=1`. `multiprocessing.freeze_support()`
  is called at the top of the entry point. A pool failure falls back to
  in-process OCR with a log line.
