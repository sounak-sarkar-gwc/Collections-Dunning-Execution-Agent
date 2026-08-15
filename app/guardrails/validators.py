"""
Output guardrails for the Groq dunning-message narration step.

The LLM is only ever asked to phrase a sentence around facts we already
computed deterministically (outstanding_balance_usd, days_overdue,
record/invoice ids) -- see app/core/decision.py. It must never introduce a
number or date of its own. Same approach proven out across AG-001/002/003:
dates are matched against an allowlist and stripped out first, then
remaining digit runs are checked against an allowed-number list, with a
word-boundary guard so a number embedded in an ID (e.g. "60010" in
"DUN-60010") isn't double-counted, and comma-grouped dollar amounts
("$7,800.00") are matched as a single token rather than chopped into
separate "fabricated" numbers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NUMBER_RE = re.compile(r"(?<!\w)-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<!\w)-?\d+(?:\.\d+)?")

_FORBIDDEN_PHRASES = (
    "as an ai",
    "i cannot",
    "i can't",
    "i recommend",
    "i suggest",
    "disclaimer",
    "note:",
    "i'm not able",
    "language model",
    "guaranteed",
    "legal action will",
)

MAX_MESSAGE_LENGTH = 500
MIN_MESSAGE_LENGTH = 15


class GuardrailValidationError(ValueError):
    """Raised when a generated dunning_message fails a guardrail check.
    Callers must catch this and fall back to the deterministic template --
    it must never propagate up as an unhandled 500.
    """


@dataclass
class DunningGuardContext:
    allowed_numbers: list[float] = field(default_factory=list)
    allowed_dates: list[str] = field(default_factory=list)


def extract_numbers(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in _NUMBER_RE.findall(text)]


def validate_dunning_text(text: str, ctx: DunningGuardContext) -> None:
    if not text or not text.strip():
        raise GuardrailValidationError("Generated dunning message is empty.")

    cleaned = text.strip()

    if len(cleaned) < MIN_MESSAGE_LENGTH:
        raise GuardrailValidationError(
            f"Generated message is too short ({len(cleaned)} chars, min {MIN_MESSAGE_LENGTH})."
        )
    if len(cleaned) > MAX_MESSAGE_LENGTH:
        raise GuardrailValidationError(
            f"Generated message is too long ({len(cleaned)} chars, max {MAX_MESSAGE_LENGTH})."
        )

    lowered = cleaned.lower()
    for phrase in _FORBIDDEN_PHRASES:
        if phrase in lowered:
            raise GuardrailValidationError(f"Generated message contains a disallowed phrase: {phrase!r}.")

    found_dates = _DATE_RE.findall(cleaned)
    for d in found_dates:
        if d not in ctx.allowed_dates:
            raise GuardrailValidationError(
                f"Generated message cites a date ({d}) that isn't one of the pre-computed "
                f"dates {ctx.allowed_dates}. The LLM may not invent a date."
            )

    text_without_dates = _DATE_RE.sub(" ", cleaned)
    found_numbers = extract_numbers(text_without_dates)
    for n in found_numbers:
        if not any(abs(n - allowed) <= 1e-6 for allowed in ctx.allowed_numbers):
            raise GuardrailValidationError(
                f"Generated message cites a number ({n}) that does not match any pre-computed "
                f"value {ctx.allowed_numbers}. The LLM may not invent a figure."
            )
