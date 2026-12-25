MASKED_FIELDS = {
    "address",
    "api_key",
    "customer_name",
    "email",
    "name",
    "phone",
    "phone_number",
}


def mask_personal_details(value):
    if isinstance(value, dict):
        return {
            key: "[masked]" if key.lower() in MASKED_FIELDS and item is not None
            else mask_personal_details(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [mask_personal_details(item) for item in value]
    return value


