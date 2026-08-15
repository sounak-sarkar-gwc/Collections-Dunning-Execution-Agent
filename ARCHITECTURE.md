# AG-006 — Architecture & Design Notes

Deep-dive companion to [`README.md`](README.md). Read this if you're
modifying the rule engine or reviewing why an account's dunning stage or
risk score came out the way it did.

## Design principle: the dunning stage and risk score are computed, never "reasoned"

Every dunning stage, risk score, and escalating communication channel is
decided by plain date arithmetic and weighted arithmetic in
`app/core/decision.py` — days overdue either falls in a bucket or it
doesn't, risk score is a weighted sum of known inputs. None of it is a
judgment call, so none of it goes through an LLM. The one Groq-touching
step (`app/graph/llm.py`) only phrases the staged dunning message around a
decision that's already final, and a guardrail
(`app/guardrails/validators.py`) rejects any generated message that cites a
number or date it wasn't given.

## Rule engine (`app/core/decision.py`)

`evaluate_account(account, today, stage1_max_days=10, stage2_max_days=30, stage3_max_days=60)`
takes `today` as an explicit parameter (not `date.today()` internally) so
tests can pin a reference date and assert exact bucket boundaries. The
FastAPI layer calls it with the real current date by default.

```
Outstanding balance <= 0?
  └─ yes → Paid / "No Action - Paid on Time" / Close Record
Days overdue <= 0 (not yet due)?
  └─ yes → "No Action - Not Yet Due" / Monitor
Otherwise, bucket days_overdue:
  ├─ <= stage1_max_days (10)  → Stage 1 - Friendly Reminder  (channel: Email)
  ├─ <= stage2_max_days (30)  → Stage 2 - Firm Reminder       (channel: Email + Phone)
  ├─ <= stage3_max_days (60)  → Stage 3 - Final Notice        (channel: Phone + Certified Letter)
  └─ >  stage3_max_days       → Final Escalation               (channel: Certified Letter)
                                 -> escalated to AR Rep / Legal Review,
                                    the ONE point in this agent that needs
                                    a human decision (see README's HITL note)
```

### Risk score formula

```
risk_score = clamp(0, 100,
    base_by_stage[stage]                              # 15 / 30 / 50 / 70
  + min(20, days_overdue * 0.25)                       # extra scaling within/past the stage
  + min(15, previous_late_payments_12mo * 5)            # repeat-offender history
  + min(10, outstanding_balance_usd / 5000)             # exposure size
)
```

Paid and not-yet-due accounts get a small flat baseline (5–15) rather than
0, reflecting that even a currently-clean account carries some inherent
risk if it has prior late payments — but nowhere near an actively overdue
account's score. Weights and caps are deliberately simple and documented
here rather than reverse-engineered from an opaque source; there was no
external ground-truth risk formula to match (see "No live source dataset"
below), so this is an original, explainable scoring model, not a fitted one.

### Why the communication channel escalates by stage, not by hash

AG-002/AG-003 use a stable hash of the record id to pick a "random but
reproducible" value where there's no real business rule to derive one
from (e.g. "which contact channel does this customer prefer"). Here there
*is* a real, sensible business rule: collections communications
legitimately escalate in formality and channel as an account ages (a
friendly email first, a phone call once it's firmer, a certified letter
once it's serious) — so the channel is a direct, deterministic function of
the stage, not a hash. Use the more specific rule when one actually exists;
reach for a stable hash only when the alternative is inventing an
arbitrary-but-plausible value with no real signal behind it.

## No live source dataset — the synthetic AR aging feed

Same situation as AG-002/AG-003: no external raw source was provided, so
`scripts/generate_sample_accounts.py` is a **seeded, reproducible**
generator standing in for "the AR aging export". Anchored to a fixed
`REFERENCE_DATE` (2026-08-16) so the seeded `due_date`s land in the
intended day-count buckets *as of that date*.

| Case | Count (of 40) | Design |
|---|---:|---|
| Paid | 8 | `amount_paid_usd == invoice_amount_usd` |
| Not yet due | 6 | `due_date` in the future |
| Stage 1 (1–10 days) | 8 | |
| Stage 2 (11–30 days) | 8 | |
| Stage 3 (31–60 days) | 6 | |
| Final Escalation (>60 days) | 4 | |

Re-running the script (`python scripts/generate_sample_accounts.py`)
reproduces the exact same file. As with the sibling agents, **the pipeline
itself always evaluates against the real current date**, not
`REFERENCE_DATE` — the table above describes the dataset's designed story
as of the reference date; live counts will drift slowly as real time moves
past 2026-08-16, which is correct behavior for a collections monitor, not a
bug.

## Guardrail details (`app/guardrails/validators.py`)

Same two-pass approach proven out across AG-001/002/003: dates matched
against an allowlist and stripped out first (none used here currently —
the dunning message only cites amounts/day-counts/IDs, not dates), then
remaining digit runs checked against an allowed-number list with a
word-boundary guard, and comma-grouped dollar amounts ("$9,816.16") matched
as a single token rather than chopped into fabricated-looking pieces.

One wrinkle specific to this agent: the prompt hands the LLM **two**
different IDs to reference by name — `record_id` (e.g. `DUN-60004`) *and*
`invoice_id` (e.g. `INV-200040`) — and a real generated message naturally
quotes the invoice id, not the record id, since that's what a customer-
facing dunning notice would cite. Both IDs' embedded digits are allowlisted
in `narrate_dunning_message()`, not just one — an earlier version of this
guardrail only allowlisted `record_id` and a genuine test message
referencing the invoice id was caught as a false positive during this
build (see `test_narrate_dunning_message_accepts_valid_llm_output`).

Groq being unreachable, unauthenticated, timing out, or rate-limited (HTTP
429 — expect this on Groq's free tier narrating 40 accounts in a row) all
degrade the same way: log a warning, fall back to the deterministic
template already sitting in `DunningResult.template_message`.
`reason_source` on every record says which path actually produced it.

## Known assumptions / POC limitations

- In-memory store — restarting the API resets to the startup seed run.
- No auth layer.
- DSO is a simplified proxy, not the textbook trailing-period formula — see
  README §5.
- `previous_late_payments_12mo` is treated as a given input fact (as if
  pulled from a real credit-history system), not derived from this batch's
  own data — a real implementation would compute it from actual payment
  history over the trailing 12 months.
- `/resolve`'s four decisions are single-step (no multi-approver workflow),
  same simplification as AG-003's renewal/decommission actions.
