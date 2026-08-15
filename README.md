# RevGuard AG-006 — Collections & Dunning Execution Agent

A FastAPI service that reads the AR aging report, determines each account's
dunning stage from days overdue, computes a numeric risk score, and
escalates unresolved final-stage accounts to an AR rep for a human
collections decision — every other stage runs automatically. Built with
**LangGraph** (pipeline orchestration), **Groq** via **LangChain** (writes
the staged dunning message only — never decides the stage or risk score),
and **FastAPI**.

This document is for the **fullstack team** wiring a frontend (e.g. the
RevGuard dashboard's Collections & Dunning Kanban board) to this service.
For the deeper "how the rule engine and guardrails actually work" writeup,
see [`ARCHITECTURE.md`](ARCHITECTURE.md).

Sixth agent in the RevGuard suite — sibling to
[`ag001_dedup_agent`](../ag001_dedup_agent) (port 8001),
[`ag002_activation_agent`](../ag002_activation_agent) (port 8002), and
[`ag003_contract_lifecycle_agent`](../ag003_contract_lifecycle_agent) (port
8003). AG-004, AG-005, and AG-007 live in a separate sibling repo
(`hackathon_week_2`) with a different implementation team's Layer 1/2/3
convention — this agent follows this project's own established pattern
instead, matching AG-001–003.

---

## 1. Quick start (local)

Requires **Python 3.11**.

```bash
git clone <this-repo-url>
cd ag006_collections_dunning_agent

python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
cp .env.example .env             # then add your own GROQ_API_KEY (optional, see below)

python run.py                    # serves on http://localhost:8006
```

On startup it automatically runs the pipeline once over the bundled sample
data (`app/data/ar_aging_raw.csv`), so `GET /api/v1/collections/accounts`
returns data immediately.

**Heads up on startup time with Groq enabled:** same caveat as AG-002/003 —
the seed run narrates all 40 accounts through Groq sequentially, which can
trip the free tier's rate limit and take ~60–90 seconds before the server
accepts requests (it always finishes; rate-limited calls just fall back to
the template). Without `GROQ_API_KEY`, startup is near-instant.

Interactive OpenAPI/Swagger docs: **http://localhost:8006/docs**

### Environment variables

| Variable | Default | Notes |
|---|---|---|
| `GROQ_API_KEY` | *(empty)* | Optional. Without it, every `dunning_message` comes from a deterministic template — check `reason_source` on a record. |
| `GROQ_MODEL` | `llama-3.1-8b-instant` | |
| `AG006_STAGE1_MAX_DAYS` | `10` | Days overdue at/under this → Stage 1. |
| `AG006_STAGE2_MAX_DAYS` | `30` | Days overdue at/under this (and over stage 1) → Stage 2. |
| `AG006_STAGE3_MAX_DAYS` | `60` | Days overdue at/under this (and over stage 2) → Stage 3; anything past it → Final Escalation. |
| `AG006_AR_AGING_CSV` | `app/data/ar_aging_raw.csv` | Bundled sample data. |
| `CORS_ORIGINS` | `*` | **Set this to your frontend's real origin(s) before deploying.** |
| `API_HOST` / `API_PORT` | `0.0.0.0` / `8006` | AG-001/002/003 use 8001/8002/8003 — keep all on separate ports if running together. |

---

## 2. Integration guide

### Base URL & auth

Local dev: `http://localhost:8006`. **No authentication layer yet** — POC
only, same caveat as the sibling agents.

### Error contract

Same shape across the whole suite:

```json
{
  "error": "record_not_found",
  "detail": "No account with record_id='DUN-99999'",
  "request_id": "8a12cb7f-3ada-48f4-ae32-215d0af3af4a"
}
```

| HTTP status | `error` value | When |
|---|---|---|
| 400 | `data_validation_error` | Bad/malformed AR aging CSV on upload |
| 404 | `record_not_found` | Unknown `record_id` |
| 409 | `invalid_action_state` | `/resolve` attempted on an account that isn't at `Final Escalation` |
| 422 | `request_validation_error` | Request body failed schema validation |
| 502 | `pipeline_execution_error` | The LangGraph pipeline itself failed |
| 500 | `internal_server_error` | Unexpected error (logged with `request_id`) |

### Endpoints

#### `GET /health`
```json
{ "status": "ok", "groq_narration_enabled": true, "stage1_max_days": 10, "stage2_max_days": 30, "stage3_max_days": 60 }
```

#### `GET /api/v1/collections/accounts`
The Kanban board's data source. Optional filters:
`?dunning_stage=Stage 3 - Final Notice`, `?escalation_flag=true`.

```json
{
  "record_id": "DUN-60004",
  "run_date": "2026-08-16",
  "customer_id": "CUST-40009",
  "customer_name": "Fairmont Property Group",
  "industry": "Real Estate",
  "invoice_id": "INV-200040",
  "invoice_date": "2026-03-19",
  "due_date": "2026-04-18",
  "credit_terms": "Net 30",
  "invoice_amount_usd": 9816.16,
  "amount_paid_usd": 0.0,
  "outstanding_balance_usd": 9816.16,
  "days_overdue": 120,
  "dunning_stage": "Final Escalation",
  "payment_status": "Open - Overdue",
  "communication_count": 1,
  "last_communication_date": "2026-08-16",
  "last_communication_channel": "Certified Letter",
  "previous_late_payments_12mo": 2,
  "risk_score": 100,
  "escalation_flag": true,
  "escalated_to": "AR Rep / Legal Review",
  "ar_rep_assigned": "Tom Baxter",
  "account_manager": "K. Simmons",
  "agent_decision": "Escalate - Final Notice Unresolved",
  "next_action": "Awaiting AR Rep Decision",
  "dunning_message": "Fairmont Property Group, invoice INV-200040 is 120 days overdue with an outstanding balance of $9,816.16.",
  "audit_trail_id": "AUD-D8004",
  "reason_source": "groq_llm"
}
```

`dunning_stage` is one of `N/A` (paid or not yet due — see `payment_status`
for which), `Stage 1 - Friendly Reminder`, `Stage 2 - Firm Reminder`,
`Stage 3 - Final Notice`, or `Final Escalation`. `risk_score` (0–100) scales
with days overdue, the account's prior-year late-payment count, and
outstanding exposure — see ARCHITECTURE.md for the exact formula.

#### `GET /api/v1/collections/accounts/{record_id}`
Same shape as above. 404 if unknown.

#### `POST /api/v1/collections/accounts/{record_id}/log-communication`
An AR rep manually logging an ad-hoc communication (e.g. a phone call made
outside the automated cadence) — **valid at any dunning stage**, unlike
`/resolve`.

```json
{ "channel": "Phone", "logged_by": "D. Osei", "note": "Left voicemail, no callback yet." }
```

#### `POST /api/v1/collections/accounts/{record_id}/resolve`
The collections decision on an account that's reached Final Escalation —
**only valid when `dunning_stage === "Final Escalation"`** (409 otherwise —
matches the wireframe's HITL scope of "final-stage escalation only", every
earlier stage runs on its own).

```json
{ "decision": "Write Off", "resolver": "R. Patel (Finance)", "note": "Customer unresponsive after 4 months, writing off." }
```
`decision` is one of `"Escalate to Legal"`, `"Assign Payment Plan"`,
`"Write Off"`, or `"Closed - Recovered"`. Response is the updated account
record.

#### `GET /api/v1/collections/meta/audit`
Every log-communication and resolve action, oldest first.

#### `GET /api/v1/collections/meta/summary`
KPI tiles for a dashboard header:
```json
{ "accounts_processed": 40, "current_dso_days": 23.1, "collection_rate_pct": 23.1, "total_outstanding_usd": 357288.54, "final_escalation_count": 4, "stage_counts": { "N/A": 14, "Stage 1 - Friendly Reminder": 8, "Stage 2 - Firm Reminder": 8, "Stage 3 - Final Notice": 6, "Final Escalation": 4 } }
```

#### `POST /api/v1/collections/run`
Re-runs the whole pipeline over the bundled data and replaces the store.
Body optional: `{ "use_llm_narration": true, "stage1_max_days": 10, "stage2_max_days": 30, "stage3_max_days": 60 }`.

#### `POST /api/v1/collections/upload`
`multipart/form-data` with one file, `ar_aging_file` — same columns as
`app/data/ar_aging_raw.csv`. Optional query param `?use_llm_narration=false`.

#### `GET /api/v1/collections/meta/export.csv`
`text/plain` CSV of the current store, matching the AG-006 column layout.

A ready-to-import Postman collection covering every endpoint (including the
404/409/422 error demos) is in
[`postman/AG-006_Collections_Dunning_Agent.postman_collection.json`](postman/AG-006_Collections_Dunning_Agent.postman_collection.json).

### Wiring this into the RevGuard dashboard (worked example)

The wireframe's AG-006 page is a Kanban board (one column per dunning
stage), not a flat table — the field mapping is the same idea as the other
agents, just grouped by stage client-side:

```js
const API_BASE = "http://localhost:8006";

async function loadKanbanFromApi() {
  const res = await fetch(`${API_BASE}/api/v1/collections/accounts`);
  if (!res.ok) { const err = await res.json(); toast(`Failed to load: ${err.detail}`); return; }
  const records = await res.json();

  const columns = {
    "Stage 1 - Friendly Reminder": [],
    "Stage 2 - Firm Reminder": [],
    "Stage 3 - Final Notice": [],
    "Final Escalation": [],
  };
  for (const r of records) {
    if (columns[r.dunning_stage]) {
      columns[r.dunning_stage].push({
        id: r.record_id,
        cust: r.customer_name,
        amt: r.outstanding_balance_usd,
        days: r.days_overdue,
        risk: r.risk_score,
        rep: r.ar_rep_assigned,
        message: r.dunning_message,
      });
    }
  }
  renderKanban(columns); // existing render function needs no changes
}

loadKanbanFromApi();

// Final Escalation card's resolution modal
async function resolveAccount(recordId, decision, resolver, note) {
  const res = await fetch(`${API_BASE}/api/v1/collections/accounts/${recordId}/resolve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision, resolver, note }),
  });
  if (!res.ok) { const err = await res.json(); toast(`Failed: ${err.detail}`); return; } // e.g. 409 if not Final Escalation
  toast(`${recordId} resolved: ${decision}.`);
  await loadKanbanFromApi();
}
```

---

## 3. Testing

```bash
python -m pytest       # 38 tests: the rule engine (stage buckets incl.
                        # exact boundary days, risk-score scaling, channel
                        # escalation, communication-count logic), CSV loader
                        # validation, guardrails (incl. comma-grouped dollar
                        # amounts and an ID-embedded-in-two-different-fields
                        # regression test), and the full API surface incl.
                        # both HITL action flows
```

## 4. Project structure

```
app/
  config.py         Settings (env vars)
  core/              Deterministic engine — no LLM here
    decision.py         Stage buckets + risk-score formula + channel escalation
    ids.py                Audit-trail ID generation
  graph/             LangGraph pipeline + the one Groq-touching node
  guardrails/        Rejects any message citing a fabricated number/date
                     (incl. comma-grouped dollar amounts)
  models/schemas.py  Pydantic request/response contracts
  storage/           CSV ingestion + in-memory account/audit store
  routers/           FastAPI endpoints
  main.py            App wiring, CORS, global error handlers
scripts/
  generate_sample_accounts.py   Reproducible generator for the bundled sample data
tests/               pytest suite
postman/             Importable Postman collection
samples/             Example output for reference
```

## 5. Known limitations

- In-memory store — restarting the process resets to the startup seed run.
- No auth layer yet.
- **DSO is a simplified proxy**, not the textbook formula: it uses
  `(total outstanding / total invoiced in the batch) × 30 days` as a stand-in
  for average credit terms, because the bundled dataset doesn't carry a full
  sales-ledger history to compute a proper trailing-period DSO. Good enough
  to show the KPI tile move in the right direction; don't treat it as a
  real finance metric without revisiting the formula against your actual
  AR ledger.
- Day counts are computed against the real current date at evaluation
  time — the bundled sample data's stage distribution was designed around
  a specific reference date (see ARCHITECTURE.md) and will drift slowly as
  real time passes, same as any real collections monitor.
