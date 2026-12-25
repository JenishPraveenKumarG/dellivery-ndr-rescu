const questions: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: 'Sorry we missed you. When would be a good time to try again?',
  FUTURE_DELIVERY_REQUESTED: 'You asked us to come back later. What day and time would suit you?',
  ADDRESS_ISSUE: 'Our driver had trouble finding the address. Could you tell me your house or flat number and street first?',
  COD_NOT_READY: 'We couldn’t collect cash at the door. Would you like to switch to online payment? Please say yes if you’d like to switch.',
  CUSTOMER_REFUSED: 'I just wanted to check if you still want the parcel. Should we keep it for you, or send it back?',
}

function introduction(language: string, brand: string) {
  const greetings: Record<string, string> = {
    en: `Hi, I’m Dellivery’s virtual assistant. I’m calling about your order${brand ? ' from ' + brand : ''}.`,
    hi: `नमस्ते, मैं डेलिवरी का वर्चुअल असिस्टेंट हूँ। यह कॉल आपके ${brand} ऑर्डर के बारे में है।`,
    ta: `வணக்கம், நான் டெல்லிவரியின் குரல் உதவியாளர். உங்கள் ${brand} ஆர்டர் பற்றிப் பேச அழைத்திருக்கிறேன்.`,
    te: `నమస్కారం, నేను డెలివరీ వాయిస్ అసిస్టెంట్‌ని. మీ ${brand} ఆర్డర్ గురించి మాట్లాడటానికి కాల్ చేశాను.`,
    kn: `ನಮಸ್ಕಾರ, ನಾನು ಡೆಲ್ಲಿವರಿಯ ಧ್ವನಿ ಸಹಾಯಕ. ನಿಮ್ಮ ${brand} ಆರ್ಡರ್ ಬಗ್ಗೆ ಮಾತನಾಡಲು ಕರೆ ಮಾಡಿದ್ದೇನೆ.`,
    hinglish: `Hi, main Dellivery ka voice assistant hoon. Ye call aapke ${brand} order ke baare mein hai.`,
  }
  return greetings[language] || greetings.en
}

const followUpLines: Record<string, string> = {
  en: 'Thanks for replying in chat. Let’s pick up where we left off.',
  hi: 'चैट पर जवाब देने के लिए धन्यवाद। चलिए, वहीं से आगे बढ़ते हैं।',
  hinglish: 'Chat par reply karne ke liye thanks. Wahi se aage badhte hain.',
  ta: 'சாட்டில் பதில் அளித்ததற்கு நன்றி. நாம் விட்ட இடத்திலிருந்து தொடரலாம்.',
  te: 'చాట్‌లో స్పందించినందుకు ధన్యవాదాలు. మనం ఆపిన దగ్గర నుంచి కొనసాగిద్దాం.',
  kn: 'ಚಾಟ್‌ನಲ್ಲಿ ಉತ್ತರಿಸಿದ್ದಕ್ಕೆ ಧನ್ಯವಾದಗಳು. ನಾವು ನಿಲ್ಲಿಸಿದಲ್ಲಿಂದ ಮುಂದುವರಿಯೋಣ.',
}

export function callWords(prompt: string, first: boolean, followUp: boolean, reason: string, brand: string, language: string) {
  // Introduce the caller once. After chat has progressed, keep the exact outstanding question.
  const opening = first && !followUp
  let text = opening && language === 'en' ? questions[reason] || prompt : prompt
  if (opening && language !== 'en') {
    text = text.replace(/^.*?\([^()]*\)[.।]\s*/u, '')
  }
  text = text.replace(/https?:\/\/\S+/g, '')
    .replace(/Can we deliver on ([A-Za-z]+), (\d{1,2}) ([A-Za-z]+) in the (morning|afternoon|evening)\? Reply yes to confirm\./i,
      (_, day, date, month, slot) => {
        const suffix = ['th', 'st', 'nd', 'rd'][+date % 10] || 'th'
        const ordinal = +date >= 11 && +date <= 13 ? 'th' : suffix
        return `How about ${day} ${slot}, the ${date}${ordinal} of ${month}? Say yes to confirm.`
      })
    .replace(/(?:reply|type) yes/ig, 'say yes')
    .replace(/reply 'keep parcel' or 'return parcel'/ig, 'say keep parcel or return parcel')
    .replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, (_, y, m, d) => {
      const date = new Date(Date.UTC(+y, +m - 1, +d))
      return date.toLocaleDateString(language === 'hinglish' ? 'en-IN' : language + '-IN',
        { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC' })
    })
  if (!first) return text
  const bridge = followUp ? (followUpLines[language] || followUpLines.en) + ' ' : ''
  return introduction(language, brand) + ' ' + bridge + text
}

export function matchingVoices(lang: string) {
  const code = lang.split('-')[0]
  const matches = window.speechSynthesis.getVoices().filter(v => v.lang.split(/[-_]/)[0] === code)
  const score = (voice: SpeechSynthesisVoice) =>
    (voice.lang.replace('_', '-') === lang ? 5 : 0) +
    (/natural|neural|enhanced|premium/i.test(voice.name) ? 8 : 0) +
    (voice.default ? 1 : 0) - (/compact|espeak|mbrola/i.test(voice.name) ? 5 : 0)
  return matches.sort((a, b) => score(b) - score(a))
}
