"""Custom exception hierarchy for the AG-006 agent.

Distinct exception types let the FastAPI layer map each failure mode to the
right HTTP status and a clear, non-leaky message instead of a generic 500
for everything.
"""
from __future__ import annotations


class AG006Error(Exception):
    """Base class for all AG-006-specific errors."""


class DataValidationError(AG006Error):
    """Raised when the AR aging CSV/upload fails schema validation."""


class RecordNotFoundError(AG006Error):
    """Raised when a requested record_id / audit_trail_id doesn't exist."""


class InvalidActionStateError(AG006Error):
    """Raised when a collections action is attempted on a record that isn't
    currently in the right state for that action (e.g. resolving an account
    that isn't at Final Escalation, or logging a duplicate payment)."""


class PipelineExecutionError(AG006Error):
    """Raised when the LangGraph pipeline fails in a way that isn't
    recoverable by the built-in guardrail fallbacks."""


class GroqUnavailableError(AG006Error):
    """Raised internally when the Groq narration call fails; callers should
    catch this and fall back to the deterministic template, never surface it
    as a hard failure to the end user."""
