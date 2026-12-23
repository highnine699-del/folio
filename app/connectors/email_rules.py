"""Email Assist rules (Phase 8).

Priority rules run first and live in an editable JSON file under
``<data root>/settings/email_rules.json``. Automatic mail and newsletters are
detected from headers and senders so they never get a draft reply.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("folio.connectors")

DEFAULT_EMAIL_RULES: dict[str, list[str]] = {
    "high_senders": [],
    "low_senders": [],
    "high_keywords": [
        "urgent",
        "deadline",
        "approval",
        "approve",
        "asap",
        "action required",
    ],
    "low_keywords": ["unsubscribe", "newsletter", "sale", "offer", "promotion"],
}

PRIORITY_LABELS: dict[str, str] = {
    "High": "Folio/High",
    "Normal": "Folio/Normal",
    "Low": "Folio/Low",
}


def email_rules_path(config: Any) -> Path:
    settings_dir = Path(getattr(config, "settings_dir", Path("settings")))
    return settings_dir / "email_rules.json"


def _clean_rules(raw: Any) -> dict[str, list[str]]:
    rules: dict[str, list[str]] = {key: list(value) for key, value in DEFAULT_EMAIL_RULES.items()}
    if not isinstance(raw, dict):
        return rules
    for key in rules:
        value = raw.get(key)
        if isinstance(value, list):
            rules[key] = [str(item).strip() for item in value if str(item).strip()]
    return rules


def load_email_rules(config: Any) -> dict[str, list[str]]:
    """Read the editable rules file, creating it with defaults on first use."""
    path = email_rules_path(config)
    try:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(DEFAULT_EMAIL_RULES, indent=2), encoding="utf-8")
            return _clean_rules(DEFAULT_EMAIL_RULES)
        return _clean_rules(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        logger.warning("Could not read email_rules.json; using built-in rules")
        return _clean_rules(DEFAULT_EMAIL_RULES)


def save_email_rules(config: Any, rules: dict[str, Any]) -> dict[str, list[str]]:
    """Save cleaned rules to the editable settings file."""
    cleaned = _clean_rules(rules)
    path = email_rules_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
    return cleaned


def sender_address(from_header: str) -> str:
    text = str(from_header or "").strip().lower()
    if "<" in text and ">" in text:
        text = text.split("<", 1)[1].split(">", 1)[0]
    return text.strip()


def header_value(detail: dict[str, Any], name: str) -> str:
    """Return one message header value by case-insensitive name."""
    headers = detail.get("headers") or {}
    wanted = str(name or "").strip().lower()
    if isinstance(headers, dict):
        for key, value in headers.items():
            if str(key).strip().lower() == wanted and value is not None:
                text = str(value).strip()
                if text:
                    return text
    return ""


def reply_target(detail: dict[str, Any]) -> str:
    """Return the address a reply goes to: Reply-To when present, else From."""
    header = header_value(detail, "reply-to")
    if header:
        return sender_address(header) or header.strip()
    sender = str(detail.get("from") or "").strip()
    return sender_address(sender) or sender


def message_id_header(detail: dict[str, Any]) -> str:
    """Return the Message-ID header value, or empty text."""
    header = header_value(detail, "message-id")
    if header:
        return header
    return str(detail.get("message_id_header") or "").strip()


def reply_references(detail: dict[str, Any]) -> str | None:
    """Existing References plus the message's Message-ID, space separated."""
    parts: list[str] = []
    existing = header_value(detail, "references") or str(detail.get("references") or "")
    for token in existing.split():
        if token and token not in parts:
            parts.append(token)
    message_id = message_id_header(detail)
    if message_id and message_id not in parts:
        parts.append(message_id)
    return " ".join(parts) or None


def is_automatic_or_newsletter(detail: dict[str, Any], own_email: str | None = None) -> bool:
    """True for automatic messages, newsletters and the user's own messages."""
    headers = {
        str(key).lower(): str(value).strip().lower()
        for key, value in (detail.get("headers") or {}).items()
    }
    auto_submitted = headers.get("auto-submitted", "")
    if auto_submitted and auto_submitted != "no":
        return True
    precedence = headers.get("precedence", "")
    if any(word in precedence for word in ("bulk", "junk", "list")):
        return True
    for name in ("list-unsubscribe", "list-id", "x-autoreply", "x-autorespond"):
        if headers.get(name):
            return True
    sender = str(detail.get("from") or headers.get("from", "")).lower()
    address = sender_address(sender)
    for marker in ("noreply", "no-reply", "mailer-daemon", "newsletter"):
        if marker in sender or marker in address:
            return True
    if own_email:
        own = str(own_email).strip().lower()
        if own and (own in sender or own == address):
            return True
    return False


def classify_with_rules(
    detail: dict[str, Any],
    rules: dict[str, list[str]],
) -> str:
    """Return High, Normal or Low from sender lists and keywords."""
    sender = sender_address(str(detail.get("from") or ""))
    high_senders = [str(item).lower() for item in rules.get("high_senders", [])]
    low_senders = [str(item).lower() for item in rules.get("low_senders", [])]
    if any(item and (item == sender or item in sender) for item in high_senders):
        return "High"
    if any(item and (item == sender or item in sender) for item in low_senders):
        return "Low"
    subject = str(detail.get("subject") or "")
    body = str(detail.get("body") or detail.get("snippet") or "")
    haystack = f"{subject}\n{body}".lower()
    for keyword in rules.get("high_keywords", []):
        if str(keyword).lower() in haystack:
            return "High"
    for keyword in rules.get("low_keywords", []):
        if str(keyword).lower() in haystack:
            return "Low"
    return "Normal"


def priority_label(priority: str) -> str:
    return PRIORITY_LABELS.get(priority, PRIORITY_LABELS["Normal"])


def reply_subject(subject: str) -> str:
    clean = str(subject or "").strip()
    if not clean:
        return "Re: your message"
    if clean.lower().startswith("re:"):
        return clean
    return f"Re: {clean}"


def build_reply_draft(detail: dict[str, Any]) -> str:
    """Plain draft reply text for staff to edit and send in Gmail."""
    subject = str(detail.get("subject") or "").strip()
    sender = str(detail.get("from") or "").strip()
    name = ""
    if "<" in sender:
        name = sender.split("<", 1)[0].strip().strip('"')
    greeting = f"Dear {name}," if name else "Hello,"
    about = f" about {subject}" if subject else ""
    return (
        f"{greeting}\n\n"
        f"Thank you for your email{about}. We have received it and will reply soon.\n\n"
        "Kind regards,\n"
    )
