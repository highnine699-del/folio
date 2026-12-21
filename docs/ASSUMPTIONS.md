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

### A-015 No sign-in screen yet: local session actor
- The sign-in screen is not part of Phase 0 or Phase 1. To let the screens
  call supervisor actions (for example cancelling a job), `app/main.py` asks
  `UserService.start_local_session()` for the first supervisor as the current
  actor. The method is allowed only without an actor and written up in
  `SECURITY.md`.
- This is a convenience for early phases. A sign-in screen must replace it
  before real institutional data is used; the action is easy to remove later.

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
