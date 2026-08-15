"""LangGraph node implementations for the AG-006 pipeline."""
from __future__ import annotations

import logging
from pathlib import Path

from app.core import ids as id_gen
from app.core.decision import evaluate_account
from app.exceptions import DataValidationError
from app.graph.llm import narrate_dunning_message
from app.graph.state import PipelineState
from app.storage.loaders import load_accounts_csv

logger = logging.getLogger("ag006.graph")


def make_ingest_node(default_ar_aging_path: str):
    def ingest_node(state: PipelineState) -> dict:
        try:
            if not state.get("accounts"):
                path = Path(state.get("ar_aging_csv_path") or default_ar_aging_path)
                accounts = load_accounts_csv(path, "AR aging feed")
            else:
                accounts = state["accounts"]

            if not accounts:
                raise DataValidationError("AR aging dataset has zero usable rows.")

            return {"accounts": accounts, "error": None}
        except DataValidationError as exc:
            logger.error("Ingest failed: %s", exc)
            return {"error": str(exc)}

    return ingest_node


def route_after_ingest(state: PipelineState) -> str:
    return "error_end" if state.get("error") else "evaluate"


def error_end_node(state: PipelineState) -> dict:
    return {"records": []}


def evaluate_node(state: PipelineState) -> dict:
    today = state["run_date"]
    s1, s2, s3 = state["stage1_max_days"], state["stage2_max_days"], state["stage3_max_days"]
    evaluated = [
        {"account": a, "result": evaluate_account(a, today, s1, s2, s3)} for a in state["accounts"]
    ]
    return {"evaluated": evaluated}


def make_narrate_node(llm):
    def narrate_node(state: PipelineState) -> dict:
        use_llm = state.get("use_llm_narration", True) and llm is not None
        narrated = []
        fallback_count = 0
        for item in state["evaluated"]:
            account, result = item["account"], item["result"]
            if use_llm:
                text, source = narrate_dunning_message(llm, account, result)
                if source == "template":
                    fallback_count += 1
            else:
                text, source = result.template_message, "template"
            narrated.append({**item, "final_message": text, "reason_source": source})
        return {"narrated": narrated, "llm_fallback_count": fallback_count}

    return narrate_node


def finalize_node(state: PipelineState) -> dict:
    run_date_str = state["run_date"].isoformat()
    records: list[dict] = []
    for i, item in enumerate(state["narrated"]):
        account, result = item["account"], item["result"]
        records.append(
            {
                "record_id": account.record_id,
                "run_date": run_date_str,
                "customer_id": account.customer_id,
                "customer_name": account.customer_name,
                "industry": account.industry,
                "invoice_id": account.invoice_id,
                "invoice_date": account.invoice_date,
                "due_date": account.due_date,
                "credit_terms": account.credit_terms,
                "invoice_amount_usd": account.invoice_amount_usd,
                "amount_paid_usd": account.amount_paid_usd,
                "outstanding_balance_usd": result.outstanding_balance_usd,
                "days_overdue": result.days_overdue,
                "dunning_stage": result.dunning_stage,
                "payment_status": result.payment_status,
                "communication_count": result.new_communication_count,
                "last_communication_date": result.new_last_communication_date,
                "last_communication_channel": result.new_last_communication_channel,
                "previous_late_payments_12mo": account.previous_late_payments_12mo,
                "risk_score": result.risk_score,
                "escalation_flag": result.escalation_flag,
                "escalated_to": result.escalated_to,
                "ar_rep_assigned": account.ar_rep_assigned,
                "account_manager": account.account_manager,
                "agent_decision": result.agent_decision,
                "next_action": result.next_action,
                "dunning_message": item["final_message"],
                "audit_trail_id": id_gen.audit_trail_id(i),
                "reason_source": item["reason_source"],
            }
        )
    return {"records": records}
