# Failed Delivery Cases and Why We Follow Up

An NDR is a Non-Delivery Report. Once a delivery attempt fails, the courier's report is available in Dellivery's transport management system (TMS). It includes a shipment tracking number (AWB), a `reason_code`, and sometimes a courier remark. Our app reads that report. It does not listen to the courier's call or require a call to have happened. The reason code tells us how to start the chat, and the customer can correct it.

## What the courier can handle and what remains

| Reported reason | Pilot split | What can happen during the attempt | What we do if the NDR remains open |
| --- | ---: | --- | --- |
| `CUSTOMER_NOT_REACHABLE` | 757 (37.85%) | The customer does not pick up or answer the door, so the courier cannot agree on a next step. | Ask when to try again. Confirm an allowed date and slot, then schedule the re-attempt in the TMS. |
| `ADDRESS_ISSUE` | 462 (23.10%) | The courier may get directions and complete the delivery. The attempt can still fail if they cannot find the address or the saved address is wrong. | Collect the house or flat details, landmark, city, and pincode. Check serviceability, confirm the corrected address, and save it so the next courier sees it. |
| `FUTURE_DELIVERY_REQUESTED` | 270 (13.50%) | The customer says “come tomorrow” or asks for later. They may have spoken to the courier without agreeing on a slot or getting it recorded. | Confirm the exact date and a morning, afternoon, or evening slot. Save it in the TMS for the next run. |
| `CUSTOMER_REFUSED` | 266 (13.30%) | The courier can ask if the customer wants the order. If the refusal and return are already recorded, the case needs no outreach. | If the case remains unresolved, offer a neutral choice. If they confirm they don't want it or insist they never ordered it, record return to origin (RTO). Don't pressure them. |
| `COD_NOT_READY` | 245 (12.25%) | The customer may arrange cash or use an available payment option and complete delivery. Sometimes payment still cannot happen at the door. | Ask if they want to switch to prepaid. After they agree, save the switch and let the TMS supply the payment link. Track payment separately. |

Source: [2,000 pilot NDRs](../1797841775583-dellivery_pack_v1.1/ndr_events.jsonl). The pilot's separate conversation set has 300 labeled examples for testing the chat and its outcomes.

## What we are closing

The courier handles the immediate attempt. Our app handles **unresolved follow-up before the parcel is sent back**. The client says its ops desk currently calls customers from a spreadsheet and reaches about 35%, often after a return has been marked. The pilot aims to contact customers within 30 minutes of the failed attempt. [Client brief](../1797841775583-dellivery_pack_v1.1/client_brief.md)

1. Read the open NDR and check the latest shipment status. Skip cases already delivered, returned, resolved, or opted out. Avoid reopening a case or sending a duplicate message when the next action is already recorded.
2. Use the reason code to open the chat. Follow the customer's answer if it points to a different issue. If neither source is clear, ask what happened before proposing a change.
3. Confirm the next action and verify the TMS saved it. A booked slot, an updated address, and a switch to prepaid each resolve a follow-up step. Count a shipment as successfully delivered only when its delivery status supports that.
4. Send one reminder for silence, then hand the case to ops. Stop automated outreach on `STOP` or when staff take over.

Re-attempts cover the two scheduling reasons. Address correction now collects and validates a draft, then confirms the update through the TMS. The next core flows are prepaid and returns. See the [state diagram](conversation-flow.md) and [pilot rules](pilot-rules.md).
