"""Static safety scans: no Gmail send endpoint, insert-only audit and provenance."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import text

from app.connectors.google import ALLOWED_GOOGLE_METHODS

APP_DIR = Path(__file__).resolve().parents[2] / "app"

SEND_PATTERNS = (
    re.compile(r"messages\(\)\s*\.\s*send\s*\("),
    re.compile(r"users\s*\.\s*messages\s*\.\s*send", re.IGNORECASE),
    re.compile(r"drafts\(\)\s*\.\s*send\s*\("),
    re.compile(r"gmail\.googleapis\.com/[^\s\"']*send", re.IGNORECASE),
    re.compile(r"/upload/gmail", re.IGNORECASE),
    re.compile(r"\bsendAs\b"),
    re.compile(r"\bsend_message\b"),
)

LOG_MUTATION_PATTERNS = (
    re.compile(
        r"(?:AuditLog|ProvenanceLog)[^\n]{0,200}?\.\s*(?:update|delete)\s*\(",
        re.IGNORECASE,
    ),
    re.compile(
        r"session\s*\.\s*delete\s*\([^)]*(?:AuditLog|ProvenanceLog)",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:UPDATE|DELETE\s+FROM)\s+(?:audit_log|provenance_log)\b", re.IGNORECASE),
)


def _python_sources() -> list[Path]:
    return sorted(APP_DIR.rglob("*.py"))


def test_no_gmail_send_endpoint_is_referenced():
    hits = []
    for path in _python_sources():
        source = path.read_text(encoding="utf-8")
        for pattern in SEND_PATTERNS:
            match = pattern.search(source)
            if match:
                hits.append(f"{path.relative_to(APP_DIR)}: {match.group(0)}")
    assert not hits, "Gmail send endpoint referenced in app code: " + "; ".join(hits)


def test_no_update_or_delete_on_audit_log_or_provenance_log():
    hits = []
    for path in _python_sources():
        source = path.read_text(encoding="utf-8")
        for pattern in LOG_MUTATION_PATTERNS:
            match = pattern.search(source)
            if match:
                hits.append(f"{path.relative_to(APP_DIR)}: {match.group(0)}")
    assert not hits, "Audit or provenance log is changed in app code: " + "; ".join(hits)


def test_google_allowlist_has_exactly_the_phase_8_operations():
    expected = {
        "get_profile",
        "list_files",
        "upload_file",
        "download_file",
        "list_messages",
        "get_message",
        "download_attachment",
        "list_folders",
        "list_labels",
        "create_label",
        "modify_message",
        "create_draft",
    }
    assert ALLOWED_GOOGLE_METHODS == expected
    assert not any("send" in name.lower() for name in ALLOWED_GOOGLE_METHODS)


ALLOWED_ENDPOINTS = {
    ("messages", "list"),
    ("messages", "get"),
    ("messages", "attachments"),
    ("messages", "modify"),
    ("labels", "list"),
    ("labels", "create"),
    ("drafts", "create"),
    ("attachments", "get"),
}
ENDPOINT_RE = re.compile(r"\.(messages|labels|drafts|attachments)\(\)\s*\.\s*([A-Za-z_]+)")


def test_no_gmail_endpoint_outside_the_allowlist_is_referenced():
    hits = []
    for path in _python_sources():
        source = path.read_text(encoding="utf-8")
        for match in ENDPOINT_RE.finditer(source):
            pair = (match.group(1), match.group(2))
            if pair not in ALLOWED_ENDPOINTS:
                hits.append(f"{path.relative_to(APP_DIR)}: {match.group(0)}")
    assert not hits, "Gmail endpoint outside the allowlist: " + "; ".join(hits)


def test_automations_table_matches_spec_16_5a(context):
    with context.db.session() as session:
        columns = [
            row[1]
            for row in session.execute(text("PRAGMA table_info(automations)")).all()
        ]
    assert columns == [
        "id",
        "name",
        "trigger_json",
        "conditions_json",
        "actions_json",
        "schedule",
        "enabled",
        "last_run_at",
        "created_at",
    ]
