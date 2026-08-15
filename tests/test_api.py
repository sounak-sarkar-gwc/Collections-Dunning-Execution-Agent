import io

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
client.__enter__()  # forces the lifespan (startup seed run) to execute for the whole test module


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_accounts_seeded_on_startup():
    resp = client.get("/api/v1/collections/accounts")
    assert resp.status_code == 200
    accounts = resp.json()
    assert len(accounts) == 40


def test_summary_counts_match_dataset_design():
    summary = client.get("/api/v1/collections/meta/summary").json()
    assert summary["accounts_processed"] == 40
    assert summary["final_escalation_count"] == 4
    assert summary["stage_counts"]["Final Escalation"] == 4
    assert summary["stage_counts"]["Stage 1 - Friendly Reminder"] == 8
    assert summary["stage_counts"]["Stage 2 - Firm Reminder"] == 8
    assert summary["stage_counts"]["Stage 3 - Final Notice"] == 6
    assert summary["stage_counts"]["N/A"] == 14  # 8 paid + 6 not-yet-due


def test_get_unknown_account_returns_404():
    resp = client.get("/api/v1/collections/accounts/DUN-DOES-NOT-EXIST")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"] == "record_not_found"
    assert "request_id" in body


def test_filter_by_dunning_stage():
    stage3 = client.get("/api/v1/collections/accounts?dunning_stage=Stage 3 - Final Notice").json()
    assert len(stage3) == 6
    for r in stage3:
        assert r["dunning_stage"] == "Stage 3 - Final Notice"


def test_filter_by_escalation_flag():
    escalated = client.get("/api/v1/collections/accounts?escalation_flag=true").json()
    assert len(escalated) == 4
    for r in escalated:
        assert r["escalation_flag"] is True


def test_log_communication_works_at_any_stage():
    accounts = client.get("/api/v1/collections/accounts?dunning_stage=Stage 1 - Friendly Reminder").json()
    target = accounts[0]
    before_count = target["communication_count"]

    resp = client.post(
        f"/api/v1/collections/accounts/{target['record_id']}/log-communication",
        json={"channel": "Phone", "logged_by": "D. Osei", "note": "Called customer, left voicemail."},
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["communication_count"] == before_count + 1
    assert updated["last_communication_channel"] == "Phone"


def test_resolve_wrong_state_returns_409():
    accounts = client.get("/api/v1/collections/accounts?dunning_stage=Stage 1 - Friendly Reminder").json()
    target = accounts[0]
    resp = client.post(
        f"/api/v1/collections/accounts/{target['record_id']}/resolve",
        json={"decision": "Write Off", "resolver": "Test AR"},
    )
    assert resp.status_code == 409
    assert resp.json()["error"] == "invalid_action_state"


def test_resolve_final_escalation_write_off():
    accounts = client.get("/api/v1/collections/accounts?escalation_flag=true").json()
    target = accounts[0]

    resp = client.post(
        f"/api/v1/collections/accounts/{target['record_id']}/resolve",
        json={"decision": "Write Off", "resolver": "R. Patel (Finance)", "note": "Uncollectible, writing off."},
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["payment_status"] == "Written Off"
    assert updated["escalation_flag"] is False

    audit = client.get("/api/v1/collections/meta/audit").json()
    entry = next(a for a in audit if a["record_id"] == target["record_id"])
    # Regression check: the enum's raw repr ("ResolutionDecisionEnum.write_off")
    # must never leak into a human-facing audit action string.
    assert "ResolutionDecisionEnum" not in entry["action"]
    assert "Write Off" in entry["action"]


def test_resolve_final_escalation_closed_recovered():
    accounts = client.get("/api/v1/collections/accounts?escalation_flag=true").json()
    target = next(a for a in accounts if a["payment_status"] != "Written Off")

    resp = client.post(
        f"/api/v1/collections/accounts/{target['record_id']}/resolve",
        json={"decision": "Closed - Recovered", "resolver": "R. Patel (Finance)"},
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["payment_status"] == "Paid"
    assert updated["outstanding_balance_usd"] == 0.0


def test_upload_rejects_bad_csv():
    bad_csv = b"not,a,valid,csv\n1,2,3\n"
    files = {"ar_aging_file": ("bad.csv", io.BytesIO(bad_csv), "text/csv")}
    resp = client.post("/api/v1/collections/upload", files=files)
    assert resp.status_code == 400
    assert resp.json()["error"] == "data_validation_error"


def test_export_csv_has_header_and_rows():
    resp = client.get("/api/v1/collections/meta/export.csv")
    assert resp.status_code == 200
    lines = resp.text.strip().splitlines()
    assert lines[0].startswith("record_id,run_date")
    assert len(lines) > 1
