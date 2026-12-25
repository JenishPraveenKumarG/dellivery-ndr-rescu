import React, { useState } from 'react'
import './chat-language.css'

const languages = {
  auto: 'Auto',
  en: 'English',
  ta: 'Tamil',
  te: 'Telugu',
  hi: 'Hindi',
  kn: 'Kannada',
  hinglish: 'Hinglish',
}

export function openingText(text: string, index: number, language: string, openings?: Record<string, string>) {
  return index === 0 ? openings?.[language] ?? text : text
}

export function useChatLanguage(id?: string) {
  const key = id && 'delivery-language-' + id
  const [preferences, setPreferences] = useState<Record<string, string>>({})
  let language = key ? preferences[key] : undefined
  if (key && !language) {
    try {
      language = sessionStorage.getItem(key) ?? 'auto'
    } catch {
      language = 'auto'
    }
  }
  function select(value: string) {
    if (!key) return
    setPreferences(previous => ({ ...previous, [key]: value }))
    try {
      sessionStorage.setItem(key, value)
    } catch {
      // Private browsing may disable storage. Keep the in-memory selection.
    }
  }
  return { language: language ?? 'auto', select }
}

export function ChatLanguage({ language, select, disabled }: ReturnType<typeof useChatLanguage> & { disabled: boolean }) {
  return <select className="chat-language" aria-label="Reply language" title="Auto follows your messages. Choose a language for the greeting and future replies."
    value={language} disabled={disabled} onChange={event => select(event.target.value)}>
    {Object.entries(languages).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
  </select>
}

function translate(hi: string, ta: string, te: string, kn: string, hinglish: string) {
  return { hi, ta, te, kn, hinglish }
}

const labels: Record<string, Record<string, string>> = {
  'Tomorrow morning': translate('कल सुबह', 'நாளை காலை', 'రేపు ఉదయం', 'ನಾಳೆ ಬೆಳಿಗ್ಗೆ', 'Kal subah'),
  'Tomorrow afternoon': translate('कल दोपहर', 'நாளை மதியம்', 'రేపు మధ్యాహ్నం', 'ನಾಳೆ ಮಧ್ಯಾಹ್ನ', 'Kal dopahar'),
  'Tomorrow evening': translate('कल शाम', 'நாளை மாலை', 'రేపు సాయంత్రం', 'ನಾಳೆ ಸಂಜೆ', 'Kal shaam'),
  Morning: translate('सुबह', 'காலை', 'ఉదయం', 'ಬೆಳಿಗ್ಗೆ', 'Subah'),
  Afternoon: translate('दोपहर', 'மதியம்', 'మధ్యాహ్నం', 'ಮಧ್ಯಾಹ್ನ', 'Dopahar'),
  Evening: translate('शाम', 'மாலை', 'సాయంత్రం', 'ಸಂಜೆ', 'Shaam'),
  Yes: translate('हाँ', 'ஆம்', 'అవును', 'ಹೌದು', 'Haan'),
  'Confirm slot': translate('समय पक्का करें', 'நேரத்தை உறுதிப்படுத்து', 'సమయాన్ని నిర్ధారించండి', 'ಸಮಯ ದೃಢೀಕರಿಸಿ', 'Slot confirm karein'),
  'Confirm address': translate('पता पक्का करें', 'முகவரியை உறுதிப்படுத்து', 'చిరునామా నిర్ధారించండి', 'ವಿಳಾಸ ದೃಢೀಕರಿಸಿ', 'Address confirm karein'),
  'Keep parcel': translate('पार्सल चाहिए', 'பார்சல் வேண்டும்', 'పార్సిల్ కావాలి', 'ಪಾರ್ಸೆಲ್ ಬೇಕು', 'Parcel rakhna hai'),
  'Return parcel': translate('पार्सल वापस भेजें', 'பார்சலைத் திருப்பி அனுப்பவும்', 'పార్సిల్ తిరిగి పంపండి', 'ಪಾರ್ಸೆಲ್ ಹಿಂದಕ್ಕೆ ಕಳುಹಿಸಿ', 'Parcel wapas bhejein'),
  'Confirm return': translate('वापसी की पुष्टि करें', 'திருப்பி அனுப்ப உறுதிப்படுத்து', 'తిరిగి పంపడం నిర్ధారించండి', 'ಹಿಂದಿರುಗಿಸಲು ದೃಢೀಕರಿಸಿ', 'Return confirm karein'),
  'Switch to online payment': translate('ऑनलाइन भुगतान चुनें', 'ஆன்லைன் கட்டணத்திற்கு மாறவும்', 'ఆన్‌లైన్ చెల్లింపుకు మారండి', 'ಆನ್‌ಲೈನ್ ಪಾವತಿಗೆ ಬದಲಿಸಿ', 'Online payment chunein'),
  'Send STOP': translate('STOP भेजें', 'STOP அனுப்பு', 'STOP పంపండి', 'STOP ಕಳುಹಿಸಿ', 'STOP bhejein'),
  'Check update': translate('स्थिति देखें', 'நிலை பார்க்கவும்', 'స్థితి చూడండి', 'ಸ್ಥಿತಿ ನೋಡಿ', 'Update dekhein'),
  'Check booking': translate('बुकिंग देखें', 'பதிவைச் சரிபார்க்கவும்', 'బుకింగ్ చూడండి', 'ಬುಕಿಂಗ್ ಪರಿಶೀಲಿಸಿ', 'Booking dekhein'),
  'Check payment mode': translate('भुगतान का तरीका देखें', 'கட்டண முறையைப் பார்க்கவும்', 'చెల్లింపు విధానం చూడండి', 'ಪಾವತಿ ವಿಧಾನ ನೋಡಿ', 'Payment mode dekhein'),
  'Check address update': translate('पता जाँचें', 'முகவரியைச் சரிபார்க்கவும்', 'చిరునామా చూడండి', 'ವಿಳಾಸ ಪರಿಶೀಲಿಸಿ', 'Address dekhein'),
  'Check return': translate('वापसी की स्थिति देखें', 'திரும்ப அனுப்பிய நிலை பார்க்கவும்', 'రిటర్న్ స్థితి చూడండి', 'ಹಿಂದಿರುಗಿಸುವ ಸ್ಥಿತಿ ನೋಡಿ', 'Return status dekhein'),
}

export function quickReply(language: string, detected?: string) {
  const code = language === 'auto' ? detected ?? 'en' : language
  return {
    code,
    label: (text: string) => labels[text]?.[code] ?? text,
  }
}
