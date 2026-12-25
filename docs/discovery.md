# Dellivery NDR Rescue Pilot

## Users and current process

When a courier marks an attempt as failed, Dellivery’s transport management system (TMS) creates a non-delivery report (NDR). About 18% of cash-on-delivery (COD) shipments fail on the first attempt. A 40-person desk in Gurugram calls customers from a spreadsheet and reaches about 35%, often after the courier has already marked the parcel for return. Each return to origin (RTO) costs the brand ₹150–₹200 in two-way freight.

Customers need a quick way to tell Dellivery what should happen next. The NDR desk needs the chat history, the recorded shipment outcome, and the ability to take over. The next courier needs the confirmed instruction in the TMS. The ops lead needs to see whether fewer parcels are returned and what it costs to rescue one.

## Pilot scope

Poll the TMS for open failures and start a WhatsApp-style web chat based on the reported reason. Target English, Hindi, Hinglish, and Tamil. Send one reminder if the customer stays silent, then hand the case to the desk. End abusive exchanges politely and honour opt-outs.

| Failure reason | Next action |
| --- | --- |
| Customer unreachable or asked for later delivery | Confirm a date and a morning, afternoon, or evening slot. Allow today through three days ahead in India time, excluding Sundays. |
| Address issue | Check pincode serviceability and confirm the address and landmark. Route destination changes or missing originals to staff for approval. |
| COD not ready | Offer prepaid. After consent, update the TMS and share its payment link. Track payment completion separately. |
| Customer refused or says they did not order | Offer to keep the parcel or return it. Record the return only after explicit confirmation. |

The pilot covers the browser chat, TMS updates, shipment timelines, and staff takeover. Production WhatsApp provisioning, courier call recording, voice outreach, payment processing, and brand-specific compensation are outside this pilot.

## Four-week success measures

| Measure | Target and calculation |
| --- | --- |
| First outreach | Within 30 minutes of a failed attempt. Compare the NDR timestamp with the first outreach timestamp. |
| Pilot-brand RTO rate | Reduce from 31% to below 24%. Use Dellivery’s existing pilot-brand denominator for both baseline and results. |
| Re-attempt success | Above 70%. Divide confirmed deliveries by re-attempts with a known outcome and report pending outcomes separately. |
| Median time to resolve | Under two hours from the reported failure to a verified outcome. |
| Cost per rescued shipment | Divide tracked pilot spend by confirmed deliveries attributable to the rescue flow. Flag results above ₹10 to ops. Report model estimates separately from total operating cost. |

## Risks and controls

- **Lost or repeated TMS requests.** Poll across pages even when webhooks are enabled. Stay within 30 requests per minute per key. Reuse the idempotency key on write retries and read back the shipment before reporting success.
- **Ambiguous replies and stale cases.** Clarify unclear dates and addresses, confirm the proposed action, and check the current shipment state before writing.
- **Privacy and messaging.** Keep phone numbers and addresses out of hosted model inputs and logs. Enforce `STOP` in the TMS and conversation flow. Avoid promises of refunds, discounts, or free delivery.

Sources are the [client brief](../1797841775583-dellivery_pack_v1.1/client_brief.md) and [kickoff transcript](../1797841775583-dellivery_pack_v1.1/kickoff_transcript.md).
