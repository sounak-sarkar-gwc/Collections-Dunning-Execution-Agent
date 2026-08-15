"""In-memory, thread-safe repository for dunning records and the audit
trail. Single-process POC store -- swap for a real DB later without
touching any other layer.
"""
from __future__ import annotations

import csv
import io
import threading
from datetime import datetime, timezone

from app.exceptions import InvalidActionStateError, RecordNotFoundError
from app.models.schemas import AuditEntry, DunningRecord

CSV_COLUMNS = [
    "record_id",
    "run_date",
    "customer_id",
    "customer_name",
    "industry",
    "invoice_id",
    "invoice_date",
    "due_date",
    "credit_terms",
    "invoice_amount_usd",
    "amount_paid_usd",
    "outstanding_balance_usd",
    "days_overdue",
    "dunning_stage",
    "payment_status",
    "communication_count",
    "last_communication_date",
    "last_communication_channel",
    "previous_late_payments_12mo",
    "risk_score",
    "escalation_flag",
    "escalated_to",
    "ar_rep_assigned",
    "account_manager",
    "agent_decision",
    "next_action",
    "dunning_message",
    "audit_trail_id",
]


class DunningStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, DunningRecord] = {}
        self._audit: list[AuditEntry] = []
        self._insertion_order: list[str] = []

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._audit.clear()
            self._insertion_order.clear()

    def bulk_upsert(self, records: list[DunningRecord]) -> None:
        with self._lock:
            for record in records:
                if record.record_id not in self._records:
                    self._insertion_order.append(record.record_id)
                self._records[record.record_id] = record

    def add_audit_entry(self, entry: AuditEntry) -> None:
        with self._lock:
            self._audit.append(entry)

    def get(self, record_id: str) -> DunningRecord:
        with self._lock:
            record = self._records.get(record_id)
            if record is None:
                raise RecordNotFoundError(f"No account with record_id={record_id!r}")
            return record

    def replace(self, record_id: str, updated: DunningRecord) -> None:
        with self._lock:
            if record_id not in self._records:
                raise RecordNotFoundError(f"No account with record_id={record_id!r}")
            self._records[record_id] = updated

    def list(
        self,
        dunning_stage: str | None = None,
        escalation_flag: bool | None = None,
    ) -> list[DunningRecord]:
        with self._lock:
            records = [self._records[rid] for rid in self._insertion_order if rid in self._records]
        if dunning_stage:
            records = [r for r in records if r.dunning_stage == dunning_stage]
        if escalation_flag is not None:
            records = [r for r in records if r.escalation_flag == escalation_flag]
        return records

    def list_audit(self) -> list[AuditEntry]:
        with self._lock:
            return list(self._audit)

    def assert_final_escalation(self, record_id: str) -> DunningRecord:
        record = self.get(record_id)
        if record.dunning_stage != "Final Escalation":
            raise InvalidActionStateError(
                f"record_id={record_id!r} has dunning_stage={record.dunning_stage!r}; "
                "only accounts at 'Final Escalation' can be resolution-actioned."
            )
        return record

    def export_csv(self) -> str:
        with self._lock:
            records = [self._records[rid] for rid in self._insertion_order if rid in self._records]
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow(record.model_dump())
        return buffer.getvalue()


dunning_store = DunningStore()


def now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now(timezone.utc).date().isoformat()
