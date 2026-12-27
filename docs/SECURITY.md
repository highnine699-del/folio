# Folio Security Notes

Security as built through Phase 11 (hardening) and Phase 12 backup and restore. Encryption at rest and key recovery are not built yet; see `docs/ENCRYPTION.md`.

## Roles

- **Operator** scans and proposes. **Supervisor** approves archiving, manages
  users, connections and automations. The **system** actor is used by
  background jobs and scheduled work.
- The permission matrix lives in one place: `app/security/permissions.py`
  (`PERMISSIONS`). Every public service method carries `@authorize(action)`.
  The decorator checks the actor before the method body runs.
- A `system` actor has `user_id = None`; a system actor with a user id is
  refused.
- Tests walk every action and role and fail if a public service method lacks
  the decorator.

## PINs and lockout

- PINs are 4–8 digits and are stored only as an Argon2id hash
  (`argon2-cffi`). The plain PIN is never stored, logged or shown.
- Signed-in sessions get an `ActorContext` once at sign-in. The UI passes it
  to every service call.
- After `pin_max_attempts` wrong tries in a row (default 5), the account is
  locked for `pin_lockout_minutes` (default 10). While locked, even the
  correct PIN is refused. A successful sign-in resets the counter.
- The lockout values live in `app_settings` and can be changed without code
  changes.

## Audit log

- `audit_log` is insert-only from the application's point of view. Rows carry
  `user_id`, `event_class` (`read`, `change`, `admin`), `action`, `target`
  and time.
- Phase 0 writes `admin` rows for user creation, PIN reset, sign-in and failed
  sign-in, and a `change` row for cancelling a job.
- Search queries are not stored and never written to the log. Opening a
  document writes a `read` row `open_document` (Pages and text, and the
  Phase 4 viewer). Export writes `read` rows in a later phase.
- The audit log is read only by supervisors (`read_audit_log`).

## Intake and originals (Phase 1)

- A source file is never changed or deleted. The app copies it to a
  `.part` file, checks the copy's SHA-256 against the source, and only then
  moves the copy into `originals/<sha256><ext>`. That stored original is made
  read-only (mode 0o444).
- Every import records `source_files.sha256` and a `provenance_log` row that
  carries the same hash. A duplicate import stores no second original and
  keeps one `source_files` row.
- `IngestService.verify_source_file` re-checks a stored original against its
  recorded hash and updates `last_verified_at`. Review (Phase 3) and export
  (Phase 4) call it again before they act.
- Failures (copy mismatch, damaged file, password-protected PDF) leave a
  failed job with a plain message and no partial `source_files`, `documents`,
  `pages`, range or provenance rows.
- The scan folder watcher imports as the system actor with `source="folder"`.
  The system actor may import and view jobs but may not cancel a job.
- Cancelling an import job only changes its status and adds a `cancelled`
  event. An unfinished copy made by that job is removed; committed originals
  and the user's source file are never touched.

### Sign-in screen

- `app/main.py` shows `SignInScreen` at every start and after the first-run
  wizard. The user types a name and PIN; `UserService.sign_in` applies the
  lockout and returns the `ActorContext` that is passed to every service call.
- The temporary local session shortcut (`start_local_session`) is removed:
  no screen or service can open a session without a PIN.
- A good sign-in writes an `admin` audit row `sign_in`; a failed try writes
  `sign_in_failed`. PINs are never logged or stored in plain text.
- Home has a Sign Out button. Signing out writes an `admin` audit row
  `sign_out`, stops the scan folder watcher and returns to the sign-in screen.
- Idle lock: after `lock_after_minutes` (default 15) with no mouse or key
  input, Folio stops the watcher, closes the main window and shows the sign-in
  screen with a plain locked message. A new PIN sign-in is needed. A time of
  0 turns the lock off.

## Clean and read (Phase 2)

- The original file and its 300 dpi page renders are never changed. The
  cleaned page is always a separate derivative file, so signatures and stamps
  stay as scanned in the original record.
- Derivative files are written under `derivatives/<source sha256>/` and each
  `document_files` row stores the file's SHA-256. A stage is verified again
  from those hashes when a job resumes.
- Opening a document on the Pages and text screen writes a `read` audit row
  `open_document` with the document id. Search queries are not stored.
- Tesseract runs locally; no document text leaves the computer in Phase 2.
  OCR text is stored in `page_ocr_results` only, never in logs.
- If Tesseract is not installed, the job fails with a plain message and the
  clean work already done is kept.

## Logs

- The rotating log file is `<data root>/logs/folio.log`.
- Logs hold technical detail only. Never write document text, email bodies,
  PINs, PIN hashes or tokens there.
- Unexpected worker exceptions are logged with a traceback in the log file,
  while the user sees only a plain message.

## Review and archive (Phase 3)

- Only a supervisor can approve and archive a document (`approve_document`
  is supervisor-only in the permission matrix). Operators can review, edit
  suggestions, choose OCR text and reject with a reason; the system actor
  cannot use the review actions at all.
- Before archiving, the stored original file is verified again against its
  recorded SHA-256. A changed or missing original stops the approval with a
  plain message and nothing is copied.
- Archived files are created exclusively (`open(..., "xb")`): an existing
  file is never overwritten; a clash takes `_2`, `_3`, ... .
- The archive record and its audit row are committed in one transaction. A
  pending-intent journal record in `<data root>/journal/` names the exact
  target file before the copy and is cleared after the commit. On a crash
  between copy and commit, startup moves that one recorded file to
  `<data root>/recycle/orphans/`; archive folders are never scanned and no
  file inside an archive folder is ever deleted.
- AI providers are optional (`ai_provider = none` by default). AI replies are
  strictly validated JSON and are only suggestions; every AI reply can be
  corrected by a human before approval. Document text is not sent anywhere
  while the provider is `none`.
- No document text, PIN or token is written to the log by the suggestion or
  archive code.

## Search and viewing (Phase 4)

- Search and viewing use `search_documents` (operator and supervisor; the
  system actor is refused). Rebuilding the search index uses
  `rebuild_search_index` (supervisor only) and writes a `change` audit row
  `rebuild_search_index`.
- Search never writes an audit row and the query text is never logged. Only
  the page hit, its snippet and the open action reach the user; nothing
  leaves the computer.
- Queries are split into plain words (`\w+`), capped at 24 words and 80
  characters, and every word is quoted before it reaches FTS5. All filters
  and the query are bound parameters. Punctuation, quotes and FTS keywords
  cannot change the SQL or raise an error.
- The `pages_fts` index holds only the chosen OCR text of archived pages.
  Documents that are not archived, rejected documents and file paths are
  not in the index.
- Opening a document in the viewer writes one `read` audit row
  `open_document` with target `document:<id>` and a success does not expose
  the file content. If the archived file and the derivative PDF are both
  missing, the user gets a plain error and no audit row.
- `folio rebuild-index` never accepts a PIN as a command line argument
  (shell history would keep it); it reads the PIN with `getpass` and signs
  in through `UserService.sign_in` with the normal lockout.
- The viewer shows page PNGs made in memory from the archived PDF; it does
  not write page images to disk. Open Folder only asks the desktop to open
  the archive folder.

## Known limits (important)

- **A local PIN does not protect against someone with administrator access to
  the Windows computer.** That person can read or replace the database file,
  change files, or attach a debugger. PINs and the audit log deter casual
  access and record what staff did; they are not a defence against a local
  administrator.
- **Encryption at rest is not built yet.** The approach and the key recovery
  procedure are recorded in `docs/ENCRYPTION.md`. BitLocker (or device
  encryption) on the Folio computer and backup drives is the deployment
  control until the code gate is built. Until that gate passes, Folio is for
  demos and pilots with test data only. Do not store real institutional or
  personal records in it.
- The archive is a plain folder of files so staff can browse it by hand. File
  system permissions on that folder are the operating system's job.
- Version 1 is for one Windows computer. A database or archive on a shared
  network folder is not supported.

## Backup and restore (Phase 12, part 1)

- Only a supervisor can use `BackupService` (`manage_backup`): `create_backup`,
  `verify_backup` and `restore_backup`. The Settings screen has a Backup
  section, and the command line has `backup` and `restore`.
- A backup is a zip with `manifest.json` (sizes, SHA-256 hashes, row counts),
  a consistent database copy made with the SQLite backup API, `originals`,
  `derivatives`, `archive`, `templates` and plain `settings` files.
- Excluded on purpose: `settings/google_client.json` (the Google client
  secret), keyring secrets (Google tokens, Gemini key), logs, the incoming
  folder, the recycle folder, generated letters and the page cache.
- Every new backup is read back and verified before it is reported: every
  hash and size, the database integrity check, the required tables and the
  row counts. A failed check removes the file.
- Restore checks the whole backup in a staging folder before moving any file.
  Paths with `..`, absolute paths, drive letters or other top folders are
  refused. It goes only into a folder without Folio data, and the running app
  refuses to replace its own data folder. A failed move rolls back so no
  partial restore stays.
- The restored archive folder is the `archive` folder inside the restored
  data folder (`archive_root` is reset). The restored audit log gets one
  `admin` row `restore_backup`; audit and provenance history survive.
- A backup is **not encrypted**. It holds document text and Argon2id PIN
  hashes. Keep it on an encrypted drive and limit access. See
  `docs/BACKUP.md`.

## Retention and deletion (Phase 11 / section 11)

- Only a supervisor can use `RetentionService` (`run_retention`).
- `preview_removal` shows the archive copy, page images, searchable PDF and
  the stored original, with sizes. A stored original or whole-document
  derivative shared with another live document is kept and noted in the plan.
- `remove_document_files` needs a reason. Files are moved (not copied) to
  `<data root>/recycle/doc-<id>-<stamp>/`, with a `manifest.json` holding the
  reason, actor, time and recycled paths. If the database step fails, the
  files are moved back.
- The document row is kept so its history survives. Its identifying fields
  (title, type, department, date, folder) are cleared and its search index
  rows are removed. A `removed` provenance row records the event and an
  `admin` audit row `remove_document_files` names only `document:<id>`, so the
  audit entry does not identify the content. Audit and provenance rows are
  never edited.
- Removed documents are refused by the viewer and Review Studio with a plain
  message.

## Splitting, reorganising and crash recovery (Phase 10/11)

- Splitting edits ranges, pages, page files, job links and provenance in one
  transaction. The source file and its hash are never touched, and an approved
  or archived document is never split.
- Reorganise a Folder reads the chosen folder only. It creates one job per
  file inside Folio and copies approved files into the archive; the chosen
  folder is not modified.
- At startup, runs left `running` by an earlier close are marked failed with a
  plain message, unfinished jobs resume, and stale `*.part` files are removed.
  Stored originals and derivatives are never touched by recovery.

## Later requirements (from the specification)

- Originals are immutable; deletion only through the supervisor retention
  procedure with an audit entry that no longer identifies the content.
- Secrets (Google OAuth tokens) go in the Windows Credential Manager through
  `keyring`, never in plain files.
- Email contents are never written to logs.
- No-send rule for Gmail: the connector wraps the Google client in an
  allowlist class and never implements a send call.
- Privacy: design with the Nigeria Data Protection Act 2023 in mind; get
  legal advice before real deployment.
