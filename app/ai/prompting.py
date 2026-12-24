"""Prompt helpers shared by the real AI providers.

Every reply must be one strict JSON object. The existing validators check the
shape for each task and fall back to rules or the insufficient-evidence reply
when the reply is not valid JSON.
"""

from __future__ import annotations

SUGGESTION_SCHEMA = (
    '{"title": "text", "doc_type": "text", "department": "text", '
    '"doc_date": "YYYY-MM-DD", "confidence": 0.0}'
)


def _instruction(rule_suggestion: object) -> str:
    if isinstance(rule_suggestion, dict):
        if rule_suggestion.get("task") == "assistant":
            return (
                "\n\nReturn only the JSON object described above. "
                "Do not add markdown, comments or extra text."
            )
        if "allowed" in rule_suggestion:
            allowed = ", ".join(f'"{item}"' for item in rule_suggestion["allowed"])
            return (
                "\n\nReturn only strict JSON in this shape: "
                f'{{"priority": one of [{allowed}]}}. '
                "Do not add markdown, comments or extra text."
            )
        return (
            "\n\nReturn only strict JSON in this shape: "
            f"{SUGGESTION_SCHEMA}. Do not add markdown, comments or extra text."
        )
    return (
        "\n\nReturn only strict JSON in this shape: "
        f"{SUGGESTION_SCHEMA}. Do not add markdown, comments or extra text."
    )


def build_provider_prompt(text: str, rule_suggestion: object = None) -> str:
    """Add the strict JSON instruction to the caller's text."""
    return f"{text}{_instruction(rule_suggestion)}"
