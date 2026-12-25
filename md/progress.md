# Dellivery Hackathon Progress

## What we proved in the prototype

1. **Read and persist failed deliveries.** We fetched the first unfiltered sandbox page and saved its 50 NDRs in SQLite. The sandbox has more pages. Importing the first page twice still gave us 50 rows. NDRs are scoped by tenant and NDR ID, and SQLite uses WAL mode.
2. **Run a terminal reschedule.** We picked a `FUTURE_DELIVERY_REQUESTED` shipment, fetched it by AWB, and saved the first chat message. The customer typed `tomorrow evening` and then `yes`. The app sent the booking to the sandbox and checked the shipment before confirming.
3. **Prove why idempotency matters.** Without a key, two identical requests both returned HTTP 200 and each added a `REATTEMPT_SCHEDULED` entry. With the same key on both requests, both returned HTTP 200 and only one booking entry was added.
4. **Recover from an interrupted booking.** The worker saves a pending job and its key before sending. After a timeout it reads the shipment first and retries with the same key only if the requested slot is missing. Verification, the customer confirmation, and the timeline entry are saved together. The local tests covered response loss before and after the sandbox saved the booking. In the live demo, the worker reported the booking as verified.

## Current milestone

The FastAPI refactor is in place. The terminal and evaluator now share one conversation handler, the hardcoded parser, and the same TMS client and SQLite booking logic. The recovery, API, and TMS client tests pass against simulated responses.

The live curl run reached `REATTEMPT_SCHEDULED` and repeated confirmation kept the timeline at one booking. We also verified the existing booking could be reopened after a server restart.

The [conversation design](conversation-flow.md) now maps all five failure reasons. The optional OpenAI parser can extract a reschedule slot from a restricted set of scheduling words. Its local tests pass with mocked responses. A live model call still needs an API key.

[Build checklist](build-plan.md) · [Sandbox and evaluator endpoints](endpoints.md)
