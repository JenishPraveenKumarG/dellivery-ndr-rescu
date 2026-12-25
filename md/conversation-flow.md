# Pilot conversation flow

The courier’s failure reason sets the opening question. The customer’s reply determines what action we propose. The [client brief](../1797841775583-dellivery_pack_v1.1/client_brief.md) and [kickoff transcript](../1797841775583-dellivery_pack_v1.1/kickoff_transcript.md) add constraints beyond the API contract. The pilot pack contains 2,000 NDRs and 300 labeled conversations in English, Hinglish, Hindi, and Tamil.

See [Failed delivery cases and why we follow up](ndr-cases.md) for the pilot split and the boundary between the courier’s attempt and the app’s follow-up.

## State diagram

```mermaid
flowchart TD
    A[Open NDR arrives] --> B{Eligible for outreach?}
    B -->|Closed, opted out, or duplicate| X[Skip]
    B -->|Eligible| C[Send reason-specific opening]
    C --> D[Await customer reply]
    D -->|Silence| E[Send one reminder]
    E -->|Still silent| F[Hand over to ops]
    E -->|Replies| G[Collect details and validate]
    D -->|Actionable reply| G
    G -->|Missing or invalid details| D
    G -->|Valid proposal| H[Ask customer to confirm exact action]
    H -->|Correction| G
    H -->|Confirms| I[Save pending action and idempotency key]
    I --> J[Write to TMS and read back]
    J -->|Transient failure| K[Recovery checks TMS before retrying]
    K --> J
    J -->|Permanent failure| F
    J -->|Verified| L[Save timeline and customer confirmation]
    D -->|STOP| M[Suppress outreach and record opt-out in TMS]
    H -->|STOP| M
    D -->|Abuse| N[Close politely without shipment write]
    H -->|Staff takes over| F
    D -->|Staff takes over| F
```

## What we ask, need, and write

| Failure reason | Opening question | What we need before acting | TMS action |
| --- | --- | --- | --- |
| `CUSTOMER_NOT_REACHABLE` (757) | “We missed you. When can we try again?” | A valid date and morning, afternoon, or evening, confirmed by the customer. | `POST /v1/shipments/{awb}/reattempt`. |
| `FUTURE_DELIVERY_REQUESTED` (270) | “You asked for a later delivery. When should we try again?” | Same date and slot rules. Repeat the exact date in India time before booking. | `POST /v1/shipments/{awb}/reattempt`. |
| `ADDRESS_ISSUE` (462) | “Can you send your house or flat number, street, landmark, city, and pincode?” | Complete corrected address and landmark. Check pincode serviceability before asking for final confirmation. If rejected, ask for a corrected pincode and retain the other details. | `GET /v1/pincodes/{pincode}`, then `POST /v1/shipments/{awb}/address` after confirmation. |
| `COD_NOT_READY` (245) | “Would you like to pay online instead?” | Customer agreement to switch to prepaid. Payment completed is a separate outcome. | `POST /v1/shipments/{awb}/payment-mode` with prepaid. The TMS supplies the payment link. |
| `CUSTOMER_REFUSED` (266) | “Do you still want the parcel, or should we return it?” | Clear refusal or insistence that they never ordered it. A request for a discount or refund alone does not authorize a return. | `POST /v1/shipments/{awb}/rto` with a reason after confirmed refusal. |

See [Pilot rules](pilot-rules.md) for the shared outreach, safety, recovery, and measurement requirements.

## Implementation status

The existing SQLite recovery path handles the two scheduling branches and address correction. Gemini extracts scheduling details, and only `yes` by itself books the proposed slot. The address path collects details locally, checks the pincode, and verifies the update in the TMS after confirmation. Prepaid, return, STOP write-back, reminders, and ops are still to build. An explicit STOP suppresses the current chat locally and blocks pending writes. Tenant-wide contact suppression and TMS opt-out are still to be implemented.
