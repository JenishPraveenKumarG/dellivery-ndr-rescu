# Dellivery NDR Rescue

This project handles rescheduling, address corrections, prepaid conversion, and confirmed returns from the [hackathon brief](md/PROJECT.md). Start with the [scratchpad](md/scratchpad.md) for current progress and demo commands.

The [conversation design](md/conversation-flow.md) maps each failure reason, state transition, and TMS action.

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

Open [the start page](http://127.0.0.1:5173) and choose **Customer** to open the chat. Type a request or tap a suggested time, then check the proposed slot and tap **Confirm slot**. The button sends the same `yes` as the terminal demo. The frontend forwards customer requests to FastAPI, which keeps the sandbox and model keys. The demo accepts only the configured AWB and is intended for local sandbox testing.

Automatic selection skips cases that already have a local conversation, cases already scheduled, and opted-out shipments. The selected shipment stays fixed until FastAPI restarts. For a specific case, set `CUSTOMER_DEMO_AWB` to its AWB instead. If a fixed AWB shows **Shipment unavailable**, use `auto` or pick another open AWB and restart only FastAPI.

To try **address correction**, leave the frontend running and start FastAPI with an unused open address issue:

```bash
ENABLE_CUSTOMER_DEMO=1 CUSTOMER_DEMO_AWB=auto CUSTOMER_DEMO_REASON=ADDRESS_ISSUE \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Refresh the chat. Try `Address: Flat 302, Example Road; Landmark: Sample Park; City: Bengaluru; Pincode: 560038`. Review the address and tap **Confirm address**. If a pincode is invalid or out of service, the app asks for a replacement and keeps the other details. The address flow doesn't send customer text to Gemini.

The frontend server uses `http://127.0.0.1:8000` by default. Set `BACKEND_URL` on the frontend process if the API runs elsewhere. To preview independently, open `frontend/dist/index.html` after building. Preview messages are simulated. For a separate build and start, use `npm --prefix frontend run build` and `npm --prefix frontend start`.

## Run the delivery ops demo

Set `OPS_ADMIN_PASSWORD` to a private password in the ignored `.env.local` file. The username defaults to `admin`. Set `OPS_ADMIN_USER` if you want a different username. From the project root, activate `.venv` and run `python main.py`. In a second terminal, run `npm --prefix frontend run dev`.

Open [Admin](http://127.0.0.1:5173/ops), sign in, and choose **Scenarios**. Select a failure reason to open a fresh sandbox shipment and reply in the embedded chat. Once a TMS update is verified, the panel keeps the result visible and loads the next unused shipment for that reason. Use **Find next case** to retry an unavailable feed or move on after `STOP`.

To run the standalone customer chat alongside Admin with faster reminder and handoff timers, use this backend command instead:

```bash
ENABLE_CUSTOMER_DEMO=1 ENABLE_OPS_API=1 CUSTOMER_DEMO_AWB=auto \
OPS_REMINDER_SECONDS=20 OPS_HANDOFF_SECONDS=20 \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Run `npm --prefix frontend run dev` and open [the customer chat](http://127.0.0.1:5173/chat) and [the admin sign-in](http://127.0.0.1:5173/ops) in separate tabs. Sign in to open the overview. Select a failure reason or case status to go straight to the filtered queue. The queue shows 50 cases per page, including loaded NDRs without a conversation. Search by AWB or NDR ID, or open a case to switch between its conversation and timeline.

The **Live sandbox** view loads records for the configured TMS tenant automatically when the backend starts. After a completed pass it waits five minutes before it checks again. Set `OPS_SYNC_INTERVAL_SECONDS` to change that interval. The dashboard refreshes as pages are saved, so staff can use cases already loaded while new ones arrive. If automatic retries run out, **Retry sync** continues from the last saved page. The **Pilot dataset** view shows the 2,000 read-only fixtures locally when the supplied pilot pack is present. Its cases are separate from the sandbox and offer no live shipment actions.

Leave a fresh chat unanswered for two timer intervals. The first adds one reminder to the browser chat. The second routes the case to **Needs staff** and pauses the bot. Click **Take over** and send a staff reply, which appears in the customer tab. Staff can also take over an open chat. The reminder and ownership state survive API restarts. Both timers default to 15 minutes when the overrides are omitted.

**Check delivery** reads and stores the current status from Dellivery for a case. The rescue percentage uses only contacted cases with a checked delivery status and counts those marked `DELIVERED`. Resolved and average resolution time use verified TMS actions. The demo sends reminders to the browser chat.

## Local setup

Use Python 3.9 or later. From the project root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
ENABLE_EVAL_API=1 python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Set `TMS_BASE_URL` and `TMS_API_KEY` in the ignored `.env.local` file or your environment. The SQLite file defaults to `.ndr-output/ndr.sqlite3`. Set `NDR_DB_PATH` to a private persistent path when deployed and point all processes at the same database. The evaluator routes are disabled unless `ENABLE_EVAL_API=1` is set.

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

Restart FastAPI and send a new scheduling request in customer chat. The admin dashboard records the model used and estimates its cost when a matching price is configured. Switch back to Gemini with `LLM_PROVIDER=gemini`. Each request goes to the selected provider.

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
