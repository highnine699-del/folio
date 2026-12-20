# Folio Security Notes

Phase 0 security as built. Later phases add connectors, encryption and backup.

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
- Search queries are not stored. Document opening and export will write
  `read` rows from Phase 4.
- The audit log is read only by supervisors (`read_audit_log`).

## Logs

- The rotating log file is `<data root>/logs/folio.log`.
- Logs hold technical detail only. Never write document text, email bodies,
  PINs, PIN hashes or tokens there.
- Unexpected worker exceptions are logged with a traceback in the log file,
  while the user sees only a plain message.

## Known limits (important)

- **A local PIN does not protect against someone with administrator access to
  the Windows computer.** That person can read or replace the database file,
  change files, or attach a debugger. PINs and the audit log deter casual
  access and record what staff did; they are not a defence against a local
  administrator.
- **Encryption at rest is not built yet.** It is designed now and implemented
  in Phase 12 (the security gate). Until that gate passes, Folio is for demos
  and pilots with test data only. Do not store real institutional or personal
  records in it.
- The archive is a plain folder of files so staff can browse it by hand. File
  system permissions on that folder are the operating system's job.
- Version 1 is for one Windows computer. A database or archive on a shared
  network folder is not supported.
- Backup and restore are Phase 12 work.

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
