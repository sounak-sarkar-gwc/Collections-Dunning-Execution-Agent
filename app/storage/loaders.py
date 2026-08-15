"""CSV ingestion for the raw AR aging feed, with schema validation.

Guardrail boundary: nothing downstream should ever see a blank record_id, a
non-numeric amount, or an unparseable date -- that gets rejected here, at
the edge, before any rule evaluation runs.
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path

import pandas as pd

from app.core.decision import AccountRecord
from app.exceptions import DataValidationError

REQUIRED_COLUMNS = [
    "record_id",
    "customer_id",
    "customer_name",
    "industry",
    "invoice_id",
    "invoice_date",
    "due_date",
    "credit_terms",
    "invoice_amount_usd",
    "amount_paid_usd",
    "previous_late_payments_12mo",
    "ar_rep_assigned",
    "account_manager",
]

OPTIONAL_COLUMNS = ["communication_count", "last_communication_date", "last_communication_channel"]


def _parse_date_or_raise(value: str, label: str, source_label: str) -> None:
    if not value:
        return
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise DataValidationError(f"{source_label}: {label} {value!r} is not a valid YYYY-MM-DD date.") from exc


def _dataframe_to_records(df: pd.DataFrame, source_label: str) -> list[AccountRecord]:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise DataValidationError(
            f"{source_label}: missing required column(s) {missing}. Found {list(df.columns)}."
        )

    df = df.fillna("")
    for col in OPTIONAL_COLUMNS:
        if col not in df.columns:
            df[col] = ""

    for col in REQUIRED_COLUMNS + OPTIONAL_COLUMNS:
        df[col] = df[col].astype(str).str.strip()

    blank_id_mask = df["record_id"] == ""
    if blank_id_mask.any():
        bad_rows = (df.index[blank_id_mask] + 2).tolist()
        raise DataValidationError(f"{source_label}: blank record_id at row(s) {bad_rows}.")

    dupes = df["record_id"][df["record_id"].duplicated()].unique().tolist()
    if dupes:
        raise DataValidationError(f"{source_label}: duplicate record_id value(s): {dupes}.")

    records: list[AccountRecord] = []
    for _, row in df.iterrows():
        rid = row["record_id"]

        if not row["customer_id"] or not row["customer_name"] or not row["invoice_id"]:
            raise DataValidationError(f"{source_label}: {rid} is missing customer_id/customer_name/invoice_id.")

        _parse_date_or_raise(row["invoice_date"], "invoice_date", f"{source_label} ({rid})")
        _parse_date_or_raise(row["due_date"], "due_date", f"{source_label} ({rid})")
        _parse_date_or_raise(row["last_communication_date"], "last_communication_date", f"{source_label} ({rid})")
        if not row["due_date"]:
            raise DataValidationError(f"{source_label}: {rid} is missing due_date.")

        try:
            invoice_amount = float(row["invoice_amount_usd"]) if row["invoice_amount_usd"] else 0.0
            amount_paid = float(row["amount_paid_usd"]) if row["amount_paid_usd"] else 0.0
        except ValueError as exc:
            raise DataValidationError(f"{source_label}: {rid} has a non-numeric amount field.") from exc

        try:
            prior_late = int(float(row["previous_late_payments_12mo"])) if row["previous_late_payments_12mo"] else 0
            if prior_late < 0:
                raise ValueError("previous_late_payments_12mo must be non-negative")
        except ValueError as exc:
            raise DataValidationError(
                f"{source_label}: {rid} has an invalid previous_late_payments_12mo "
                f"{row['previous_late_payments_12mo']!r}."
            ) from exc

        try:
            comm_count = int(float(row["communication_count"])) if row["communication_count"] else 0
        except ValueError as exc:
            raise DataValidationError(
                f"{source_label}: {rid} has an invalid communication_count {row['communication_count']!r}."
            ) from exc

        records.append(
            AccountRecord(
                record_id=rid,
                customer_id=row["customer_id"],
                customer_name=row["customer_name"],
                industry=row["industry"],
                invoice_id=row["invoice_id"],
                invoice_date=row["invoice_date"],
                due_date=row["due_date"],
                credit_terms=row["credit_terms"],
                invoice_amount_usd=invoice_amount,
                amount_paid_usd=amount_paid,
                previous_late_payments_12mo=prior_late,
                ar_rep_assigned=row["ar_rep_assigned"],
                account_manager=row["account_manager"],
                communication_count=comm_count,
                last_communication_date=row["last_communication_date"],
                last_communication_channel=row["last_communication_channel"],
            )
        )
    return records


def load_accounts_csv(path: Path, source_label: str) -> list[AccountRecord]:
    if not path.exists():
        raise DataValidationError(f"{source_label}: file not found at {path}")
    try:
        df = pd.read_csv(path, dtype=str)
    except pd.errors.EmptyDataError as exc:
        raise DataValidationError(f"{source_label}: CSV file is empty.") from exc
    except pd.errors.ParserError as exc:
        raise DataValidationError(f"{source_label}: CSV could not be parsed ({exc}).") from exc

    if df.shape[0] == 0:
        raise DataValidationError(f"{source_label}: CSV has a header but no data rows.")

    return _dataframe_to_records(df, source_label)


def load_accounts_csv_bytes(content: bytes, source_label: str) -> list[AccountRecord]:
    try:
        df = pd.read_csv(io.BytesIO(content), dtype=str)
    except pd.errors.EmptyDataError as exc:
        raise DataValidationError(f"{source_label}: uploaded CSV is empty.") from exc
    except pd.errors.ParserError as exc:
        raise DataValidationError(f"{source_label}: uploaded CSV could not be parsed ({exc}).") from exc
    except UnicodeDecodeError as exc:
        raise DataValidationError(f"{source_label}: uploaded file is not valid UTF-8 text/CSV.") from exc

    if df.shape[0] == 0:
        raise DataValidationError(f"{source_label}: uploaded CSV has a header but no data rows.")

    return _dataframe_to_records(df, source_label)
