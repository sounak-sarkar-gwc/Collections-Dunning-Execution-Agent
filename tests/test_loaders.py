from pathlib import Path

import pytest

from app.exceptions import DataValidationError
from app.storage.loaders import load_accounts_csv

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "data"


def test_loads_bundled_ar_aging_feed():
    accounts = load_accounts_csv(DATA_DIR / "ar_aging_raw.csv", "AR aging")
    assert len(accounts) == 40


def test_missing_file_raises(tmp_path):
    with pytest.raises(DataValidationError):
        load_accounts_csv(tmp_path / "nope.csv", "AR aging")


def test_missing_due_date_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "record_id,customer_id,customer_name,industry,invoice_id,invoice_date,due_date,"
        "credit_terms,invoice_amount_usd,amount_paid_usd,previous_late_payments_12mo,"
        "ar_rep_assigned,account_manager\n"
        "DUN-1,CUST-1,Acme,Tech,INV-1,2026-07-01,,Net 30,5000,0,0,D. Osei,K. Simmons\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError):
        load_accounts_csv(bad, "AR aging")


def test_duplicate_record_id_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "record_id,customer_id,customer_name,industry,invoice_id,invoice_date,due_date,"
        "credit_terms,invoice_amount_usd,amount_paid_usd,previous_late_payments_12mo,"
        "ar_rep_assigned,account_manager\n"
        "DUN-1,CUST-1,Acme,Tech,INV-1,2026-07-01,2026-07-31,Net 30,5000,0,0,D. Osei,K. Simmons\n"
        "DUN-1,CUST-2,Acme2,Tech,INV-2,2026-07-01,2026-07-31,Net 30,3000,0,0,D. Osei,K. Simmons\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError):
        load_accounts_csv(bad, "AR aging")


def test_invalid_date_format_raises(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "record_id,customer_id,customer_name,industry,invoice_id,invoice_date,due_date,"
        "credit_terms,invoice_amount_usd,amount_paid_usd,previous_late_payments_12mo,"
        "ar_rep_assigned,account_manager\n"
        "DUN-1,CUST-1,Acme,Tech,INV-1,2026-07-01,07/31/2026,Net 30,5000,0,0,D. Osei,K. Simmons\n",
        encoding="utf-8",
    )
    with pytest.raises(DataValidationError):
        load_accounts_csv(bad, "AR aging")
