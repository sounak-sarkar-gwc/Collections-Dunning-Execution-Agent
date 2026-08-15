"""
Proves the dunning-message guardrail rejects a hallucinated number/date and
falls back to the deterministic template, without needing a live Groq call.
Includes a regression test for comma-grouped dollar amounts and for digits
embedded in a record id -- the two failure modes proven out (and fixed)
across AG-001/002/003.
"""
from datetime import date, timedelta

from app.core.decision import AccountRecord, evaluate_account
from app.graph.llm import narrate_dunning_message
from app.guardrails.validators import (
    DunningGuardContext,
    GuardrailValidationError,
    validate_dunning_text,
)

TODAY = date(2026, 8, 16)


class _FakeMessage:
    def __init__(self, content: str):
        self.content = content


class _FakeLLM:
    def __init__(self, responses: list[str]):
        self._responses = list(responses)

    def invoke(self, messages):
        return _FakeMessage(self._responses.pop(0))


def _overdue_account_and_result():
    account = AccountRecord(
        record_id="DUN-60010",
        customer_id="CUST-1",
        customer_name="Ironclad Manufacturing",
        industry="Manufacturing",
        invoice_id="INV-200010",
        invoice_date="2026-07-01",
        due_date=(TODAY - timedelta(days=45)).isoformat(),
        credit_terms="Net 30",
        invoice_amount_usd=7800.0,
        amount_paid_usd=0.0,
        previous_late_payments_12mo=1,
        ar_rep_assigned="D. Osei",
        account_manager="K. Simmons",
    )
    result = evaluate_account(account, TODAY)
    return account, result


def test_validator_accepts_comma_grouped_dollar_amount():
    _, result = _overdue_account_and_result()
    ctx = DunningGuardContext(allowed_numbers=[7800.0, 45.0, 60010.0, 200010.0], allowed_dates=[])
    validate_dunning_text(
        "Ironclad Manufacturing's invoice INV-200010 ($7,800.00) is 45 days overdue -- "
        "final notice, please remit payment.",
        ctx,
    )  # should not raise


def test_validator_rejects_fabricated_number():
    ctx = DunningGuardContext(allowed_numbers=[7800.0, 45.0], allowed_dates=[])
    try:
        validate_dunning_text("Your balance of $99,999 is overdue.", ctx)
        assert False, "expected GuardrailValidationError for a fabricated amount"
    except GuardrailValidationError:
        pass


def test_validator_ignores_digits_embedded_in_record_id():
    ctx = DunningGuardContext(allowed_numbers=[7800.0, 45.0, 60010.0], allowed_dates=[])
    validate_dunning_text(
        "Record DUN-60010: $7,800.00 outstanding, 45 days overdue.",
        ctx,
    )  # should not raise


def test_validator_rejects_disallowed_legal_threat_phrase():
    ctx = DunningGuardContext(allowed_numbers=[7800.0, 45.0], allowed_dates=[])
    try:
        validate_dunning_text("Pay now or legal action will be taken immediately.", ctx)
        assert False, "expected GuardrailValidationError for a disallowed phrase"
    except GuardrailValidationError:
        pass


def test_narrate_dunning_message_falls_back_when_llm_hallucinates():
    account, result = _overdue_account_and_result()
    fake_llm = _FakeLLM(
        [
            "Your balance of $99,999 is now 200 days overdue!",
            "Pay the full $50,000 immediately.",
        ]
    )
    text, source = narrate_dunning_message(fake_llm, account, result)
    assert source == "template"
    assert text == result.template_message


def test_narrate_dunning_message_accepts_valid_llm_output():
    account, result = _overdue_account_and_result()
    fake_llm = _FakeLLM([f"Invoice {account.invoice_id} is {result.days_overdue} days overdue ($7,800.00 due)."])
    text, source = narrate_dunning_message(fake_llm, account, result)
    assert source == "groq_llm"
    assert "45" in text


def test_narrate_dunning_message_falls_back_when_llm_call_raises():
    account, result = _overdue_account_and_result()

    class _BrokenLLM:
        def invoke(self, messages):
            raise RuntimeError("simulated Groq outage")

    text, source = narrate_dunning_message(_BrokenLLM(), account, result)
    assert source == "template"
    assert text == result.template_message
