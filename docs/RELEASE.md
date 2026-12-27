# Folio Release Notes and Checklist

## Version and license

- Version: read from `app/__init__.py` (`__version__`), the single source.
  `pyproject.toml` reads the same value, `app/main.py --version` prints
  `Folio <version>`, and `packaging/build.ps1` passes it to the installer.
- License: All rights reserved. See `LICENSE`.
- Release metadata: `pyproject.toml` (name, description, license, version).

Before a release, change `__version__` in `app/__init__.py` only. Then update
`packaging/folio.iss`'s fallback `#define MyAppVersion` if the small test in
`tests/unit/test_release_metadata.py` asks for it. `build.ps1` overrides it
with the real value anyway.

## Release checklist

1. `ruff check app tests` is clean.
2. `python -m pytest` passes on the build machine.
3. `python -m app.main selftest` reports PASS for every required item on a
   Windows machine with Tesseract installed.
4. Build the frozen app and installer on Windows (see `packaging/README.md`).
5. Run the Windows acceptance checklist below on a clean Windows PC.
6. Run the live Gmail test below against your own test Google account.
7. Backup and restore are built and tested (`docs/BACKUP.md`). Encryption at
   rest and key recovery are not built (`docs/ENCRYPTION.md`). Until the
   Phase 12 security gate passes, ship for demos and pilots with test data
   only, unless the Folio PC and backup drives use BitLocker and the office
   accepts that control in writing.

## Windows acceptance checklist (item 2)

None of these steps have been run on a real Windows PC in this build. Treat
the first run as the acceptance test.

- [ ] `packaging\build.ps1` creates `.venv-build`, installs `requirements.lock`
      and Folio, runs pytest, runs the self-test, builds `dist\Folio\Folio.exe`
      and compiles `packaging\output\Folio-Setup.exe`.
- [ ] The installer runs as a normal user with no admin prompt and installs to
      `%LOCALAPPDATA%\Programs\Folio`.
- [ ] The Start menu shows Folio and starts the frozen app.
- [ ] First-run wizard appears, text size slider changes the text, the
      supervisor name and PIN are saved, folders are created.
- [ ] If Tesseract is not installed: the wizard and Scan screen show the
      download steps. With `packaging\vendor\tesseract-setup.exe` present, the
      installer offers to install Tesseract silently.
- [ ] Sign in; add a PDF in Scan or Add Papers; check that the text is read and
      the Review Studio shows both pages and both OCR texts.
- [ ] Review Studio: change the name, split a two-document pile, approve, find
      again with Find a Document, open the viewer, remove the files as a
      supervisor and check the recycle folder.
- [ ] Home: Sign Out returns to sign-in. Set the lock time to 1 minute in
      Settings, leave the app idle, and check the lock screen asks for the PIN.
- [ ] Close Folio during an import job, start it again: the job resumes without
      loss. Kill it during an automation run: the run history shows the run as
      stopped.
- [ ] Settings: add an operator user, change a PIN, save text size and high
      contrast, and set the lock time.
- [ ] Logs and data are in `%LOCALAPPDATA%\Folio\Folio`; the self-test report
      from the frozen windowed app is in `logs\selftest.txt`.
- [ ] Windows Credential Locker stores the Gmail token and the Gemini key (no
      plain file contains them).
- [ ] `install_windows.bat` (git-based setup, no installer) works on a fresh
      Windows PC.
- [ ] Backup: Settings → Backup → Back up now writes one zip. Run `python -m
      app.main restore --source <zip> --target <empty folder>` and check that
      sign-in, Find a Document and one viewer page work on the restored
      folder (start Folio with `FOLIO_DATA_DIR` set to it). Try a damaged copy
      of the zip and check that the restore is refused and the folder stays
      empty.

## Code signing (item 10)

An unsigned installer shows the Windows SmartScreen "unknown publisher"
warning. Signing needs a paid code-signing certificate; it is not part of this
free build and was not tested here.

Steps when a certificate is available:

1. Install the certificate (`.pfx`) on the build PC and the Windows SDK
   (`signtool.exe`).
2. Set these environment variables before running `packaging\build.ps1`:
   - `FOLIO_SIGN_PFX`: path to the `.pfx` file.
   - `FOLIO_SIGN_PFX_PASSWORD`: its password (leave unset if not needed).
   - `FOLIO_TIMESTAMP_URL`: optional timestamp server (default
     `http://timestamp.digicert.com`).
   - `FOLIO_SIGN_TOOL`: optional Inno Setup sign tool name, passed to ISCC as
     `/DMySignTool=...` so the installer's own signing hook is used too.
3. `build.ps1` signs `dist\Folio\Folio.exe` and `packaging\output\Folio-Setup.exe`
   with `signtool sign /fd sha256 /tr <url> /td sha256`.
4. Check the signature with `signtool verify /pa Folio-Setup.exe` and test on a
   clean Windows PC that SmartScreen no longer shows "unknown publisher".
5. Consider an EV certificate for an immediate SmartScreen reputation.

This signing path has **not** been run. The `FOLIO_SIGN_TOOL` directive is
only included in the installer when the variable is set.

## Google OAuth verification (item 10)

Folio requests:

- `gmail.readonly` for Gmail attachment intake (default connection).
- `gmail.modify` only when a supervisor turns on Email Assist (labels and
  drafts). The consent screen says plainly that this permission also
  technically allows sending mail and that Folio never sends mail.

Verification is done in the Google Cloud Console and by Google review. It
cannot be done from code. Checklist:

1. Create a Google Cloud project, enable the Gmail API, and create an
   "Desktop app" OAuth client. Download the client JSON and put it in
   `<data root>\settings\google_client.json` (or point
   `FOLIO_GOOGLE_CLIENT_CONFIG` at it). Never commit this file.
2. Fill in the OAuth consent screen: app name Folio, support email, developer
   contact, authorised domain, privacy policy URL and terms URL.
3. Add scopes `gmail.readonly` and (only if Email Assist is offered)
   `gmail.modify`.
4. Scope justification examples:
   - `gmail.readonly`: "Folio reads Gmail messages chosen by the office to
     save attachment files (PDF, JPG, PNG, TIFF) into the local Folio document
     pipeline. Folio never sends or deletes mail with this scope."
   - `gmail.modify`: "When a supervisor turns on Email Assist, Folio adds its
     own `Folio/High`, `Folio/Normal` and `Folio/Low` labels and creates draft
     replies for staff to edit and send themselves. Folio implements no send
     call; the client is wrapped in an allowlist."
5. While the app is in "Testing", add your test account as a test user.
6. For production, submit for verification (or use a Workspace internal app
   for the deploying institution). Keep the client JSON out of the repo.
7. Note: Google may require a security assessment for restricted scopes if the
   app is distributed publicly. For a single institution, an internal
   Workspace app avoids most of this.

## Live Gmail test (item 10)

Automated tests use a mocked Google client only. A live test needs your own
test Google account and has **not** been run on the build machine (no Google
account or client config is available there).

Manual script:

1. Connect Google in Connections with the test account. Confirm the consent
   screen shows read-only access and that a token appears only in the OS
   keyring.
2. Send yourself a test email with a small PDF attachment. In Connections,
   press Fetch Gmail Attachments. Check the attachment lands in the scan
   folder, enters the pipeline, and is not fetched twice on the next run.
3. Turn on Email Assist: the status asks you to Reconnect for the new
   permission. Press Reconnect and check `connectors.scopes` now includes
   `gmail.modify`.
4. Use Create Draft on a message. Check a draft exists in Gmail with thread
   linking, and that nothing was sent.
5. Check a newsletter or automatic message gets no draft and no label.
6. Press Disconnect. Check the token is removed from the keyring and Gmail
   access is revoked in the Google account permissions page (if not, revoke it
   there).
7. Check the logs contain no email body, no tokens and no document text.
