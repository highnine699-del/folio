"""Strict JSON validation for AI suggestions.

An AI reply must be plain JSON with only these fields: title, doc_type,
department, doc_date (YYYY-MM-DD) and confidence (0 to 1). Anything else is
refused and the rule suggestions are used instead.
"""

from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic import ValidationError as PydanticError

from app import strings
from app.errors import ValidationError


class AiSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str = Field(min_length=1, max_length=200)
    doc_type: str = Field(min_length=1, max_length=80)
    department: str = Field(min_length=1, max_length=80)
    doc_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("title", "doc_type", "department")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("must not be blank")
        return clean

    @field_validator("doc_date")
    @classmethod
    def _real_date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value


def parse_ai_suggestion(raw: object) -> AiSuggestion:
    """Parse and strictly validate an AI reply. Raises ValidationError."""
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
        return AiSuggestion.model_validate(raw)
    except PydanticError as exc:
        raise ValidationError(strings.t("error_ai_bad_reply"), detail=str(exc)) from exc
