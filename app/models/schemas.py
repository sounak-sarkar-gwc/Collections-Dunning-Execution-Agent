"""
Pydantic schemas for AG-006. Field constraints are the first guardrail
layer -- a record that would violate the schema is rejected at construction
time rather than persisted or served.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PaymentStatusEnum(str, Enum):
    paid = "Paid"
    open_not_due = "Open - Not Due"
    open_overdue = "Open - Overdue"
    written_off = "Written Off"


class ResolutionDecisionEnum(str, Enum):
    escalate_legal = "Escalate to Legal"
    payment_plan = "Assign Payment Plan"
    write_off = "Write Off"
    closed_recovered = "Closed - Recovered"


class DunningRecord(BaseModel):
    """Mirrors the AG-006_Collections_Dunning_Execution.csv schema, plus
    `dunning_message` (Groq/template narrated) and `reason_source`."""

    model_config = ConfigDict(use_enum_values=True)

    record_id: str
    run_date: str
    customer_id: str
    customer_name: str
    industry: str
    invoice_id: str
    invoice_date: str
    due_date: str
    credit_terms: str
    invoice_amount_usd: float = Field(ge=0)
    amount_paid_usd: float = Field(ge=0)
    outstanding_balance_usd: float = Field(ge=0)
    days_overdue: int
    dunning_stage: str
    payment_status: PaymentStatusEnum
    communication_count: int = Field(ge=0)
    last_communication_date: str = ""
    last_communication_channel: str = ""
    previous_late_payments_12mo: int = Field(ge=0)
    risk_score: int = Field(ge=0, le=100)
    escalation_flag: bool
    escalated_to: str = ""
    ar_rep_assigned: str
    account_manager: str
    agent_decision: str
    next_action: str
    dunning_message: str
    audit_trail_id: str

    reason_source: str = Field(
        default="template",
        description="'groq_llm' if dunning_message was narrated by Groq, 'template' otherwise.",
    )


class AuditEntry(BaseModel):
    audit_trail_id: str
    record_id: str
    action: str
    performed_by: str
    dunning_stage: str
    timestamp: str


class ResolutionActionRequest(BaseModel):
    decision: ResolutionDecisionEnum
    resolver: str = Field(min_length=1, max_length=120)
    note: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("resolver")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("resolver must not be blank")
        return v


class LogCommunicationRequest(BaseModel):
    channel: str = Field(min_length=1, max_length=60)
    logged_by: str = Field(min_length=1, max_length=120)
    note: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("logged_by")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("logged_by must not be blank")
        return v


class RunRequest(BaseModel):
    use_llm_narration: bool = True
    stage1_max_days: Optional[int] = Field(default=None, ge=1)
    stage2_max_days: Optional[int] = Field(default=None, ge=1)
    stage3_max_days: Optional[int] = Field(default=None, ge=1)


class RunSummary(BaseModel):
    accounts_processed: int
    current_dso_days: float
    collection_rate_pct: float
    total_outstanding_usd: float
    final_escalation_count: int
    stage_counts: dict[str, int]
    started_at: datetime
    finished_at: datetime
    llm_narration_used: bool
    llm_fallback_count: int


class RunResult(BaseModel):
    summary: RunSummary
    records: list[DunningRecord]


class ErrorResponse(BaseModel):
    error: str
    detail: str
    request_id: Optional[str] = None
