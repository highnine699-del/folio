# Folio Backup Evaluation Note

Phase 11 deliverable. This note says what is backed up, where a backup should
be kept, how often to make one, and how to prove that a restore works. The
backup and restore code was built with this note (see `docs/DECISIONS.md`
D-052 and `docs/SECURITY.md`).

## What a backup holds

One backup is one zip file named `folio-backup-<YYYYMMDD-HHMMSS>.zip`.

| Inside the zip | What it is |
| --- | --- |
| `manifest.json` | Format number, Folio version, time, who made it, row counts and a SHA-256 hash and size for every file. |
| `db/folio.db` | A copy of the SQLite database made with the SQLite backup API, so data still in the write-ahead log is included. Users, documents, pages, OCR text, suggestions, provenance, audit log, settings, templates list, automations and connectors rows are all inside. |
| `originals/` | Stored originals. Each one is checked against its recorded SHA-256 again on restore. |
| `derivatives/` | Page renders, cleaned pages and searchable PDFs. |
| `archive/` | Archived PDFs. The archive folder may be outside the data folder; the backup stores these files by their archive path under `archive/`. |
| `templates/` | Word letter templates. |
| `settings/` | Plain settings files (`doc_types.json`, `email_rules.json`). |

Not in a backup, on purpose:

- `settings/google_client.json` (the Google OAuth client secret) and every
  secret in the operating system keyring: Google tokens and the Gemini API
  key. Connect Google and re-enter the Gemini key after a restore.
- `logs/`: technical logs are not needed for a restore.
- `incoming/`: files waiting to be imported come from the scan folder.
- `recycle/`: files a supervisor removed under retention, kept only for
  disposal. The audit and provenance rows about them stay in the database.
- `letters/`: generated letters are output. Audit rows about them remain.
- `cache/`: the searchable-page OCR cache is rebuilt on demand.

A backup is **not encrypted** by Folio. It holds document text and PIN hashes.
Keep it on a drive with BitLocker (or device encryption) and limit who can
open the folder. See `docs/ENCRYPTION.md`.

## How to make a backup

- In Folio: Settings → Backup → choose the folder → **Back up now** (supervisor
  only).
- Command line (no window needed, no PIN on the command line):

```bash
python -m app.main backup --user "Supervisor Name" --dest "D:\FolioBackups"
```

Folio writes the zip to a `.part` file, checks every hash, the database
integrity check and the row counts in the new zip, and only then renames it to
the final name and writes an `admin` audit row `create_backup`. The report
shows the file path and the number of files. A backup made while a task is
running is still consistent for the database, but wait until imports finish so
every stored file is in it.

## Where and how often

- Keep at least one copy on a different drive or an external disk that is
  stored away from the computer (the same rule as any office records).
- Suggested routine for a small office: one backup at the end of each working
  day, keep 10 daily files, plus one copy taken home weekly. Delete older
  backups only after a newer one has been checked by a restore.
- A backup stays on the computer's own disk only if that disk is encrypted and
  the office accepts losing it together with the computer.

## How a restore works

Restore needs a supervisor PIN from the backup itself. The PIN is read from
the keyboard or console, never from a command argument.

```bash
python -m app.main restore --source "D:\FolioBackups\folio-backup-20261227-090000.zip" --target "C:\Users\Office\AppData\Local\Folio\Folio"
```

- With no `--target`, the current data folder is used. Close Folio first.
- The target folder must be empty of Folio data: no users or documents in its
  database, and no files under `originals`, `derivatives`, `archive` or
  `templates`. The command refuses a non-empty folder and changes nothing.
- Folio checks the whole backup first (hashes, sizes, database integrity check,
  row counts, safe paths), in a staging folder. Only after every check passes
  does it move files into the target. If a move fails, the moved files go back
  and the target keeps no partial restore.
- The restored `archive_root` setting is reset to an empty value, so Folio uses
  the `archive` folder inside the restored data folder. The restored audit log
  gets one `admin` row `restore_backup`.
- Audit and provenance history are part of the database and survive a restore.

Steps for a new Windows PC:

1. Install Folio (installer or `install_windows.bat`). Do not complete the
   first-run wizard on the new PC. If the wizard was completed, the target
   folder has data and the restore is refused on purpose.
2. Copy the backup zip to the new PC and run the `restore` command above.
3. Start Folio and sign in with the supervisor name and PIN from the backup.
4. Connect Google again and enter the Gemini key again in Settings if they
   were used. Copy `google_client.json` from the old PC.
5. Run `python -m app.main selftest` and open one document from Find a
   Document.

A restore into a different, empty folder also works from code
(`BackupService.restore_backup`). The running app refuses to restore over its
own data folder.

## Proving a restore works

Automated tests cover: backup contents and exclusions, damaged backups,
restore into a clean folder with history, archive files and search working,
refusal of a live or non-empty target, rollback on damaged input, operator
denial and both command line commands. Run:

```bash
pytest tests/unit/test_backup.py
```

The manual test on Windows has **not** been run on the build machine. Add it
to the Windows acceptance run in `docs/RELEASE.md`: make a backup from
Settings, restore it into an empty folder with `--target`, start Folio on that
folder and check sign-in, Find a Document and one viewer page.
