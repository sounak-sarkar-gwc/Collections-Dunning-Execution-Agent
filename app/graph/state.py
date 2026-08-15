"""LangGraph state definition for the AG-006 pipeline.

Linear DAG over the whole batch, same shape as AG-001/002/003:
`ingest -> evaluate -> narrate -> finalize`, with `ingest` having a
conditional edge to `error_end` on bad/missing input.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional, TypedDict

from app.core.decision import AccountRecord, DunningResult


class EvaluatedAccount(TypedDict):
    account: AccountRecord
    result: DunningResult


class NarratedAccount(TypedDict):
    account: AccountRecord
    result: DunningResult
    final_message: str
    reason_source: str


class PipelineState(TypedDict, total=False):
    ar_aging_csv_path: Optional[str]
    accounts: list[AccountRecord]

    run_date: date
    stage1_max_days: int
    stage2_max_days: int
    stage3_max_days: int
    use_llm_narration: bool

    evaluated: list[EvaluatedAccount]
    narrated: list[NarratedAccount]

    records: list[dict[str, Any]]
    llm_fallback_count: int
    error: Optional[str]
