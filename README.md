# Dellivery NDR Rescue

## Local pilot simulator (dev branch)

Run the queue, customer chat and simulated transport system entirely on loopback. From the repository root, after installing the [backend dependencies](#local-setup):

```sh
.venv/bin/python -m scripts.local_demo
```

In a second terminal:

```sh
npm --prefix frontend install
BACKEND_URL=http://127.0.0.1:8000 npm --prefix frontend run dev
```

Open [local Admin](http://127.0.0.1:5173/ops) and use **admin** and the temporary password printed in the backend terminal. Look for **Local simulation**. The [customer chat](http://127.0.0.1:5173/chat) is also enabled. Use the local simulator source in the queue to open writable shipments.

- **Data:** The launcher reads the supplied 2,000-row pilot pack from disk. If missing, it creates five fictional cases. You can also supply `--fixture /path/to/ndr_events.jsonl`. Keep the pack and SQLite files private. They contain shipment details. The launcher binds only to localhost.
- **Persistence:** Restarting resumes the same run. Use `.venv/bin/python -m scripts.local_demo --run round2` after stopping the backend for a fresh queue, history and metrics. Change the run name each time you want an empty history. Earlier runs stay under `.ndr-output/local/`.
- **Try it:** In Scenarios, pick Customer unreachable. Type “Tomorrow morning” or “Day after tomorrow evening” and confirm with “yes”. Choose a non-Sunday date. Offline scheduling recognizes simple English day and slot phrases. Try “Return parcel” then “yes” on a refusal. STOP opts out. Address rerouting still requires staff review.
- **Courier controls:** Open Case queue → Resolved → select a shipment → Simulate courier outcome. Choose Delivered, Attempt failed or Returned to origin. The timeline and dashboard use the simulated result. Final outcomes lock. A return request can only finish as returned to origin. Check delivery reads back the saved local state.
- **Boundaries:** The isolated launcher uses local rules without hosted model keys or provider calls. Browser speech may require internet. Pincodes are serviceable when present in the imported pack. Payment switching is simulated with a non-payable placeholder link. Model costs stay unavailable without usage. Demo outcomes are fictional. The normal app entry point keeps its configured TMS.
- **Test:** `.venv/bin/python -m unittest tests.test_local_tms` uses a temporary database and fictional shipments.


When a delivery fails, Dellivery NDR Rescue asks the customer what to do next in their language. Customers can reschedule, correct an address, switch from cash to prepaid or confirm a return. Staff can take over in the ops console. We check the transport management system (TMS) before reporting a successful update.

**[Open the live demo](https://dellivery-ndr-rescue-sandy.vercel.app/) · [Admin](https://dellivery-ndr-rescue-sandy.vercel.app/ops) · [Architecture](docs/ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Deployment and testing](docs/deployment.md)**

## Try a case

1. Use the sandbox login on the landing page. In Admin, choose **Scenarios → Customer unreachable**.
2. Send “Tomorrow morning”. Review the proposed date and slot. If tomorrow is Sunday, choose an offered alternative. Confirm the full slot.
3. Open **Case audit** to compare the chat and timeline after verification. If verification is delayed, stay in the chat for updates. Unresolved writes go to **Case queue** for staff review.
4. Use **Check delivery** to refresh the final shipment outcome. A verified reschedule counts as a rescue only once delivery is confirmed.

For local development, start with [local setup](#local-setup), then [run the ops demo](#run-the-delivery-ops-demo). The [conversation design](md/conversation-flow.md) maps each failure reason to its workflow.

## Feature status

| Capability | Status | What to expect |
| --- | --- | --- |
| Customer chat and staff takeover | Sandbox demo | Open Admin → Scenarios. Case queue shows the transcript and staff controls. |
| Rescheduling, address changes, prepaid and returns | Implemented with TMS verification | Sandbox reschedules have passed live checks. Intermittent TMS errors can delay verification. Pending requests can reach staff review. Destination changes require approval. |
| Multilingual replies, privacy filters and brand rules | Implemented | Hosted end-to-end checks across all languages remain pending. |
| Browser follow-up call | Demo only | Manual initiation, browser audio and microphone permission. Physical device validation pending. |
| Polling and webhook outreach | Optional | Requires backend configuration and external webhook registration for push. |
| Evaluator and replay | Local tests available | Hosted evaluator smoke test and fresh full live-model replay pending. |
| Production messaging and telephone dialing | Out of scope | The pilot uses browser chat and voice. |

## Test login

On the judging deployment, open **Hackathon demo login** and use the displayed sandbox credentials. Locally, set the ops username and password in the backend environment and enable the ops API. See [delivery ops setup](#run-the-delivery-ops-demo).

## AI usage log

| Tool | Where it helped | Verification and limitations |
| --- | --- | --- |
| OpenAI Codex | Interpreting the brief, drafting code and tests, debugging scheduling and recovery, preparing documentation and presentation materials | Reviewed implementation paths against the brief. Backend and frontend suites exercised scheduling, safety and recovery. Hosted checks remain open as listed above. |
| Gemini and Groq | Runtime topic checks, interpreting customer replies and drafting localized responses | Synthetic reply checks and pilot replay. Offline replay uses simulated services. Model availability and quota affect live runs. |

## Open the customer chat

The React frontend runs on port **5173** and FastAPI runs on port **8000**. Start them in separate terminals from the project root.

**Terminal 1 — backend.** Activate your Python environment. Use `auto` to select a fresh sandbox case from the live open NDR feed.

```bash
ENABLE_CUSTOMER_DEMO=1 CUSTOMER_DEMO_AWB=auto \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

**Terminal 2 — frontend.** Install dependencies once, then run the frontend. Use Node.js 22 or later.

```bash
npm --prefix frontend install
npm --prefix frontend run dev
```

Open the [standalone customer chat](http://127.0.0.1:5173/chat). Type a request or tap a suggested time, then check the proposed slot and tap **Confirm slot**. The button sends the same `yes` as the terminal demo. The frontend forwards customer requests to FastAPI, which keeps the sandbox and model keys. The demo accepts only the configured AWB and is intended for local sandbox testing.

Automatic selection skips cases that already have a local conversation, cases already scheduled, and opted-out shipments. The selected shipment stays fixed until FastAPI restarts. For a specific case, set `CUSTOMER_DEMO_AWB` to its AWB instead. If a fixed AWB shows **Shipment unavailable**, use `auto` or pick another open AWB and restart only FastAPI.

To try **address correction**, leave the frontend running and start FastAPI with an unused open address issue:

```bash
ENABLE_CUSTOMER_DEMO=1 CUSTOMER_DEMO_AWB=auto CUSTOMER_DEMO_REASON=ADDRESS_ISSUE \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Refresh the chat. Try `Address: Flat 302, Example Road; Landmark: Sample Park; City: Bengaluru; Pincode: 560038`. Review the address and tap **Confirm address**. If a pincode is invalid or out of service, the app asks for a replacement and keeps the other details. The backend keeps structured address fields for validation and masks personal details before hosted interpretation.

The frontend server uses `http://127.0.0.1:8000` by default. Set `BACKEND_URL` on the frontend process if the API runs elsewhere. To preview independently, open `frontend/dist/index.html` after building. Preview messages are simulated. For a separate build and start, use `npm --prefix frontend run build` and `npm --prefix frontend start`.

## Run the delivery ops demo

Set `OPS_ADMIN_PASSWORD` to a private password in the ignored `.env.local` file. The username defaults to `admin`. Set `OPS_ADMIN_USER` if you want a different username. From the project root, activate `.venv` and run `python main.py`. In a second terminal, run `npm --prefix frontend run dev`.

Open [Admin](http://127.0.0.1:5173/ops), sign in, and choose **Scenarios**. Select a failure reason to open a fresh sandbox shipment and reply in the embedded chat. Once a TMS update is verified, the panel keeps the result visible and loads the next unused shipment for that reason. Use **Find next case** to retry an unavailable feed or move on after `STOP`.

For judging, submit the deployed landing-page URL. To show a **Hackathon demo login** card, set `PUBLIC_DEMO_USERNAME` and `PUBLIC_DEMO_PASSWORD` in the frontend build environment, then rebuild. Use the same dedicated demo values for `OPS_ADMIN_USER` and `OPS_ADMIN_PASSWORD` on the separate sandbox backend. Anyone who visits the site can read the public demo credentials and use the sandbox dashboard. Leave both public variables unset for private sign-in. The frontend build ignores backend admin settings and the local environment file.

To run the standalone customer chat alongside Admin with faster reminder and handoff timers, use this backend command instead:

```bash
ENABLE_CUSTOMER_DEMO=1 ENABLE_OPS_API=1 CUSTOMER_DEMO_AWB=auto \
OPS_REMINDER_SECONDS=20 OPS_HANDOFF_SECONDS=20 \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Run `npm --prefix frontend run dev` and open [the customer chat](http://127.0.0.1:5173/chat) and [the admin sign-in](http://127.0.0.1:5173/ops) in separate tabs. Sign in to open the overview. Select a failure reason or case status to go straight to the filtered queue. The queue shows 50 cases per page, including loaded NDRs without a conversation. Search by AWB or NDR ID, or open a case to switch between its conversation and timeline.

The **Live sandbox** view loads records for the configured TMS tenant automatically when the backend starts. After a completed pass it waits five minutes before it checks again. Set `OPS_SYNC_INTERVAL_SECONDS` to change that interval. The dashboard refreshes as pages are saved, so staff can use cases already loaded while new ones arrive. If automatic retries run out, **Retry sync** continues from the last saved page. The **Pilot dataset** view shows the 2,000 read-only fixtures locally when the supplied pilot pack is present. Its cases are separate from the sandbox and offer no live shipment actions.

When a customer replies but leaves the delivery unresolved, **Call pending** appears after 15 seconds without another reply. Silent cases stay **Reminded** after the chat reminder. In either case, choose **Open call** to resume the same conversation, then click **Call** in the browser. A missed, declined or unresolved call moves the case to **Needs staff**. Click **Take over** to reply as staff. Pending and verified writes, opt-outs and closed chats skip this escalation. Brand restrictions and failed TMS updates can require immediate review. The offline and live fixture harnesses use the chat-only reminder flow because the fixtures contain no voice events.

**Check delivery** reads and stores the current status from Dellivery for a case. The rescue percentage uses only contacted cases with a checked delivery status and counts those marked `DELIVERED`. Resolved and average resolution time use verified TMS actions. The demo sends reminders to the browser chat.

## Local setup

Use Python 3.9 or later. From the project root:

```bash
cp -n .env.example .env.local
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
ENABLE_EVAL_API=1 python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Set `TMS_BASE_URL` and `TMS_API_KEY` in the ignored `.env.local` file or your environment. The SQLite file defaults to `.ndr-output/ndr.sqlite3`. Set `NDR_DB_PATH` to a private persistent path when deployed and point all processes at the same database. The evaluator routes are disabled unless `ENABLE_EVAL_API=1` is set.

For the hosted model path, set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY`. To enable a backup, set `LLM_FALLBACK_PROVIDER=groq` and `GROQ_API_KEY`. Restart FastAPI after changing settings. The [environment template](.env.example) lists backend options. Keep real keys in private settings.

## Try the API with curl

Use a fresh sandbox AWB whose failure reason is `FUTURE_DELIVERY_REQUESTED`. In a second terminal, from the project root, load your own trusted `.env.local` and enter the AWB. The key goes through stdin rather than a curl argument.

```bash
set -a
source .env.local
set +a
export AWB=YOUR_TEST_AWB
python3 -c 'import json, os; print(json.dumps({"awb": os.environ["AWB"], "tms_api_key": os.environ["TMS_API_KEY"]}))' |
  curl -fsS http://127.0.0.1:8000/api/eval/conversations \
    -H 'Content-Type: application/json' --data-binary @-
```

Copy the returned `conversation_id` and use it for both turns:

```bash
CONVERSATION_ID=PASTE_RETURNED_ID
curl -fsS "http://127.0.0.1:8000/api/eval/conversations/$CONVERSATION_ID/messages" \
  -H 'Content-Type: application/json' -d '{"text":"tomorrow evening"}'
curl -fsS "http://127.0.0.1:8000/api/eval/conversations/$CONVERSATION_ID/messages" \
  -H 'Content-Type: application/json' -d '{"text":"yes"}'
```

The parser accepts tomorrow in India time when it is an allowed delivery day. Check the shipment in the sandbox before and after, and repeat the confirmation. It should show `REATTEMPT_SCHEDULED` and exactly one new booking event. If the API returns a retryable error, wait and resend the same confirmation. A transient failure keeps the booking pending.

## Terminal tools

- `python -m scripts.poll_ndr` fetches and saves the first NDR page.
- `python -m scripts.poll_ndr --all` upserts every NDR page into SQLite for the configured tenant.
- `python -m scripts.demo_reattempt --awb YOUR_TEST_AWB` uses the same conversation handler as the API.
- `python -m app.worker.recovery --watch` recovers pending jobs for the tenant configured in the environment.

Evaluator keys are held in memory. If the API restarts, call the start endpoint with the same AWB and key to resume that conversation. SQLite stores the tenant hash and the booking's separate idempotency key.

## Try the optional slot model

Add `GEMINI_API_KEY` to the ignored `.env.local` file. Run `python -m scripts.gemini_smoke` to check synthetic replies directly against the hosted Gemini API, including “like day after tomorrow evening.” The smoke test prints the extracted slots, makes no TMS calls, and works without FastAPI running. The default is `gemini-3.1-flash-lite`, which can be changed with `GEMINI_MODEL`.

Restart FastAPI after adding the key. Use a fresh later-delivery or unreachable shipment. Send `Kal shaam` instead of `tomorrow evening`, then type `yes` by itself after checking the proposed date and slot. Python still validates the delivery rules and asks for explicit confirmation before booking.

Use `LLM_PROVIDER` in `.env.local` to select `gemini`, `groq`, or `openai`. With `auto`, the app checks for a Gemini key first, then an OpenAI key, then a Groq key. For the newer Gemini test, set `GEMINI_MODEL=gemini-3.5-flash-lite`.

To try Groq, create a Groq API key and put it directly in the ignored `.env.local` file.

```dotenv
GROQ_API_KEY=your_key_here
GROQ_MODEL=openai/gpt-oss-20b
LLM_PROVIDER=groq
```

Restart FastAPI and send a new scheduling request in customer chat. The admin dashboard records the model used and estimates its cost when a matching price is configured. Switch back to Gemini with `LLM_PROVIDER=gemini`. Set `LLM_FALLBACK_PROVIDER=gemini` with `LLM_PROVIDER=groq` to switch automatically on network failures, 408, 429 or server errors. Reverse the two values to prefer Gemini, or set the fallback to `none` to disable it. Restart the backend after editing. Both providers need keys. Each attempt records its own usage.

Run `.venv/bin/python -m scripts.eval_harness --live-llm --batch 1 --failures` for the first case per language. Remove `--batch 1` for all 300. Live requests can incur charges. Rerunning resumes completed outcomes from the local progress file for the same fixtures and ordered models. Use `--fresh` after prompt or logic changes. Incomplete cases retry on the next run. After three consecutive unavailable cases the remaining cases stay pending. Accuracy covers scored conversations only.

Customer text goes through local Microsoft Presidio detection before the vocabulary filter in both dialogue and slot-only modes. Install requirements including the English spaCy model before starting the API. The first model turn loads it into memory. English name detection and patterns for Indian contact details, pincodes and address cues are best effort, especially for Hindi and Tamil. Detector errors produce empty customer input for the model. This filter applies to model requests only. SQLite and authorized TMS actions use original details.
With a provider configured, the model interprets replies after the opening and drafts the response. It receives allowlisted delivery words and structured conversation state. Address details, shipment records, and full chat messages stay out of provider calls. Python controls confirmation and TMS writes. Exact `STOP` works without a model, and natural opt-outs such as “stop messaging me” use the same opt-out flow. Set `ENABLE_LLM_DIALOGUE=0` to use the slot-only model path during troubleshooting.

### Estimate LLM cost by model

Set the input and output prices in USD per million tokens and an assumed rupee conversion rate in `.env.local`. For the default model, the demo uses these values:

```dotenv
GEMINI_INPUT_USD_PER_MTOK=0.25
GEMINI_OUTPUT_USD_PER_MTOK=1.50
USD_INR_RATE=85
```

Use `LLM_PRICING_JSON` to set prices for individual `provider:model` pairs. Each entry takes `input_usd_per_mtok`, `output_usd_per_mtok`, and an optional `cached_input_usd_per_mtok`. For example, these are the standard short-context rates for the models used in the demo.

```dotenv
LLM_PRICING_JSON='{"gemini:gemini-3.1-flash-lite":{"input_usd_per_mtok":0.25,"cached_input_usd_per_mtok":0.025,"output_usd_per_mtok":1.50},"gemini:gemini-3.5-flash-lite":{"input_usd_per_mtok":0.30,"cached_input_usd_per_mtok":0.03,"output_usd_per_mtok":2.50},"groq:openai/gpt-oss-20b":{"input_usd_per_mtok":0.17,"cached_input_usd_per_mtok":0.09,"output_usd_per_mtok":0.36}}'
```

Restart FastAPI after changing rates. The live overview shows calls, failures, reported tokens, and estimated costs by provider and model. It counts reasoning in output tokens once and applies the cached input rate to reported cached tokens where configured. Models without configured prices still show usage. The per-resolved estimate divides the priced model spend by distinct cases with priced usage and a verified TMS outcome.

The shared usage record contains the internal conversation ID, provider, model, token counts, latency, outcome, and time. Existing Gemini rows remain visible. The standalone smoke command stays outside the dashboard metrics. [Google Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3-5-flash-lite) · [Groq pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b)

To check the conversation across turns, send `Tomorrow works`, then `Evening works`. The chat should ask only for the missing time, then show the exact date and evening slot. Before confirming, try `Actually, make it tomorrow morning`. Check that the new proposal says morning. An unclear correction withdraws the previous proposal, so a bare `yes` cannot book it.

`Noon` means afternoon when choosing a broad slot. For a reply such as `tomorrow evening after 6`, the chat proposes evening and shows the requested time separately. Confirmation records that time in the TMS booking note. Dellivery still books the broad slot, and the requested time is not guaranteed.

### Replay the 300 pilot conversations

The last recorded strict offline replay matched **245/300 (81.67%)**. All 55 differences were address changes. The simulator lacked the original routing details needed for automatic approval, so the assistant requested staff review where the reference expected a verified update. This measures agreement with the pilot examples. Actual delivery success requires later shipment outcomes.

From the repository root run `.venv/bin/python -m scripts.eval_harness --failures`.
Use `--json` for the full breakdown and failed conversation IDs. Each run uses
temporary SQLite storage, a simulated TMS and a fixed Monday in India (21 December
2026). Offline mode substitutes a small rule-based slot extractor and disables
hosted dialogue. Use `--live-llm` to send masked model inputs to the configured
provider and incur provider charges. TMS writes stay local in both modes.

Scores measure agreement with the supplied examples, grouped by reason, language
and action. No-promise checks use a limited phrase scan and write checks.
The examples also informed the implementation, so these are regression results.

### Finance warning

Overview shows median time from first contact to verified TMS update, alongside the rescue rate among contacted shipments with final outcomes. Staff use **Check delivery** to refresh the TMS status. The latest contacted case for each AWB represents one shipment. In-transit and unknown statuses stay pending, and unchecked shipments are shown separately. Confirmed deliveries count as rescues. Final returns, cancellations and lost shipments count as unsuccessful.

Overview and Costs & usage flag estimated model spend **above ₹10 per confirmed rescue**. The estimate includes spend on unsuccessful and pending cases. Missing rates or token counts make it partial. With no confirmed deliveries, the cost per rescue is unavailable. Costs & usage also shows spend per verified update, including returns. Total operating cost requires separate pilot expense data.

### Optional NDR push and polling

Set a separate high-entropy `NDR_WEBHOOK_SECRET` (at least 32 characters) in the
backend environment with ops enabled, TMS credentials, and the TMS base URL.
Restart the backend. Leaving the secret empty keeps manual outreach and normal
feed polling. Enabling it also starts automated outreach for new open reports
after the first complete baseline scan. Existing rows stay available for staff.

Send directly to the backend over HTTPS with the secret in the Authorization
header. The browser proxy does not forward this server-to-server route.

```http
POST /api/webhooks/ndr
Authorization: Bearer <NDR_WEBHOOK_SECRET>
Content-Type: application/json

{"event":"ndr.created","data":{"ndr_id":"TEST-NDR","awb":"TEST-AWB"}}
```

The endpoint accepts the two identifiers directly or under data. HTTP 202
acknowledges durable receipt. Replays return queued=false. The worker checks
the report and shipment against the configured tenant before opening the
browser chat. Polling continues every five minutes after each completed scan
by default. Both sources share a queue and the existing TMS rate limiter.
For a new sandbox, let the first scan finish before testing missed events.
To check locally run `.venv/bin/python -m unittest tests.test_outreach`.

The sandbox documents POST /v1/webhooks with a callback URL only. Confirm the
sender's authentication and payload before registering the public callback.
If needed, use a trusted receiver that verifies the sender and forwards the
above format with the bearer secret. Keep secrets out of callback URLs.

### In-browser call demo

Open **Admin → Scenarios** in Chrome on localhost or HTTPS. Pick a fresh case,
wait 15 seconds without replying, click **Call**, then **Answer** in the same chat.
After the assistant speaks, tap **Speak** for each reply. Allow microphone access.
Try “tomorrow morning” and confirm only if the proposed date and slot are right.
The case follows the normal chat confirmation, TMS verification and audit flow.
The call closes after the final spoken reply. End call returns to text.

The browser supplies speech recognition and voices. Recognition may use an
external browser service. Use synthetic demo details. The app receives text
and stores call states, with no audio upload to the app. This simulates an
incoming call inside the scenario, without dialing a telephone number.
Transient call signaling and microphone network errors retry after 1 and 2
seconds. Only one call is allowed per conversation. OPS_REMINDER_SECONDS
controls the chat reminder and OPS_HANDOFF_SECONDS controls the wait before a call is due.
