"""Deterministic, sequential audit-trail ID generation, matching the
RevGuard AG-006 naming convention (AUD-D6xxx style)."""
from __future__ import annotations

AUDIT_ID_START = 8001


def audit_trail_id(index: int) -> str:
    return f"AUD-D{AUDIT_ID_START + index}"
