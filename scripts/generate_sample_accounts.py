"""
One-off, reproducible generator for app/data/ar_aging_raw.csv -- the
synthetic "raw AR aging feed" this agent's pipeline reads.

No external raw source was provided for this agent (same situation as
AG-002/AG-003), so this script stands in for "the ERP/AR aging export".
Anchored to REFERENCE_DATE (2026-08-16, matching this project's "current as
of Aug 2026" framing) so the seeded due_dates land in the intended
days-overdue buckets *as of that date*; the pipeline itself always
evaluates against the real current date, so bucket assignment will drift
slowly as real time passes -- correct behavior for a collections monitor,
not a bug.

Run: python scripts/generate_sample_accounts.py
"""
from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20260816
REFERENCE_DATE = date(2026, 8, 16)
OUT_PATH = Path(__file__).resolve().parent.parent / "app" / "data" / "ar_aging_raw.csv"

CUSTOMERS = [
    ("CUST-40001", "Meridian Manufacturing Co.", "Manufacturing"),
    ("CUST-40002", "Sterling Capital Advisors", "Finance"),
    ("CUST-40003", "Northwind MSP Solutions", "Technology"),
    ("CUST-40004", "Cobalt Endpoint Security", "Technology"),
    ("CUST-40005", "Vertex Data Systems", "Technology"),
    ("CUST-40006", "Glenview Health Partners", "Healthcare"),
    ("CUST-40007", "Silverline IT Group", "Technology"),
    ("CUST-40008", "Lumina Healthcare Systems", "Healthcare"),
    ("CUST-40009", "Fairmont Property Group", "Real Estate"),
    ("CUST-40010", "Horizon Biotech Labs", "Healthcare"),
    ("CUST-40011", "Cobblestone Law Group", "Legal"),
    ("CUST-40012", "Pinegrove Real Estate Trust", "Real Estate"),
    ("CUST-40013", "Ironclad Manufacturing", "Manufacturing"),
    ("CUST-40014", "Willowbrook School District", "Education"),
    ("CUST-40015", "Tidewater Marine Logistics", "Logistics"),
    ("CUST-40016", "Oakridge Municipal Services", "Government"),
    ("CUST-40017", "Falcon Point Energy", "Energy"),
    ("CUST-40018", "Crestpoint Retail Holdings", "Retail"),
    ("CUST-40019", "Cascade Freight Systems", "Logistics"),
    ("CUST-40020", "Harborview Legal Partners", "Legal"),
]

AR_REPS = ["D. Osei", "A. Grant", "Fiona Clarke", "Tom Baxter", "Priya Nair"]
ACCOUNT_MANAGERS = ["K. Simmons", "M. Osei", "J. Kowalski", "L. Ferreira"]

COLUMNS = [
    "record_id", "customer_id", "customer_name", "industry", "invoice_id",
    "invoice_date", "due_date", "credit_terms", "invoice_amount_usd",
    "amount_paid_usd", "previous_late_payments_12mo", "ar_rep_assigned",
    "account_manager",
]


def build_rows() -> list[dict]:
    rng = random.Random(SEED)
    rows: list[dict] = []
    next_id = 60001

    def new_row(days_overdue_target: int, paid: bool, credit_days: int = 30):
        nonlocal next_id
        cust_id, cust_name, industry = rng.choice(CUSTOMERS)
        due_date = REFERENCE_DATE - timedelta(days=days_overdue_target)
        invoice_date = due_date - timedelta(days=credit_days)
        amount = rng.choice([3500, 5200, 7800, 9200, 12400, 15600, 18900, 23800])
        amount = round(amount * rng.uniform(0.9, 1.1), 2)
        paid_amount = amount if paid else 0.0
        row = {
            "record_id": f"DUN-{next_id}",
            "customer_id": cust_id,
            "customer_name": cust_name,
            "industry": industry,
            "invoice_id": f"INV-{next_id + 140000}",
            "invoice_date": invoice_date.isoformat(),
            "due_date": due_date.isoformat(),
            "credit_terms": f"Net {credit_days}",
            "invoice_amount_usd": amount,
            "amount_paid_usd": paid_amount,
            "previous_late_payments_12mo": rng.choice([0, 0, 1, 1, 2, 3, 4]),
            "ar_rep_assigned": rng.choice(AR_REPS),
            "account_manager": rng.choice(ACCOUNT_MANAGERS),
        }
        next_id += 1
        return row

    # 8 paid on time (due date already passed or upcoming, fully paid either way)
    for days in [-10, -5, 0, 3, 8, 15, 25, 40]:
        rows.append(new_row(days, paid=True))

    # 6 not yet due
    for days in [-45, -30, -20, -14, -7, -2]:
        rows.append(new_row(days, paid=False))

    # 8 Stage 1 (1-10 days overdue)
    for days in [1, 2, 3, 4, 5, 6, 8, 10]:
        rows.append(new_row(days, paid=False))

    # 8 Stage 2 (11-30 days overdue)
    for days in [11, 14, 16, 19, 22, 24, 27, 30]:
        rows.append(new_row(days, paid=False))

    # 6 Stage 3 (31-60 days overdue)
    for days in [32, 38, 44, 50, 55, 60]:
        rows.append(new_row(days, paid=False))

    # 4 Final Escalation (>60 days overdue)
    for days in [65, 75, 90, 120]:
        rows.append(new_row(days, paid=False))

    rng.shuffle(rows)
    for i, row in enumerate(rows, start=1):
        row["record_id"] = f"DUN-{60000 + i}"
    return rows


def main() -> None:
    rows = build_rows()
    with OUT_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {OUT_PATH}")


if __name__ == "__main__":
    main()
