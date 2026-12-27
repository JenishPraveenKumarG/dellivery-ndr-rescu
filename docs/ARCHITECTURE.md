# Dellivery NDR Rescue

A non-delivery report (NDR) starts a conversation about a failed attempt. The transport management system (TMS) owns shipment truth. SQLite records what the customer agreed to and which requests still need verification.

## High-level design

```text
+---------------------- VERCEL -----------------------+
|   Customer chat and calls       Ops console         |
+-----------------------------------------------------+
                          |
                          | HTTPS
                          v
+---------------------- RAILWAY ----------------------+
|                    FastAPI routes                   | <--> Evaluator
|                          |                          |
|                          v                          |
| NDR intake ------> Conversation orchestrator        |
| Poll / webhook     STOP, takeover, brand rules      |
|                          |                          |
|                          +----> Masked LLM gateway  | <--> Gemini / Groq
|                          |      Intent and drafting |
|                          v                          |
|                   Delivery workflow                 |
|                   Validate and confirm              |
|                          |                          |
|                          v                          |
| +--------------- SQLite volume -------------------+ |
| | Cases, messages, confirmed requests, retry keys | |
| +-------------------------------------------------+ |
|                          ^                          |
|                          | Job and result           |
|                          v                          |
|                  Booking and recovery               |
+-----------------------------------------------------+
                          |
                          | Write and verify
                          v
+------------------- DELLIVERY TMS -------------------+
| Shipment status, delivery slots and NDR feed        |
+-----------------------------------------------------+
           |
           +----> NDR intake via polling or webhook
```

The browser and evaluator share one conversation engine. The model gateway interprets replies and drafts wording. Delivery workflows enforce the rules for each action. The recovery worker checks the TMS before the chat reports success.

## Trace a reschedule

1. The [transport client](../app/tms/client.py) pages through failures under the per-key quota. [Outreach](../app/worker/outreach.py) checks for existing chats and opt-outs. In a demo the operator can select a fresh case manually.
2. [Ops scenarios](../app/api/ops.py) and the [evaluator](../app/api/eval.py) share the [orchestrator](../app/agent/orchestrator.py). Explicit STOP triggers opt-out. Human takeover pauses automated replies. [Guardrails](../app/agent/guardrails.py) handle abuse and topic redirects. Disabled brand actions go to staff.
3. [Redaction](../app/safety/model_input.py) protects hosted inputs. Interpretation uses the saved proposal and current reply. Code checks dates in India time, excludes Sundays and asks for confirmation of the complete slot. A changed preference requires a new confirmation.
4. Save the confirmed payload and key before writing. [Recovery](../app/worker/recovery.py) checks shipment eligibility and compares the recorded slot with the request. If a response is lost, read back before retrying with the same key. Persistent failures reach staff. The chat polls for delayed replies.
5. Staff can compare the transcript with the recorded request and verification. A matching shipment proves the requested change was recorded. A later delivery check establishes whether the parcel arrived.

## Data model

The [SQLite schema](../app/db/schema.py) separates shipment identity, customer turns and durable actions.

| Records | Relationship and purpose |
| --- | --- |
| `ndrs` → `conversations` | Tenant hash and NDR ID identify a failure. AWB identifies the parcel. A partial unique index permits one active chat per failure and retains closed conversations. |
| `conversation_tokens`, `chat_messages`, `conversation_history` | Resolve the public token and retain the conversation, saved prompts and decisions. |
| `proposed_slots`, `slot_drafts`, `address_drafts` | Hold tentative choices across turns so an incomplete reply can be clarified. |
| `booking_jobs` | One row per conversation with a unique idempotency key, request body, retry details and pending, verified or failed state. |
| `first_message_jobs`, `outreach_jobs`, `opt_out_jobs` | Persist work across restarts, including consent updates. |
| `brand_configs`, `llm_calls`, `delivery_checks` | Store tenant-specific rules, provider attempts and later shipment outcomes for reporting. |

The database contains sensitive shipment and chat information. Keep it on private storage outside Git. Backend credentials stay server-side. Public demo login values grant sandbox access to any visitor.

## Trade-offs

- **SQLite on one persistent volume.** Simple recovery for a five-day pilot. Multiple replicas would require shared transactional storage, coordinated job ownership and a shared quota limiter.
- **Hybrid intake.** Push reduces latency. Polling covers dropped events but consumes part of the 30 requests per minute per key available for shipment checks and writes.
- **Model interpretation with explicit rules.** Models handle mixed-language replies. Code owns permissions, confirmation and writes. Separate topic checks add latency and cost on selected turns.
- **Conservative rerouting.** Pincode serviceability cannot establish that a destination change is authorized. Changed or missing routing details require staff review, increasing workload and reducing strict replay accuracy.
- **Verification before success.** Read-back costs an extra request. It protects against ambiguous responses. Duplicate prevention also depends on the TMS honoring the original key.

See the [README](../README.md) for configuration and current sandbox limitations. [Booking tests](../tests/test_booking_worker.py) exercise lost responses and recovery.
