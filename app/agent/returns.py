"""Recognize explicit refusal and confirm a return to sender."""

from app.agent.parser import words


REASON = "CUSTOMER_REFUSED"
OPENING = "Do you still want the parcel, or would you like us to return it? Reply 'keep parcel' or 'return parcel'."
KEEP = {"no", "keep parcel", "keep it", "i still want it", "i want it"}
RETURN_STATUSES = {
    "RTO", "RTO_REQUESTED", "RTO_CONFIRMED", "RTO_INITIATED", "RTO_MARKED",
    "RTO_IN_TRANSIT", "RTO_DELIVERED", "RETURNED_TO_ORIGIN",
}
PROMPTS = {
    "te": "పార్సిల్‌ను తిరిగి పంపాలా? నిర్ధారించడానికి అవును అని పంపండి.",
    "kn": "ಪಾರ್ಸೆಲ್ ಹಿಂದಿರುಗಿಸಲೇ? ದೃಢೀಕರಿಸಲು ಹೌದು ಎಂದು ಕಳುಹಿಸಿ.",
    "en": "I can send the parcel back to the sender. Do you want me to do that? Type yes to confirm.",
    "hinglish": "Parcel sender ko wapas bhej dein? Confirm karne ke liye haan likhein.",
    "hi": "क्या हम पार्सल भेजने वाले को वापस भेज दें? पुष्टि के लिए हाँ लिखें।",
    "ta": "பார்சலை அனுப்பியவருக்குத் திருப்பி அனுப்பலாமா? உறுதிப்படுத்த ஆம் என எழுதுங்கள்.",
}
COMPLETIONS = {
    "te": "మీ పార్సిల్‌ను తిరిగి పంపాలని నమోదు చేశాం.",
    "kn": "ನಿಮ್ಮ ಪಾರ್ಸೆಲ್ ಹಿಂದಿರುಗಿಸಲು ದಾಖಲಿಸಲಾಗಿದೆ.",
    "en": "Your parcel has been marked for return to the sender.",
    "hinglish": "Aapka parcel sender ko wapas bhejne ke liye mark kar diya gaya hai.",
    "hi": "आपका पार्सल भेजने वाले को वापस भेजने के लिए दर्ज कर दिया गया है।",
    "ta": "உங்கள் பார்சலை அனுப்பியவருக்குத் திருப்பி அனுப்ப பதிவு செய்துள்ளோம்.",
}
REQUESTS = {
    "te": ("తిరిగి పంపండి", "పార్సిల్ తిరిగి పంపండి"),
    "kn": ("ಹಿಂದಕ್ಕೆ ಕಳುಹಿಸಿ", "ಪಾರ್ಸೆಲ್ ಹಿಂದಕ್ಕೆ ಕಳುಹಿಸಿ"),
    "en": (
        "return parcel", "return it", "please return it", "send it back", "cancel it",
        "i d like to return it", "please cancel my order", "i do not want this parcel",
        "i don t want it", "i don t want it anymore", "i don t want it anymore return it",
        "i never ordered this", "i never ordered this cancel it", "i didn t order this",
    ),
    "hinglish": ("nahi chahiye ab wapas le jao", "maine order hi nahi kiya cancel karo", "wapas bhej do"),
    "hi": ("अब नहीं चाहिए वापस ले जाइए", "मैंने यह ऑर्डर नहीं किया रद्द कीजिए", "वापस भेज दीजिए"),
    "ta": ("நான் இதை ஆர்டர் செய்யவில்லை ரத்து செய்யுங்கள்", "இனி வேண்டாம் திருப்பி அனுப்புங்கள்", "திருப்பி அனுப்புங்கள்"),
}


def requested_language(text):
    if any(character.isdecimal() for character in text):
        return None
    reply = " ".join(words(text))
    return next((language for language, phrases in REQUESTS.items() if reply in phrases), None)


def matches(shipment, request):
    return request["reason"] == REASON and shipment.get("status") in RETURN_STATUSES
