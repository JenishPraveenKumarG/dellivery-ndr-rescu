# Dellivery Session Handoff

Read this first after `/compact` or in a new session. See the [hackathon brief](PROJECT.md), [required discovery note](../docs/discovery.md), [five failure reasons and data split](ndr-cases.md), and [API endpoints](endpoints.md).

## Where we left off

- The customer chat and ops dashboard are built in React under `frontend/`. They run on port **5173** and forward requests to FastAPI on **8000**. The start page offers Customer (`/chat`) and Admin (`/ops`). Admin uses a username and password with a browser session.
- Admin opens on Overview with a feed progress card, priority staff cases, and charts for failure reasons, case status, and daily failed attempts. The case queue lists 50 records per page and includes loaded shipments without chats. Switch between **Live sandbox** and the separate **Pilot dataset** with 2,000 local read-only fixtures. The live sandbox loads on backend startup and automatically checks again five minutes after each completed pass by default. The worker checkpoints each page and publishes new cases as soon as they are saved.
- The live dashboard distinguishes locally saved NDRs from reports returned in the latest sync. A previous pass saved 2,000 cases, and subsequent passes returned fewer. Imports keep older cases and their chat history. The LLM card has a separate totals summary, a colored Estimated cost badge, and a compact model table. The card grows with its rows up to the chart area height. When extra models need another page, use the arrows in the card.
- The live overview tracks Gemini, OpenAI, and Groq through shared usage records. The local demo selects Groq's `openai/gpt-oss-20b` with `LLM_PROVIDER=groq`. Switch to `LLM_PROVIDER=gemini` for Gemini 3.5 Flash-Lite. `LLM_PRICING_JSON` sets prices by provider and model. Groq GPT-OSS 20B uses $0.17 input, $0.09 cached input, and $0.36 output per million tokens. The demo estimates rupees at the configured `USD_INR_RATE=85`.
- Both evaluator routes work. The terminal demo, evaluator, and browser share `app/agent/orchestrator.py`. The live reschedule test produced one `REATTEMPT_SCHEDULED` entry, and reopening a booked conversation after an API restart returned the saved confirmation.
- SQLite keeps tenant-scoped NDRs, conversation state, and booking jobs. A pending booking and its idempotency key are saved before the TMS call. The worker reads Dellivery back before confirming or retrying. We tested both duplicate requests and lost responses.
- The hosted providers are wired in through `app/agent/llm.py`. An earlier live Gemini smoke test passed in English, Hinglish, Hindi, and Tamil. Only filtered scheduling words go to the provider. Python validates the dates and requires **`yes` by itself** for a slot booking. The browser’s **Confirm slot** button sends that same `yes`.
- **Reschedule works in the live browser:** the customer gave the date first, then the time, and confirmed one booking. Slot changes ask for fresh confirmation. “After 6” is a preference in the TMS note alongside the broad evening slot.
- **Address correction is built.** It collects the address locally, checks the pincode, and saves the address only after confirmation. It keeps other fields when the pincode is rejected. A house number alone, such as `No 89`, now asks for the street or locality. Customer address text never goes to Gemini.
- **Prepaid conversion is built.** A `COD_NOT_READY` chat offers online payment. Explicit agreement queues the update with a saved idempotency key. The worker verifies the mode through a shipment read and the chat shows Dellivery’s HTTPS payment link when supplied. Payment completion is separate. The chat copy is in English and accepts a small set of explicit confirmations in all four pilot languages.
- The live sandbox returned `PREPAID_PENDING` with a payment link. The verifier accepts this as a completed mode switch. Reopening a conversation that previously failed the eligibility check reads the shipment again and can recover the link with no additional write.
- **Confirmed returns are built.** A `CUSTOMER_REFUSED` chat offers Keep parcel and Return parcel. An explicit refusal opens a separate confirmation. Only a confirmed request queues the return. The worker checks the shipment before writing and verifies the return through a shipment read. The confirmation and completion messages support the refusal phrases from the four pilot languages.
- **STOP writes through to the TMS.** The first STOP suppresses reminders and staff replies immediately, then queues an idempotent write and verifies `opted_out` on the shipment. The chat shows one closing reply and saves it in the transcript. Repeated STOP stays silent. Closing copy is “Sorry for the inconvenience. Thank you for your time. We’ll stop sending messages about this delivery.”
- **Live checks completed on the developer’s Mac.** The user confirmed the Groq and Gemini usage smoke test, then marked live STOP, return, and reminder-to-staff verification complete. The Codex environment could run local tests but could not resolve the hosted provider or sandbox URLs during its smoke attempts.
- Final local verification passed **32 backend tests, 3 frontend tests, and the frontend build**. The tests cover redacted model inputs, token accounting, estimated cost, duplicate STOP, tenant isolation, staff suppression, and lost TMS responses. The address parser previously matched 55/55 labeled address examples and 11/11 pincode corrections.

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
ENABLE_CUSTOMER_DEMO=1 ENABLE_EVAL_API=1 ENABLE_OPS_API=1 CUSTOMER_DEMO_AWB=auto \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

Open [Customer Chat](http://127.0.0.1:5173/chat) and [Admin](http://127.0.0.1:5173/ops). The admin username defaults to `admin` and the password is already saved locally. The `auto` setting reads the live open NDR feed, picks an unused reschedule case, and keeps that shipment fixed until the API restarts. Opening the chat makes no booking. See the [README](../README.md) for first-time setup.

```bash
python -m unittest discover -v
npm --prefix frontend test
python -m scripts.gemini_smoke
```

The last command needs a network connection and Gemini key. It sends only synthetic examples and makes no TMS calls.

## Next session

Admin now has an in-page **Scenarios** workspace for all five failure reasons. Start with `python main.py` and `npm --prefix frontend run dev`, then open `/ops`. Verified outcomes stay visible as the next unused sandbox shipment loads for the same scenario. Live browser validation is still needed because this environment could not resolve the sandbox host.

1. **Deploy and smoke-test the evaluator.** Keep SQLite on persistent storage. Enable the evaluator API on the deployed backend. Use both evaluator routes with a fresh sandbox shipment and confirm that a successful reschedule creates exactly one `REATTEMPT_SCHEDULED` entry.
2. **Verify multilingual cases end to end.** Use the pilot dialogues to check English, Hinglish, Hindi, and Tamil for the main actions and edge cases. The earlier four-language Gemini smoke covered slot extraction.
3. **Build automatic provider fallback.** Each app instance currently selects one model. Reuse the existing provider adapters and usage records to try a backup on retryable provider failures and account for each call. Try OpenRouter after Gemini ↔ Groq fallback works.
4. **Polish the ops drill-down if time allows.** Reason and status charts already open a filtered queue. Improve the path from a chart to a shipment’s conversation and timeline.

To replay a specific chat, set `CUSTOMER_DEMO_REASON` to `CUSTOMER_REFUSED`, `COD_NOT_READY`, or `ADDRESS_ISSUE` with `CUSTOMER_DEMO_AWB=auto`, then restart FastAPI. Use a disposable sandbox shipment for `STOP` and return tests.
