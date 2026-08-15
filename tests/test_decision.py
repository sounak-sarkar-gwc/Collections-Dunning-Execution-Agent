from datetime import date, timedelta

from app.core.decision import AccountRecord, evaluate_account

TODAY = date(2026, 8, 16)


def _account(**overrides) -> AccountRecord:
    base = dict(
        record_id="DUN-1",
        customer_id="CUST-1",
        customer_name="Acme Co",
        industry="Technology",
        invoice_id="INV-1",
        invoice_date="2026-07-01",
        due_date="2026-07-31",
        credit_terms="Net 30",
        invoice_amount_usd=5000.0,
        amount_paid_usd=0.0,
        previous_late_payments_12mo=0,
        ar_rep_assigned="D. Osei",
        account_manager="K. Simmons",
    )
    base.update(overrides)
    return AccountRecord(**base)


def test_paid_account_needs_no_action():
    account = _account(amount_paid_usd=5000.0, due_date=(TODAY - timedelta(days=10)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.payment_status == "Paid"
    assert result.dunning_stage == "N/A"
    assert result.agent_decision == "No Action - Paid on Time"
    assert result.escalation_flag is False


def test_not_yet_due_needs_no_action():
    account = _account(due_date=(TODAY + timedelta(days=10)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.payment_status == "Open - Not Due"
    assert result.dunning_stage == "N/A"
    assert result.agent_decision == "No Action - Not Yet Due"


def test_stage1_within_10_days():
    account = _account(due_date=(TODAY - timedelta(days=5)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.days_overdue == 5
    assert result.dunning_stage == "Stage 1 - Friendly Reminder"
    assert result.agent_decision == "Send Stage 1 Friendly Reminder"
    assert result.escalation_flag is False


def test_stage2_11_to_30_days():
    account = _account(due_date=(TODAY - timedelta(days=20)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.dunning_stage == "Stage 2 - Firm Reminder"


def test_stage3_31_to_60_days():
    account = _account(due_date=(TODAY - timedelta(days=45)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.dunning_stage == "Stage 3 - Final Notice"


def test_final_escalation_over_60_days():
    account = _account(due_date=(TODAY - timedelta(days=90)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.dunning_stage == "Final Escalation"
    assert result.escalation_flag is True
    assert result.escalated_to == "AR Rep / Legal Review"
    assert result.agent_decision == "Escalate - Final Notice Unresolved"
    assert result.next_action == "Awaiting AR Rep Decision"


def test_boundary_exactly_10_days_is_stage1():
    account = _account(due_date=(TODAY - timedelta(days=10)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.dunning_stage == "Stage 1 - Friendly Reminder"


def test_boundary_exactly_11_days_is_stage2():
    account = _account(due_date=(TODAY - timedelta(days=11)).isoformat())
    result = evaluate_account(account, TODAY)
    assert result.dunning_stage == "Stage 2 - Firm Reminder"


def test_risk_score_increases_with_overdue_days_and_repeat_offenses():
    low = evaluate_account(_account(due_date=(TODAY - timedelta(days=5)).isoformat(), previous_late_payments_12mo=0), TODAY)
    high = evaluate_account(_account(due_date=(TODAY - timedelta(days=5)).isoformat(), previous_late_payments_12mo=4), TODAY)
    assert high.risk_score > low.risk_score
    assert 0 <= low.risk_score <= 100
    assert 0 <= high.risk_score <= 100


def test_risk_score_is_deterministic():
    a = _account(due_date=(TODAY - timedelta(days=45)).isoformat(), previous_late_payments_12mo=2)
    r1 = evaluate_account(a, TODAY)
    r2 = evaluate_account(a, TODAY)
    assert r1.risk_score == r2.risk_score


def test_communication_count_increments_on_new_stage_action():
    account = _account(due_date=(TODAY - timedelta(days=5)).isoformat(), communication_count=2)
    result = evaluate_account(account, TODAY)
    assert result.new_communication_count == 3
    assert result.new_last_communication_date == TODAY.isoformat()
    assert result.new_last_communication_channel == "Email"


def test_communication_count_unchanged_when_paid():
    account = _account(
        amount_paid_usd=5000.0,
        due_date=(TODAY - timedelta(days=5)).isoformat(),
        communication_count=2,
        last_communication_date="2026-08-01",
        last_communication_channel="Email",
    )
    result = evaluate_account(account, TODAY)
    assert result.new_communication_count == 2
    assert result.new_last_communication_date == "2026-08-01"


def test_channel_escalates_by_stage():
    s1 = evaluate_account(_account(due_date=(TODAY - timedelta(days=5)).isoformat()), TODAY)
    s2 = evaluate_account(_account(due_date=(TODAY - timedelta(days=20)).isoformat()), TODAY)
    s3 = evaluate_account(_account(due_date=(TODAY - timedelta(days=45)).isoformat()), TODAY)
    final = evaluate_account(_account(due_date=(TODAY - timedelta(days=90)).isoformat()), TODAY)
    assert s1.new_last_communication_channel == "Email"
    assert s2.new_last_communication_channel == "Email + Phone"
    assert s3.new_last_communication_channel == "Phone + Certified Letter"
    assert final.new_last_communication_channel == "Certified Letter"


def test_custom_thresholds_are_respected():
    account = _account(due_date=(TODAY - timedelta(days=15)).isoformat())
    result = evaluate_account(account, TODAY, stage1_max_days=20, stage2_max_days=40, stage3_max_days=80)
    assert result.dunning_stage == "Stage 1 - Friendly Reminder"  # 15 <= 20 under custom thresholds
