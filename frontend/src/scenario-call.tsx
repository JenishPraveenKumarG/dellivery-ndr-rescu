import { callWords, matchingVoices } from './call-wording'
import { useEffect, useRef, useState } from 'react'

type Phase = 'idle' | 'connecting' | 'ringing' | 'connected' | 'done'
type EventName = 'ringing' | 'answered' | 'missed' | 'declined' | 'ended'
type Recognition = {
  lang: string
  start(): void
  abort(): void
  onresult: (event: {results: ArrayLike<ArrayLike<{transcript: string}>>}) => void
  onerror: (event: {error: string}) => void
  onend: () => void
}
type BrowserSpeech = Window & {
  SpeechRecognition?: new () => Recognition
  webkitSpeechRecognition?: new () => Recognition
}
const locale: Record<string, string> = {
  en: 'en-IN', hi: 'hi-IN', ta: 'ta-IN', te: 'te-IN', kn: 'kn-IN', hinglish: 'hi-IN',
}
const wait = (ms: number) => new Promise(resolve => window.setTimeout(resolve, ms))

type Props = {
  active: boolean
  waiting: boolean
  sending: boolean
  followUp: boolean
  turn: number
  reason: string
  brand: string
  prompt: string
  language: string
  record: (body: {call_id: string; event: EventName}) => Promise<unknown>
  reply: (text: string) => Promise<void>
  onBusy: (busy: boolean) => void
}

function Phone({ down = false }: { down?: boolean }) {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"
    style={{ transform: down ? 'rotate(135deg)' : undefined }}>
    <path d="M6.6 10.8a15 15 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.24 12 12 0 0 0 4.1.7 1.5 1.5 0 0 1 1.5 1.5V21a1 1 0 0 1-1 1A19 19 0 0 1 2 3a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1 13 13 0 0 0 .8 4.5 1 1 0 0 1-.25 1Z"/>
  </svg>
}

export function ScenarioCall({ active, waiting, sending, followUp, turn, prompt, reason, brand, language, record, reply, onBusy }: Props) {
  const [phase, setPhase] = useState<Phase>('idle')
  const [seconds, setSeconds] = useState(15)
  const [elapsed, setElapsed] = useState(0)
  const [speaking, setSpeaking] = useState(false)
  const [listening, setListening] = useState(false)
  const [hint, setHint] = useState('')
  const callId = useRef('')
  const recognition = useRef<Recognition | null>(null)
  const retry = useRef(0)
  const speechTimer = useRef(0)
  const lastSpoken = useRef(-1)
  const live = useRef(false)
  const connected = useRef(false)
  const speech = window as BrowserSpeech
  const Recognizer = speech.SpeechRecognition || speech.webkitSpeechRecognition
  const available = Recognizer && window.speechSynthesis && window.isSecureContext
  const ringing = phase === 'ringing'
  const talking = phase === 'connected'
  const lang = locale[language] || 'en-IN'

  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([])
  const [choice, choose] = useState('')
  useEffect(() => {
    if (!active || !available) return
    const synth = window.speechSynthesis
    const refresh = () => setVoices(matchingVoices(lang))
    refresh()
    synth.addEventListener('voiceschanged', refresh)
    return () => synth.removeEventListener('voiceschanged', refresh)
  }, [active, available, lang])

  useEffect(() => {
    if (!active || phase !== 'idle' || !waiting || sending) {
      setSeconds(15)
      return
    }
    const until = Date.now() + 15000
    setSeconds(15)
    const timer = window.setInterval(() => {
      const left = Math.max(0, Math.ceil((until - Date.now()) / 1000))
      setSeconds(left)
      if (!left) clearInterval(timer)
    }, 250)
    return () => clearInterval(timer)
  }, [active, waiting, sending, turn, phase])

  // Only call events are idempotent. Never replay a customer confirmation on a network error.
  async function signal(event: EventName) {
    for (let attempt = 0; ; attempt++) {
      try {
        await record({ call_id: callId.current, event })
        return
      } catch (error) {
        const status = (error as { status?: number }).status
        if (attempt >= 2 || (status && status < 500 && status !== 429)) throw error
        if (!live.current && (event === 'ringing' || event === 'answered')) throw error
        if (event === 'ringing' || event === 'answered') {
          setHint('Retrying connection in ' + 2 ** attempt + 's…')
        }
        await wait(1000 * 2 ** attempt)
      }
    }
  }

  function stopMic() {
    clearTimeout(retry.current)
    const mic = recognition.current
    recognition.current = null
    mic?.abort()
    setListening(false)
  }

  function finish(event: 'declined' | 'missed' | 'ended') {
    if (!live.current) return
    live.current = false
    connected.current = false
    stopMic()
    clearTimeout(speechTimer.current)
    window.speechSynthesis?.cancel()
    setPhase('done')
    onBusy(false)
    void signal(event).catch(() => setHint('Could not sync the call outcome.'))
  }

  useEffect(() => {
    if (!active) {
      finish(connected.current ? 'ended' : 'missed')
      return
    }
    return () => finish(connected.current ? 'ended' : 'missed')
  }, [active])

  useEffect(() => {
    if (!ringing) return
    const timeout = window.setTimeout(() => finish('missed'), 25000)
    return () => clearTimeout(timeout)
  }, [ringing])

  useEffect(() => {
    if (!talking) return
    const start = Date.now()
    const timer = window.setInterval(() => setElapsed(Math.floor((Date.now() - start) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [talking])

  function speak(first: boolean) {
    stopMic()
    setHint('')
    const line = callWords(prompt, first, followUp, reason, brand, language)
    const parts = line.match(/[^.!?।]+[.!?।]*\s*/gu)?.map(part => part.trim()).filter(Boolean) || [line]
    const selected = voices.find(v => v.voiceURI === choice) || voices[0]
    setSpeaking(true)

    function play(index: number) {
      if (!live.current || !connected.current) return
      const part = parts[index] ?? ''
      const voice = new SpeechSynthesisUtterance(part)
      if (selected) voice.voice = selected
      voice.lang = selected?.lang || lang
      // Keep the voice's original pitch. Give dates and decisions a little more room.
      voice.rate = /\d/.test(part) ? .93 : part.endsWith('?') ? .97 : 1
      function failed() {
        clearTimeout(speechTimer.current)
        if (!live.current) return
        setSpeaking(false)
        setHint('Could not play this voice. Read the message below.')
        if (!waiting) finish('ended')
      }
      voice.onend = () => {
        clearTimeout(speechTimer.current)
        if (!live.current) return
        if (index + 1 < parts.length) {
          const pause = part.endsWith('?') ? 350 : first && index === 0 ? 240 : 165
          speechTimer.current = window.setTimeout(() => play(index + 1), pause)
          return
        }
        setSpeaking(false)
        if (!waiting) finish('ended')
      }
      voice.onerror = failed
      speechTimer.current = window.setTimeout(() => {
        voice.onend = voice.onerror = null
        window.speechSynthesis.cancel()
        failed()
      }, Math.max(18000, part.length * 150))
      window.speechSynthesis.speak(voice)
    }
    play(0)
  }

  useEffect(() => {
    if (ringing && !waiting) finish('missed')
    if (!talking || sending) return
    if (lastSpoken.current !== turn && prompt) {
      const first = lastSpoken.current === -1
      lastSpoken.current = turn
      speak(first)
    } else if (!waiting && !speaking) finish('ended')
  }, [turn, ringing, talking, sending, waiting])

  async function begin(answer: boolean) {
    if (!answer) {
      live.current = true
      callId.current = crypto.randomUUID().replaceAll('-', '')
    }
    setPhase('connecting')
    onBusy(true)
    try {
      await signal(answer ? 'answered' : 'ringing')
      if (!live.current) return
      setHint('')
      connected.current = answer
      setPhase(answer ? 'connected' : 'ringing')
    } catch (error) {
      live.current = false
      onBusy(false)
      setPhase('done')
      setHint((error as Error).message || 'Call unavailable. Continue in chat.')
    }
  }

  function listen(attempt = 0) {
    clearTimeout(retry.current)
    if (!Recognizer || !connected.current || sending || speaking || recognition.current) return
    setHint('')
    setListening(true)
    const mic = new Recognizer()
    recognition.current = mic
    mic.lang = lang
    mic.onresult = event => {
      if (recognition.current !== mic) return
      const text = event.results[0]?.[0]?.transcript.trim()
      stopMic()
      if (text) void reply(text)
    }
    mic.onerror = event => {
      if (recognition.current !== mic) return
      stopMic()
      if (event.error === 'network' && attempt < 2) {
        const delay = 2 ** attempt
        setHint('Reconnecting microphone in ' + delay + 's…')
        retry.current = window.setTimeout(() => listen(attempt + 1), delay * 1000)
      } else {
        setHint(event.error === 'not-allowed' ? 'Allow microphone access in your browser or return to chat.'
          : 'Could not hear you. Tap the mic to try again.')
      }
    }
    mic.onend = () => {
      if (recognition.current === mic) {
        stopMic()
        setHint('No speech detected. Tap Speak to try again.')
      }
    }
    try { mic.start() }
    catch { stopMic(); setHint('Microphone unavailable. Check browser permissions.') }
  }

  if (!active) return null
  if (phase === 'done') return hint ? <span className="voice-note" role="status">{hint}</span> : null
  if (phase === 'idle') {
    if (!waiting) return null
    return <button className="voice-start" disabled={!available || sending || seconds > 0}
      title={!available ? 'Use Chrome on localhost or HTTPS for browser voice' : 'Call customer in this chat'}
      onClick={() => void begin(false)}><Phone/>{!available ? 'Voice unavailable' : seconds ? 'Call in ' + seconds + 's' : 'Call'}</button>
  }
  return <div className="voice-layer" role="dialog" aria-label="Delivery voice call">
    <div className={'voice-orb' + (ringing || speaking || listening ? ' pulsing' : '')}>d</div>
    <h2>Dellivery Assistant</h2>
    <div role="status">{ringing ? 'Incoming voice call' : !talking ? 'Connecting…' :
      [Math.floor(elapsed / 60), elapsed % 60].map(n => String(n).padStart(2,'0')).join(':') +
      ' · ' + (sending ? 'Thinking…' : speaking ? 'Speaking' : listening ? 'Listening…' : 'Your turn')}</div>
    {talking && <blockquote>{prompt.replace(/https?:\/\/\S+/g, '')}</blockquote>}
    <p>{hint || (ringing ? 'In-browser call · Your browser may send speech to its recognition service.'
      : talking && waiting ? 'Tap the mic and speak. Your words will be sent to this chat.' : '')}</p>
    {ringing && voices.length > 1 && <select aria-label="Assistant voice" className="voice-picker"
      value={choice} onChange={event => choose(event.target.value)}>
      <option value="">Auto · {voices[0]?.name}</option>
      {voices.map(v => <option key={v.voiceURI} value={v.voiceURI}>{v.name} · {v.lang}</option>)}
    </select>}
    <div className="voice-controls">
      {ringing && <button onClick={() => finish('declined')}><Phone down/>Decline</button>}
      {ringing && <button onClick={() => void begin(true)}><Phone/>Answer</button>}
      {talking && <>
        <button disabled={sending || speaking || !waiting} onClick={() => listening ? stopMic() : listen()}>
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3"/></svg>
          {listening ? 'Cancel mic' : 'Speak'}</button>
        <button onClick={() => finish('ended')}><Phone down/>End call</button>
      </>}
    </div>
  </div>
}
