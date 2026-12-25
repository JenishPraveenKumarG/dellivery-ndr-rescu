"""Confirm a switch from cash on delivery to online payment."""

from urllib.parse import urlsplit

REASON = "COD_NOT_READY"
INELIGIBLE = "Shipment is no longer eligible for online payment"
OPENING = "Would you like to switch from cash on delivery to online payment? Type yes to confirm."


def can_switch(shipment):
    return shipment.get("status") == "NDR" and str(shipment.get("payment_mode")).casefold() == "cod"


def matches(shipment, request):
    return request["mode"] == "prepaid" and str(shipment.get("payment_mode")).casefold() in {
        "prepaid", "prepaid_pending",
    }


PAYMENT_PENDING = "Your shipment was switched to online payment. Payment is pending."


def confirmation(shipment, message=PAYMENT_PENDING):
    link = shipment.get("payment_link")
    if isinstance(link, str) and not any(character.isspace() for character in link):
        try:
            url = urlsplit(link)
            if url.scheme == "https" and url.hostname and url.username is None and "\\" not in link:
                return f"{message}\n{link}"
        except ValueError:
            pass
    return message
