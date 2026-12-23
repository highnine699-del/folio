"""Strict JSON validation for the Email Assist AI priority reply."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticError

from app import strings
from app.errors import ValidationError


class AiPriority(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    priority: Literal["High", "Normal", "Low"]


def parse_ai_priority(raw: object) -> AiPriority:
    """Parse and strictly validate an AI priority reply. Raises ValidationError."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValidationError(strings.t("error_ai_bad_reply"), detail=str(exc)) from exc
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValidationError(strings.t("error_ai_bad_reply"), detail=str(exc)) from exc
    if not isinstance(raw, dict):
        raise ValidationError(strings.t("error_ai_bad_reply"), detail="reply is not an object")
    try:
        return AiPriority.model_validate(raw)
    except PydanticError as exc:
        raise ValidationError(strings.t("error_ai_bad_reply"), detail=str(exc)) from exc
