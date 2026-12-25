"""Local wording for delivery facts that must stay out of provider requests."""

from app.agent import address, prepaid, returns
from app.db.repo import read_message

CODES = ("en", "hi", "ta", "te", "kn", "hinglish")


def is_neutral(text):
    """Short actions and date-only answers carry little language information."""
    value = text.strip().casefold().rstrip(".!?")
    return value in {"yes", "no", "ok", "okay", "confirm"} or not any(char.isalpha() for char in value)


def selected(database, conversation):
    return read_message(database, conversation, "reply_language")


def remember(database, conversation, language):
    database.execute(
        """INSERT INTO chat_messages (conversation_id, kind, text) VALUES (?, 'reply_language', ?)
           ON CONFLICT (conversation_id, kind) DO UPDATE SET text = excluded.text""",
        (conversation, language),
    )


def translations(*values):
    return dict(zip(CODES[1:], values, strict=True))


TIME = translations(
    "{day} को सुबह, दोपहर या शाम में से कौन सा समय ठीक रहेगा?",
    "{day} அன்று காலை, மதியம் அல்லது மாலை எப்போது வசதியாக இருக்கும்?",
    "{day} ఉదయం, మధ్యాహ్నం లేదా సాయంత్రం ఏ సమయం మీకు అనుకూలం?",
    "{day} ಬೆಳಿಗ್ಗೆ, ಮಧ್ಯಾಹ್ನ ಅಥವಾ ಸಂಜೆ ಯಾವ ಸಮಯ ನಿಮಗೆ ಅನುಕೂಲ?",
    "{day} ko subah, dopahar ya shaam mein se kya theek rahega?",
)
DAY = translations(
    "{slot} के लिए कौन सा दिन ठीक रहेगा?", "{slot} எந்த நாள் வசதியாக இருக்கும்?",
    "{slot} ఏ రోజు మీకు అనుకూలం?", "{slot} ಯಾವ ದಿನ ನಿಮಗೆ ಅನುಕೂಲ?", "{slot} ke liye kaunsa din theek rahega?",
)
PAYMENT = translations(
    "ऑनलाइन भुगतान चुना गया है। भुगतान अभी बाकी है।", "ஆன்லைன் கட்டணத்திற்கு மாற்றப்பட்டது. பணம் இன்னும் செலுத்தப்படவில்லை.",
    "ఆన్‌లైన్ చెల్లింపుకు మార్చాం. చెల్లింపు ఇంకా పూర్తి కాలేదు.", "ಆನ್‌ಲೈನ್ ಪಾವತಿಗೆ ಬದಲಿಸಲಾಗಿದೆ. ಪಾವತಿ ಇನ್ನೂ ಬಾಕಿ ಇದೆ.",
    "Online payment par switch ho gaya hai. Payment abhi baaki hai.",
)
ADDRESS_SAVED = translations(
    "आपका डिलीवरी पता बदल दिया गया है।", "உங்கள் விநியோக முகவரி மாற்றப்பட்டது.",
    "మీ డెలివరీ చిరునామా మార్చాం.", "ನಿಮ್ಮ ವಿತರಣಾ ವಿಳಾಸವನ್ನು ಬದಲಿಸಲಾಗಿದೆ.", "Aapka delivery address update ho gaya hai.",
)
ADDRESS_REVIEW = translations(
    "पता बदलने से पहले हमारी टीम इसकी जाँच करेगी। अभी पता नहीं बदला है।",
    "முகவரியை மாற்றும் முன் எங்கள் குழு சரிபார்க்கும். முகவரி இன்னும் மாறவில்லை.",
    "చిరునామా మార్చే ముందు మా బృందం తనిఖీ చేస్తుంది. ఇంకా చిరునామా మార్చలేదు.",
    "ವಿಳಾಸ ಬದಲಿಸುವ ಮೊದಲು ನಮ್ಮ ತಂಡ ಪರಿಶೀಲಿಸುತ್ತದೆ. ಇನ್ನೂ ವಿಳಾಸ ಬದಲಾಗಿಲ್ಲ.",
    "Address badalne se pehle hamari team check karegi. Abhi address change nahi hua hai.",
)
ADDRESS_REVIEW["en"] = "Our team will review the new address before changing it. Your delivery address hasn't changed yet."

ADDRESS_CHECK = translations(
    "क्या यह पता सही है? {details}। सहेजने के लिए हाँ लिखें।",
    "இந்த முகவரி சரியா? {details}. சேமிக்க ஆம் என எழுதுங்கள்.",
    "ఈ చిరునామా సరైనదేనా? {details}. సేవ్ చేయడానికి అవును అని పంపండి.",
    "ಈ ವಿಳಾಸ ಸರಿಯೇ? {details}. ಉಳಿಸಲು ಹೌದು ಎಂದು ಕಳುಹಿಸಿ.",
    "Kya yeh address sahi hai? {details}. Save karne ke liye yes likhein.",
)
STOP = translations(
    "इस डिलीवरी के बारे में अब संदेश नहीं भेजेंगे।", "இந்த விநியோகம் குறித்த செய்திகள் இனி வராது.",
    "ఈ డెలివరీ గురించి ఇకపై సందేశాలు పంపము.", "ಈ ವಿತರಣೆಯ ಬಗ್ಗೆ ಇನ್ನು ಸಂದೇಶ ಕಳುಹಿಸುವುದಿಲ್ಲ.",
    "Is delivery ke baare mein ab messages nahi bhejenge.",
)
QUESTIONS = {
    prepaid.OPENING: translations(
        "ऑनलाइन भुगतान करना चाहते हैं? पुष्टि के लिए हाँ लिखें।", "ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா? ஆம் என எழுதுங்கள்.",
        "ఆన్‌లైన్‌లో చెల్లించాలా? అవును అని పంపండి.", "ಆನ್‌ಲೈನ್ ಪಾವತಿ ಬೇಕೇ? ಹೌದು ಎಂದು ಕಳುಹಿಸಿ.", "Online payment karna hai? Haan likhein.",
    ),
    returns.OPENING: translations(
        "पार्सल रखना है या वापस भेजना है?", "பார்சல் வேண்டுமா அல்லது திருப்பி அனுப்பலாமா?",
        "పార్సిల్ కావాలా లేదా తిరిగి పంపాలా?", "ಪಾರ್ಸೆಲ್ ಬೇಕೇ ಅಥವಾ ಹಿಂದಿರುಗಿಸಲೇ?", "Parcel rakhna hai ya wapas bhejna hai?",
    ),
    address.STREET_QUESTION: translations(
        "गली या इलाके का नाम क्या है?", "தெரு அல்லது பகுதியின் பெயர் என்ன?",
        "వీధి లేదా ప్రాంతం పేరు ఏమిటి?", "ರಸ್ತೆ ಅಥವಾ ಪ್ರದೇಶದ ಹೆಸರೇನು?", "Street ya area ka naam kya hai?",
    ),
    address.QUESTIONS["line1"]: translations(
        "मकान नंबर और गली का नाम क्या है?", "வீட்டு எண் மற்றும் தெருவின் பெயர் என்ன?",
        "ఇంటి నంబర్, వీధి పేరు ఏమిటి?", "ಮನೆ ಸಂಖ್ಯೆ ಮತ್ತು ರಸ್ತೆಯ ಹೆಸರೇನು?", "House number aur street ka naam kya hai?",
    ),
    address.QUESTIONS["landmark"]: translations(
        "पास में कौन सी पहचानने योग्य जगह है?", "அருகில் உள்ள அடையாளம் என்ன?",
        "దగ్గరలో ఏ గుర్తింపు స్థలం ఉంది?", "ಹತ್ತಿರದ ಗುರುತು ಯಾವುದು?", "Paas ka landmark kya hai?",
    ),
    address.QUESTIONS["city"]: translations(
        "शहर का नाम क्या है?", "நகரத்தின் பெயர் என்ன?", "నగరం పేరు ఏమిటి?", "ನಗರದ ಹೆಸರೇನು?", "City ka naam kya hai?",
    ),
    address.QUESTIONS["pincode"]: translations(
        "छह अंकों का पिनकोड क्या है?", "ஆறு இலக்க அஞ்சல் குறியீடு என்ன?",
        "ఆరు అంకెల పిన్‌కోడ్ ఏమిటి?", "ಆರು ಅಂಕಿಯ ಪಿನ್‌ಕೋಡ್ ಏನು?", "Chhe digit ka pincode kya hai?",
    ),
}

WHEN = translations(
    "डिलीवरी के लिए कौन सा दिन और समय ठीक रहेगा?",
    "எந்த நாள், எந்த நேரத்தில் விநியோகம் செய்யலாம்?",
    "డెలివరీకి ఏ రోజు, ఏ సమయం అనుకూలం?",
    "ವಿತರಣೆಗೆ ಯಾವ ದಿನ, ಯಾವ ಸಮಯ ಅನುಕೂಲ?",
    "Delivery ke liye kaunsa din aur time theek rahega?",
)
SUNDAY = translations(
    "{day} को रविवार है। रविवार को डिलीवरी नहीं होती। क्या {choices} ठीक रहेगा?",
    "{day} ஞாயிற்றுக்கிழமை என்பதால் விநியோகம் இல்லை. {choices} வசதியாக இருக்குமா?",
    "{day} ఆదివారం కావడంతో డెలివరీ ఉండదు. {choices} మీకు అనుకూలమా?",
    "{day} ಭಾನುವಾರವಾದ್ದರಿಂದ ವಿತರಣೆ ಇಲ್ಲ. {choices} ನಿಮಗೆ ಅನುಕೂಲವೇ?",
    "{day} ko Sunday hai. Sunday ko delivery nahi hoti. Kya {choices} theek rahega?",
)
OR = translations(" या ", " அல்லது ", " లేదా ", " ಅಥವಾ ", " ya ")

CHOOSE_DAY = translations(
    "{slot} के लिए कौन सा दिन ठीक रहेगा — {choices}?",
    "{slot} எந்த நாள் வசதியாக இருக்கும் — {choices}?",
    "{slot} ఏ రోజు అనుకూలం — {choices}?",
    "{slot} ಯಾವ ದಿನ ಅನುಕೂಲ — {choices}?",
    "{slot} ke liye kaunsa din theek rahega — {choices}?",
)

OPENINGS = {
    "CUSTOMER_NOT_REACHABLE": translations(
        "हम आपसे संपर्क नहीं कर पाए। दोबारा डिलीवरी के लिए कौन सा दिन और समय ठीक रहेगा?",
        "உங்களைத் தொடர்புகொள்ள முடியவில்லை. மீண்டும் எந்த நாள், எந்த நேரத்தில் டெலிவரி செய்யலாம்?",
        "మిమ్మల్ని సంప్రదించలేకపోయాం. మళ్లీ డెలివరీ చేయడానికి ఏ రోజు, ఏ సమయం అనుకూలం?",
        "ನಿಮ್ಮನ್ನು ಸಂಪರ್ಕಿಸಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ. ಮತ್ತೆ ವಿತರಿಸಲು ಯಾವ ದಿನ, ಯಾವ ಸಮಯ ಅನುಕೂಲ?",
        "Aapse contact nahi ho paaya. Delivery ke liye kaunsa din aur time theek rahega?",
    ),
    "FUTURE_DELIVERY_REQUESTED": translations(
        "आपने डिलीवरी बाद में मांगी थी। कौन सा दिन और समय ठीक रहेगा?",
        "பிறகு டெலிவரி செய்யச் சொன்னீர்கள். எந்த நாள், எந்த நேரம் வசதியாக இருக்கும்?",
        "డెలివరీ తర్వాత చేయమని అడిగారు. ఏ రోజు, ఏ సమయం అనుకూలం?",
        "ನಂತರ ವಿತರಿಸಲು ಕೇಳಿದ್ದೀರಿ. ಯಾವ ದಿನ, ಯಾವ ಸಮಯ ಅನುಕೂಲ?",
        "Aapne delivery baad mein maangi thi. Kaunsa din aur time theek rahega?",
    ),
    "ADDRESS_ISSUE": translations(
        "सही पता भेजें। मकान नंबर, गली, पास की पहचान, शहर और छह अंकों का पिनकोड भी लिखें।",
        "சரியான முகவரியை அனுப்புங்கள். வீட்டு எண், தெரு, அருகிலுள்ள அடையாளம், நகரம், ஆறு இலக்க அஞ்சல் குறியீடு ஆகியவற்றைச் சேர்க்கவும்.",
        "సరైన చిరునామా పంపండి. ఇంటి నంబర్, వీధి, దగ్గరలోని గుర్తు, నగరం, ఆరు అంకెల పిన్‌కోడ్ చేర్చండి.",
        "ಸರಿಯಾದ ವಿಳಾಸ ಕಳುಹಿಸಿ. ಮನೆ ಸಂಖ್ಯೆ, ರಸ್ತೆ, ಹತ್ತಿರದ ಗುರುತು, ನಗರ ಮತ್ತು ಆರು ಅಂಕಿಯ ಪಿನ್‌ಕೋಡ್ ಸೇರಿಸಿ.",
        "Sahi address bhejein. House number, street, landmark, city aur 6 digit ka pincode bhi likhein.",
    ),
    prepaid.REASON: QUESTIONS[prepaid.OPENING],
    returns.REASON: QUESTIONS[returns.OPENING],
}


def order_label(event):
    """Use catalog labels only, never free-form courier notes or customer fields."""
    def label(value):
        if not isinstance(value, str) or not 0 < len(value.strip()) <= 55:
            return ""
        if any(not (c.isalpha() or c in " -&'.") for c in value) or not any(c.isalpha() for c in value):
            return ""
        return " ".join(value.split())

    brand = label(event.get("brand"))
    items = event.get("items")
    if not isinstance(items, list) or not items:
        return brand
    first = items[0] if isinstance(items[0], dict) else {}
    product = label(first.get("name"))
    if not product:
        return brand
    if brand and not product.casefold().startswith(brand.casefold()):
        product = f"{brand} · {product}"
    if len(items) > 1:
        product += f" + {len(items) - 1}"
    return product


def greeting(event, code, question):
    order = order_label(event)
    intro = {
        "en": f"Hi! This is Dellivery. We’re getting in touch about your order ({order}).",
        "hi": f"नमस्ते! डेलिवरी की ओर से आपके ऑर्डर ({order}) के बारे में एक सवाल है।",
        "ta": f"வணக்கம்! டெல்லிவரியிலிருந்து உங்கள் ஆர்டர் ({order}) பற்றிய செய்தி.",
        "te": f"నమస్కారం! డెలివరీ నుంచి మీ ఆర్డర్ ({order}) గురించి సందేశం.",
        "kn": f"ನಮಸ್ಕಾರ! ಡೆಲ್ಲಿವರಿಯಿಂದ ನಿಮ್ಮ ಆರ್ಡರ್ ({order}) ಕುರಿತು ಸಂದೇಶ.",
        "hinglish": f"Hi! Dellivery se aapke order ({order}) ke baare mein ek sawaal hai.",
    }
    greeting_text = intro[code] if order else intro[code].replace(" ()", "")
    return f"{greeting_text} {question}"
