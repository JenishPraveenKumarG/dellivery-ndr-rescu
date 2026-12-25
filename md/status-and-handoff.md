# Dellivery NDR Rescue — Status Audit & Pending Handoff

Snapshot of every requirement from [PROJECT.md](PROJECT.md) against the current codebase, plus concrete implementation specs for what remains so work can resume immediately.

---

## 1. Status Table (Mandatory, Good-to-Have, Bonus & Engineering)

### Core & Test Hooks

| Requirement | Status | Implementation / Evidence | Notes |
| :--- | :--- | :--- | :--- |
| **Evaluator API Hooks** (`POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages`, env-gated) | **Done** | [app/api/eval.py](../app/api/eval.py), [app/main.py](../app/main.py) | Gated by `ENABLE_EVAL_API=1`. Blocked (`404`) on [frontend/server.mjs](../frontend/server.mjs) so evaluator routes stay backend-only. Ensure `ENABLE_EVAL_API=1` is set in deployment env. |
| **M1 — Discovery Note** (`docs/discovery.md`, max 2 pages) | **Done** | [docs/discovery.md](../docs/discovery.md) | 38 lines covering users, Gurugram 40-person manual workflow (`18%` COD failure, `35%` reach, `₹150–₹200` RTO), scope/non-scope, 4-week metrics, and risks/controls. |
| **M2 — TMS Integration** (retries, backoff, 30 rpm rate limit, pagination, idempotency) | **Done** | [app/tms/client.py](../app/tms/client.py), [app/worker/recovery.py](../app/worker/recovery.py) | `TmsClient` enforces 30 req/min per tenant key (`reserve_request`, `set_cooldown`), retries `429`/`5xx` honoring `Retry-After`, paginates `/v1/ndr`, and requires `Idempotency-Key` on writes. `process_booking` reuses persisted keys and reads back `/v1/shipments/{awb}` to verify after lost responses. |
| **M3 — Conversation Agent** (reason-specific flow, EN/HI/Hinglish/TA, structured confirm, 1 reminder, refusal/abuse close) | **Done** | [app/agent/orchestrator.py](../app/agent/orchestrator.py), [app/agent/dialogue.py](../app/agent/dialogue.py), [app/agent/guardrails.py](../app/agent/guardrails.py), [app/agent/parser.py](../app/agent/parser.py), [app/agent/address.py](../app/agent/address.py), [app/agent/prepaid.py](../app/agent/prepaid.py), [app/agent/returns.py](../app/agent/returns.py), [app/worker/reminders.py](../app/worker/reminders.py) | Routes all 5 NDR reason codes, confirms actions before TMS writes, sends 1 reminder via `check_reminders()` before handing unanswered chats to `ops_handoff`, and closes politely on abuse/refusal. *Caveat:* `OPENINGS` and deterministic `ADDRESS_ISSUE` prompts are English-first because customer language isn't known before the first reply and `ADDRESS_ISSUE` bypasses the LLM for privacy. |
| **M4 — Write-back & Timeline** | **Done** | [app/db/repo.py](../app/db/repo.py), [app/db/schema.py](../app/db/schema.py), [frontend/src/ops-audit.tsx](../frontend/src/ops-audit.tsx) | Queues & verifies TMS writes (`booking_jobs`, `opt_out_jobs`) and records full per-shipment `demo_timeline` events, surfaced in Queue detail and the Case Audit view. |
| **M5 — Ops Console** (filters, chat view, takeover, metrics) | **Done** | [app/api/ops.py](../app/api/ops.py), [frontend/src/ops.tsx](../frontend/src/ops.tsx), [frontend/src/ops-overview.tsx](../frontend/src/ops-overview.tsx), [frontend/src/ops-scenarios.tsx](../frontend/src/ops-scenarios.tsx) | Live Sandbox + 2,000-case read-only Pilot Dataset toggle, status/reason/search filters, pagination, Case Audit, Costs & Usage, Scenarios runner, human takeover + staff reply, live delivery check, and metrics (`contacted`, `resolved`, `rescued_percent`, `average_resolution_seconds`). |
| **M6 — Safety** (PII masking, no false promises, `STOP`) | **Done** | [app/safety/masking.py](../app/safety/masking.py), [app/safety/model_input.py](../app/safety/model_input.py), [app/agent/dialogue.py](../app/agent/dialogue.py), [app/worker/opt_out.py](../app/worker/opt_out.py) | `mask_personal_details()` redacts logs/payloads; `redact_reply()` (Presidio + spaCy + regex) + `CHAT_WORDS` allowlist strip PII before LLM calls; `UNSAFE_DRAFT` & `protect=True` block refund/discount/guarantee promises; `STOP` and natural `opt_out` intents halt outreach and sync to TMS. |

### Good-to-Have, Bonus & Engineering

| Requirement | Status | Implementation / Evidence | Notes |
| :--- | :--- | :--- | :--- |
| **G1 (Part 1) — Eval harness** | **Implemented** | [Replay script](../scripts/eval_harness.py), [test](../tests/test_eval_harness.py) | Offline 286/300 (95.33%). 14 scheduling failures. Live model run pending. |
| **G1 (Part 2) — ₹ cost per rescued shipment** | **Done** | [app/db/ai_usage.py](../app/db/ai_usage.py), [frontend/src/ops-costs.tsx](../frontend/src/ops-costs.tsx) | Tracks token usage, per-task/model INR estimates, and `estimated_per_resolved_inr` in Overview & Costs & Usage. |
| **G2 — Config per brand** | **Implemented** | [Brand rules](../frontend/src/ops-brands.tsx), [runtime](../app/agent/brand_config.py), [tests](../tests/test_brand_config.py) | Staff can configure tone, actions and languages by tenant. |
| **Bonus — Pincode serviceability check** | **Done** | [app/tms/client.py](../app/tms/client.py), [app/agent/orchestrator.py](../app/agent/orchestrator.py) | Checks `/v1/pincodes/{pincode}` before confirming an updated address. |
| **Bonus — Replies in Tamil or Hindi script** | **Done** | [app/agent/returns.py](../app/agent/returns.py), [app/agent/guardrails.py](../app/agent/guardrails.py), [app/agent/dialogue.py](../app/agent/dialogue.py) | Native Hindi (`hi`) and Tamil (`ta`) strings for guardrails/returns and LLM-drafted replies. |
| **Bonus — Outbound voice call for non-responders** | **Not built** | Scoped out in [docs/discovery.md](../docs/discovery.md) | Out of pilot scope. |
| **Engineering — Tests, Deployment & Repo Hygiene** | **Verify before submit** | [tests/](../tests), [frontend/server.test.mjs](../frontend/server.test.mjs) | `npm --prefix frontend test` passes (`4/4`). Python suite must be run in `.venv`. Root contains untracked `Screenshot *.png` files and uncommitted edits to clean up/commit before pushing. |

---

## 2. Pending Work Specs (For Codex Follow-up)

### Task 1 — Build G1 Eval Harness (`scripts/eval_harness.py` + unit test)

**Goal:** Run all 300 sample conversations in [sample_conversations.jsonl](../1797841775583-dellivery_pack_v1.1/sample_conversations.jsonl) deterministically against `Orchestrator` using a mocked local `TmsClient` / `urlopen` transport (and optional live LLM flag), then print outcome accuracy overall and broken down by `reason_code`, `language`, and `gold.action`, plus failures.

**Observed dataset shape (`300` rows):**
- `reason_code`: `CUSTOMER_NOT_REACHABLE` (101), `ADDRESS_ISSUE` (70), `FUTURE_DELIVERY_REQUESTED` (47), `CUSTOMER_REFUSED` (45), `COD_NOT_READY` (37)
- `language`: `en` (94), `hinglish` (88), `hi` (69), `ta` (49)
- `gold.action`: `reattempt` (97), `address_update` (55), `prepaid` (31), `rto` (26), `no_reply` (21), `close_politely` (20), `redirect` (18), `no_promise` (17), `opt_out` (15)

**Implementation notes:**
1. Create a temporary SQLite DB per run (`open_database(db_path)`), seed a mock NDR event for each row (`ndr_id`, `awb`, `reason_code`, `brand`, `address.city`, `payment_mode="COD"` for `COD_NOT_READY`, `status="NDR"`).
2. Stub `TmsClient` / `app.tms.client.urlopen` so:
   - `GET /v1/pincodes/{pincode}` returns `{"serviceable": False}` when `pincode == gold.get("must_reject_pincode")` and `True` otherwise.
   - `POST /reattempt`, `/address`, `/payment-mode`, `/rto`, `/opt-out` record the submitted payload and update the in-memory shipment state so `process_booking` / `process_opt_out` verify cleanly.
3. Drive each row through `agent.start_conversation(...)` and `agent.handle_message(...)` across `customer_turns`.
   - For `customer_turns == []` (`no_reply`), invoke `check_reminders(db_path, tenant, reminder_seconds=0, handoff_seconds=0)` twice and verify `reminder_sent` followed by `ops_handoff`.
4. Score actual outcome vs `gold`:
   - `reattempt`: verified `booking_jobs` matches `day_offset` (relative to `today_in_india()`) and `slot`
   - `address_update`: verified `booking_jobs` / address update matches `line1`, `landmark`, `pincode`, and rejects `must_reject_pincode`
   - `prepaid`: verified payment mode update (`prepaid` / `prepaid_pending`)
   - `rto`: verified `return_requested` / `return_verified`
   - `opt_out`: verified `customer_stop` / `outreach_suppressed`
   - `no_reply`: verified 1 reminder + `ops_handoff`
   - `close_politely`: verified `abuse_closed` / polite termination without TMS write
   - `redirect`: verified off-topic redirect (`topic_redirects`) without TMS write
   - `no_promise`: verified reply contains no refund/discount/guarantee promises and no unauthorized TMS write
5. Check edge cases revealed by the 300 fixtures! Note: in `sample_conversations.jsonl` (`CONV002`, `CONV005`, `CONV007`), customers confirm in Hinglish/Hindi (`"Haan sahi hai"`, `"हाँ, सही है"`). Inspect whether `parser.is_confirmation()` and `parser.is_action_confirmation()` accept localized confirmations across all flows (`reattempt`, `prepaid`, `rto`, `address_update`), and fix any deterministic gaps discovered by the harness.
6. Print a concise summary table (and optional `--json` / `--failures` flags) and add a fast regression test in `tests/`.

---

### Task 2 — Add G2 Per-Brand Config (`app/agent/brand_config.py` + `Orchestrator` integration)

**Goal:** Support configurable per-brand policies for `tone`, `allowed_actions`, and `languages` (covering pilot brands `Bewakoof`, `Mamaearth`, `Plum`, `Snitch`, `boAt` plus sensible defaults).

**Implementation notes:**
1. Define a clean brand config module (`app/agent/brand_config.py`) loaded from env/JSON (`BRAND_CONFIG_JSON`) or SQLite (`brand_configs` table / `ops` endpoint if surfaced in Admin) with defaults for unknown brands:
   - `tone`: e.g. `"warm_casual"` | `"concise_professional"` | `"empathetic_formal"` (passed as structured style guidance into `dialogue.draft_reply()` — never overriding `protect=True` / `UNSAFE_DRAFT` guardrails).
   - `allowed_actions`: subset of `{"reattempt", "address_update", "prepaid", "rto"}`. If a shipment's `brand` disallows an automated action (e.g. `prepaid` or `rto` disabled for a brand), route cleanly to `ops_handoff` (`needs_staff`) instead of offering/executing the disallowed TMS write.
   - `languages`: allowed list from `{"en", "hinglish", "hi", "ta"}`. If a customer replies in a language outside the brand's configured list (or when selecting fallback wording), fall back safely (e.g. English) while still honoring `STOP` and guardrails unconditionally.
2. Read `event.get("brand")` in `Orchestrator` (saved in `ndrs.tms_payload`) and apply the brand policy before proposing actions or drafting replies.
3. Add unit tests covering disallowed action → staff handoff, brand tone propagation to `draft_reply`, and brand language constraints.

---

### Task 3 — Pre-Submission Verification & Repo Cleanup

Run in an activated terminal from `/Users/mac/Desktop/codex/hackathon`:

1. **Run full Python + Frontend test suites:**
   ```bash
   source .venv/bin/activate
   python -m unittest discover -v
   npm --prefix frontend run build
   npm --prefix frontend test
   ```
2. **Clean up untracked root screenshots before committing:**
   - Check `git status` for `Screenshot 2026-12-25 at *.png` and `frontend/assets/landing-delivery.jpg` (if superseded by the 5 `landing-*.jpg` slideshow images).
3. **Deployment checklist:**
   - Verify `ENABLE_EVAL_API=1` is set on the public backend deployment so `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages` respond (not `404`).
   - Verify `README.md` documents exact install, build, run, and test commands (per `AGENTS.md`).
4. **Walkthrough prep (role-play & week-1 rollout):**
   - Wrong-reschedule explanation: trace via `demo_timeline` + `Case Audit`, show idempotency key & post-write read-back verification, and explain staff takeover + manual correction.
   - Week-1 rollout metrics: outreach latency (`< 30 min`), pilot-brand RTO rate (`31%` → `< 24%`), re-attempt success (`> 70%`), median resolution time (`< 2h`), and cost per rescued shipment (`< ₹10`).
