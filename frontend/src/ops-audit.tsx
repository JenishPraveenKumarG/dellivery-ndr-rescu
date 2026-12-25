import React, {useEffect, useRef, useState} from 'react'

const outcomes: Record<string, string> = {
  booking_verified: 'Delivery rescheduled', address_update_verified: 'Address corrected',
  payment_mode_verified: 'Online payment selected', return_verified: 'Return initiated',
  outreach_suppressed: 'Customer opted out', abuse_closed: 'Chat closed by guardrails',
}
const events: Record<string, string> = {
  voice_ringing: 'Incoming call', voice_answered: 'Call answered', voice_declined: 'Call declined',
  voice_missed: 'Missed call', voice_ended: 'Call ended',
  empathy_retry: 'One more attempt offered', confirmation: 'Confirmation sent', first_message: 'Outreach started', customer_reply: 'Customer replied', reminder_sent: 'Reminder sent',
  booking_requested: 'Slot requested', address_update_requested: 'Address change requested',
  payment_mode_requested: 'Payment change requested', return_requested: 'Return requested',
  ops_takeover: 'Staff took over', ops_handoff: 'Sent to staff', opt_out_verified: 'Opt-out verified',
  opt_out_failed: 'Opt-out needs review', ...outcomes,
}
const actors: Record<string, string> = {customer: 'Customer', assistant: 'Assistant', staff: 'Staff', reminder: 'Reminder'}
type Run = {
  product?: string | null
  id: number; awb: string; ndr_id: string; reason: string; outcome: string; started_at: string | null; ended_at: string
  calls: number; spend: number | null; unknown: number
  opt_out: string | null; retry_count: number | null; delivery_status: string | null
}
type Trace = Run & {
  events: {event: string; detail: string; created_at: string}[]
  messages: {actor: string; text: string; created_at: string}[]
}
const indianDate = new Intl.DateTimeFormat('en-IN', {timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric'})
const indianTime = new Intl.DateTimeFormat('en-IN', {timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false})
const utc = (value: string) => new Date(value.replace(' ', 'T') + 'Z')
const stamp = (value: string) => indianTime.format(utc(value))
function secondsToClose(run: Run) {
  if (!run.started_at) return null
  const seconds = Math.round((+utc(run.ended_at) - +utc(run.started_at)) / 1000)
  return seconds >= 0 ? seconds : null
}
function duration(seconds: number | null) {
  if (seconds === null) return '—'
  if (seconds < 60) return seconds + 's'
  if (seconds < 3600) return Math.floor(seconds / 60) + 'm ' + seconds % 60 + 's'
  return Math.floor(seconds / 3600) + 'h ' + Math.floor(seconds % 3600 / 60) + 'm'
}
function verification(run: Run) {
  if (run.outcome === 'abuse_closed') return 'Guardrails blocked'
  if (run.outcome !== 'outreach_suppressed' || run.opt_out === 'verified') return 'TMS verified'
  return run.opt_out === 'failed' ? 'Needs review' : 'Opt-out pending'
}
function CaseStory({run, reason, costs}: {run: Trace; reason: string; costs: (id: number) => void}) {
  const [tab, setTab] = useState<'timeline' | 'chat'>('timeline')
  const status = verification(run)
  const verified = status === 'TMS verified'
  const end = run.events.find(event => event.event === run.outcome)
  const replies = run.messages.filter(message => message.actor === 'customer').length
  const spend = amount(run.spend)
  return <article className="audit-story" aria-label={'Conversation #' + run.id}>
    <div className="audit-hero">
      <div className="audit-heading"><span>Conversation #{run.id} · {run.awb}</span>
        <span className={run.outcome === 'abuse_closed' ? 'audit-blocked' : verified ? 'audit-verified' : 'audit-local'}>{verified ? '✓ ' : ''}{status}</span></div>
      <h2>{outcomes[run.outcome]}</h2>
      {run.product && <p className="audit-products">{run.product}</p>}
      <p>{reason}{run.outcome === 'booking_verified' && end && ' → ' + end.detail}</p>
      <div className="audit-facts">
        <div><span>Time to close</span><b>{duration(secondsToClose(run))}</b></div>
        <div><span>Customer replies</span><b>{replies}</b></div>
        <div><span>Delivery status</span><b>{run.delivery_status?.replaceAll('_',' ') || 'Unchecked'}</b></div>
        <button disabled={!run.calls} onClick={() => costs(run.id)}>
          <span>Model calls {run.calls > 0 && '↗'}</span>
          <b>{run.calls ? run.calls + ' · ' + spend + (run.unknown ? ' *' : '') : 'No calls logged'}</b>
        </button>
      </div>
    </div>
    <div className="audit-evidence">
      <section className={tab === 'timeline' ? 'active' : ''}>
        <header><h3>Decision timeline</h3><small>IST</small></header>
        <ol>{run.events.map(event => <li key={event.event} className={event.event.endsWith('_verified') ? 'proof' : ''}>
          <time>{stamp(event.created_at)}</time>
          <div><strong>{events[event.event] || event.event.replaceAll('_',' ')}</strong>
            {event.event !== 'first_message' && <p>{event.detail}</p>}</div>
        </li>)}</ol>
      </section>
      <section className={tab === 'chat' ? 'active' : ''}>
        <header><h3>Conversation</h3><small>{run.messages.length} messages</small></header>
        <div className="audit-chat">
          {run.messages.map((msg,index) => <div key={index} className={msg.actor === 'customer' ? 'from-customer' : ''}>
            <small>{actors[msg.actor] || msg.actor} · {stamp(msg.created_at)}</small>
            <p>{msg.text}</p>
          </div>)}
          {!run.messages.length && <p>No transcript was saved for this case.</p>}
        </div>
      </section>
    </div>
    <div className="audit-tabs">
      <button aria-pressed={tab === 'timeline'} onClick={() => setTab('timeline')}>Timeline</button>
      <button aria-pressed={tab === 'chat'} onClick={() => setTab('chat')}>Conversation</button>
    </div>
    <footer><span>{run.ndr_id}</span><span>{indianDate.format(utc(run.ended_at))} · {stamp(run.ended_at)} IST</span>
      {run.retry_count != null && <span>{run.retry_count} retries</span>}
      {run.unknown > 0 && <span>* Partial estimate</span>}</footer>
  </article>
}

const currency = new Intl.NumberFormat('en-IN', {style:'currency', currency:'INR', maximumFractionDigits:4})
function amount(value: number | null) {
  if (value == null) return '—'
  return value > 0 && value < 0.0001 ? '<₹0.0001' : currency.format(value)
}

function AuditMetrics({rows}: {rows: Run[]}) {
  const verified = rows.filter(row => verification(row) === 'TMS verified').length
  const times = rows.map(secondsToClose).filter((n): n is number => n !== null).sort((a,b) => a-b)
  const middle = Math.floor(times.length / 2)
  const median = times.length ? Math.round((times[middle] + times[Math.floor((times.length-1)/2)]) / 2) : null
  const priced = rows.filter(row => row.spend != null)
  const spend = priced.length ? priced.reduce((sum,row) => sum + (row.spend ?? 0),0) : null
  const partial = rows.some(row => !row.calls || row.unknown)
  return <section className="audit-metrics" aria-label="Closed case metrics">
    <div><span>Cases closed</span><strong>{rows.length.toLocaleString('en-IN')}</strong><small>Completed conversations</small></div>
    <div><span>TMS verified</span><strong>{verified}</strong><small>{rows.length ? Math.round(verified / rows.length * 100) + '% of closures' : 'No closures'}</small></div>
    <div><span>Median time to close</span><strong>{duration(median)}</strong><small>From first contact · {times.length} timed</small></div>
    <div><span>Est. model spend</span><strong>{amount(spend)}</strong>
      <small>{!priced.length ? 'No priced calls' : (partial ? 'Partial · ' : '') + priced.length + ' cases priced'}</small></div>
  </section>
}

function AuditDrawer({close, children}: {close: () => void; children: React.ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const drawer = ref.current!
    drawer.showModal()
    return () => drawer.close()
  }, [])
  return <dialog ref={ref} className="audit-drawer" aria-label="Case audit details" onCancel={close}
    onClick={event => { if (event.target === ref.current) close() }}>
    <header><strong>Case details</strong><button aria-label="Close case details" onClick={close}>×</button></header>
    {children}
  </dialog>
}

export function OpsAudit({api, initial, reasons, costs, expired}: {
  api: <T>(path: string) => Promise<T>; initial: number | null; reasons: Record<string,string>
  costs: (id: number) => void; expired: () => void
}) {
  const [runs, setRuns] = useState<Run[] | null>(null)
  const [selected, setSelected] = useState(initial)
  const [detail, setDetail] = useState<Trace | null>(null)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('')
  const [error, setError] = useState('')
  const needle = search.trim().toLowerCase()
  const found = (runs ?? []).filter(run =>
    (needle === '#' + run.id || String(run.id) === needle || [run.awb, run.ndr_id, run.product || ''].some(value => value.toLowerCase().includes(needle))))
  const available = new Set(found.map(row => row.outcome))
  const matches = found.filter(run => !filter || run.outcome === filter)
  const id = selected
  useEffect(() => {
    let active = true
    let loading = false
    async function refresh() {
      if (loading) return
      loading = true
      try {
        const {cases} = await api<{cases: Run[]}>('/audit')
        if (active) { setRuns(cases); setError('') }
      } catch (error) {
        if (!active) return
        if ((error as {status?: number}).status === 401) expired()
        else setError((error as Error).message)
      } finally { loading = false }
    }
    void refresh()
    const timer = window.setInterval(refresh, 5000)
    return () => { active = false; clearInterval(timer) }
  }, [api])
  const current = matches.find(row => row.id === id)
  useEffect(() => {
    if (id == null) return
    let active = true
    api<Trace>('/audit/' + id).then(row => {
      if (active) { setDetail(row); setError('') }
    }).catch(error => {
      if (!active) return
      if (error.status === 401) expired()
      else setError(error.message)
    })
    return () => { active = false }
  }, [api, id, current?.opt_out, current?.delivery_status])
  if (!runs) return <section className="panel audit-empty" role="status">
    {error || 'Loading closed cases…'}
  </section>
  return <div className="audit-dashboard">
    <AuditMetrics rows={matches}/>
    <section className="audit-index panel">
      <header>
        <h2>Closed cases <span>{matches.length}</span></h2>
        <input aria-label="Find closed case" type="search" placeholder="Search AWB, case ID or product" value={search} onChange={e => { setSearch(e.target.value); setFilter('') }}/>
        <select aria-label="Filter outcome" value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">All outcomes</option>
          {Object.entries(outcomes).filter(([key]) => available.has(key)).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </header>
      {error && id == null && <p role="alert" className="error">{error}</p>}
      <div className="audit-table-wrap">
        <table aria-label="Closed cases">
          <thead><tr><th>Shipment / AWB</th><th>Outcome</th><th>Verification</th><th>Closed · IST</th>
            <th>Time to close</th><th>Est. cost</th><th aria-label="Details"/></tr></thead>
          <tbody>{matches.map(row => {
            const status = verification(row)
            return <tr key={row.id} onClick={() => setSelected(row.id)}>
              <td><button aria-label={'Open audit for #' + row.id + ' ' + row.awb}>{row.awb}</button><small title={row.product || undefined}>#{row.id}{row.product && ' · ' + row.product}</small></td>
              <td><strong>{row.outcome === 'abuse_closed' ? 'Chat ended' : outcomes[row.outcome]}</strong><small>{reasons[row.reason] || row.reason}</small></td>
              <td><span className={row.outcome === 'abuse_closed' ? 'audit-blocked' : status === 'TMS verified' ? 'audit-verified' : 'audit-local'}>{status}</span></td>
              <td>{indianDate.format(utc(row.ended_at))}<small>{stamp(row.ended_at)}</small></td>
              <td>{duration(secondsToClose(row))}</td>
              <td>{amount(row.spend)}{!row.calls ? <small>No calls logged</small> : row.unknown > 0 && <small>{row.spend === null ? 'Unpriced' : 'Partial'}</small>}</td>
              <td aria-hidden="true">›</td>
            </tr>
          })}</tbody>
        </table>
        {!matches.length && <div className="audit-empty"><h3>{runs.length ? 'No matching cases' : 'No closed cases yet'}</h3>
          <p>{runs.length ? 'Try another shipment or outcome.' : 'Finish a scenario to see it here.'}</p></div>}
      </div>
    </section>
    {id !== null && <AuditDrawer close={() => { setSelected(null); setDetail(null); setError('') }}>
      {error ? <p role="alert" className="error">{error}</p> : detail?.id === id ?
        <CaseStory key={id} run={detail} reason={reasons[detail.reason] || detail.reason} costs={costs}/> :
        <p role="status">Loading case…</p>}
    </AuditDrawer>}
  </div>
}
