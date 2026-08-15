"""
Deterministic rule engine for AG-006: given one AR aging record and today's
date, decide the dunning stage, a numeric risk score, the escalating
communication channel, and the next action -- pure date arithmetic and
weighted arithmetic, no LLM.

Rule order mirrors "Observe -> Reason -> Decide":
  1. Is the invoice paid off?                    -> no dunning, closed
  2. Is it not yet due?                          -> no dunning, monitor
  3. Otherwise, bucket days_overdue into a stage  -> Stage 1/2/3/Final
     and compute a risk score from overdue days + repeat-payment history +
     exposure size.

`today` is an explicit parameter (not date.today() baked in) specifically so
tests can pin a reference date and assert exact bucket boundaries without
flaking as real time passes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Optional

DunningStage = Literal[
    "N/A", "Stage 1 - Friendly Reminder", "Stage 2 - Firm Reminder",
    "Stage 3 - Final Notice", "Final Escalation",
]
PaymentStatus = Literal["Paid", "Open - Not Due", "Open - Overdue"]

_STAGE_CHANNEL = {
    "Stage 1 - Friendly Reminder": "Email",
    "Stage 2 - Firm Reminder": "Email + Phone",
    "Stage 3 - Final Notice": "Phone + Certified Letter",
    "Final Escalation": "Certified Letter",
}
_STAGE_RECHECK_DAYS = {
    "Stage 1 - Friendly Reminder": 5,
    "Stage 2 - Firm Reminder": 5,
    "Stage 3 - Final Notice": 3,
}
_STAGE_BASE_RISK = {
    "Stage 1 - Friendly Reminder": 15.0,
    "Stage 2 - Firm Reminder": 30.0,
    "Stage 3 - Final Notice": 50.0,
    "Final Escalation": 70.0,
}


@dataclass
class AccountRecord:
    record_id: str
    customer_id: str
    customer_name: str
    industry: str
    invoice_id: str
    invoice_date: str
    due_date: str
    credit_terms: str
    invoice_amount_usd: float
    amount_paid_usd: float
    previous_late_payments_12mo: int
    ar_rep_assigned: str
    account_manager: str
    communication_count: int = 0
    last_communication_date: str = ""
    last_communication_channel: str = ""

    @property
    def outstanding_balance_usd(self) -> float:
        return round(self.invoice_amount_usd - self.amount_paid_usd, 2)


@dataclass
class DunningResult:
    outstanding_balance_usd: float
    days_overdue: int
    dunning_stage: DunningStage
    payment_status: PaymentStatus
    risk_score: int
    escalation_flag: bool
    escalated_to: str
    agent_decision: str
    next_action: str
    new_communication_count: int
    new_last_communication_date: str
    new_last_communication_channel: str
    template_message: str


def _parse_date(iso_date: str, field_name: str, record_id: str) -> date:
    try:
        return datetime.strptime(iso_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"{record_id}: {field_name} {iso_date!r} is not a valid YYYY-MM-DD date.") from exc


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _stage_for_days(days_overdue: int, stage1_max: int, stage2_max: int, stage3_max: int) -> DunningStage:
    if days_overdue <= stage1_max:
        return "Stage 1 - Friendly Reminder"
    if days_overdue <= stage2_max:
        return "Stage 2 - Firm Reminder"
    if days_overdue <= stage3_max:
        return "Stage 3 - Final Notice"
    return "Final Escalation"


def evaluate_account(
    account: AccountRecord,
    today: date,
    stage1_max_days: int = 10,
    stage2_max_days: int = 30,
    stage3_max_days: int = 60,
) -> DunningResult:
    outstanding = account.outstanding_balance_usd
    due = _parse_date(account.due_date, "due_date", account.record_id)
    days_overdue = (today - due).days

    if outstanding <= 0:
        return DunningResult(
            outstanding_balance_usd=0.0,
            days_overdue=0,
            dunning_stage="N/A",
            payment_status="Paid",
            risk_score=int(round(_clamp(5 + min(5, account.previous_late_payments_12mo), 0, 100))),
            escalation_flag=False,
            escalated_to="",
            agent_decision="No Action - Paid on Time",
            next_action="Close Record",
            new_communication_count=account.communication_count,
            new_last_communication_date=account.last_communication_date,
            new_last_communication_channel=account.last_communication_channel,
            template_message=(
                f"Thanks -- invoice {account.invoice_id} for {account.customer_name} is paid in full. No further action."
            ),
        )

    if days_overdue <= 0:
        return DunningResult(
            outstanding_balance_usd=outstanding,
            days_overdue=0,
            dunning_stage="N/A",
            payment_status="Open - Not Due",
            risk_score=int(round(_clamp(8 + min(7, account.previous_late_payments_12mo * 2), 0, 100))),
            escalation_flag=False,
            escalated_to="",
            agent_decision="No Action - Not Yet Due",
            next_action="Monitor",
            new_communication_count=account.communication_count,
            new_last_communication_date=account.last_communication_date,
            new_last_communication_channel=account.last_communication_channel,
            template_message=(
                f"Invoice {account.invoice_id} for {account.customer_name} (${outstanding:,.2f}) "
                "is not yet due -- no action needed."
            ),
        )

    stage = _stage_for_days(days_overdue, stage1_max_days, stage2_max_days, stage3_max_days)

    overdue_extra = min(20.0, days_overdue * 0.25)
    repeat_offender_extra = min(15.0, account.previous_late_payments_12mo * 5.0)
    balance_extra = min(10.0, outstanding / 5000.0)
    risk_score = int(
        round(_clamp(_STAGE_BASE_RISK[stage] + overdue_extra + repeat_offender_extra + balance_extra, 0, 100))
    )

    channel = _STAGE_CHANNEL[stage]
    is_final = stage == "Final Escalation"

    if is_final:
        agent_decision = "Escalate - Final Notice Unresolved"
        next_action = "Awaiting AR Rep Decision"
        escalated_to = "AR Rep / Legal Review"
        message = (
            f"{account.customer_name}'s invoice {account.invoice_id} (${outstanding:,.2f}, "
            f"{days_overdue} days overdue) has reached Final Escalation with no resolution -- "
            "routed to the AR rep for a collections decision."
        )
    else:
        agent_decision = f"Send {stage.split(' - ')[0]} {stage.split(' - ')[1]}"
        next_action = f"Recheck in {_STAGE_RECHECK_DAYS[stage]} days"
        escalated_to = ""
        message = (
            f"Reminder: invoice {account.invoice_id} for {account.customer_name} (${outstanding:,.2f}) "
            f"is {days_overdue} days overdue. Please remit payment or contact your account manager."
        )

    return DunningResult(
        outstanding_balance_usd=outstanding,
        days_overdue=days_overdue,
        dunning_stage=stage,
        payment_status="Open - Overdue",
        risk_score=risk_score,
        escalation_flag=is_final,
        escalated_to=escalated_to,
        agent_decision=agent_decision,
        next_action=next_action,
        new_communication_count=account.communication_count + 1,
        new_last_communication_date=today.isoformat(),
        new_last_communication_channel=channel,
        template_message=message,
    )
