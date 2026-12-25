import React, { useEffect, useRef, useState } from 'react'

const scenarios = [
  { id: 'unreachable', reason: 'CUSTOMER_NOT_REACHABLE', name: 'Customer unreachable', detail: 'Arrange another delivery attempt after a missed contact.', hint: 'Suggest a day and time, then confirm the slot.', icon: '↗' },
  { id: 'later', reason: 'FUTURE_DELIVERY_REQUESTED', name: 'Later delivery requested', detail: 'Book the date and time that work for the customer.', hint: 'Give the day first, then reply with a time of day.', icon: '◷' },
  { id: 'address', reason: 'ADDRESS_ISSUE', name: 'Address issue', detail: 'Collect and verify a corrected delivery address.', hint: 'Send the house number, street, landmark, city, and pincode.', icon: '⌖' },
  { id: 'payment', reason: 'COD_NOT_READY', name: 'Cash on delivery unavailable', detail: 'Switch to online payment with the customer’s consent.', hint: 'Accept the switch and check for the TMS payment link.', icon: '₹' },
  { id: 'return', reason: 'CUSTOMER_REFUSED', name: 'Customer refused', detail: 'Confirm whether the customer wants to return the parcel.', hint: 'Choose Return parcel, then confirm the return.', icon: '↶' },
  { id: 'stop', reason: 'CUSTOMER_NOT_REACHABLE', name: 'Customer opted out', detail: 'Send STOP to end delivery messages and reminders.', hint: 'Send STOP and check the closing reply.', icon: '⊘' },
] as const

type Scenario = typeof scenarios[number]
type Stage = 'awaiting_reply' | 'awaiting_confirmation' | 'pending' | 'verified' | 'failed' | 'stopped' | 'staff'
type Message = { role: 'assistant' | 'customer' | 'staff'; text: string }
type Reply = { state: Stage; messages: Message[]; needs_time?: boolean }
type Chat = Reply & { conversation_id: string; awb: string; cursor: number }
type ScenarioApi = <T>(path: string, body?: object) => Promise<T>

const labels: Record<Stage, string> = {
  awaiting_reply: 'Waiting for a reply', awaiting_confirmation: 'Awaiting confirmation', pending: 'Verifying in TMS',
  verified: 'Verified in TMS', failed: 'Needs staff review', stopped: 'Messages stopped', staff: 'With delivery support',
}

function MessageText({ text, payment }: { text: string; payment: boolean }) {
  const link = payment ? /^(.*)\n(https:\/\/\S+)$/i.exec(text) : null
  return link ? <>{link[1]} <a href={link[2]} target="_blank" rel="noopener noreferrer">Open payment link</a></> : <>{text}</>
}

function suggestions(reason: Scenario['reason'], stage: Stage, needsTime?: boolean) {
  if (stage === 'pending') return [['Check update', 'yes']]
  if (stage === 'awaiting_confirmation') {
    if (reason === 'COD_NOT_READY') return [['Switch to online payment', 'yes']]
    if (reason === 'CUSTOMER_REFUSED') return [['Confirm return', 'yes'], ['Keep parcel', 'Keep parcel']]
    return [[reason === 'ADDRESS_ISSUE' ? 'Confirm address' : 'Confirm slot', 'yes']]
  }
  if (stage !== 'awaiting_reply') return []
  if (reason === 'CUSTOMER_REFUSED') return [['Keep parcel', 'Keep parcel'], ['Return parcel', 'Return parcel']]
  if (reason === 'ADDRESS_ISSUE' || reason === 'COD_NOT_READY') return []
  const times = needsTime ? ['Morning', 'Afternoon', 'Evening'] : ['Tomorrow morning', 'Tomorrow afternoon', 'Tomorrow evening']
  return times.map(time => [time, time])
}

function ScenarioRun({ scenario, api, active, onBack }: { scenario: Scenario; api: ScenarioApi; active: boolean; onBack: () => void }) {
  const [chat, setChat] = useState<Chat | null>(null)
  const [completed, setCompleted] = useState<{ awb: string; text: string } | null>(null)
  const [draft, setDraft] = useState('')
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [notice, setNotice] = useState('')
  const log = useRef<HTMLDivElement>(null)
  const cursor = useRef(0)

  async function loadNext() {
    setLoading(true)
    setNotice('')
    try {
      const next = await api<Chat>('/scenarios', { reason: scenario.reason })
      cursor.current = next.cursor
      setChat(next)
      setDraft('')
    } catch (error) {
      setNotice((error as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void loadNext() }, [])
  useEffect(() => {
    if (active && log.current) log.current.scrollTop = log.current.scrollHeight
  }, [active, chat?.messages, loading, sending, notice])
  useEffect(() => {
    if (!active || !chat || ['verified', 'stopped', 'failed'].includes(chat.state)) return
    const id = chat.conversation_id
    let waiting = false
    let disposed = false
    const timer = window.setInterval(async () => {
      if (waiting) return
      waiting = true
      try {
        const update = await api<Reply & { cursor: number }>(`/scenarios/${id}/updates?after=${cursor.current}`)
        if (disposed) return
        cursor.current = update.cursor
        if (update.messages.length || update.state === 'staff' || update.state === 'stopped') {
          setChat(current => current?.conversation_id === id
            ? { ...current, state: update.state, messages: [...current.messages, ...update.messages] } : current)
        }
      } catch {
        // The next refresh can recover staff replies and reminders.
      } finally {
        waiting = false
      }
    }, 2000)
    return () => { disposed = true; window.clearInterval(timer) }
  }, [active, chat?.conversation_id, chat?.state, api])

  async function send(value: string) {
    const text = value.trim()
    if (!chat || !text || loading || sending) return
    setSending(true)
    setNotice('')
    setDraft('')
    setChat(current => current && { ...current, messages: [...current.messages, { role: 'customer', text }] })
    try {
      const reply = await api<Reply>(`/scenarios/${chat.conversation_id}/messages`, { text })
      setChat(current => current && { ...current, ...reply, messages: [...current.messages, ...reply.messages] })
      if (reply.state === 'verified') {
        setCompleted({ awb: chat.awb, text: reply.messages[reply.messages.length - 1]?.text || '' })
        await loadNext()
      }
    } catch (error) {
      const message = (error as Error).message
      if (message.endsWith('is pending verification.')) setChat(current => current && { ...current, state: 'pending' })
      else if (message.endsWith('needs staff review.')) setChat(current => current && { ...current, state: 'failed' })
      setNotice(message)
    } finally {
      setSending(false)
    }
  }

  const finished = chat && ['verified', 'stopped', 'failed'].includes(chat.state)
  const canSend = chat && !finished && !loading && !sending
  const actions = chat && (scenario.id === 'stop' && !finished ? [['Send STOP', 'STOP']] : suggestions(scenario.reason, chat.state, chat.needs_time))
  return <div className="scenario-run" data-scenario={scenario.id} hidden={!active}>
    <aside className="scenario-context" aria-label="Scenario details">
      <button type="button" className="quiet scenario-back" onClick={onBack}>← All scenarios</button>
      <div className="panel scenario-brief">
        <span className="scenario-icon" aria-hidden="true">{scenario.icon}</span>
        <h2>{scenario.name}</h2><p>{scenario.hint}</p>
        {chat && <dl><div><dt>Shipment AWB</dt><dd>{chat.awb}</dd></div>
          <div><dt>Status</dt><dd>{labels[chat.state]}</dd></div></dl>}
      </div>
      {completed && <div className="scenario-result" role="status">
        <strong>Verified in TMS · {completed.awb}</strong><p><MessageText text={completed.text} payment={scenario.reason === 'COD_NOT_READY'} /></p>
      </div>}
    </aside>
    <section className="panel scenario-chat" aria-label={`${scenario.name} demo`}>
      <header className="scenario-chat-heading">
        <span className="scenario-avatar" aria-hidden="true">d</span>
        <div><h2>Dellivery Assistant</h2><small>Delivery support</small></div>
      </header>
      <div className="scenario-transcript" role="log" aria-label="Conversation messages" ref={log}>
        {!!chat?.messages.length && <span className="scenario-day">Today</span>}
        {chat?.messages.map((message, index) => <div className={`scenario-message ${message.role}`} key={index}>
          {message.role !== 'customer' && <small>{message.role === 'staff' ? 'Delivery support' : 'Dellivery'}</small>}
          <p><MessageText text={message.text}
            payment={chat.state === 'verified' && message.role === 'assistant' && scenario.reason === 'COD_NOT_READY'} /></p>
          {message.role === 'customer' && <span className="scenario-sent" aria-hidden="true">✓✓</span>}
        </div>)}
        {sending && !loading && <span className="scenario-typing" role="status">Dellivery is replying…</span>}
        {loading && <span className="scenario-day" role="status">Finding an unused sandbox case…</span>}
        {notice && <p className="error" role="status">{notice}</p>}
        {(!chat || finished) && !loading && <button type="button" className="scenario-next" onClick={() => void loadNext()}>Find next case ↗</button>}
      </div>
      {chat && !finished && <footer className="scenario-composer">
        <div className="scenario-actions">{actions?.map(([label, value]) =>
          <button type="button" key={label} disabled={!canSend} onClick={() => void send(value)}>{label}</button>)}</div>
        <form onSubmit={event => { event.preventDefault(); void send(draft) }}>
          <input aria-label="Message" placeholder="Type a message…" value={draft}
            onChange={event => setDraft(event.target.value)} maxLength={600} disabled={!canSend} />
          <button className="scenario-send" type="submit" aria-label="Send message" disabled={!canSend || !draft.trim()}>➤</button>
        </form>
      </footer>}
    </section>
  </div>
}

export function OpsScenarios({ api, active }: { api: ScenarioApi; active: boolean }) {
  const [selected, setSelected] = useState<Scenario['id'] | null>(null)
  const [opened, setOpened] = useState<Scenario['id'][]>([])
  return <div className="scenario-workspace" hidden={!active}>
    <nav className="scenario-picker" aria-label="Demo scenarios" hidden={selected !== null}>
      <p className="scenario-instruction">Click a scenario to explore more.</p>
      {scenarios.map(scenario => <button className="scenario-card" data-scenario={scenario.id} key={scenario.id} type="button"
        onClick={() => {
          setSelected(scenario.id)
          setOpened(current => current.includes(scenario.id) ? current : [...current, scenario.id])
        }}>
        <span className="scenario-card-top"><span className="scenario-icon" aria-hidden="true">{scenario.icon}</span>
          <span className="scenario-open" aria-hidden="true">↗</span></span>
        <strong>{scenario.name}</strong><small>{scenario.detail}</small>
      </button>)}
    </nav>
    {scenarios.filter(scenario => opened.includes(scenario.id)).map(scenario =>
      <ScenarioRun key={scenario.id} scenario={scenario} api={api} active={active && selected === scenario.id} onBack={() => setSelected(null)} />)}
  </div>
}
