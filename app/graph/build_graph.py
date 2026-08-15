"""
Assembles the AG-006 LangGraph pipeline:

    START -> ingest -> [error_end -> END]
                     -> evaluate -> narrate -> finalize -> END

`ingest` has a conditional edge: a bad/missing CSV routes to `error_end`
(empty result + the recorded error) instead of raising mid-graph.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from langgraph.graph import END, StateGraph

from app.config import Settings
from app.core.decision import AccountRecord
from app.exceptions import PipelineExecutionError
from app.graph.llm import build_llm
from app.graph.nodes import (
    error_end_node,
    evaluate_node,
    finalize_node,
    make_ingest_node,
    make_narrate_node,
    route_after_ingest,
)
from app.graph.state import PipelineState
from app.models.schemas import DunningRecord, RunResult, RunSummary


def build_ag006_graph(settings: Settings):
    llm = build_llm(settings)

    graph = StateGraph(PipelineState)
    graph.add_node("ingest", make_ingest_node(settings.ar_aging_csv))
    graph.add_node("error_end", error_end_node)
    graph.add_node("evaluate", evaluate_node)
    graph.add_node("narrate", make_narrate_node(llm))
    graph.add_node("finalize", finalize_node)

    graph.set_entry_point("ingest")
    graph.add_conditional_edges(
        "ingest", route_after_ingest, {"error_end": "error_end", "evaluate": "evaluate"}
    )
    graph.add_edge("evaluate", "narrate")
    graph.add_edge("narrate", "finalize")
    graph.add_edge("error_end", END)
    graph.add_edge("finalize", END)

    return graph.compile()


def run_pipeline(
    settings: Settings,
    *,
    accounts: list[AccountRecord] | None = None,
    use_llm_narration: bool = True,
    run_date: date | None = None,
    stage1_max_days: int | None = None,
    stage2_max_days: int | None = None,
    stage3_max_days: int | None = None,
) -> RunResult:
    """Compile-and-invoke convenience wrapper used by both the FastAPI router
    and any offline/CLI script. Raises PipelineExecutionError on failure;
    never raises a raw exception from inside the graph.
    """
    app = build_ag006_graph(settings)

    initial_state: PipelineState = {
        "accounts": accounts or [],
        "run_date": run_date or date.today(),
        "stage1_max_days": stage1_max_days if stage1_max_days is not None else settings.stage1_max_days,
        "stage2_max_days": stage2_max_days if stage2_max_days is not None else settings.stage2_max_days,
        "stage3_max_days": stage3_max_days if stage3_max_days is not None else settings.stage3_max_days,
        "use_llm_narration": use_llm_narration,
    }

    started_at = datetime.now(timezone.utc)
    try:
        final_state = app.invoke(initial_state)
    except Exception as exc:  # noqa: BLE001
        raise PipelineExecutionError(f"AG-006 pipeline failed: {exc}") from exc
    finished_at = datetime.now(timezone.utc)

    if final_state.get("error"):
        raise PipelineExecutionError(final_state["error"])

    raw_records = final_state.get("records", [])
    records = [DunningRecord(**r) for r in raw_records]

    total = len(records)
    total_outstanding = round(sum(r.outstanding_balance_usd for r in records), 2)
    total_invoiced = round(sum(r.invoice_amount_usd for r in records), 2)
    total_paid = round(sum(r.amount_paid_usd for r in records), 2)
    collection_rate = round(100.0 * total_paid / total_invoiced, 1) if total_invoiced else 0.0

    # Simplified DSO proxy for this POC: (total outstanding AR / total
    # invoiced in the batch) x number of days spanned by the batch's credit
    # terms -- see ARCHITECTURE.md for the exact assumption and its limits.
    avg_credit_days = 30.0
    current_dso = round((total_outstanding / total_invoiced) * avg_credit_days, 1) if total_invoiced else 0.0

    final_escalation_count = sum(1 for r in records if r.dunning_stage == "Final Escalation")
    stage_counts: dict[str, int] = {}
    for r in records:
        stage_counts[r.dunning_stage] = stage_counts.get(r.dunning_stage, 0) + 1

    llm_actually_attempted = use_llm_narration and settings.groq_enabled

    summary = RunSummary(
        accounts_processed=total,
        current_dso_days=current_dso,
        collection_rate_pct=collection_rate,
        total_outstanding_usd=total_outstanding,
        final_escalation_count=final_escalation_count,
        stage_counts=stage_counts,
        started_at=started_at,
        finished_at=finished_at,
        llm_narration_used=llm_actually_attempted,
        llm_fallback_count=final_state.get("llm_fallback_count", 0),
    )
    return RunResult(summary=summary, records=records)
