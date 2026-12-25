# Dellivery Hackathon Build Plan

Work down the list and tick each box once its check passes. Add the date, test result, or demo link under the step as you go. See [the project brief](PROJECT.md) for submission requirements and [the endpoint guide](endpoints.md) for API details.

## Stack and data

- **Frontend · React + Vite + TypeScript.** Build the WhatsApp-style chat and the ops dashboard in one website. Both screens call our Python API.
- **Backend · Python + FastAPI.** Handle customer replies, confirmation, sandbox calls, and the judges' two API routes. The sandbox key authorizes access to Dellivery's API. Our backend keeps it server-side and runs the conversation and reminder rules.
- **App database · SQLite.** Store chat messages, pending confirmations, reminders, takeovers, opt-outs, and action IDs used to prevent duplicate bookings. Use SQLite on persistent disk for a single-host demo. Use PostgreSQL if the API and worker run on separate hosts or the deployment has no persistent disk.
- **Shipment data · TMS sandbox.** Read live sandbox shipments and save confirmed changes there. Keep the supplied JSONL files as test fixtures.

## Day 1 · Set up and read one failed delivery

- [ ] **1. Set up the app.** Scaffold the React frontend and FastAPI backend, and initialize SQLite. Keep the sandbox key in the server environment. **Done when** both pages open locally, the frontend can call the backend, and the backend can read and write app state.
- [ ] **2. Read one sandbox shipment.** Fetch an open NDR, then read its shipment by AWB. **Done when** the app shows the tracking number and failure reason for a real sandbox record.
- [ ] **3. Draft the discovery note.** Add `docs/discovery.md` in two pages or less. Cover the ops desk, current workflow, scope, risks, RTO rate, and re-attempt success. **Done when** it explains who uses the app and what the pilot will measure.

## Day 2 · Finish one reschedule end to end

- [ ] **4. Build the first customer chat flow.** Open with a message that fits the failed delivery. Accept typed replies first, then add quick buttons that enter the same flow. Confirm the exact date and slot. **Done when** “Kal shaam” becomes a concrete evening slot and the app rejects Sundays and dates outside the sandbox window in IST.
- [ ] **5. Save the booking and read it back.** Write the confirmed slot to the TMS and record the chat, confirmation, and write result in the shipment timeline. **Done when** the sandbox shows the booking and retrying a lost write response with the same idempotency key creates one booking.
- [ ] **6. Add both judge endpoints.** Enable them with an environment flag and connect them to the same logic as the chat. **Done when** the judge can start a chat using its own key and AWB, send a reply, and read the result after the TMS action finishes.

## Day 3 · Handle the other customer replies

- [ ] **7. Add address, prepaid, and return flows.** Collect the corrected address and landmark, check serviceability before saving, switch to prepaid through the TMS, and mark a confirmed refusal for return. **Done when** each flow produces the intended sandbox update and timeline entry.
- [ ] **8. Add language and safety rules.** Support English, Hindi, Hinglish, and Tamil. Mask personal data before model calls and logs, decline refund or discount requests, close politely on abuse, redirect off-topic messages, and record `STOP` in the sandbox. **Done when** those cases behave as expected and an opted-out customer gets no further outreach.

## Day 4 · Run automatically and give ops control

- [ ] **9. Add background polling and reminders.** Follow TMS pagination, respect the per-key rate limit and `Retry-After`, and back off on temporary failures. Open one chat per NDR. Send one reminder for silence, then hand the case to ops. **Done when** repeat polls create no duplicate chats and opt-out or takeover suppresses automated reminders.
- [ ] **10. Complete the ops dashboard.** Show a live queue with filters, conversation history, shipment timeline, takeover, and metrics for contacted, resolved, rescued percentage, and time to resolve. **Done when** an operator can take over a live chat and see whether its TMS action succeeded. Report confirmed re-attempts separately from successful deliveries wherever delivery status is available.

## Day 5 · Verify the scenarios

- [ ] **11. Run end-to-end checks.** Start with representative cases from the pilot pack in all four languages, then cover invalid pincodes, no reply, `STOP`, abuse, takeover, rate limiting, and a lost write response. **Done when** each case produces the expected conversation behavior and sandbox result.

## Day 6 · Deploy and rehearse

- [ ] **12. Deploy and prepare the submission.** Use a public GitHub repo created after the brief unlocks, configure secrets on the host, enable the judge endpoints for evaluation, and document local setup and the demo in the README. **Done when** a fresh session can complete the reschedule flow on the deployed app and see the booking in the sandbox and on the ops dashboard.

## If time remains

- [ ] Run all 300 sample conversations in an automated harness and report outcome accuracy.
- [ ] Estimate cost per rescued shipment and add per-brand tone, language, or action settings.
