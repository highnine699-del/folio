# Folio Assumptions

Places where the specification leaves a choice. Each one uses the simplest
option that fits the specification.

## Phase 0 — Foundation

### A-001 PIN format
- A PIN is 4 to 8 digits (only the characters 0–9). The specification says
  "salted, slow password hash" and "PIN" but gives no length. Four digits is
  the common office PIN length; eight digits leaves room for a stronger PIN.

### A-002 Strings location and the layering rule
- Rule 6 says services never import UI code; section 16.1 says every
  user-facing string lives in `app/ui/strings.py`. To satisfy both, the text
  dictionary lives in `app/strings.py` and `app/ui/strings.py` re-exports it.
  Services and security code import `app.strings`, never `app.ui`.

### A-003 Actions added to the permission matrix
- Section 16.6 does not list actions for settings, job viewing or audit
  recording, but every public service method must carry `@authorize`.
- Added: `view_jobs` (operator, supervisor, system), `read_settings` and
  `change_settings` (operator, supervisor, system), `record_audit` (operator,
  supervisor, system; internal helper), `sign_in`, `check_first_run`,
  `complete_first_run` (allowed without an actor because they happen before
  anyone is signed in).
- An unknown action name raises `ValueError`; an unknown role raises
  `ValidationError`.
- A "system" actor may only exist with `user_id = None`.

### A-004 First-run bootstrap
- The first supervisor is created by `UserService.create_first_supervisor`
  during first-run setup. It is refused if any user already exists.
- The action is allowed without an actor, and the audit row is written under
  the system actor.
- The first-run wizard is shown when the `users` table is empty.

### A-005 Audit event classes used in Phase 0
- Creating a user, resetting a PIN, signing in and signing out write `admin`
  audit rows.
- A failed sign-in writes an `admin` row with action `sign_in_failed`.
- Cancelling a job writes a `change` row with action `cancel_job`.
- PINs and document text are never written to the audit log or to log files.

### A-006 Failed sign-in behaviour
- An unknown user name gives the same plain message as a wrong PIN.
- A wrong PIN reports how many tries are left.
- On the fifth wrong try in a row, the account is locked for
  `pin_lockout_minutes`. While locked, even the correct PIN is refused.
- A successful sign-in resets the failed-attempt count. After the lockout
  time passes, the next attempt starts from a clean count.

### A-007 Job statuses
- `ingest_jobs.status` uses `pending`, `running`, `done`, `failed`,
  `cancelled`.
- A job starts `pending`, becomes `running` when its first stage starts.
- A stage that succeeds leaves the job `running` unless it is submitted with
  `final=True`; that marks the job `done`.
- A failed stage marks the job `failed` and records the stage in
  `current_stage`.
- Cancelling a finished (`done` or `failed`) job is refused with a plain
  message. Cancelling an already cancelled job does nothing.
- Resume of unfinished jobs (`resume_unfinished_jobs`) belongs to the Phase 1
  intake service; Phase 0 only lists unfinished jobs.

### A-008 Folder settings
- `archive_root` and `incoming_folder` are stored as the full path the user
  chose in first-run setup. The default folder suggestions are
  `<data root>/archive` and `<data root>/incoming`.
- Other stored paths (originals, derivatives, templates, db) stay under the
  data root.

### A-009 First-run wizard contents
- Step 1: welcome, language (English only in v1), text size slider with a
  live preview.
- Step 2: supervisor name, PIN, confirm PIN, archive folder, scan folder.
- Google connection is not in this wizard in Phase 0 (Phase 6).
- A "Sign in" screen is not part of Phase 0. The home screen is the demo
  screen; sign-in is available through `UserService.sign_in` and tested.

### A-010 Theme values
- `font_scale` 1.0–1.5 maps to 16–24 pt. Values outside the range are
  clamped. The default 1.25 gives 20 pt.
- Home button text is drawn two points larger than the base size and never
  below 18 pt.
- High contrast uses a black background, white text and yellow focus borders.

### A-011 Platform
- Version 1 runs on Windows. Paths use `pathlib`, text uses UTF-8, and the
  data root comes from `platformdirs` (or `FOLIO_DATA_DIR` for tests and
  portable use). No code needs administrator rights.

### A-012 Logging
- A rotating file log is written to `<data root>/logs/folio.log`
  (5 files of 1 MB). It holds technical detail only: no PINs, no document
  text, no email bodies, no tokens.

## Phase 1 — Intake

### A-013 Where stored originals live
- A stored original is saved as `originals/<sha256><ext>` under the data
  root (extension in lower case). `source_files.original_path` stores that
  path relative to the data root. Section 6 says stored paths are relative to
  the archive root; the archive root chosen in setup applies to the archive
  folder tree from Phase 3. Originals always stay in the data root so that
  changing the archive folder does not move them.
- The stored original is made read-only with mode 0o444 where the filesystem
  allows it.

### A-014 Duplicate record
- A duplicate import still creates a job and a `documents` row with status
  `DUPLICATE`, linked through `job_documents` and pointing at the existing
  `source_files` row (no second source row and no second stored original).
- The duplicate document gets a page range and page rows like a normal
  import, plus a `provenance_log` row at stage `duplicate` that records the
  existing document id and the same SHA-256. Its `job_events` are
  `copy done`, `hash duplicate`, `record done`; the job status is `done`.
- The plain message is: "This file is already in Folio. The first copy is
  document N." The number is the first document made from that source file.
- The duplicate import copies to a temporary `.part` file for verification
  and removes only that temporary file. The stored original is not touched.

### A-015 Sign-in screen (replaced the local session actor)
- Phase 0 and Phase 1 had no sign-in screen and used a temporary local
  session actor (`UserService.start_local_session`). That shortcut is now
  removed.
- The sign-in screen is shown at every start and after the first-run wizard.
  The user types a name and PIN; the lockout, tries-left and locked messages
  come from `UserService.sign_in`. A good sign-in opens the main window with
  that actor.
- Sign-out and idle lock were built in the Phase 11 hardening pass: Home has
  a Sign Out button, and Folio locks to sign-in after `lock_after_minutes`
  with no use. See D-047.

### A-016 How import failures are reported
- A missing file, a folder that does not exist, or an unsupported suffix is
  refused with `ValidationError` before a job is created.
- A pipeline failure after the job exists (copy error, copy hash mismatch,
  damaged or password-protected file, database error) is recorded on the job:
  the job ends `failed`, the last `job_events` row holds the plain message and
  retryable flag, and `import_file` returns that `JobInfo` with `status`
  `failed` and the plain `message`. Nothing is partly written.
- Plain messages come from section 16.9: a damaged or protected PDF says it
  may be damaged or protected with a password and asks the user to scan it
  again. A damaged image gets the same kind of message for images.

### A-017 Watcher timing and scope
- The watcher waits for 1.0 s of no size or modified-time change before it
  imports a file; it polls every 0.2 s. Both values are constructor options
  so tests can use shorter times.
- It watches one folder, not its subfolders. One job is created per file.
- Supported files already present when watching starts are imported, so files
  dropped while Folio was closed are picked up at the next start.

### A-018 Cancellation
- Cancellation is checked before and after each stage and before the record
  transaction. A cancelled import removes only its own unpublished `.part` or
  freshly stored file; the user's source file and every committed original
  stay untouched. Cancelling never deletes records.

### A-019 Resume of unfinished jobs
- At startup (and when called directly), `resume_unfinished_jobs` handles
  each pending or running job. If the job has no recorded document yet, the
  intake stages re-run for the same job id (the copy is replaced atomically).
  If the job already has a linked document, the stored original is re-verified
  and the job is marked `done` without new rows.
- A job whose source file is gone is marked `failed` with a plain message
  asking the user to add the file again.

### A-020 Audit rows for imports
- Each completed import (normal or duplicate) writes one `audit_log` row with
  event class `change`, action `import_document` and the source file name as
  the target.

## Phase 2 — Clean and read

### A-021 Derivative folder layout
- All derivatives of a source file live under
  `derivatives/<source sha256>/` in the data root, with fixed names:
  `pNNNN-original.png` (300 dpi page render), `pNNNN-enhanced.png` (cleaned
  copy), `searchable.pdf`. Stored paths are relative to the data root, like
  the stored originals.

### A-022 Image sources
- PDF pages are rendered at 300 dpi with PyMuPDF. JPG, PNG and multi-page
  TIFF frames are saved frame by frame as PNG page renders at 300 dpi (the
  frame size is kept, no resampling). Enhancement and OCR then run on those
  page renders for every file type.

### A-023 Page confidence, chosen variant and low-confidence flag
- Page confidence is the mean of the word confidences above zero from
  `pytesseract.image_to_data`, rounded to two decimals. A page with no words
  gets confidence `None` and empty text.
- The enhanced page is read first, in a small process pool sized to the CPU
  count minus one. The original page is read only when the enhanced
  confidence is missing or below `ocr_confidence_threshold`. When the original
  is read too, the higher-confidence variant is chosen and written to
  `pages.selected_ocr`; otherwise `enhanced` is chosen. A tie (including two
  `None` values) keeps `original`.
- A page is flagged low-confidence when the chosen confidence is below
  `ocr_confidence_threshold` (default 70). The flag is shown on the Pages and
  text screen, not stored in the database.

### A-024 Blank pages
- A blank page gives empty text for both variants, no error, and still gets
  its 300 dpi render, enhanced copy and a page in the searchable PDF.

### A-025 Pages and text screen
- See Pages is enabled only for a finished job whose document is not a
  duplicate. Operators and supervisors can open it; the system actor cannot.
  Opening a document writes one `read` audit row with action `open_document`.
- The screen is a simple viewer for the Phase 2 demo. Changing the chosen OCR
  variant belongs to the Phase 3 Review Studio (`select_ocr_variant`).

### A-026 Cancellation during clean and read
- The job status is checked before and between pages. Work already committed
  stays recorded; nothing is deleted. A cancelled job stays cancelled.

### A-027 Tesseract location
- Tesseract lookup order: the `tesseract_path` setting, `FOLIO_TESSERACT_CMD`,
  PATH, `C:\Program Files\Tesseract-OCR\tesseract.exe`, then
  `C:\Program Files (x86)\Tesseract-OCR\tesseract.exe`. A missing Tesseract
  gives the plain message `error_ocr_unavailable` and a failed job; clean work
  already done is kept.

### A-028 Done message after reading
- A finished normal import shows the plain message for the last stage. From
  Phase 3 it is "Suggested name and folder. Choose Review Document to check
  and approve." Duplicate jobs keep the duplicate message.

## Phase 3 — Suggest, review, archive

### A-029 Keyword map file location
- Section 16.4 does not name a folder for the editable keyword map.
  `settings/` was added under the data root and stores `doc_types.json`.
  The built-in defaults are used if the file is missing or cannot be read.

### A-030 Missing suggestion values
- When no keyword matches, the document type is `Other` and the department
  is `General`; when no date is found, today's date is used. The title is the
  first line of the read text, or the document type for a blank page. This
  means every document can still be named, reviewed and archived by hand.
- A reviewer can correct every field on the Review Studio before approval.

### A-031 AI provider scope in Phase 3
- Phase 3 needs only the provider interface, the strict JSON check and the
  `none` provider. Real `gemini` and `ollama` providers and the zero-cost
  rules were added later; see D-042 and D-043. A bad or unavailable provider
  still falls back to the rule suggestions. The document privacy switch
  `allow_ai_read_documents` (default off) guards this path.
- An AI reply may suggest title, document type, department, date and a
  confidence value. Folder and file name are always computed from those
  fields by the section 7 rules, never taken from the AI.

### A-032 Archive folder and name details
- The archive root is the `archive_root` setting. If it is empty (for
  example before first-run setup is changed), `<data root>/archive` is used.
- A name clash appends `_2`, `_3`, ... to the end of the file name before
  `.pdf`. Existing files are never overwritten.
- The archived document stores the folder relative to the archive root in
  `documents.folder_path`. The file name and full relative path are in the
  `archived` provenance row, the audit row target and the `ArchiveResult`.
- Re-approving, editing, choosing OCR text or rejecting after approval or
  rejection is refused with the plain `error_review_finished` message.

### A-033 Review Studio entry point
- The home screen keeps its four big buttons. Review Studio opens from the
  Review Document button on the Scan or Add Papers screen for a finished,
  non-duplicate job. Operators and supervisors can review; only supervisors
  see Approve enabled.

### A-034 Audit rows in Phase 3
- Opening the Review Studio writes a `read` row `open_review` with target
  `document:<id>`. Editing suggestions and choosing OCR text write `change`
  rows. Reject writes a `change` row `reject_document` (the reason is in
  provenance, not the audit target). Approval writes the `change` row
  `approve_document` with the archive path as target in the same transaction
  as the archive record.

## Phase 4 — Search and viewing

### A-035 Only archived documents are searchable
- The specification says the search index is filled from selected OCR text
  of archived documents. A suggested or awaiting-review document therefore
  gives no hits until a supervisor approves it.
- A page whose chosen OCR text is empty is indexed as empty text; the page
  row exists but no word can match it.

### A-036 Query words and limits
- Section 16.6 does not fix query parsing. Folio splits the query into words
  (`\w+`, Unicode), removes repeats, quotes every word for FTS5, and joins
  them with AND. The limits (24 words, 80 characters, 14 snippet tokens,
  200 hits at most, default limit 20) are implementation choices so that a
  pasted page of text cannot make a query too heavy.
- `doc_date` is stored as `YYYY-MM-DD`, so the year filter is the first four
  characters. Filter values are exact matches taken from the archive; there
  is no free-text filter box in Phase 4.

### A-037 Viewer details
- Page images are rendered from the archived PDF on each open at 120 dpi and
  passed to the screen as PNG bytes; they are not stored on disk.
- The viewer shows the page image and the chosen OCR text side by side in one
  scroll area (image above text). It opens on the page of the search hit.
- The history list shows each `provenance_log` row in order with a plain
  stage label and a date (`YYYY-MM-DD`). Unknown stages show "Recorded".
- `open_document` is used for the read audit action in both the reading
  screen and the viewer; the target is `document:<id>`. Search queries are
  never written to the audit log or to the log file.

### A-038 Command line rebuild
- `folio rebuild-index` needs `--user NAME` (or prompts for the name) and
  always asks for the PIN with `getpass`; there is no `--pin` flag so the PIN
  does not land in shell history.
- Exit codes: 0 done, 1 refused or failed (with a plain message), 2 bad
  arguments (with the usage line).
- Rebuilding the index is not in the UI in Phase 4; it is a supervisor
  command. No new permission rows were needed: `search_documents` and
  `rebuild_search_index` already exist in the 16.6 matrix.

### A-039 Letter fields and output
- `register_template` takes an optional `kind` argument (letter, memo or
  report) defaulting to `letter`, because the specification's signature
  does not pass a kind yet. The UI does not choose a kind in Phase 5.
- Field types are text, number and date only, as the specification asks.
  The supervisor picks the type and label for each placeholder; the
  placeholder names themselves cannot be renamed, because they are the keys
  the Word template expects.
- A template with no placeholders is refused at registration, with a plain
  message telling the user to add `{{ name }}` markers in Word.
- Dates are written into the letter as `12 March 2026`. Accepted input
  formats are ISO (2026-03-12), day-first numeric (12/03/2026,
  12-03-2026, 12.03.2026) and month-name forms (12 March 2026, 12 Mar
  2026, March 12, 2026).
- Generated letters are written to `<data root>/letters/`. The
  specification lists only `templates/` as a subfolder; `letters/` is added
  so generated files do not sit in the templates folder.
- PDF conversion is best-effort and never blocks the Word file. If neither
  Microsoft Word nor LibreOffice headless is present, the user gets the Word
  file and the plain message `error_letter_pdf_unavailable`.
- `get_fields` uses the `generate_letters` permission, because operators
  need it to fill in a form. `save_fields` uses
  `register_letter_template` (supervisor only), as the matrix says.

## Phase 6 and Phase 7 completion

- Gmail intake is exposed as a supervisor action under `manage_connectors`,
  because the 16.6 matrix has no separate Gmail fetch row. Scheduled runs go
  through the runner as the system actor with `run_automations`.
- `ConnectorsScreen` and `AutomationsScreen` are reached from two small link
  buttons on the home screen. The four big home buttons stay as listed in
  section 10.
- Gmail label and draft actions are placeholders in Phase 7. They do not call
  Google and never send mail. Labels and drafts are Phase 8 work.
- Attachment file names are reduced to safe characters before saving in the
  incoming folder. A name clash gets a numeric suffix.
- The automation runner stops a run on the first failed action and records
  the failed action name in the run history. Later runs are not blocked.

## Phase 10 and 11 — splitting, retention, sign-out and hardening

- Splitting signals are deterministic rules: a blank page, a short separator
  sheet (for example "separator" or "new document"), and a page image aspect
  ratio change above 15 percent start a new document on the next page. AI
  judgement over page text is not used in this build because the provider
  interface only validates document-field suggestions; rules work with
  `ai_provider = none`.
- Splitting needs the ranges to cover every page of the document exactly once.
- Reorganising uses the rule suggestions on the file name and then runs the
  normal import pipeline (one job per file) before archiving, so OCR and
  suggestions work as usual. Only a supervisor can file; operators can preview.
- Retention moves files to `<data root>/recycle/` and clears the document's
  identifying fields. The document status is left unchanged because the status
  list in section 16.5 is frozen; a `removed` provenance row marks it.
- Two actions were added to the permission matrix: `reorganise_folder`
  (operator, supervisor) and `sign_out` (operator, supervisor).
- A `lock_after_minutes` value of 0 turns the idle lock off.

## Phase 12 — backup and restore

- A backup is one zip file chosen by the supervisor. The destination folder
  is not stored as a setting; Settings shows a folder line that starts at the
  user's home folder `Folio Backups`.
- `settings/google_client.json` is left out of a backup because it is an OAuth
  client secret. Keyring secrets are never in files. Logs, the incoming
  folder, the recycle folder, generated letters and the page cache are left
  out as temporary or output data.
- A restore goes only into a data folder with no Folio data, never over the
  running app's own data folder. The restored `archive_root` is reset to an
  empty value so the restored `archive` folder is used, even when the old
  archive root was on another drive.
- Restoring needs a supervisor PIN from the database inside the backup; the
  live data folder is not needed. The restored audit log gets one `admin` row
  `restore_backup`.
- `manage_backup` is a new supervisor-only permission row. It is not in the
  section 16.6 matrix, which has no backup row.
- Encryption at rest and key recovery are not implemented; see
  `docs/ENCRYPTION.md`. The backup is a plain zip.
