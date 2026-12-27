# Folio — Master Specification v1.3 — Frozen Implementation Edition

Working title: Folio (placeholder, rename freely). A personal build combining the ArchiveOS idea (scan, clean, archive) and the Hokara Legacy idea (connectors and office automation) into one desktop product.

## Changes from v1.1

v1.2 fixes six implementation inconsistencies found in an independent review. No architecture decision was reopened.

- Gmail: no draft-only permission exists. gmail.compose permits sending as well, so no-send is enforced inside Folio's own code and tests.
- Search: pages_fts is now a regular FTS5 table that stores its text, because a contentless table cannot return snippets.
- Migrations: Phase 0 creates only the foundational tables. Later phases add their own tables through new migrations (16.5A).
- Jobs: one import job can produce several documents, so ingest_jobs links to a source file and a job_documents table links jobs to documents.
- Demo: the Gmail step is a manual fetch. Scheduled automations are demonstrated only after Phase 7.
- Authorization: every service call takes an ActorContext, and a permission matrix defines who may do what.

## Changes from v1.0

v1.1 is the technical consensus edition after an independent review. Nothing was removed; deferred items keep their priorities.

- Source files and documents are separate. One imported PDF can contain several documents, so the canonical hash lives on the source file.
- Every derivative file is tracked with a link to its parent.
- OCR runs on both the original and the enhanced copy of each page, and both results are kept.
- Jobs are stored in the database and resume after a crash.
- The document system and the automation engine are separate systems.
- Gmail is built first. Drive, Docs and Forms follow as separately tested capabilities.
- Embeddings wait until FTS5 search has been measured.
- Encryption at rest is implemented in P2, but it is a mandatory gate before real institutional data is stored.
- PDF/A depends on a packaging and licensing spike (section 4A). The v1 fallback is Tesseract searchable PDFs.
- Version 1 runs on one Windows computer. A database shared over a network folder is unsupported.

## 0. How to use this document

Plain-language summary. Read sections 1 to 3 to understand what is being built and why. Then give the whole document to your AI coding agent (your IDE) and have it build ONE phase at a time from section 12. A phase is finished only when its acceptance tests pass. Do not let the agent jump ahead.

### Rules for the AI coding agent

1. Section 4 decisions are fixed. Do not swap libraries or frameworks without being told.
2. Build phase by phase (section 12). Do not start phase N+1 until phase N tests pass.
3. Never modify an original scanned file, and never delete one except through the supervisor-controlled retention and deletion procedure in section 11. Everything the app produces is a new file.
4. Every AI action must be reviewable by a human before it becomes the official record.
5. Every error shown to a user must be plain English with a next step, never a stack trace.
6. Keep UI code and logic code separate. The UI calls services; services never import UI code.
7. Write tests as you go. Commit small and often.
8. If something is ambiguous, pick the simplest option that fits this spec, write the assumption in docs/ASSUMPTIONS.md, and continue.

## 1. The product in plain language

Offices still run on paper and on scattered email attachments. Staff, many of them older and not comfortable with computers, scan badly, name files inconsistently, lose documents in random folders, and retype the same letters every week.

Folio is one desktop app that does four jobs through a single pipeline:

1. Bring documents in: from a scanner folder, from imported files, from Gmail attachments, from form responses.
2. Make them good: clean up faded or skewed pages, read the text (OCR), split a pile of pages into separate documents, give each a sensible name, and suggest where it belongs. A person confirms before anything becomes the archived record.
3. Keep them findable: a clear folder structure, full-text search, and an assistant that answers questions and shows the exact page its answer came from, or says plainly that it does not know.
4. Do the repetitive work: generate letters and memos from templates, convert files, and run scheduled automations such as downloading new email attachments into a folder.

One-sentence pitch: Drop in paper or email attachments and get clean, named, filed, searchable documents, then automate the paperwork around them, in an app an older secretary can actually use.

Honesty rule for any pitch: do not claim partnerships, pilots or endorsements that do not exist. Government agencies can be named as examples of the problem, never as customers.

## 2. Users and design principles

Primary user: a secretary, records clerk or administrative assistant, often 45 or older, using a shared office Windows computer. Low computer confidence. High fear of breaking something.

Secondary users: a supervisor who approves documents and sets up automations, and an IT admin who installs the app and connects accounts.

Design principles (these are requirements, not suggestions):

- Home screen has at most four big buttons with plain words: Scan or Add Papers, Find a Document, Letters and Forms, Ask for Help.
- Minimum text size 16 pt, adjustable up to 24 pt. High-contrast theme included. Full keyboard navigation.
- One task per screen. Wizards with a visible step count (Step 2 of 4).
- Plain words. Say Save, not Commit; Folder, not Directory; Reading the text, not OCR.
- Every destructive action asks for confirmation and can be undone, or is not offered.
- Nothing happens silently. The user always sees what the app did and can review it.
- Never block the screen without a progress message. Long jobs run in the background and the app stays usable.
- The first run takes under five minutes and needs no technical knowledge.

## 3. Scope and priorities

P0 means required for a working, demoable v1. P1 means important and built next. P2 means architected for, built later.

| Area | Feature | Priority |
| --- | --- | --- |
| Intake | Import files (PDF, JPG, PNG, TIFF) and watched scan folder | P0 |
| Intake | Direct scanner control (WIA on Windows) | P1 |
| Intake | Exact-duplicate detection (SHA-256) | P0 |
| Cleanup | Deskew, denoise, contrast, background clean-up (OpenCV) | P0 |
| Cleanup | Signature protection: originals untouched, enhanced copy kept separate | P0 |
| Cleanup | AI upscaling of very poor scans | P2 |
| Reading | OCR with confidence scores (Tesseract) | P0 |
| Output | Searchable PDF (PDF/A only if the packaging spike in section 4A succeeds) | P0 |
| Splitting | Detect where one document ends and the next begins | P1 |
| Naming | Suggested name and folder with human confirmation | P0 |
| Review | Review screen showing original vs cleaned, with approve, edit, reject | P0 |
| Search | Full-text search across the archive | P0 |
| Assistant | Questions answered with page citations or an honest insufficient evidence reply | P1 |
| Connectors | Google: Gmail attachments, Drive, Docs, Forms | P1 |
| Automation | Scheduled and triggered automations, templates for them | P1 |
| Letters | Fill Word templates (letters, memos) from a form or typed fields | P0 |
| Email | Inbox priority labels and draft-only replies for approval | P1 |
| Conversion | Image to PDF, Word to PDF, merge and split PDFs | P1 |
| Reorganise | Re-process an existing messy folder tree | P1 |
| Security | Two roles (Operator, Supervisor), audit log, provenance | P0 |
| Security | Encryption at rest, backup and restore | P2 |
| Access | Microsoft 365 connector, mobile companion, wallet and token billing | P2 |

## 4. Technology decisions (fixed)

| Concern | Decision | Why |
| --- | --- | --- |
| Platform | Windows 10 and 11 desktop app first | Target offices run Windows |
| Language | Python 3.11 or newer | One language for UI, pipeline and AI |
| UI | PySide6 (Qt) | Native desktop, scalable fonts, accessible, packages to an installer |
| Database | SQLite with SQLAlchemy 2.0 and Alembic migrations | Zero setup, enough for thousands of documents |
| Full-text search | SQLite FTS5 | Built in, fast, offline |
| Image processing | OpenCV and NumPy | Deskew, denoise, CLAHE, thresholding |
| OCR | Tesseract via pytesseract, English first | Free, offline |
| PDF building | Tesseract searchable-PDF output with PyMuPDF and img2pdf (v1 default). ocrmypdf for PDF/A is an optional upgrade, adopted only after the section 4A spike | Reliable and offline, with no hard dependency on Ghostscript |
| Word templates | docxtpl (python-docx plus Jinja placeholders) | Secretaries design templates in Word |
| Scheduling | APScheduler running inside the app, with persistent execution records | Simple, no server |
| Google | google-api-python-client and google-auth-oauthlib, installed-app OAuth flow | Official libraries |
| Secrets | keyring library (Windows Credential Manager) for OAuth tokens | Tokens never sit in plain files |
| AI, text tasks | Provider interface with two implementations: Gemini API (cloud) and Ollama (local, optional) | Works online or offline |
| Embeddings | Deferred until FTS5 search has been measured (Phase 9); then a small multilingual sentence-transformers model, vectors stored as binary data in SQLite | CPU friendly |
| Packaging | PyInstaller then Inno Setup installer | Staff just run Setup |
| Tests | pytest, plus a folder of sample bad scans | Quality is measured, not assumed |

Notes the agent must respect:

- Everything must run on a modest laptop CPU. No feature may require a GPU.
- Cloud AI is optional. The app must be fully usable offline for scanning, cleanup, OCR, filing and search. Only Gmail, Google Docs and cloud AI need internet.
- Cloud AI free-tier limits change often. Check current limits before relying on them, and always fail gracefully when a quota is hit.
- Scanners: most office scanners and copiers can scan to a folder. The P0 design relies on a watched folder, which works with almost any device. Direct control via WIA is P1.

### 4A. Packaging and licensing spike (before committing to PDF/A)

ocrmypdf on Windows needs Tesseract installed separately, and Ghostscript is recommended and required for some PDF/A conversions. There is no single command that installs all of them. Ghostscript is offered under the AGPL and under a commercial licence from its publisher, so distributing the AGPL version inside a closed-source commercial installer needs legal review and must not be assumed.

The spike has four steps:

1. Build a test installer with PyInstaller and Inno Setup that includes Tesseract.
2. Run ocrmypdf on a clean Windows machine with that installer.
3. Test ocrmypdf's built-in PDF/A validation and, if available, veraPDF as a cross-check.
4. Check the Ghostscript licensing options.

Decision rule: if bundling is reliable and the licensing is acceptable, use ocrmypdf for PDF/A. If not, ship v1 with Tesseract-generated searchable PDFs built with PyMuPDF and defer PDF/A. Folio must never depend on a PDF/A feature that stops the rest of the app from shipping.

## 5. Architecture

Layers, from top to bottom. Higher layers may call lower ones, never the reverse.

1. UI (PySide6 screens and widgets)
2. Services (application logic: IngestService, ReviewService, SearchService, AutomationService, AssistantService)
3. Engines (pipeline stages, connectors, template filler, AI providers)
4. Storage (SQLite, file store, keyring)

Background work (cleanup, OCR, automations) runs in a worker thread pool so the UI never freezes. Services report progress through signals the UI listens to.

Two systems. Folio has two separate functional systems that talk through services: the document system (intake, review, archive, search) and the automation system (connectors, triggers, conditions, actions, scheduling, run history). A Gmail attachment can enter the document system, but an automation such as generating a Word letter must work without creating an archived document first. The UI never runs database queries, OCR or connector calls itself.

```
folio/
  app/
    main.py
    config.py
    ui/            # screens/, widgets/, themes/, strings.py (all user-facing text)
    services/      # ingest, review, archive, search, automation, assistant
    pipeline/      # receive, hashing, enhance, ocr, split, classify, naming, compile
    connectors/    # base.py, filesystem/, google/ (gmail first, then drive, docs, forms)
    automation/    # triggers, conditions, actions, runner, scheduler
    letters/       # filler, template_store
    ai/            # provider, gemini, ollama, embeddings (deferred)
    db/            # models, migrations/, session
    security/      # audit, provenance, roles, secrets
    workers/       # background job runner and recovery
  tests/
    unit/
    integration/
    fixtures/
  sample_scans/    # deliberately bad test scans
  docs/            # ASSUMPTIONS.md, DECISIONS.md, ARCHITECTURE.md, SECURITY.md
  data/
  pyproject.toml
```

All user-facing text lives in one strings file so wording can be made simpler later and translated.

## 6. Data model

SQLite tables and their key columns. Every table has an integer primary key id and a created_at timestamp.

- users: name, role (operator or supervisor), pin_hash (salted, slow hash), failed_attempts, locked_until
- source_files: sha256 (UNIQUE, the canonical hash of the imported file), original_path, page_count, imported_at, last_verified_at
- documents: title, status, doc_type, department, doc_date, folder_path, confirmed_by, confirmed_at
- document_source_ranges: document_id, source_file_id, start_page, end_page. One source file can feed several documents.
- document_files: document_id, file_role (original page image, enhanced page image, searchable PDF, PDF/A, other), file_path, sha256, parent_source_file_id or parent_document_file_id (links each derivative to its source; at least one is set)
- pages: document_id, page_no (UNIQUE within the document), source_file_id, source_page_no, selected_ocr (original or enhanced)
- page_ocr_results: page_id, variant (original or enhanced), text, confidence
- pages_fts: FTS5 virtual table over the selected page text
- page_embeddings: page_id, vector. Optional and deferred.
- ingest_jobs: source (folder, import, gmail, form), source_ref, source_file_id (set once the file is hashed), status, current_stage. A job_documents table links a job to every document it produced.
- job_events: job_id, stage, outcome, retryable, error_message, at
- provenance_log: document_id, stage, detail_json, at. Answers: what happened to this document.
- audit_log: user_id, event_class (read, change or admin), action, target, at. Answers: who did what.
- connectors: kind (google), account_email, status, token_ref (a keyring key, never the token itself)
- automations: name, trigger_json, conditions_json, actions_json, schedule, enabled, last_run_at
- automation_events: connector, external_event_id (UNIQUE together), first_seen_at, processed_at
- automation_runs: automation_id, started_at, finished_at, status, log
- templates: name, kind (letter, memo, report), file_path, fields_json
- app_settings: key, value
- usage_ledger: feature, units. Records usage only. Billing and wallets are P2.

Provenance and audit are different things and both are required. When a supervisor approves a document, write one audit_log row and one provenance_log row.

Database rules: foreign keys are enforced; source_files.sha256 is unique; page numbers are unique within a document; every stored path is relative to the configured archive root so the archive folder can be moved. Approving a document writes the archive record, the audit row and the provenance row in one transaction.

## 7. The document pipeline

States: RECEIVED, HASHED, ENHANCED, READ, SUGGESTED, AWAITING_REVIEW, APPROVED, ARCHIVED. Side outcomes: DUPLICATE, REJECTED, FAILED. Splitting is a capability applied when a file needs it, not a state every document passes through.

1. Receive. Copy the file into the originals store and verify the copy's hash against the source. Set the stored original read-only where the filesystem allows. Image-processing code only reads originals; every output is written to a separate location.
2. Hash. SHA-256 of the source file, stored once in source_files. If it already exists, mark DUPLICATE and show the user the existing document.
3. Enhance. For each page: deskew, remove noise, correct uneven lighting, boost contrast of faded ink. Save as a separate derivative file with a parent link to the original. Originals are never overwritten, so signatures are never altered in the record.
4. Read. Run OCR on the enhanced page first; run it on the original page only when the enhanced confidence is missing or below the confidence threshold. Store each result that was read with its confidence score, select the better one by measured confidence, and show the choice to the reviewer, who can switch. A variant that was never read has no text and cannot be chosen for archiving. Pages under a confidence threshold are flagged. Finishing OCR never means the text is accurate.
5. Split (when needed, P1). A pile of pages may contain several documents. Signals: blank separator pages, separator sheets with a QR code, large changes in layout or letterhead, and an AI judgement over page text. Output: proposed page ranges within the source file, always shown to the reviewer.
6. Suggest. Propose a title, document type, department, date and folder. Start with rules (dates and keywords found in the text), then use AI for the rest. AI must return strict JSON with a confidence value, and every AI output is only a suggestion.
7. Review. The reviewer sees original and cleaned pages side by side and the suggestions. They can approve, edit or reject.
8. Archive. Re-verify the original hash, build the searchable PDF (PDF/A only if the section 4A spike succeeded), store it using the naming convention below, index it for search, and write audit and provenance rows in one transaction.

Folder structure: Department / Year / Document Type / file.pdf. File name: Department_DocType_YYYYMMDD_ShortDescription.pdf, so a person can browse the archive by hand even if the app is not running.

Reorganise (P1). Point the same pipeline at an existing messy folder. It never moves the originals. It builds a proposed new structure in a preview that the supervisor approves, then copies files into the archive.

### 7A. Jobs and crash recovery

Every import creates an ingest_jobs row. Each pipeline stage writes a job_events row when it finishes, recording the stage, the outcome, whether it can be retried and any error message. On startup the app finds unfinished jobs and resumes each from its last verified completed stage. A stage counts as verified when its output files exist and match their recorded hashes. A failed job names the stage that failed and tells the user in plain words what to do next. A job can be cancelled, and cancelling never deletes anything.

## 8. Connectors and automations

Connector interface. Every connector implements the same small contract (connect, disconnect, status, list_triggers, list_actions) so more can be added later without touching the rest of the app. Build Google first. Microsoft 365 comes later.

Google setup facts the agent must respect:

- Use the installed-app OAuth flow. Tokens go in keyring.
- During development the OAuth consent screen stays in Testing mode with named test users. No Google verification is needed for that.
- Gmail read and modify permissions are classed as restricted. A public release to many users needs Google verification and a security assessment. A pilot inside one organization is simpler, because that organization's Workspace admin can approve the app for its own users. Check current Google rules before planning a release.
- Forms responses and new mail are polled on a schedule, because push notifications need a public server the desktop app does not have.
- Request the narrowest permission that works for each feature.

Triggers (v1): on a schedule (every N minutes or hours), new file in a folder, new email with attachment, new Google Form response.

Actions (v1): save email attachments to a folder, send a file into the document pipeline, fill a template and produce a Word and PDF letter, convert a file to PDF, create a Gmail draft, add a Gmail label, notify the user on screen.

Automation templates. Ship ready-made automations so users do not build from scratch, for example: Save new email attachments every 3 hours; Make a letter from each new form response; Weekly summary of newly archived documents.

Letters. A secretary designs the letter once in Word and inserts placeholders such as the recipient name and date. The app reads the placeholders, shows a simple form to fill them in (or fills them from a Google Form response), and produces the Word file and a PDF.

Email handling. Sort messages into priority labels using rules first (sender lists, keywords such as urgent, deadline, approval) then AI. Replies are drafts only. The app never sends a reply by itself, and never replies to newsletters or automatic messages.

Capability order. Build and test Gmail first (list, attachments, labels, drafts). Add Drive, Docs and Forms one at a time, each with its own tests.

Independent engine. Workflows are saved as JSON (trigger, conditions, actions). Connectors return structured results and errors and never touch the UI.

Execution lifecycle. Detect the trigger, validate permissions and inputs, check for duplicates, run the actions and record each result, handle errors, then record completion with a readable summary.

No double runs. Each external event gets a unique key built from the connector and its external id, stored in automation_events, and a key already processed is skipped. Each run takes an execution lock so two runs of one automation never overlap. Every action defines its retry policy, and an action that may already have succeeded outside the app, such as creating a Gmail draft, is never retried blindly.

## 9. The assistant

Purpose: answer questions about the archive and help with app tasks.

- Retrieval first: full-text search plus embeddings pick the most relevant pages. Only those pages go to the AI.
- Every answer lists its sources as document title and page number. Clicking a source opens that page in the viewer.
- If the retrieved pages do not support an answer, the assistant must say it did not find enough evidence in the archive, and must not guess.
- The assistant can only read the archive and suggest. It cannot delete, move or send anything.
- Works offline through the local provider if Ollama is installed. Otherwise it explains that it needs an internet connection.

## 10. Screens

1. First-run setup: language, text size, create supervisor PIN, choose archive folder, optional Google connection.
2. Home: four big buttons plus a small recent-activity list.
3. Scan or Add Papers: drag files in, or choose the scan folder. Shows progress for each batch.
4. Review Studio: original and cleaned pages side by side, zoom, suggested name and folder, Approve, Edit, Reject. Low-confidence words highlighted.
5. Find a Document: big search box, results with a preview, filters by department, year and type.
6. Document viewer: pages, details, history (provenance), open folder.
7. Letters and Forms: choose a template, fill the simple form, produce the letter.
8. Automations: list with on and off switches, a Make a New One wizard, a Templates tab, a run history.
9. Ask for Help: the assistant chat with clickable sources.
10. Settings: text size, contrast, connections, users, archive location.

## 11. Security and trust rules

- Originals are immutable. The app has no code path that edits an original; removal happens only through the retention and deletion procedure below.
- SHA-256 of each source file is stored once, in source_files, and provenance records must reference that same value.
- Two roles. Operators scan and propose. Supervisors approve archiving, manage automations and connections.
- Audit log and provenance log are append-only from the app's point of view.
- Secrets only in keyring. Email contents are never written to logs.
- Privacy: the app stores personal data, so design with the Nigeria Data Protection Act 2023 in mind: access logging, a clear record of why data is processed, and the ability to delete on a lawful request. Get proper legal advice before real deployment.
- No automatic deletion anywhere. Deleting a document is a supervisor action that moves it to a recycle area first.
- Encryption at rest is designed for now and implemented in P2, but it is a mandatory gate before any real institutional data is stored. Backup and restore are also P2. The Operator and Supervisor permission matrix in 16.6 is P0; only additional roles or per-department access are P2.
- PINs use a salted, slow password hash, lock out after repeated wrong tries and sign out after inactivity. Only supervisors manage users.
- A local PIN does not stop someone with administrator access to the Windows computer. Document this limit in docs/SECURITY.md.
- Original hashes are re-verified at review and at export.
- Retention and deletion: a supervisor-controlled procedure, settled with legal advice before deployment, removes document files on a lawful request and leaves an audit entry that no longer identifies the content. Audit history is never silently edited.
- Until the encryption gate is met, Folio is for demos and pilots with test data only.
- Version 1 supports one Windows computer. A database or archive on a shared network folder is explicitly unsupported.

## 12. Build phases and acceptance tests

Build in order. Each phase ends with a working app that can be run and shown. A phase is finished only when its automated tests pass and it has also been demonstrated working end to end by hand.

- Phase 0: Scaffold. Repo, config, foundational database schema and migrations, empty UI shell with the four-button home screen, strings file, theme and font-size setting. Tests: app launches; the initial migration creates every foundational table defined in section 16.5, including the FTS5 table, and later-phase tables are created only by their designated migrations in section 16.5A; font size changes apply; the layering rule holds (services do not import UI).
- Phase 1: Intake. Import files and watch a scan folder. Copy to originals, hash, detect exact duplicates, write provenance. Tests: same file twice gives DUPLICATE; original bytes unchanged after processing; the copy's hash is verified against the source before processing continues, and re-verified at review and export; supports PDF, JPG, PNG and TIFF.
- Phase 2: Clean and read. Enhancement, OCR on both the original and the enhanced copy of each page, confidence scores, searchable PDF build. Tests: on the sample_scans set, both OCR results are stored for every page; the better one is chosen by measured confidence and shown to the reviewer, who can switch; average accuracy across the set must not drop between releases; every output PDF opens and is searchable; if PDF/A is produced, a validation result is recorded, otherwise the file is marked not validated.
- Phase 3: Suggest, review, archive. Naming and folder suggestion (rules first, then AI), the Review Studio, archive step with audit and provenance. Tests: nothing reaches the archive without approval; file name follows the convention; reject leaves no archive entry.
- Phase 4: Search. FTS index, search screen, document viewer. Tests: a word known to be on page 3 finds that page; search returns in under one second on 1,000 documents.
- Phase 5: Letters. Template store, placeholder detection, fill form, Word and PDF output. Tests: every placeholder is filled or the user is told which is missing; output opens in Word.
- Phase 6: Google connector. OAuth and Gmail first (attachment download, labels, drafts). Drive, Docs and Forms follow one at a time as separately tested capabilities. Tests: connect and disconnect cleanly; token stored only in keyring; attachments from a test inbox land in the chosen folder and flow into the pipeline.
- Phase 7: Automations. Triggers, actions, scheduler, templates, run history, on and off switches, idempotency keys and duplicate-event protection. Tests: a schedule fires on time; a failed run is logged with a plain message and does not stop later runs; disabling stops it; the same email seen in two polling cycles is processed once; a draft is never created twice for the same message.
- Phase 8: Email priority and drafts. Priority labels and draft-only replies. Tests: no message is ever sent automatically; automatic messages and newsletters get no draft.
- Phase 9: Assistant. Retrieval, cited answers, insufficient evidence behaviour. Embeddings are added here only if FTS5 retrieval measures as insufficient. Tests: a question with a known answer cites the right page; a question with no answer in the archive gets the insufficient evidence reply.
- Phase 10: Splitting and reorganise. Multi-document splitting (documents reference page ranges of one source file) and the messy-folder reorganiser. Tests: a sample pile of mixed pages is proposed as the correct groups; reorganise never modifies the source folder.
- Phase 11: Package and harden. Installer, first-run wizard polish, crash recovery, backup evaluation, the encryption decision, a usability pass with a real older user. Tests: install on a clean Windows machine; kill the app mid-job and restart without data loss; a non-technical person completes scan to archive without help.
- Phase 12: Security gate. Encryption at rest, key storage and recovery, and tested backup and restore. Tests: restore onto a clean machine; behaviour with the key unavailable; temporary files and exports handled safely. Until it passes, Folio is for test data only. Details are in 16.7.

## 13. Quality bar

- Keep a folder of deliberately bad scans: faded, skewed, shadowed, stamped, handwritten notes, signatures. Re-run it after every pipeline change.
- Track OCR character accuracy on that set and never let it drop silently.
- No crash on a corrupt or password-protected file: show a plain message and move on.
- Never ship a feature that works only sometimes without showing the user how confident the result is. First impressions with older users decide whether they ever trust the tool again.
- Test with at least one real office worker before calling any phase done.

## 14. Pitch framing for this personal version

- Position as one product with one spine: documents flow in, get cleaned and filed with human approval, and then get searched and acted on.
- What sets it apart from general automation tools: built for non-technical, older staff; handles scanned paper, not just born-digital files; and keeps a provable record that originals were never altered.
- Be explicit about what is built and what is roadmap. A smaller working demo is more convincing than a long feature list.
- Core demo: the script in 16.10 (scan, clean, review, approve, search, generate a letter, fetch a Gmail attachment). Extended demos, shown only after their phases pass: the assistant answering with a clickable citation (Phase 9), a Google Form response producing a letter (the Forms capability), and scheduled attachment fetching with run history (Phase 7).
- Do not imply any agency, school or company has agreed to use it unless that is true.

## 15. Open decisions

- Final product name.
- Whether Ollama ships in the installer or stays an optional advanced install.
- Which scanner models can be tested, and when direct scanner control moves from P1 to P0.
- The outcome of the packaging and licensing spike (section 4A).
- Whether Google Docs and Forms access can be approved in the intended deployment environment.
- The exact retention and encryption model for institutional documents.
- Whether a later version needs several computers sharing one archive, which needs a different storage design.
- Whether to add Pidgin or other languages after English works well.
- Whether a deploying institution accepts a Gmail permission that technically allows sending, given that Folio enforces no-send in its own code. If it does not, draft creation is removed for that deployment.

## 16. IDE build playbook (everything the coding agent must do)

This part turns sections 1 to 15 into working instructions. If anything here seems to conflict with an earlier section, the earlier section wins and the conflict goes in docs/ASSUMPTIONS.md.

### 16.1 Session protocol

1. At the start of every session, read this whole spec plus docs/DECISIONS.md and docs/ASSUMPTIONS.md, then state which phase is current.
2. Work on the current phase only. List its tasks, build them, run the tests, fix failures, then stop and report: what was built, test results, assumptions made, and the manual demo steps for the human to try.
3. A phase is done only when its automated tests pass and the manual demo works. Then tag the commit phase-N-done.
4. Git: initialise the repo in Phase 0. One branch per phase (phase-2-clean-and-read), small commits, merge to main only when the phase is done.
5. Use only the dependencies in 16.3. Any new one is added to docs/DECISIONS.md with a reason.
6. Do not refactor finished phases unless a test or a bug requires it. Record any such change in docs/DECISIONS.md.
7. Every user-facing string lives in app/ui/strings.py.
8. Errors shown to users are plain English with a next step. Technical detail goes to the log file only. Never write document text, email bodies or tokens to logs.
9. Ask the human only when a decision is not covered by this spec and affects data safety. Otherwise pick the simplest option and record the assumption.
10. Use pathlib, UTF-8 and relative paths under the archive root. Nothing may need administrator rights to run.

Frozen architecture. Sections 1 to 15 and the schema in 16.5 are frozen. Do not redesign them. If a real test shows a conflict or a defect, stop, report it and wait for the human to decide. Do not change the architecture yourself.

### 16.2 Machine setup (the human does this once)

1. Install Python 3.11 or newer and Git.
2. Install Tesseract for Windows (the UB Mannheim build is the usual one), add it to PATH, and check that tesseract --version works.
3. Create a virtual environment, then run pip install -e .[dev] in the repo.
4. Install Microsoft Word or LibreOffice if you want PDF output from letters (Phase 5).
5. Later: a Google Cloud project (Phase 6) and Ollama (optional, Phase 9).

### 16.3 Dependencies

Pin each to the current stable version at install time and commit the lock file.

- Runtime: PySide6, SQLAlchemy (2.x), alembic, opencv-python-headless, numpy, pillow, pytesseract, pymupdf, img2pdf, docxtpl, python-docx, apscheduler, watchdog, keyring, argon2-cffi, platformdirs, pydantic, rapidfuzz, google-api-python-client, google-auth-oauthlib, google-auth-httplib2.
- Dev: pytest, pytest-qt, ruff, pyinstaller (Phase 11).
- Optional or later: docx2pdf (only if Word is installed), ocrmypdf (only if the section 4A spike passes), sentence-transformers (only if FTS5 proves insufficient), google-genai (Gemini provider), httpx (Ollama provider).
- Use opencv-python-headless, never opencv-python. The full package bundles its own Qt plugins and clashes with PySide6.

### 16.4 Configuration defaults

- Data root: the platformdirs user data folder, in a Folio directory. Subfolders: originals, derivatives, archive, incoming (the watched scan folder), templates, logs, db.
- Database: SQLite file in db. On every connection set PRAGMA foreign_keys=ON and journal_mode=WAL.
- Defaults stored in app_settings: font_scale 1.25 (base text 16 pt or more), high_contrast off, ocr_language eng, ocr_confidence_threshold 70 (scale 0 to 100), ai_provider none (other values: gemini, ollama), lock_after_minutes 15, pin_max_attempts 5, pin_lockout_minutes 10.
- The archive root and the watched folder are chosen in first-run setup and can be changed in Settings.

### 16.5 Core schema (SQLite)

The first Alembic migration (Phase 0) creates the foundational tables below. Tables for later features are created by new migrations in the phase that introduces them, using the definitions in 16.5A.

```sql
CREATE TABLE users (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('operator','supervisor')),
  pin_hash TEXT NOT NULL, failed_attempts INTEGER NOT NULL DEFAULT 0, locked_until TEXT, created_at TEXT NOT NULL);
CREATE TABLE source_files (
  id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, original_path TEXT NOT NULL,
  page_count INTEGER NOT NULL, imported_at TEXT NOT NULL, last_verified_at TEXT);
CREATE TABLE documents (
  id INTEGER PRIMARY KEY, title TEXT, doc_type TEXT, department TEXT, doc_date TEXT, folder_path TEXT,
  status TEXT NOT NULL CHECK (status IN ('RECEIVED','HASHED','ENHANCED','READ','SUGGESTED','AWAITING_REVIEW',
    'APPROVED','ARCHIVED','DUPLICATE','REJECTED','FAILED')),
  confirmed_by INTEGER REFERENCES users(id), confirmed_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE document_source_ranges (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
  source_file_id INTEGER NOT NULL REFERENCES source_files(id),
  start_page INTEGER NOT NULL, end_page INTEGER NOT NULL, CHECK (end_page >= start_page));
CREATE TABLE pages (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id), page_no INTEGER NOT NULL,
  source_file_id INTEGER NOT NULL REFERENCES source_files(id), source_page_no INTEGER NOT NULL,
  selected_ocr TEXT CHECK (selected_ocr IN ('original','enhanced')), UNIQUE (document_id, page_no));
CREATE TABLE page_ocr_results (
  id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES pages(id),
  variant TEXT NOT NULL CHECK (variant IN ('original','enhanced')), text TEXT NOT NULL,
  confidence REAL, UNIQUE (page_id, variant));
CREATE TABLE document_files (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
  page_id INTEGER REFERENCES pages(id),
  file_role TEXT NOT NULL CHECK (file_role IN ('page_render','page_enhanced','searchable_pdf','pdfa','other')),
  file_path TEXT NOT NULL, sha256 TEXT NOT NULL,
  parent_source_file_id INTEGER REFERENCES source_files(id), parent_document_file_id INTEGER REFERENCES document_files(id), created_at TEXT NOT NULL, CHECK (parent_source_file_id IS NOT NULL OR parent_document_file_id IS NOT NULL));
CREATE TABLE ingest_jobs (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_ref TEXT, status TEXT NOT NULL,
  current_stage TEXT, source_file_id INTEGER REFERENCES source_files(id), created_at TEXT NOT NULL);
CREATE TABLE job_documents (
  job_id INTEGER NOT NULL REFERENCES ingest_jobs(id), document_id INTEGER NOT NULL REFERENCES documents(id),
  PRIMARY KEY (job_id, document_id));
CREATE TABLE job_events (
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES ingest_jobs(id), stage TEXT NOT NULL,
  outcome TEXT NOT NULL, retryable INTEGER NOT NULL DEFAULT 0, error_message TEXT, at TEXT NOT NULL);
CREATE TABLE provenance_log (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
  stage TEXT NOT NULL, detail_json TEXT, at TEXT NOT NULL);
CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), event_class TEXT NOT NULL CHECK (event_class IN ('read','change','admin')), action TEXT NOT NULL, target TEXT, at TEXT NOT NULL);
CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE VIRTUAL TABLE pages_fts USING fts5(text, tokenize='porter unicode61');
```

Clarifications that make the pipeline workable:

- On import, create one provisional document (status RECEIVED) that covers the whole source file, plus its page rows. Splitting divides it by editing the ranges and re-pointing pages inside one transaction.
- document_files.page_id is set for per-page images and left empty for whole-document files such as the final PDF.
- pages_fts is a regular FTS5 table that stores its text, so snippets and highlighting work. It is filled only from the selected OCR text of archived documents, inserted with the page id as an explicit rowid.
- Audit and provenance tables are insert-only in application code.
- A page render's parent is the source file. An enhanced page image's parent is its page render. A whole-document file built from many page images, such as the searchable PDF, records the source file as its parent, and its exact page inputs are written to provenance_log.detail_json.

### 16.5A Tables created by later phases

Each table below is created by a new Alembic migration in the phase shown, never earlier.

```sql
-- Phase 5
CREATE TABLE templates (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, file_path TEXT NOT NULL,
  fields_json TEXT NOT NULL, created_at TEXT NOT NULL);
-- Phase 6
CREATE TABLE connectors (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, account_email TEXT, status TEXT NOT NULL,
  token_ref TEXT, created_at TEXT NOT NULL);
CREATE TABLE automation_events (
  id INTEGER PRIMARY KEY, connector TEXT NOT NULL, external_event_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL, processed_at TEXT, UNIQUE (connector, external_event_id));
-- Phase 7
CREATE TABLE automations (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, trigger_json TEXT NOT NULL, conditions_json TEXT,
  actions_json TEXT NOT NULL, schedule TEXT, enabled INTEGER NOT NULL DEFAULT 0,
  last_run_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE automation_runs (
  id INTEGER PRIMARY KEY, automation_id INTEGER NOT NULL REFERENCES automations(id),
  started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, log TEXT);
CREATE TABLE usage_ledger (
  id INTEGER PRIMARY KEY, feature TEXT NOT NULL, units INTEGER NOT NULL, at TEXT NOT NULL);
-- Phase 9, only if measured FTS5 retrieval is not good enough
CREATE TABLE page_embeddings (
  page_id INTEGER PRIMARY KEY REFERENCES pages(id), vector BLOB NOT NULL);
```

### 16.6 Service contracts

Services take and return plain data objects. They never import UI code and never show messages.

```python
@dataclass(frozen=True)
class ActorContext:
    user_id: int | None   # None only for the system actor
    name: str
    role: str             # 'operator', 'supervisor' or 'system'

class IngestService:
    def import_file(self, actor: ActorContext, source_path: str) -> JobInfo: ...
    def import_folder(self, actor: ActorContext, folder_path: str) -> list[JobInfo]: ...
    def get_job(self, actor: ActorContext, job_id: int) -> JobInfo: ...
    def cancel_job(self, actor: ActorContext, job_id: int) -> None: ...
    def resume_unfinished_jobs(self, actor: ActorContext) -> list[JobInfo]: ...

class ReviewService:
    def get_review_item(self, actor: ActorContext, document_id: int) -> ReviewItem: ...
    def update_suggestions(self, actor: ActorContext, document_id: int, metadata: dict) -> None: ...
    def select_ocr_variant(self, actor: ActorContext, page_id: int, variant: str) -> None: ...
    def approve(self, actor: ActorContext, document_id: int) -> ArchiveResult: ...
    def reject(self, actor: ActorContext, document_id: int, reason: str) -> None: ...

class SearchService:
    def search(self, actor: ActorContext, query: str, filters: SearchFilters, limit: int = 20) -> list[SearchHit]: ...
    def rebuild_index(self, actor: ActorContext) -> None: ...

class LetterService:
    def register_template(self, actor: ActorContext, docx_path: str, name: str) -> Template: ...
    def get_fields(self, actor: ActorContext, template_id: int) -> list[FieldSpec]: ...
    def generate(self, actor: ActorContext, template_id: int, values: dict, make_pdf: bool) -> GeneratedLetter: ...

class AutomationService:
    def create(self, actor: ActorContext, definition: AutomationDefinition) -> int: ...
    def set_enabled(self, actor: ActorContext, automation_id: int, enabled: bool) -> None: ...
    def run_now(self, actor: ActorContext, automation_id: int) -> RunInfo: ...
    def list_runs(self, actor: ActorContext, automation_id: int) -> list[RunInfo]: ...

class AssistantService:
    def ask(self, actor: ActorContext, question: str) -> AssistantAnswer: ...

class BaseConnector:
    def connect(self, actor: ActorContext) -> ConnectorStatus: ...
    def disconnect(self, actor: ActorContext) -> None: ...
    def status(self) -> ConnectorStatus: ...
    def list_triggers(self) -> list[TriggerSpec]: ...
    def list_actions(self) -> list[ActionSpec]: ...
    def execute_action(self, actor: ActorContext, action: str, inputs: dict) -> ActionResult: ...
```

Three more services own the operations the matrix mentions:

```python
class UserService:
    def sign_in(self, name: str, pin: str) -> ActorContext: ...
    def create_user(self, actor: ActorContext, name: str, role: str, pin: str) -> int: ...
    def reset_pin(self, actor: ActorContext, user_id: int, new_pin: str) -> None: ...
    def list_users(self, actor: ActorContext) -> list[UserInfo]: ...

class AuditService:
    def list_events(self, actor: ActorContext, filters: AuditFilters) -> list[AuditEvent]: ...
    def record(self, actor: ActorContext, event_class: str, action: str, target: str | None) -> None: ...

class RetentionService:
    def preview_removal(self, actor: ActorContext, document_id: int) -> RemovalPlan: ...
    def remove_document_files(self, actor: ActorContext, document_id: int, reason: str) -> None: ...
```

Rules for every service method: check the actor's role against the permission matrix below, write the audit row, and make each database operation or pipeline stage transactional and idempotent. A completed stage stays recorded and verified. If a later stage fails, Folio keeps the completed work, records the failure and resumes from the last verified stage. Approval into the archive is a single transaction. External actions are never repeated blindly. Failures come back as typed errors with a plain-language message and a retryable flag.

Authorization. The signed-in local user becomes an ActorContext when the session starts and is passed to every service call. Background recovery and scheduled automations run as the system actor, which may only do what the matrix marks for System, and every audit row it writes names the automation or job responsible.

| Action | Operator | Supervisor | System |
| --- | --- | --- | --- |
| Import documents | Yes | Yes | Yes (watched folder, automations) |
| Cancel an import job | Yes | Yes | No |
| Resume unfinished jobs | No | Yes | Yes (at startup) |
| Review suggestions and choose an OCR variant | Yes | Yes | No |
| Split or re-split a document before approval | Yes | Yes | No |
| Reject documents | Yes | Yes | No |
| Approve into the archive | No | Yes | No |
| Search, open documents and see document history | Yes | Yes | No |
| Export documents | Yes | Yes | No |
| Rebuild the search index | No | Yes | No |
| Register or edit letter templates | No | Yes | No |
| Generate letters | Yes | Yes | Yes (automations) |
| Manage connectors | No | Yes | No |
| Create, edit and enable automations | No | Yes | No |
| View automation run history | Yes | Yes | No |
| Run enabled automations | No | Yes | Yes |
| Manage users | No | Yes | No |
| Read the audit log | No | Yes | No |
| Run retention and deletion | No | Yes | No |

Every public service method carries an @authorize(action) decorator that looks the action up in one permissions.py table. A parametrised test walks the matrix above and fails if any method allows or blocks an action differently from the table, and a second test fails if any public service method lacks the decorator.

Audit classes. Opening or exporting a document writes a read event. Changing metadata, an OCR choice, a split or an approval writes a change event. User, connector, automation, template and retention actions write admin events. Search queries are not stored, because they can contain personal data; only the opening and exporting of documents is recorded.

### 16.7 Phase task lists

Each phase lists what to build, the extra tests beyond section 12, the manual demo, and what must not be built yet.

#### Phase 0: Foundation

- Build: repo, pyproject, package layout from section 5, config.py, rotating log file, database session with the pragmas from 16.4, models, an initial Alembic migration that creates the foundational tables in 16.5 (later phases add their own tables through new migrations), first-run setup (create the first supervisor with a PIN, choose folders), roles module, strings.py, theme manager (font scale and high contrast through Qt stylesheets), main window with the four big buttons opening placeholder screens, background job runner skeleton backed by ingest_jobs.
- Extra tests: the initial migration creates every foundational table and the FTS table; foreign keys are enforced; PIN hashing and lockout work; a layering test scans imports and fails if services import UI code.
- Demo: the app opens, the text size slider visibly resizes the interface, a wrong PIN five times locks the account.
- Do not build: OCR, image processing, connectors, AI.

#### Phase 1: Intake and preservation

- Build: IngestService, a watchdog watcher on the incoming folder that waits until a file stops changing before importing, copy then verify then hash, source_files insert, duplicate detection, a provisional document and page rows (PDF page count through PyMuPDF, multi-page TIFF supported), job and job_events records, provenance rows, read-only flag on stored originals, the Scan or Add Papers screen with drag and drop and a live job list.
- Extra tests: a file still being written is not imported early; a corrupt or password-protected PDF fails with a plain message and no partial rows; cancelling a job leaves the original intact.
- Demo: drop a PDF and see it listed; drop the same file again and see the duplicate message pointing to the first copy.
- Do not build: enhancement, OCR.

#### Phase 2: Clean and read

- Build: render PDF pages to images at 300 dpi with PyMuPDF and store them as derivatives; enhancement (deskew, denoise, lighting correction, contrast boost on faded ink) producing a separate enhanced file; OCR with pytesseract image_to_data on both variants, page confidence as the mean of word confidences above zero; choose the variant with the higher confidence; searchable PDF built from the page images and Tesseract PDF output merged with PyMuPDF; the evaluation harness in 16.8.
- Extra tests: running the stage twice gives the same result and no duplicate files; a blank page returns empty text without crashing; a job killed mid-stage resumes from the last verified stage.
- Demo: import a faded, skewed scan and see original and cleaned pages with the text read from each.
- Do not build: splitting, naming, AI.

#### Phase 3: Suggest, review, archive

- Build: rule-based suggestions (date patterns including day-month-year formats common in Nigeria, a keyword to document-type map kept in an editable settings file), the AI provider interface with strict JSON validation (provider none just returns rule suggestions), naming and folder convention from section 7, ReviewService, the Review Studio screen, ArchiveService (copy the PDF to Department/Year/DocType, add _2, _3 on name clashes, never overwrite), supervisor-only approval, reject path.
- Extra tests: an operator cannot approve; two documents with the same suggested name both archive safely; approval failure halfway leaves no archive row and no stray file.
- Demo: review a document, correct the suggested name, approve, and find the PDF in the folder tree.
- Do not build: search, assistant.

#### Phase 4: Search and viewing

- Build: fill pages_fts on archive, SearchService with query sanitising so odd characters never raise errors, highlighted snippets, filters (department, year, type), the Find a Document screen, a viewer that renders pages with PyMuPDF, a rebuild-index command.
- Extra tests: punctuation and quotes in a query do not crash; searching returns in under one second on 1,000 generated documents.
- Demo: search for a word known to be on page 3 and open that page.

#### Phase 5: Letters and forms

- Build: template store, placeholder detection using docxtpl's undeclared-variable listing, a field editor where the user chooses their own fields (name, type text, number or date, label shown to staff), a fill form generated from those fields, Word output, PDF output through docx2pdf if Word is installed or LibreOffice headless if present, otherwise offer the Word file only and say so plainly.
- Extra tests: a missing value is reported by field label; dates format as the user expects; output opens in Word.
- Demo: make a generic letter template, define three fields, fill and produce the letter.

#### Phase 6: Google connector (Gmail first)

- Build: OAuth installed-app flow, tokens in keyring, connector status screen, Gmail list messages with attachments since a date, download attachments to the incoming folder, record each message in automation_events so it is never fetched twice, create labels, create draft replies in the right thread. Then, as separate sub-steps each with its own tests: Drive, Docs, Forms.
- Scopes: request only what an enabled feature needs. Phase 6 intake needs only gmail.readonly, which cannot send mail, so request only that. Labels and drafts arrive in Phase 8 and need gmail.modify, which also covers applying labels and creating drafts. Both gmail.modify and gmail.compose technically permit sending, so the consent step must tell the user so. Check Google's current scope tables before building, because scopes change. Folio enforces no-send itself: the Gmail connector wraps the Google client in a class that exposes only an allowlist of operations, the raw client never leaves that class, no send call is implemented and no Send button exists. Tests: a mocked client fails if the connector attempts any operation outside the allowlist, and a code scan fails if a send endpoint is referenced.
- Extra tests: use a mocked Google client for automated tests, plus one documented live test against your own test account; expired tokens trigger a plain re-connect message; API rate limits back off and retry.
- Demo: connect your account and watch a test email's attachment land in the incoming folder and enter the pipeline.

#### Phase 7: Automations

- Build: pydantic schema for the workflow JSON, trigger types (schedule, new file, new email attachment, new form response), an action registry, a runner with an execution lock and event keys, APScheduler loading enabled automations at startup, catch-up of one missed run after startup, run history, the Automations screen with the Make a New One wizard and the Templates tab.
- Extra tests: two overlapping runs never happen; a failing action stops that run, records which action failed, and does not block the next scheduled run.
- Demo: an automation saves new attachments every few minutes, visible in run history.

#### Phase 8: Email priority and drafts

- Build: rule-based priority (sender lists, keywords then optional AI), Gmail labels Folio/High, Folio/Normal, Folio/Low, draft replies for staff to edit and send themselves. Skip automatic mail: Auto-Submitted or Precedence bulk headers, List-Unsubscribe, noreply senders.
- Extra tests: no code path calls a send endpoint; newsletters and automatic messages get no draft.

#### Phase 9: Assistant

- Build: retrieval of the top pages by FTS5 BM25 ranking, a prompt containing only those pages with their ids, answers that must cite page ids, a validator that rejects any answer citing a page that was not retrieved, and an insufficient-evidence reply when retrieval is empty or weak. Add embeddings only if measured FTS5 retrieval is not good enough, and record that measurement in docs/DECISIONS.md.
- Extra tests: a question with a known answer cites the right page; an unanswerable question returns insufficient evidence; with no provider configured the assistant says what it needs.

#### Phase 10: Splitting and reorganising

- Build: separator-page and QR-sheet detection, layout-change signals, AI judgement over page text, proposed page ranges shown to the reviewer and applied by the splitting transaction in 16.7A; the reorganiser reads a chosen folder without changing it, creates a job per file, shows a preview of the proposed tree, and copies approved files into the archive.
- Extra tests: a generated pile of three mixed documents is proposed as three ranges; the source folder is byte-identical afterwards.

#### Phase 11: Package and harden

- Build: PyInstaller spec, Inno Setup script that installs Folio and Tesseract, a first-run wizard polish pass, a version stamp, crash-recovery tests, docs/SECURITY.md, a backup evaluation note and the encryption decision note. Note that an unsigned installer shows a Windows SmartScreen warning, so plan for code signing before wider release.
- Demo: install on a clean Windows machine and have one non-technical person scan, review, archive and search without help.

#### Phase 12: Security gate (before any real institutional data)

- Build: encryption at rest for the database and the file store using the approach chosen in the Phase 11 decision note, a key storage and recovery procedure, and tested backup and restore.
- Tests: restore from a backup onto a clean machine; behaviour when the key is unavailable (a plain message, no data loss, no partial writes); temporary files and exports are removed or protected; audit and provenance history survive backup and restore.
- Until every test here passes, Folio is for test data only.

### 16.7A Splitting lifecycle

Import creates one provisional document covering the whole source file. If no split is needed, that document is the final document. When a source file splits into several documents, the provisional document becomes the first resulting document and new documents are created for the other ranges. The record of the import itself is kept by the ingest job, the source file and its hash, not by a separate placeholder document.

One transaction must do all of this:

1. Update the first document and create the others.
2. Rewrite document_source_ranges.
3. Re-point and renumber the pages, and re-point the page-level files in document_files, keeping page numbers unique within each document.
4. Update job_documents.
5. Write a provenance row for every resulting document, recording that it was split from the provisional document and which page range it holds.
6. Leave the source file and its hash untouched.

Splitting and re-splitting are allowed until a document is approved. An approved or archived document is never split.

### 16.8 Test data and the OCR quality gate

- Write a script in tests/fixtures that generates degraded scans from clean PDFs with known text: rotate by up to 3 degrees, fade the ink, add noise, add a shadow gradient, add a signature-like scribble and a stamp. Save the clean text as ground truth.
- Measure character error rate with rapidfuzz against the ground truth for original OCR, enhanced OCR and the selected result.
- Store the baseline numbers in tests/fixtures/ocr_baseline.json. A change fails the test if the mean error rate of the selected result worsens by more than 2 percentage points.
- Add real, non-sensitive scans from the human as they become available, never real government or personal records.

### 16.9 Plain-language messages (examples of the required tone)

- This file is already in Folio. Open the existing copy?
- We could not read this PDF. It may be damaged or protected with a password. Try scanning it again.
- The page is hard to read. Please check it before approving.
- You need a supervisor to approve this document.
- Folio could not reach Gmail. Check the internet connection and try again.
- Your Google connection has expired. Press Reconnect to continue.

### 16.10 Definition of done for the v1 demo

Phases 0 to 5 pass, Phase 6 works for Gmail attachments, and this script runs without help:

1. Drop three bad scans into the scan folder.
2. Watch them cleaned and read, and open the review screen.
3. Correct one suggested name and approve.
4. Search for a word from page 2 and open the page.
5. Fill a letter template and produce the Word and PDF files.
6. Fetch a Gmail attachment manually through the Gmail connector and watch it enter the pipeline.
7. Show the audit and provenance history of one document.

Scheduled automations are demonstrated only after Phase 7 passes: an automation saves new attachments on a schedule and the run appears in its history.

### 16.11 The first prompt to give the IDE

You are building Folio from the attached master specification v1.2. Read the whole specification first, especially section 16. Work on Phase 0 only. Create the repo, build everything listed for Phase 0, write the tests, run them, and fix failures. Use only the dependencies in section 16.3. Do not start Phase 1. When Phase 0 is complete, stop and report: what you built, test results, assumptions you made, and the manual demo steps I should try. Record decisions in docs/DECISIONS.md and assumptions in docs/ASSUMPTIONS.md.

For each later phase, replace Phase 0 with the next phase number and say that the previous phase is tagged done.
