# Folio Encryption Decision Note

Phase 11 deliverable that defines the Phase 12 security gate. It records the
threat model, the options, the chosen approach and the current status.

## Current state

| Data | Where it is now | Protection today |
| --- | --- | --- |
| Database (`db/folio.db`, `-wal`, `-shm`) | Plain SQLite files in the data folder | Windows user account and folder permissions |
| Originals, derivatives, archive, templates | Plain files | Read-only bit on originals; folder permissions |
| PINs | Argon2id hashes in the database | Salted, slow hash; never stored in plain text |
| Google OAuth tokens, Gemini API key | Operating system keyring only | Windows Credential Locker for the signed-in user |
| Google client secret | `settings/google_client.json` | Folder permissions; not in a backup |
| Backups | One zip file | Folder permissions; not encrypted |

A local PIN, lockout, idle lock and audit log stop casual use of a signed-in
session. They do **not** protect files on a stolen computer, a stolen backup
drive or from a local administrator.

## Threat model

1. Another person at the office PC without the PIN. Covered today (sign-in,
   lockout, idle lock).
2. A lost or stolen laptop, disk or backup drive. **Not covered today.**
   Anyone who removes the disk can read the database, documents and backups.
3. A local administrator or someone who can copy the data folder. Not covered
   by a PIN; the operating system permissions are the control.
4. Malware running as the signed-in Windows user. Not covered by file
   encryption on the same unlocked account.

Risk 2 is the reason at-rest encryption is part of the security gate: small
offices lose laptops and external disks.

## Options considered

**Option A: Operating system full-disk encryption (BitLocker or Windows device
encryption).**
- Covers the whole disk, including the database, write-ahead log, temporary
  `.part` files, page cache, letter output and backups on an encrypted drive.
- No code change and no new dependency. The key is protected by the Windows
  account or TPM.
- Needs Windows setup (BitLocker on the data drive and on the backup drive),
  and a recovery key kept offline.
- Does not stop someone who is already signed in as that Windows user or an
  administrator.

**Option B: Application-level encryption of the file store and SQLCipher for
the database.**
- Data key: random 256-bit key. Each file encrypted with AES-256-GCM
  (chunked for large PDFs) using a fresh nonce per file. The database opened
  with SQLCipher.
- Key storage: data key wrapped and kept in the operating system keyring
  (Windows Credential Locker), with a supervisor-held recovery key printed
  once and kept offline for a new PC.
- Cost: `cryptography` is already pinned, but SQLCipher is not in the
  dependency list of specification 16.3 and needs a native build that
  PyInstaller must bundle. Every reader of a stored file (probe, render,
  viewer, archive, split, retention, backup, searchable page cache and the
  temporary `.part` files) must decrypt in memory. The archive folder stops
  being plain PDFs that staff can browse by hand, which the current security
  note lists as a deliberate feature. Page cache files must be removed or
  encrypted too. Large change with real regression risk.

**Option C: Field-level encryption of database columns.** Breaks FTS5 search
over OCR text and needs a key on every query; does not protect files. Not
chosen.

**Option D: Password-protected archive or zip.** The app would need to unlock
it on every start and it cannot run directly from it. Not chosen.

## Decision

Two steps, in this order.

**Step 1 — deployment control (no code, available now).** Real
institutional use requires BitLocker (or device encryption) on the Folio
computer and on every drive that holds a backup. The deployment checklist
must record this. This controls risk 2 for the whole disk, including
temporary and cache files, without changing file formats that staff and the
viewer rely on.

**Step 2 — the Phase 12 code gate (not built).** If an institution's policy
does not accept BitLocker alone, implement Option B:

- Data key: 32 random bytes, stored wrapped in the OS keyring (service
  `folio`, key `data_key`). Rollout prints a recovery key (Crockford Base32,
  grouped) once; the supervisor keeps it offline. Recovery on a new PC: start
  Folio with no key, enter the recovery key, Folio rewraps the data key in the
  new keyring.
- Database: SQLCipher with the data key, opened through the existing engine
  setup. Adding the SQLCipher dependency and its packaging to
  `requirements.lock`, `packaging/folio.spec` and the licence review is part
  of the gate.
- Files: originals, archive, derivatives, searchable page cache, temporary
  `.part` files and backups encrypted with AES-256-GCM under the data key
  (backups also acceptable with a passphrase-derived key for off-site
  storage). Plain files never reach the disk.
- Key unavailable: a plain message (`Folio cannot open its data because the
  security key is missing.`), no data loss, no partial writes. Open and check
  the key before any write.
- Tests for the gate: restore a backup onto a clean machine; start with the
  key removed (plain message, files untouched); confirm no plain document
  text remains in temporary files or exports; confirm audit and provenance
  history survive backup and restore.

## Status and release rule

- Step 1 is a deployment instruction; it is not enforced by code.
- Step 2 is **not implemented**. Encryption at rest and key recovery remain
  open parts of the Phase 12 gate.
- Backup and restore (the other Phase 12 item) are built and tested; see
  `docs/BACKUP.md`. They are not a substitute for encryption because a backup
  is a plain zip.
- Until the key recovery and encryption work of Step 2 passes, Folio stays
  for demos, pilots and test data. A pilot with real documents is only
  acceptable when the Folio computer and backup drives use BitLocker and the
  office accepts that control in writing.
