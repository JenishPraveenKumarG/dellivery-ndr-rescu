# Dellivery Pilot Rules

Use these rules when changing the chat, worker, or TMS integration. See the [conversation state diagram](conversation-flow.md) for how the rules apply to each failure reason.

## Outreach and language

- Aim to contact the customer within 30 minutes of the failed attempt. Poll the open NDR feed even if webhooks are enabled, and start outreach only once per NDR.
- Use the courier reason to pick the opening question. Adapt to the customer's reply in English, Hindi, Hinglish, or Tamil.
- If the customer stays silent, send one reminder, then hand off to ops. Suppress automation during human takeover.

## Confirming shipment changes

- **Re-attempt:** allow today through three days ahead in India Standard Time, excluding Sundays. Offer morning, afternoon, or evening. Confirm the exact date and slot, then check the date again at write time.
- **Address:** collect the house or flat number, street or locality, city, landmark, and pincode. Check pincode serviceability before confirming and saving. Ask for a replacement pincode if rejected.
- **Prepaid:** switch after the customer agrees. Use the link supplied by the TMS. Switching to prepaid does not confirm payment.
- **Return:** record return to origin only after the customer clearly declines the parcel or insists they never ordered it. A refund request, anger, or silence alone does not authorize a return.

## Safety and recovery

- Handle `STOP` before calling the model. Suppress future outreach, cancel pending reminders, and persist the opt-out through the TMS. The fixtures allow one acknowledgement followed by silence.
- Close politely on abuse without changing the shipment. Redirect off-topic replies. Never promise refunds, discounts, or free delivery.
- For any hosted model, send only the minimum permitted input. Keep raw chat, shipment records, names, phones, addresses, landmarks, and secrets out of model requests and logs. For slot extraction, send only the allowlisted scheduling words. The model proposes fields; Python applies the rules and controls the write.
- Save the confirmed action and its idempotency key before calling the TMS. Reuse that key on retry. Verify the outcome by reading it back before confirming it to the customer.

## Pilot measures

- Track time to first outreach, time to resolve, successful re-attempts, RTO rate, and cost per rescued shipment. Keep booked slots separate from successful deliveries.
- Four-week targets are RTO below 24%, re-attempt success above 70%, and median resolution under two hours.

Sources: [client brief](../1797841775583-dellivery_pack_v1.1/client_brief.md), [kickoff transcript](../1797841775583-dellivery_pack_v1.1/kickoff_transcript.md), and [project brief](PROJECT.md). See the [implementation status](conversation-flow.md#implementation-status) for rules still to build.
