"""Slow service call timing log tests."""

from __future__ import annotations

import logging
import time

from app.timing import install_slow_call_logging


class _SampleService:
    def slow(self, secret_text: str) -> str:
        time.sleep(0.06)
        return secret_text

    def fast(self) -> str:
        return "ok"


def test_slow_call_logs_method_name_and_elapsed_only(caplog):
    service = _SampleService()
    wrapped = install_slow_call_logging([service], threshold=0.03)
    assert wrapped == ["_SampleService.fast", "_SampleService.slow"]
    assert service.fast() == "ok"
    with caplog.at_level(logging.WARNING, logger="folio.timing"):
        assert service.slow("SECRET-DOCUMENT-TEXT") == "SECRET-DOCUMENT-TEXT"

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 1
    assert messages[0].startswith("Slow service call: _SampleService.slow took ")
    assert messages[0].endswith(" s")
    assert "SECRET-DOCUMENT-TEXT" not in messages[0]
    # Calling the installer again does not wrap the same instance twice.
    assert install_slow_call_logging([service], threshold=0.03) == []


def test_fast_call_is_not_logged(caplog):
    service = _SampleService()
    install_slow_call_logging([service], threshold=1.0)
    with caplog.at_level(logging.WARNING, logger="folio.timing"):
        assert service.fast() == "ok"
    assert caplog.records == []


def test_build_context_installs_slow_call_logging(context):
    for name in (
        "settings",
        "users",
        "jobs",
        "audit",
        "ingest",
        "reading",
        "archive",
        "review",
        "retention",
        "split",
        "reorganise",
        "search",
        "letters",
        "connectors",
        "assistant",
        "ai_settings",
        "automations",
    ):
        service = getattr(context, name)
        assert getattr(service, "_folio_timed", False) is True, name
