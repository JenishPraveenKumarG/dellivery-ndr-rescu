import './chat-keyboard'
import { ChatLanguage, QuickReplyLabel, verificationStatus, openingText, quickReply, useChatLanguage } from './chat-language'
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

type Stage = 'awaiting_reply' | 'awaiting_confirmation' | 'pending' | 'verified' | 'failed' | 'stopped' | 'guardrails' | 'staff'
type Message = { role: 'assistant' | 'customer' | 'staff'; text: string }
type Reply = { reply_language?: string; state: Stage; messages: Message[]; needs_time?: boolean }
type Conversation = Reply & { conversation_id: string; openings?: Record<string, string>; awb: string; cursor?: number; flow?: 'address' | 'prepaid' | 'return' }

const opening: Message = { role: 'assistant', text: 'Hi! You asked for a later delivery. When should we try again?' }
const quickReplies = ['Tomorrow morning', 'Tomorrow afternoon', 'Tomorrow evening']

const icons = {
  brand: <><path d="m5 7 10 0-3.6 4.3H3"/><path d="M14 7h2.2a4 4 0 0 1 0 8H9l3.5-4.2"/><path d="M5 15h2"/></>,
  package: <><path d="M21 8v8.2a2 2 0 0 1-1 1.7l-7 4a2 2 0 0 1-2 0l-7-4a2 2 0 0 1-1-1.7V8a2 2 0 0 1 1-1.7l7-4a2 2 0 0 1 2 0l7 4A2 2 0 0 1 21 8Z"/><path d="m3.3 7 8.7 5 8.7-5M12 12v10m-4.5-17.5 9 5.1"/></>,
  send: <><path d="m22 2-7 20-4-9-9-4 20-7ZM22 2 11 13"/></>,
  check: <path d="m5 12 4 4L19 6"/>,
  arrow: <path d="M5 12h14m-6-6 6 6-6 6"/>,
  calendar: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18m-13 5h2m4 0h2"/></>,
  chat: <path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.6-3.3A7.5 7.5 0 1 1 20 11.5Z"/>,
  clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  info: <><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/></>,
}

function Icon({ name, size = 20 }: { name: keyof typeof icons; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {icons[name]}
    </svg>
  )
}

class ChatError extends Error {
  constructor(readonly status: number, message: string) { super(message) }
}

async function post<T>(path: string, body?: { text: string; language: string }): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    throw new ChatError(response.status, typeof data?.detail === 'string' ? data.detail : 'Could not connect to delivery support.')
  }
  return data
}

function previewDate(text: string) {
  const indiaToday = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' })
  const parts = Object.fromEntries(indiaToday.formatToParts(new Date()).map(({ type, value }) => [type, value]))
  const day = new Date(Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day)))
  if (/day after tomorrow/i.test(text)) day.setUTCDate(day.getUTCDate() + 2)
  else if (/tomorrow/i.test(text)) day.setUTCDate(day.getUTCDate() + 1)
  else if (!/today/i.test(text)) return null
  const slot = /\b(morning|afternoon|evening)\b/i.exec(text)?.[1]?.toLowerCase()
  if (!slot || day.getUTCDay() === 0) return null
  return `${day.toISOString().slice(0, 10)} (${slot})`
}

function App() {
  const [mode, setMode] = useState<'connecting' | 'live' | 'preview' | 'offline' | 'unavailable'>('connecting')
  const [chat, setChat] = useState<Conversation | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [stage, setStage] = useState<Stage>('awaiting_reply')
  const [needsTime, setNeedsTime] = useState(false)
  const language = useChatLanguage(chat?.conversation_id)
  const chips = quickReply(language.language, chat?.reply_language)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [previewSlot, setPreviewSlot] = useState('')
  const messageList = useRef<HTMLDivElement>(null)
  const composer = useRef<HTMLInputElement>(null)
  const cursor = useRef(0)

  async function connect() {
    if (location.protocol === 'file:') {
      showPreview()
      return
    }
    setMode('connecting')
    setNotice('')
    setMessages([])
    setChat(null)
    try {
      const data = await post<Conversation>('/api/customer/conversations')
      cursor.current = data.cursor ?? 0
      setChat(data)
      setMessages(data.messages)
      setStage(data.state)
      setNeedsTime(Boolean(data.needs_time))
      setMode('live')
    } catch (error) {
      if (error instanceof ChatError && error.status === 404 && error.message === 'Not Found') {
        showPreview()
        return
      }
      if (error instanceof ChatError && error.status === 404 &&
          ['Open failed delivery not found.', 'No unused open reschedule shipment was found.',
            'No unused open address correction shipment was found.',
            'No unused open cash-on-delivery shipment was found.',
            'No unused open refused shipment was found.'].includes(error.message)) {
        setMode('unavailable')
        setNotice('No open failed delivery was found for this test shipment. Try another shipment or use the preview.')
        return
      }
      setMode('offline')
      setNotice(error instanceof ChatError ? error.message : 'Delivery support is temporarily unavailable.')
    }
  }

  useEffect(() => { void connect() }, [])
  useEffect(() => {
    if (mode !== 'live' || !chat || busy || stage === 'verified' || stage === 'stopped' || stage === 'guardrails') return
    if (chat.cursor === undefined && stage !== 'pending') return
    let disposed = false
    let checking = false
    const timer = window.setInterval(async () => {
      if (checking) return
      checking = true
      try {
        const response = await fetch(`/api/customer/conversations/${chat.conversation_id}/updates?after=${cursor.current}`, { cache: 'no-store' })
        if (!response.ok || disposed) return
        const update: Reply & { cursor: number } = await response.json()
        if (disposed) return
        cursor.current = update.cursor
        if (update.messages.length) setMessages(previous => [...previous, ...update.messages])
        if (stage === 'pending' || update.state === 'verified' || update.state === 'failed' || update.state === 'staff' || update.state === 'stopped' || update.state === 'guardrails') setStage(update.state)
      } catch {
        // Keep the open chat usable while the next background check retries.
      } finally {
        checking = false
      }
    }, 2000)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [chat, mode, stage, busy])
  useEffect(() => {
    const list = messageList.current
    if (list) list.scrollTop = list.scrollHeight
  }, [messages, busy, notice, stage])

  function showPreview() {
    setChat(null)
    setMessages([opening])
    setStage('awaiting_reply')
    setNeedsTime(false)
    setNotice('')
    setMode('preview')
  }

  function previewReply(text: string): Reply {
    if (text.toLowerCase() === 'stop') return {
      state: 'stopped', messages: [{ role: 'assistant', text: 'Sorry for the inconvenience. Thank you for your time. We’ll stop sending messages about this delivery.' }],
    }
    if (stage === 'awaiting_confirmation') {
      return text.toLowerCase() === 'yes'
        ? { state: 'verified', messages: [{ role: 'assistant', text: `Preview complete. In a live chat, your delivery would now be booked for ${previewSlot}.` }] }
        : { state: stage, messages: [{ role: 'assistant', text: `Shall I book ${previewSlot}? Type yes to confirm.` }] }
    }
    const slot = previewDate(text)
    if (!slot) return { state: 'awaiting_reply', messages: [{ role: 'assistant', text: 'Please choose a delivery day and time. For example, “Tomorrow afternoon”. Deliveries aren’t scheduled on Sundays.' }] }
    setPreviewSlot(slot)
    return { state: 'awaiting_confirmation', messages: [{ role: 'assistant', text: `Shall I book ${slot}? Type yes to confirm.` }] }
  }

  async function send(value: string, visibleText?: string) {
    const text = value.trim()
    if (!text || busy || stage === 'pending' || (mode !== 'live' && mode !== 'preview')) return
    setMessages(previous => [...previous, { role: 'customer', text: visibleText ?? text }])
    setDraft('')
    setNotice('')
    setBusy(true)
    try {
      const result = mode === 'preview'
        ? previewReply(text)
        : await post<Reply>(`/api/customer/conversations/${chat?.conversation_id}/messages`, { text, language: visibleText ? chips.code : language.language })
      if (result.reply_language) {
        setChat(current => current && { ...current, reply_language: result.reply_language })
      }
      setStage(result.state)
      setNeedsTime(Boolean(result.needs_time))
      setMessages(previous => [...previous, ...result.messages])
    } catch (error) {
      if (error instanceof ChatError && error.message.endsWith('is pending verification.')) {
        setStage('pending')
        return
      }
      if (error instanceof ChatError && error.message.endsWith('needs staff review.')) {
        setStage('failed')
        return
      }
      if (error instanceof ChatError && error.message.startsWith("I couldn't look up a delivery slot")) {
        setStage('awaiting_reply')
        setDraft(text)
      }
      setNotice(error instanceof ChatError ? error.message : 'The connection was interrupted. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  const finished = stage === 'verified' || stage === 'stopped' || stage === 'guardrails'
  const isAddress = chat?.flow === 'address'
  const isPrepaid = chat?.flow === 'prepaid'
  const isReturn = chat?.flow === 'return'
  const available = mode === 'live' || mode === 'preview'
  const showOptions = available && !busy &&
    ((!isAddress && !isPrepaid && stage === 'awaiting_reply') || stage === 'awaiting_confirmation')
  const confirmLabel = isReturn ? 'Confirm return' : isPrepaid ? 'Switch to online payment' : isAddress ? 'Confirm address' : 'Confirm slot'
  const progress = verificationStatus(stage, chips.label)
  const status = !available ? (mode === 'connecting' ? 'Checking shipment' : 'No shipment connected')
    : stage === 'verified' ? (mode === 'preview' ? 'Preview complete' : isReturn ? 'Return requested' : isPrepaid ? 'Online payment selected' : isAddress ? 'Address updated' : 'Delivery rescheduled')
    : stage === 'pending' ? (isReturn ? 'Checking your return' : isPrepaid ? 'Checking your payment mode' : isAddress ? 'Checking your address update' : 'Checking your booking')
    : stage === 'staff' ? 'With delivery support'
    : stage === 'guardrails' ? 'Chat closed' : stage === 'stopped' ? 'Messages stopped' : 'Delivery attempt missed'

  return (
    <div className="page">
      <header className="topbar">
        <a className="brand" href="/"><span className="brand-mark" aria-hidden="true">d</span><span>dellivery<span className="brand-dot">.</span></span></a>
        <span className="top-meta"><span className="top-divider" />Customer workspace</span>
      </header>

      <main className="layout">
        <aside className="context">
          <div className="intro">
            <h1>{isReturn ? 'Manage your parcel' : isPrepaid ? 'Pay online' : isAddress ? 'Update your address' : 'Arrange delivery'}</h1>
          </div>

          <section className="shipment" aria-label="Shipment summary">
            <div className="shipment-art" aria-hidden="true">
              <div className="orbit orbit-one" /><div className="orbit orbit-two" /><div className="orbit orbit-three" />
              <span className="trail trail-one" /><span className="trail trail-two" /><span className="trail trail-three" />
              <span className="parcel"><Icon name="package" size={51} /></span>
              <span className="art-star">✳</span><span className="art-dot" />
            </div>
            <div className="shipment-details">
              <span className="label">YOUR SHIPMENT</span>
              <strong>{chat?.awb || (mode === 'preview' ? 'Demo shipment' : 'Shipment details')}</strong>
              <div className={`shipment-status ${stage === 'verified' ? 'success' : ''}`}>
                <span className="status-dot" />{status}
              </div>
            </div>
          </section>
          {!isAddress && !isPrepaid && !isReturn && <p className="local-time"><Icon name="clock" size={15} /> Delivery times are shown in India time.</p>}
        </aside>

        <section className="chat" aria-label="Delivery support chat">
          <header className="chat-top">
            <span className="agent-mark"><Icon name="brand" size={28} /></span>
            <div><h2>Dellivery Assistant</h2><p><span className="online-dot" /> Delivery support</p></div>
            <span className={`mode-pill ${mode === 'preview' ? 'is-preview' : ''}`}>
              {mode === 'live' ? 'Sandbox chat' : mode === 'preview' ? 'Preview mode' : mode === 'offline' ? 'Offline' : mode === 'unavailable' ? 'Shipment unavailable' : 'Connecting'}
            </span>
            <ChatLanguage {...language} disabled={busy || mode !== 'live'} />
          </header>

          <div className="messages" role="log" aria-label="Conversation messages" ref={messageList}>
            <div className="day-separator"><span />Today<span /></div>
            {mode === 'preview' && <div className="mode-note"><Icon name="info" size={15} /> Preview only. No shipment changes are sent.</div>}
            {messages.map((message, index) => {
              const paymentLink = isPrepaid && message.role === 'assistant' && stage === 'verified'
                ? /^(.*)\n(https:\/\/\S+)$/i.exec(message.text)
                : null
              return (
                <div className={`message-row ${message.role === 'customer' ? 'customer' : 'assistant'}`} key={index}>
                  {message.role !== 'customer' && <div className="mini-agent"><Icon name="brand" size={18} /></div>}
                  <div className="message-content">
                    <span className="message-name">{message.role === 'staff' ? 'Delivery support' : message.role === 'assistant' ? 'Dellivery Assistant' : 'You'}</span>
                    <div className={`bubble ${stage === 'verified' && index === messages.length - 1 ? 'verified-bubble' : ''}`}>
                      {stage === 'verified' && index === messages.length - 1 && <Icon name="check" size={18} />}
                      {paymentLink ? (
                        <span>{paymentLink[1]}<br />
                          <a href={paymentLink[2]} target="_blank" rel="noopener noreferrer">Open payment link</a>
                        </span>
                      ) : openingText(message.text, index, language.language, chat?.openings)}
                    </div>
                  </div>
                </div>
              )
            })}
            {progress && <div className="message-row assistant" role="status"><div className="mini-agent"><Icon name="brand" size={18} /></div><div className="bubble">{progress}</div></div>}
            {busy && <div className="message-row assistant"><div className="mini-agent"><Icon name="brand" size={18} /></div><div className="typing" aria-label="Dellivery Assistant is typing"><i /><i /><i /></div></div>}
            {showOptions && (
              <div className="suggestions">
                {stage === 'awaiting_reply' ? (isReturn ? ['Keep parcel', 'Return parcel'] : needsTime ? ['Morning', 'Afternoon', 'Evening'] : quickReplies).map(text => (
                  <button className="chip" key={text} onClick={() => void send(text, chips.label(text))}><Icon name={isReturn ? 'package' : 'calendar'} size={15} /><QuickReplyLabel text={chips.label(text)} /></button>
                )) : (
                  <>
                    <button className="chip confirm" onClick={() => void send('yes', chips.label('Yes'))}>
                      <Icon name="check" size={16} />
                      {chips.label(confirmLabel)}
                    </button>
                    {isReturn && stage === 'awaiting_confirmation' &&
                      <button className="chip" onClick={() => void send('Keep parcel', chips.label('Keep parcel'))}>{chips.label('Keep parcel')}</button>}
                  </>
                )}
              </div>
            )}
            {notice && <div className="notice" role="status"><Icon name="info" size={17} /><span>{notice}</span>
              {mode === 'offline' || mode === 'unavailable' ? <><button onClick={() => void connect()}>Reconnect</button><button onClick={showPreview}>Try preview</button></>
                : stage !== 'pending' && <button onClick={() => void connect()}>Reconnect</button>}</div>}
            {(stage === 'stopped' || stage === 'guardrails') && <div className="mode-note">This conversation is closed.</div>}
            {stage === 'staff' && <div className="mode-note">Delivery support is handling this conversation.</div>}
          </div>

          <footer className="chat-bottom">
            <form className="composer" onSubmit={event => { event.preventDefault(); void send(draft); composer.current?.focus() }}>
              <Icon name="chat" size={21} />
              <input aria-label="Message" ref={composer} value={draft} onChange={event => setDraft(event.target.value)}
                placeholder={finished ? 'Conversation complete' : 'Type your message…'}
                maxLength={600} disabled={!available || finished || stage === 'failed' || stage === 'pending'} />
              <button type="submit" aria-label="Send message" disabled={!available || finished || stage === 'pending' || stage === 'failed' || busy || !draft.trim()}><Icon name="send" size={19} /></button>
            </form>
          </footer>
        </section>
      </main>
      <footer className="workspace-copyright">© 2026 Dellivery</footer>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
