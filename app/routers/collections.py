from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import PlainTextResponse

from app.config import Settings, get_settings
from app.graph.build_graph import run_pipeline
from app.models.schemas import (
    AuditEntry,
    DunningRecord,
    LogCommunicationRequest,
    ResolutionActionRequest,
    RunRequest,
    RunResult,
)
from app.storage.loaders import load_accounts_csv_bytes
from app.storage.store import dunning_store, now_str, today_str

logger = logging.getLogger("ag006.api")
router = APIRouter(prefix="/api/v1/collections", tags=["AG-006 Collections & Dunning Execution"])


@router.post("/run", response_model=RunResult)
def run_default_dataset(
    body: RunRequest | None = None, settings: Settings = Depends(get_settings)
) -> RunResult:
    """Re-run the pipeline over the bundled AR aging feed and replace the
    current store."""
    body = body or RunRequest()
    result = run_pipeline(
        settings,
        use_llm_narration=body.use_llm_narration,
        stage1_max_days=body.stage1_max_days,
        stage2_max_days=body.stage2_max_days,
        stage3_max_days=body.stage3_max_days,
    )
    dunning_store.clear()
    dunning_store.bulk_upsert(result.records)
    return result


@router.post("/upload", response_model=RunResult)
async def run_uploaded_dataset(
    ar_aging_file: UploadFile = File(..., description="AR aging feed CSV"),
    use_llm_narration: bool = True,
    settings: Settings = Depends(get_settings),
) -> RunResult:
    """Run the pipeline against an uploaded AR aging CSV. Validated
    (required columns, parseable dates, non-negative amounts) before any
    rule evaluation runs.
    """
    content = await ar_aging_file.read()
    accounts = load_accounts_csv_bytes(content, "AR aging (uploaded)")

    result = run_pipeline(settings, accounts=accounts, use_llm_narration=use_llm_narration)
    dunning_store.clear()
    dunning_store.bulk_upsert(result.records)
    return result


@router.get("/accounts", response_model=list[DunningRecord])
def list_accounts(
    dunning_stage: str | None = Query(default=None),
    escalation_flag: bool | None = Query(default=None),
) -> list[DunningRecord]:
    return dunning_store.list(dunning_stage=dunning_stage, escalation_flag=escalation_flag)


@router.get("/accounts/{record_id}", response_model=DunningRecord)
def get_account(record_id: str) -> DunningRecord:
    return dunning_store.get(record_id)


@router.post("/accounts/{record_id}/log-communication", response_model=DunningRecord)
def log_communication(record_id: str, body: LogCommunicationRequest) -> DunningRecord:
    """An AR rep manually logging an ad-hoc communication (e.g. a phone call
    made outside the automated cadence) -- valid at any dunning stage,
    unlike /resolve which is gated to Final Escalation only.
    """
    record = dunning_store.get(record_id)
    before = dict(record)

    updated = record.model_copy(
        update={
            "communication_count": record.communication_count + 1,
            "last_communication_date": today_str(),
            "last_communication_channel": body.channel,
        }
    )
    dunning_store.replace(record_id, updated)
    dunning_store.add_audit_entry(
        AuditEntry(
            audit_trail_id=record.audit_trail_id,
            record_id=record_id,
            action=f"Manual Communication Logged ({body.channel}) by {body.logged_by}",
            performed_by=body.logged_by,
            dunning_stage=updated.dunning_stage,
            timestamp=now_str(),
        )
    )
    return updated


@router.post("/accounts/{record_id}/resolve", response_model=DunningRecord)
def resolve_escalation(record_id: str, body: ResolutionActionRequest) -> DunningRecord:
    """AR rep / collections decision on an account at Final Escalation --
    only valid there (409 otherwise; matches the wireframe's HITL scope of
    'final-stage escalation only').
    """
    record = dunning_store.assert_final_escalation(record_id)
    before = dict(record)

    if body.decision == "Escalate to Legal":
        updated = record.model_copy(
            update={
                "escalated_to": "Legal (Escalated)",
                "agent_decision": "Escalated to Legal",
                "next_action": "Awaiting Legal Outcome",
            }
        )
    elif body.decision == "Assign Payment Plan":
        updated = record.model_copy(
            update={
                "agent_decision": "Payment Plan Assigned",
                "next_action": "Monitor Payment Plan Compliance",
                "escalation_flag": False,
            }
        )
    elif body.decision == "Write Off":
        updated = record.model_copy(
            update={
                "payment_status": "Written Off",
                "agent_decision": "Written Off - Bad Debt",
                "next_action": "Close Record",
                "escalation_flag": False,
            }
        )
    else:  # Closed - Recovered
        updated = record.model_copy(
            update={
                "payment_status": "Paid",
                "outstanding_balance_usd": 0.0,
                "agent_decision": "Closed - Recovered by AR Rep",
                "next_action": "Close Record",
                "escalation_flag": False,
            }
        )

    dunning_store.replace(record_id, updated)
    dunning_store.add_audit_entry(
        AuditEntry(
            audit_trail_id=record.audit_trail_id,
            record_id=record_id,
            action=f"Resolution: {body.decision.value} ({body.resolver})",
            performed_by=body.resolver,
            dunning_stage=updated.dunning_stage,
            timestamp=now_str(),
        )
    )
    return updated


@router.get("/meta/audit", response_model=list[AuditEntry])
def list_audit() -> list[AuditEntry]:
    return dunning_store.list_audit()


@router.get("/meta/summary")
def summary() -> dict:
    records = dunning_store.list()
    total = len(records)
    total_outstanding = round(sum(r.outstanding_balance_usd for r in records), 2)
    total_invoiced = round(sum(r.invoice_amount_usd for r in records), 2)
    total_paid = round(sum(r.amount_paid_usd for r in records), 2)
    collection_rate = round(100.0 * total_paid / total_invoiced, 1) if total_invoiced else 0.0
    current_dso = round((total_outstanding / total_invoiced) * 30.0, 1) if total_invoiced else 0.0
    final_escalations = sum(1 for r in records if r.dunning_stage == "Final Escalation")
    stage_counts: dict[str, int] = {}
    for r in records:
        stage_counts[r.dunning_stage] = stage_counts.get(r.dunning_stage, 0) + 1
    return {
        "accounts_processed": total,
        "current_dso_days": current_dso,
        "collection_rate_pct": collection_rate,
        "total_outstanding_usd": total_outstanding,
        "final_escalation_count": final_escalations,
        "stage_counts": stage_counts,
    }


@router.get("/meta/export.csv", response_class=PlainTextResponse)
def export_csv() -> str:
    return dunning_store.export_csv()
