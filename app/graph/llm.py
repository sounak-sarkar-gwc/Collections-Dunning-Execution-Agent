"""
Groq-backed narration step (LangChain + LangGraph) for AG-006.

Scope of the LLM's job, deliberately narrow: turn ALREADY-DECIDED facts
(dunning stage, days overdue, outstanding balance) into one short staged
collections message. The LLM never decides the dunning stage, the risk
score, or the escalation -- that's all app/core/decision.py. Its output is
guardrail-checked to reject any number or date it wasn't given.

If GROQ_API_KEY is unset, the Groq call errors out, or the guardrail
rejects the output twice, the caller falls back to the deterministic
template already computed in DunningResult.template_message.
"""
from __future__ import annotations

import logging

from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import Settings
from app.core.decision import AccountRecord, DunningResult
from app.exceptions import GroqUnavailableError
from app.guardrails.validators import (
    DunningGuardContext,
    GuardrailValidationError,
    validate_dunning_text,
)

logger = logging.getLogger("ag006.llm")

_SYSTEM_PROMPT = (
    "You are a collections communications assistant for a B2B SaaS billing system, "
    "writing a SHORT staged dunning message about an overdue invoice.\n"
    "You will be given pre-decided facts: the dunning stage, days overdue (or that "
    "the invoice is paid / not yet due), and the outstanding balance.\n"
    "Rules you MUST follow:\n"
    "1. Use ONLY the facts given to you. Never invent, calculate, or restate a "
    "different number, date, or invoice id.\n"
    "2. Write 1-2 short plain sentences, no preamble, no markdown, no disclaimers.\n"
    "3. Match the tone to the stage: Stage 1 is a friendly reminder, Stage 2 is firmer, "
    "Stage 3 is a final notice, Final Escalation is a factual note to an internal AR "
    "rep (not the customer) that the account needs a collections decision. Never "
    "threaten specific legal action or make a promise the facts don't support.\n"
    "4. Keep it under 350 characters."
)


def build_llm(settings: Settings):
    if not settings.groq_enabled:
        return None
    try:
        from langchain_groq import ChatGroq
    except ImportError:
        logger.warning("langchain-groq not installed; narration will use templates only.")
        return None

    return ChatGroq(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        temperature=0.0,
        timeout=settings.groq_timeout_seconds,
        max_retries=0,
    )


def _record_number_suffix(record_id: str) -> float | None:
    digits = "".join(ch for ch in record_id if ch.isdigit())
    return float(digits) if digits else None


def _build_user_prompt(account: AccountRecord, result: DunningResult) -> str:
    return (
        f"record_id = {account.record_id}\n"
        f"customer_name = {account.customer_name}\n"
        f"invoice_id = {account.invoice_id}\n"
        f"dunning_stage = {result.dunning_stage}\n"
        f"payment_status = {result.payment_status}\n"
        f"days_overdue = {result.days_overdue}\n"
        f"outstanding_balance_usd = {result.outstanding_balance_usd:.2f}\n"
        f"agent_decision = {result.agent_decision}\n\n"
        "Write the dunning message now."
    )


@retry(
    reraise=True,
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
    retry=retry_if_exception_type(Exception),
)
def _invoke_llm(llm, messages) -> str:
    result = llm.invoke(messages)
    content = getattr(result, "content", None)
    if not content or not isinstance(content, str):
        raise GroqUnavailableError("Groq returned an empty/non-text response.")
    return content.strip()


def narrate_dunning_message(
    llm,
    account: AccountRecord,
    result: DunningResult,
) -> tuple[str, str]:
    """Returns (message, source) where source is 'groq_llm' or 'template'.
    Never raises -- any failure degrades to the deterministic template.
    """
    if llm is None:
        return result.template_message, "template"

    from langchain_core.messages import HumanMessage, SystemMessage

    allowed_numbers: list[float] = [result.outstanding_balance_usd, float(result.days_overdue)]
    # The prompt hands the LLM both record_id and invoice_id to reference by
    # name (e.g. "invoice INV-200010 is 45 days overdue") -- both IDs'
    # embedded digits need to be allowlisted, or the guardrail would wrongly
    # flag a legitimately-quoted ID as a fabricated number.
    for identifier in (account.record_id, account.invoice_id):
        number = _record_number_suffix(identifier)
        if number is not None:
            allowed_numbers.append(number)

    ctx = DunningGuardContext(allowed_numbers=allowed_numbers, allowed_dates=[])
    user_prompt = _build_user_prompt(account, result)
    messages = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=user_prompt)]

    for attempt in range(2):  # initial attempt + 1 corrective retry
        try:
            text = _invoke_llm(llm, messages)
        except Exception as exc:  # noqa: BLE001 - any Groq/network failure degrades gracefully
            logger.warning(
                "Groq narration call failed for %s (%s); falling back to template.",
                account.record_id,
                exc,
            )
            return result.template_message, "template"

        try:
            validate_dunning_text(text, ctx)
            return text, "groq_llm"
        except GuardrailValidationError as exc:
            logger.warning(
                "Groq narration for %s failed guardrail check (attempt %d): %s",
                account.record_id,
                attempt + 1,
                exc,
            )
            messages.append(
                HumanMessage(
                    content=(
                        f"That response was rejected: {exc}. "
                        "Rewrite as 1-2 compliant sentences using only the facts given."
                    )
                )
            )

    logger.warning(
        "Groq narration for %s failed guardrail checks twice; falling back to template.",
        account.record_id,
    )
    return result.template_message, "template"
