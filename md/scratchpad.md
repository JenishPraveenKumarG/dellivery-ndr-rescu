# Dellivery Session Handoff

Read this first after `/compact` or in a new session. See the [hackathon brief](PROJECT.md), [required discovery note](../docs/discovery.md), [five failure reasons and data split](ndr-cases.md), and [API endpoints](endpoints.md).

## Latest checkpoint before /compact

- Last pushed checkpoint: bc4be4e on main, in sync with origin/main. Login and rescue metrics shipped in that commit. 67 backend tests, 5 frontend tests and frontend build passed.
- **Admin tour complete locally.** Every successful login starts a six-page walkthrough (Overview → Case queue → Scenarios → Case audit → Costs & usage → Brand rules). Restored sessions see it once per tab via sessionStorage. Skip stays on the current page, Finish returns to Overview, Take tour replays it. Chrome checks with mock data covered navigation and restored login. Frontend build and 5 tests passed. User confirmed visibility.
- **Address approval implemented locally.** After serviceability and customer confirmation, compare the current shipment street, city and pincode. Explicit unit or landmark corrections at a known matching destination can proceed automatically. Changed or missing routing fields trigger address_review under Needs staff, pause automation and notify the customer. No call or distance threshold is required. Case queue shows current and requested details. Staff can take over or approve the confirmed draft. Approval checks the conversation cursor, reuses the booking job and verifies the TMS update. Changed shipment details after approval block the write. This is a conservative pilot policy pending client sign-off.
- **Verification:** 69 backend tests, 5 frontend tests and frontend build passed. Mock TMS tests cover minor edits, review before write, stale and duplicate approval, and verified resolution. Browser review UI and live evaluation remain unverified. Check the hosted shipment address fields and test both routes before the demo.
- **Admin polish:** Tour replay on the right, compact profile and sign-out icon, dataset selector in queue and on pilot overview, desktop queue and spend cards sized to audit.
- **Next session:** Hosting is next. Check git status and remote sync first. Keep unrelated untracked file 0 out of commits.
- **Judge access:** Only PUBLIC_DEMO_USERNAME and PUBLIC_DEMO_PASSWORD enable the public login card and autofill. Use a separate judging sandbox. The build ignores local admin credentials. Four configured credentials had zero exact matches across the 16 rebuilt private-mode assets. Rotate any password exposed by an older build.
- **Next:** prepare Railway deployment with persistent SQLite, enable evaluator routes and test the public URL. Keep provider and TMS keys server-side.
- Verified both evaluator hooks locally against the hosted sandbox, including a duplicate confirmation. Public deployment and physical microphone/speaker checks remain pending.
- Voice demo: wait 15 seconds, click Call → Answer → Speak. Follow-up calls skip reminders and resume the last assistant question. Partial replies can reach Call pending. Silent cases stay Reminded after the reminder. Missed, declined and unresolved browser calls go to Needs staff. No phone dialing.
- Reason-specific call intros, order context in greetings, spoken dates, conversational confirmations, browser voice picker and sentence pauses implemented. Latest frontend build passed. Physical audio unverified. Review older ISO date assertions when running the full suite again.
- Product summaries and search in Case queue and Case audit, full order details in drawers. 7 ops tests and frontend build passed. Brand rules implemented per tenant, including handoff for disabled actions.

- **Pilot metrics:** Overview shows median time from first contact to a verified TMS update. Check delivery refreshes outcomes. Count the latest contacted case per AWB once, with pending and unchecked shipments excluded from the rescue rate. Overview and Costs & usage warn above ₹10 estimated model spend per confirmed rescue. Per verified case remains available separately. Missing pricing can make the model estimate partial.
- **Hybrid NDR outreach** [setup](../README.md#optional-ndr-push-and-polling). Disabled by default. NDR_WEBHOOK_SECRET enables authenticated POST /api/webhooks/ndr plus background processing. Only the configured ops tenant is used. After baseline, newly seen open reports from polling and pushed IDs share durable SQLite jobs. The agent verifies TMS data, opt-outs, existing chats and brand rules. No external registration performed. Verify provider payload, callback authentication and public routing before a live demo. Run tests.test_outreach with simulated TMS.


- **G1 evaluation.** Current strict offline 245/300 (81.67%). All 55 address update drafts matched gold but lacked original street and pincode in the simulator. They require staff approval and count as failures because gold requires a verified write. The harness reports these separately and uses a new checkpoint fingerprint. The earlier 300/300 predates this policy. Historical live checkpoint combines 283 earlier passes and 17 successful retries after the multilingual masking fix. Separate 100-case routing run paused at 55 passes, 10 incomplete and 35 pending after provider limits. Local routing reports are in the ignored output directory. Run a fresh full live replay when quota allows.

- The latest request is complete. Wait for the user's next task after compaction. The user runs the demo manually. Check current processes before restarting anything. No reset, new sandbox conversation, booking, deployment or push is pending.
- **Scenarios** now keeps the verified chat open until **Find next case**. A Tamil booking succeeded but the automatic next-case request returned 503 after the local 30/min request window filled. The original upstream status was lost. Removed auto-fetch, added a 429 message with Retry-After for scenario lookup. The verification card and **View case audit** derive from the active verified chat only, clearing when the next case opens. The summary and admin controls stay in English. See `frontend/src/ops-scenarios.tsx`.
- **Chat language** in Scenarios and live customer chat supports Auto, English, Hindi, Tamil, Telugu, Kannada and Hinglish. Explicit selection immediately switches the displayed greeting and quick replies and sets the response language. Auto opens in English and follows customer input each turn, preserving language on short confirmations. Chips use localized labels with canonical action values. The browser stores the per-conversation choice in session storage. The backend returns reply_language to clients sending language. Evaluator payloads must stay unchanged. See `frontend/src/chat-language.tsx`, `app/agent/languages.py`, `app/api/customer.py`, and `app/agent/orchestrator.py`. Some fallback and error copy remains English.
- **Scheduling** uses India time, today through three days ahead, excluding Sundays. Preserve unavailable dates for explanation, offer valid future alternatives, ask which date when ambiguous, and remember time-first replies. Verified the numbered Hindi sequence “परसों डिलीवरी कर दीजिए।” → “दोपहर में।” → “सोमवार ठीक है।” in a Friday regression test. The previous loop dropped the Hindi weekday and forgot the partial slot. Protected booking replies skip drafting to avoid filler and misleading promises. Sunday wording currently uses local templates. The user prefers natural prompt-driven phrasing while keeping dates, choices and writes validated.
- **Verification:** 45 backend tests and 4 frontend tests passed before the final UI-only audit card change. After it, frontend build, 4 frontend tests and diff checks passed. Chrome with synthetic data verified language switching and localized chips. Groq and Gemini extracted sample Telugu/Kannada slots and understood Hinglish “kal” after the privacy-filter fix. Groq classified Roman Hinglish as Hindi. Live end-to-end coverage across every language and action remains incomplete. Recheck the left card in a browser after switching cases.
- The old reset counts below are historical. The user has since tested live conversations. Preserve existing SQLite data, rates, opt-outs, idempotency keys and TMS state.

## Where we left off

- The landing page at `/` explains the pilot. It uses the Admin blue and indigo palette, five generated delivery photos with autoplay, pause, and reduced motion, a gradient with drifting particles, a four-stage animated pipeline, five failure cards with verified pilot shares, and a separate STOP safeguard. The primary demo button has a rotating light border. The landing files are `frontend/start.html`, `frontend/src/landing.css`, and `frontend/assets/landing-*.jpg`. Antigravity added frontend effects that were kept during later edits.
- The React frontend runs on **5173** and forwards requests to FastAPI on **8000**. Use **Launch sandbox demo** on the homepage to open Admin (`/ops`). The standalone chat remains at `/chat` when its backend feature is enabled. Admin uses a username and password with a browser session.
- **Admin → Scenarios** shows a six-card grid covering the five failed-delivery reasons plus STOP. Each card opens the customer chat in the same tab using a fresh sandbox case. After verification or STOP, use **Find next case** to request another shipment.
- Admin opens on Overview with a feed progress card, priority staff cases, and charts for failure reasons, case status, and daily failed attempts. The case queue lists 50 records per page and includes loaded shipments without chats. Switch between **Live sandbox** and the separate **Pilot dataset** with 2,000 local read-only fixtures. The live sandbox loads on backend startup and automatically checks again five minutes after each completed pass by default. The worker checkpoints each page and publishes new cases as soon as they are saved.
- **Local demo:** check ports 5173 and 8000 before starting. Use the two terminals below. The last local reset synced 1,991 sandbox NDRs, with zero chats and model calls, and retained three hashed opt-out exclusions. The protected pre-reset backup is under the ignored local output directory. TMS updates survive local resets. Sign in again after a reset.
- **Admin walkthrough:** finish a scenario, then click **View case audit** to open that conversation before loading the next case. Case audit has four filtered metrics, an AWB/ID search and a closed-case table. Select a row for the timeline and transcript drawer. A verified TMS update is distinct from confirmed delivery. Cases without model records show missing spend. Audit and queue filters use available values and guardrail closures have red badges.
- **Costs & usage** has task and model breakdowns, four recent calls, and a scrollable **View full logs** dialog. Conversation IDs filter calls. Turn IDs group calls from the same customer message internally. **Edit model rates** saves tenant-specific overrides and an exchange rate. Calls with saved prices retain them. Partial estimates exclude unknown costs.
- The local configuration selects Groq's `openai/gpt-oss-20b` with dialogue enabled. Gemini, OpenAI and Groq share usage tracking. `LLM_PROVIDER=auto` picks one configured provider at startup. No automatic failover. `LLM_PRICING_JSON` sets provider/model defaults and `USD_INR_RATE` sets the conversion rate.
- Both evaluator routes work. The terminal demo, evaluator, and browser share `app/agent/orchestrator.py`. The live reschedule test produced one `REATTEMPT_SCHEDULED` entry, and reopening a booked conversation after an API restart returned the saved confirmation.
- SQLite keeps tenant-scoped NDRs, conversation state, and booking jobs. A pending booking and its idempotency key are saved before the TMS call. The worker reads Dellivery back before confirming or retrying. We tested both duplicate requests and lost responses.
- **LLM flow:** all six scenarios share the orchestrator. Opening a scenario uses zero calls. In dialogue mode a typical reply in each of the five delivery flows uses one interpretation call and an optional drafting call. A suspected off-topic request can add a topic check. Exact `STOP` runs locally. Natural-language opt-outs normally use interpretation. Local Presidio redaction and vocabulary filtering precede provider requests. Python validates actions and requires an explicit standalone confirmation such as **`yes`**, **हाँ** or **ஆம்** to book a proposed slot. The browser’s **Confirm slot** button sends that same `yes`.
- **Guardrails:** local phrase matching gives the first flagged complaint an empathetic retry with the delivery question. A second flagged complaint in the same chat or direct abuse closes it politely. This is separate from a TMS opt-out. The retry counter persists across calm turns. There is no LLM mood judge. Off-topic redirects leave the case open. Test with `This service is terrible`, then `I am fed up`. Test `STOP` separately. Logged topic checks and actual blocks are different metrics.
- **Reschedule works in the live browser:** the customer gave the date first, then the time, and confirmed one booking. Slot changes ask for fresh confirmation. “After 6” is a preference in the TMS note alongside the broad evening slot.
- **Address correction is built.** It collects the address locally, checks the pincode, and saves the address only after confirmation. It keeps other fields when the pincode is rejected. A house number alone, such as `No 89`, now asks for the street or locality. Customer address text never goes to Gemini.
- **Prepaid conversion is built.** A `COD_NOT_READY` chat offers online payment. Explicit agreement queues the update with a saved idempotency key. The worker verifies the mode through a shipment read and the chat shows Dellivery’s HTTPS payment link when supplied. Payment completion is separate. Payment prompts and verified results have localized wording. Payment links remain local to the application.
- The live sandbox returned `PREPAID_PENDING` with a payment link. The verifier accepts this as a completed mode switch. Reopening a conversation that previously failed the eligibility check reads the shipment again and can recover the link with no additional write.
- **Confirmed returns are built.** A `CUSTOMER_REFUSED` chat offers Keep parcel and Return parcel. An explicit refusal opens a separate confirmation. Only a confirmed request queues the return. The worker checks the shipment before writing and verifies the return through a shipment read. The confirmation and completion messages support the refusal phrases from the four pilot languages.
- **STOP writes through to the TMS.** Exact STOP works without a model. The user also confirmed the live natural-language opt-out “nah stop messaging i dont like.” Both paths suppress reminders and staff replies, queue an idempotent write, verify `opted_out`, and save one closing reply. Staff can review the history. Unanswered or unresolved cases follow a separate staff handoff path.
- **Live checks completed on the developer’s Mac.** The user confirmed the Groq and Gemini usage smoke test, then marked live STOP, return, and reminder-to-staff verification complete. The Codex environment could run local tests but could not resolve the hosted provider or sandbox URLs during its smoke attempts.
- Earlier UI checks: Local Chrome checks covered Overview, Costs & usage, Case audit, queue filters, and desktop/mobile layouts. Red badges were checked with browser-only sample rows to keep the sandbox empty.

## Credentials and running the demo

Store fresh credentials in the project’s ignored `.env.local` file. Use secret values only on your machine:

```dotenv
TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net
TMS_API_KEY=YOUR_SANDBOX_KEY
GEMINI_API_KEY=YOUR_GEMINI_KEY
GEMINI_MODEL=gemini-3.5-flash-lite
GROQ_API_KEY=YOUR_GROQ_KEY
GROQ_MODEL=openai/gpt-oss-20b
LLM_PROVIDER=groq
OPS_ADMIN_PASSWORD=YOUR_LOCAL_ADMIN_PASSWORD
```

Changing the TMS key changes which sandbox tenant and AWBs you can access. Old local rows are scoped to the previous tenant, so let the demo choose an open shipment again. Changing either key requires restarting FastAPI. If the demo shows an old slot after a restart, use a fresh test shipment rather than confirming a slot you did not intend.

From the repo root, run the backend and frontend in separate terminals:

```bash
source .venv/bin/activate
python main.py
```

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

Open the [landing page](http://127.0.0.1:5173/) or [Admin](http://127.0.0.1:5173/ops). The admin username defaults to `admin` and the password is configured locally. `python main.py` enables Admin. Set `ENABLE_EVAL_API=1` when running evaluator checks. Opening a scenario makes no booking. See the [README](../README.md) for standalone chat and setup commands.

```bash
python -m unittest discover -v
npm --prefix frontend test
python -m scripts.gemini_smoke
```

The last command needs a network connection and Gemini key. It sends only synthetic examples and makes no TMS calls.

## Next session

The public GitHub repo is `JenishPraveenKumarG/dellivery-ndr-rescu`. Keep keys, databases, raw fixtures and local reports private.

1. **Deploy and smoke-test the evaluator.** Railway backend and Vercel frontend are the agreed direction. A working public deployment has not been confirmed. Start FastAPI with `python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT`, mount a persistent volume at `/data`, and set `NDR_DB_PATH=/data/ndr.sqlite3`. Connect the frontend API routes to Railway while keeping Admin cookies working. Enable the evaluator for judging and confirm one reschedule produces one `REATTEMPT_SCHEDULED` entry. Submit the Vercel landing URL and public GitHub URL.
2. **Verify multilingual cases end to end.** Use the pilot dialogues and synthetic Telugu and Kannada examples to check all six languages for the main actions and edge cases. The earlier four-language Gemini smoke covered slot extraction.
3. **Provider fallback implemented.** LLM_PROVIDER selects the primary and LLM_FALLBACK_PROVIDER selects the backup. Groq to Gemini fallback was observed on HTTP 429. Check quotas before live runs.
4. **Polish the ops drill-down if time allows.** Reason and status charts already open a filtered queue. Improve the path from a chart to a shipment’s conversation and timeline.

For the public landing **Hackathon demo login** card, set the frontend build variables `PUBLIC_DEMO_USERNAME` and `PUBLIC_DEMO_PASSWORD` to the same dedicated sandbox-only values as the backend `OPS_ADMIN_USER` and `OPS_ADMIN_PASSWORD`. The card is omitted unless configured. These values are intentionally visible to visitors. Keep TMS and model keys server-side, and keep the standalone customer demo disabled on the public backend unless needed.
