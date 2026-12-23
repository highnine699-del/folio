"""Strict JSON validation for the Ask for Help assistant reply.

The AI reply must be plain JSON with only ``answer`` (text) and ``citations``
(a list of retrieved page ids). An answer with no citation, or with a
citation for a page that was not retrieved, is refused.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic import ValidationError as PydanticError

from app import strings
from app.errors import ValidationError


class AiAssistantAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer: str = Field(min_length=1)
    citations: list[int] = Field(min_length=1)

    @field_validator("answer")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("answer must not be blank")
        return clean

    @field_validator("citations")
    @classmethod
    def _clean_citations(cls, value: list[int]) -> list[int]:
        cleaned: list[int] = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                raise ValueError("citation must be a positive page id")
            if item not in cleaned:
                cleaned.append(item)
        if not cleaned:
            raise ValueError("at least one citation is required")
        return cleaned


def parse_assistant_answer(raw: object, retrieved_page_ids: Iterable[int]) -> AiAssistantAnswer:
    """Parse and strictly validate an assistant reply. Raises ValidationError."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValidationError(
                strings.t("error_assistant_bad_answer"), detail=str(exc)
            ) from exc
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValidationError(
                strings.t("error_assistant_bad_answer"), detail=str(exc)
            ) from exc
    if not isinstance(raw, dict):
        raise ValidationError(
            strings.t("error_assistant_bad_answer"), detail="reply is not an object"
        )
    try:
        parsed = AiAssistantAnswer.model_validate(raw)
    except PydanticError as exc:
        raise ValidationError(
            strings.t("error_assistant_bad_answer"), detail=str(exc)
        ) from exc
    allowed = {int(page_id) for page_id in retrieved_page_ids}
    unknown = [page_id for page_id in parsed.citations if page_id not in allowed]
    if unknown:
        raise ValidationError(
            strings.t("error_assistant_bad_answer"),
            detail="citation outside the retrieved pages",
        )
    return parsed


# Alias for callers that use the longer name.
validate_assistant_answer = parse_assistant_answer
