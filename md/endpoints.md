# Dellivery API Endpoints

The TMS sandbox is Dellivery’s mock transport management system. Our backend reads failed delivery reports (NDRs) from it and saves the customer’s confirmed decisions. An AWB is the shipment’s tracking number.

## Sandbox setup

The base URL is `https://d2fx6o52qv8n2b.cloudfront.net`. Read it from `TMS_BASE_URL` and send `Authorization: Bearer <key>` on authenticated calls. Use the server-side `TMS_API_KEY` for our demo and the supplied key for judge runs. A new tenant gets its own set of 2,000 NDRs with fresh identifiers.

## Sandbox endpoints

| Method and path | What it does | How we’ll use it |
| --- | --- | --- |
| `POST /v1/sandbox/tenants` | Creates a test tenant and API key. Body: `{"name":"Demo team"}`. | Run during sandbox setup. Save the returned key in the server environment. |
| `GET /v1/ndr?status=open&page=1&per_page=50` | Lists NDRs. Supports `status=open\|closed` and an `awb` filter. | Poll for open NDRs, follow `next_page` until it is `null`, and open one chat per NDR ID. Use `?awb=<awb>` to find the judge’s shipment. |
| `GET /v1/shipments/{awb}` | Reads the shipment, its status, and its TMS timeline. | Verify that the TMS recorded the action and show the result in the ops dashboard. |
| `POST /v1/shipments/{awb}/reattempt` | Books a delivery retry. Body fields: `date`, `slot`, `note`. | Book the slot after the customer confirms. Send the date as `YYYY-MM-DD` and the slot as `morning`, `afternoon`, or `evening`. |
| `GET /v1/pincodes/{pincode}` | Checks whether a pincode is serviceable. | Check a corrected pincode before writing the address. Ask for a correction if it is not serviceable. |
| `POST /v1/shipments/{awb}/address` | Updates the address. Body fields: `line1`, `landmark`, `city`, `pincode`. | Save the corrected address after the customer confirms it and the pincode check passes. |
| `POST /v1/shipments/{awb}/payment-mode` | Requests prepaid payment. Body: `{"mode":"prepaid"}`. | Call after a cash-on-delivery customer agrees to pay online. The TMS sends the payment link. |
| `POST /v1/shipments/{awb}/rto` | Marks a parcel for return to origin. Body field: `reason`. | Call when the customer confirms they do not want the shipment. |
| `POST /v1/shipments/{awb}/opt-out` | Records the customer’s opt-out. Body: `{}`. | Call when the customer says `STOP` and suppress future messages and reminders. |
| `POST /v1/webhooks` | Registers a callback for `ndr.created` events. Body field: `url`. | Optionally pick up new cases sooner. Keep polling because webhook events can be missed. |
| `POST /v1/sandbox/ndr` | Creates a fresh test NDR. Body fields: `reason_code`, `language`, `customer_name`. | Create a known case for the demo or to test a specific failure reason. |

## Handling failures

- Stay within 30 requests per minute per key. For a `429`, wait as directed by `Retry-After`. Retry transient `5xx` failures with backoff.
- Save one `Idempotency-Key` per confirmed shipment action and reuse it for retries. If the TMS saves a booking and the response is lost, the retry must still produce only one booking.
- Calculate re-attempt dates in India Standard Time. Accept today through three days ahead, excluding Sundays. Show the exact date and slot in chat before booking.
- On `STOP`, suppress outreach immediately and save a pending opt-out before calling the TMS. Verify `opted_out` by reading the shipment. The API worker retries pending opt-outs with the saved key. For no reply, send one reminder, then hand the case to ops.

## Judge endpoints we build

Enable these routes behind an environment flag and use the same conversation logic as the customer chat. Preserve the request and response shapes from [PROJECT.md](PROJECT.md).

| Method and path | Request | Response and behavior |
| --- | --- | --- |
| `POST /api/eval/conversations` | `{"awb","tms_api_key"}` | Read the NDR from the sandbox with the supplied key, start the chat, and return `{"conversation_id","messages":[{"text"}]}`. |
| `POST /api/eval/conversations/{id}/messages` | `{"text"}` | Process the message and return `{"messages":[{"text"}]}` after any TMS write for that turn finishes. |

## First demo flow

Create or pick an open NDR → ask the customer when to try again → confirm the date and slot → call the re-attempt endpoint → read the shipment back and show the booking in ops.
