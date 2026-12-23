"""Email Assist service aliases (Phase 8).

Email Assist uses the Gmail client and connectors service. These aliases let
callers and the UI use either name.
"""

from __future__ import annotations

from app.services.connector_service import ConnectorService

EmailAssistService = ConnectorService
EmailService = ConnectorService
PriorityService = ConnectorService

__all__ = ["EmailAssistService", "EmailService", "PriorityService"]
