import { FinanceWarning } from './finance-warning'
import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { OpsOverview, OverviewSkeleton, type OverviewData } from './ops-overview'
import { OpsScenarios, QueueCall } from './ops-scenarios'
import { OpsBrands } from "./ops-brands"
import { OpsCosts, type Costs } from './ops-costs'
import { OpsAudit } from './ops-audit'
import { OpsTour, tourSteps, type OpsView } from './ops-tour'
import './ops.css'

declare const __DEMO_USERNAME__: string
declare const __DEMO_PASSWORD__: string

const statuses: Record<string, string> = {
  call_due: 'Call pending', calling: 'Call in progress', needs_staff: 'Needs staff', staff: 'With staff', open: 'Open', reminded: 'Reminded',
  verifying: 'Verifying', resolved: 'Resolved', stopped: 'Stopped', not_contacted: 'Not contacted',
  guardrails: 'Guardrails blocked', closed: 'Closed in TMS', sample: 'Pilot sample',
}
const reasons: Record<string, string> = {
  FUTURE_DELIVERY_REQUESTED: 'Later delivery requested', CUSTOMER_NOT_REACHABLE: 'Customer unreachable',
  ADDRESS_ISSUE: 'Address issue', COD_NOT_READY: 'Cash unavailable', CUSTOMER_REFUSED: 'Customer refused',
  UNKNOWN: 'Unknown reason',
}
const actors: Record<string, string> = { assistant: 'Assistant', reminder: 'Reminder', customer: 'Customer', staff: 'Delivery support' }
const reasonMarks: Record<string, string> = {
  FUTURE_DELIVERY_REQUESTED: '◷', CUSTOMER_NOT_REACHABLE: '↗',
  ADDRESS_ISSUE: '⌖', COD_NOT_READY: '₹', CUSTOMER_REFUSED: '↶',
}
type Source = 'sandbox' | 'pilot'
type Case = {
  product?: string | null
  city?: string | null; attempt_no?: number | null; attempted_at?: string | null; handoff_at?: string | null; handoff_reason?: string; call_phase?: string
  id: number | null; ndr_id: string; awb: string; reason: string | null; state: string; delivery_status: string | null }
type Entry = { label: string; text: string; created_at: string; tone?: string; key: string }
type Detail = Case & {
  local_outcomes?: string[]
  address_review?: { original: Record<string, string>, proposed: Record<string, string>, cursor: number }
  messages: { actor: string; text: string; created_at: string }[]
  timeline: { event: string; detail: string; created_at: string }[]
  shipment?: { brand: string | null; city: string | null; payment_mode: string | null; attempt_no: number | null; attempted_at?: string | null }
}
type Queue = {
  filters: { states: Record<string, number>; reasons: Record<string, number> }
  cases: Case[]; state_counts: Record<string,number>; metrics: {total_cases: number}; reason_counts: Record<string,number>
  page: number; page_size: number; total: number; total_pages: number
}
const number = new Intl.NumberFormat('en-IN')

const time = (value: string) => new Date(value.replace(' ', 'T') + 'Z').toLocaleString('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
})
class OpsError extends Error {
  constructor(readonly status: number, detail: string) { super(detail) }
}

async function api<T>(path: string, body?: object): Promise<T> {
  const response = await fetch('/api/ops' + path, {
    method: body ? 'POST' : 'GET', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await response.json()
  if (!response.ok) {
    const message = response.status === 404 && (path === '/login' || path.startsWith('/costs')) ? 'Admin route unavailable. Restart the frontend and backend to load the latest routes.' : data.detail
    throw new OpsError(response.status, message || 'Could not connect to delivery operations.')
  }
  return data
}

function useFitRows(rowHeight: number) {
  const element = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState(1)
  useEffect(() => {
    const panel = element.current
    if (!panel) return
    const observer = new ResizeObserver(([entry]) => {
      setSize(Math.max(1, Math.floor(entry.contentRect.height / rowHeight)))
    })
    observer.observe(panel)
    return () => observer.disconnect()
  }, [rowHeight])
  return { element, size }
}

function Pager({ count, size, page, onPage, label }: {
  count: number; size: number; page: number; onPage: (page: number) => void; label: string
}) {
  const last = Math.max(0, Math.ceil(count / size) - 1)
  return <div className="pager" aria-label={label}>
    <span>{count ? `${page * size + 1}–${Math.min((page + 1) * size, count)} of ${count}` : '0 results'}</span>
    <div>
      <button className="quiet" type="button" aria-label={`Previous ${label}`} disabled={page === 0} onClick={() => onPage(page - 1)}>‹</button>
      <button className="quiet" type="button" aria-label={`Next ${label}`} disabled={page === last} onClick={() => onPage(page + 1)}>›</button>
    </div>
  </div>
}

const attemptTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
function lastAttempt(value?: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(+date) ? '—' : attemptTime.format(date)
}
function staffWait(row: Case) {
  if (row.state !== 'needs_staff' || !row.handoff_at) return null
  const mins = Math.max(0, Math.floor((Date.now() - Date.parse(row.handoff_at.replace(' ', 'T') + 'Z')) / 60000))
  if (mins < 1) return '<1m'
  if (mins < 60) return mins + 'm'
  return Math.floor(mins / 60) + 'h ' + mins % 60 + 'm'
}

function CaseQueue({queue, choose, filters, onPage, onSize, loading, shortcuts}: {
  queue: Queue | null; choose: (row: Case) => void; filters: React.ReactNode; shortcuts: React.ReactNode
  onPage: (page: number) => void; onSize: (size: number) => void; loading: boolean
}) {
  const {element, size} = useFitRows(52)
  useEffect(() => { onSize(Math.min(50, size)) }, [size, onSize])
  const rows = queue?.cases ?? []
  const page = queue?.page ?? 1
  const total = queue?.total ?? 0
  const offset = (page - 1) * (queue?.page_size ?? size)
  return <div className="dispatch">
    {shortcuts}
    <section className="panel dispatch-panel" aria-label="Delivery queue">
      {filters}
      <div className="dispatch-columns dispatch-head" aria-hidden="true">
        <span>Shipment / AWB</span><span>City</span><span>Failure reason</span><span>Attempt</span>
        <span>Last attempt · IST</span><span>Status</span><span>Action</span>
      </div>
      <div className="dispatch-rows" ref={element} aria-busy={loading}
        style={{gridTemplateRows: 'repeat(' + Math.min(50,size) + ',minmax(0,1fr))'}}>
        {rows.map(row => {
          const wait = staffWait(row)
          const label = reasons[row.reason || 'UNKNOWN'] || row.reason
          return <button key={row.ndr_id} className="dispatch-columns dispatch-row" type="button"
            aria-label={'Open ' + row.awb + ', ' + (row.product ? row.product + ', ' : '') + label + ', ' + statuses[row.state]}
            onClick={() => choose(row)}>
            <span className="dispatch-awb"><strong>{row.awb}</strong><small title={row.product || row.ndr_id}>{row.product || row.ndr_id}</small></span>
            <span className="dispatch-city">{row.city || '—'}</span>
            <span className="dispatch-reason"><i className={'case-mark ' + row.reason}>{reasonMarks[row.reason || ''] || '·'}</i>{label}</span>
            <span className="dispatch-attempt">{row.attempt_no == null ? '—' : '#' + row.attempt_no}</span>
            <span className="dispatch-time">{lastAttempt(row.attempted_at)}</span>
            <span className="dispatch-state"><Badge state={row.state}/>{wait && <small>Waiting {wait}</small>}</span>
            <span className="dispatch-link">{row.state === 'needs_staff' ? 'Review' : row.state === 'staff' ? 'Reply' : row.state === 'call_due' ? 'Review call' : 'Open'} <b>›</b></span>
          </button>
        })}
        {!rows.length && <p className="empty">{loading ? 'Loading cases…' : 'No cases match these filters.'}</p>}
      </div>
      <footer className="pager">
        <span>{total ? number.format(offset + 1) + '–' + number.format(offset + rows.length) + ' of ' + number.format(total) : '0 cases'}</span>
        <div>
          <button className="quiet" aria-label="Previous case page" disabled={loading || page <= 1} onClick={() => onPage(page - 1)}>‹</button>
          <select aria-label="Jump to case page" value={page} disabled={loading || !total} onChange={e => onPage(Number(e.target.value))}>
            {Array.from({length:queue?.total_pages || 1},(_,i) => <option key={i} value={i+1}>Page {i+1} of {queue?.total_pages || 1}</option>)}
          </select>
          <button className="quiet" aria-label="Next case page" disabled={loading || page >= (queue?.total_pages ?? 1)} onClick={() => onPage(page + 1)}>›</button>
        </div>
      </footer>
    </section>
  </div>
}

function CaseDrawer({close, children}: {close: () => void; children: React.ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const modal = ref.current!
    modal.showModal()
    return () => modal.close()
  }, [])
  return <dialog ref={ref} className="dispatch-drawer" aria-label="Shipment workspace" onCancel={close}
    onClick={event => { if (event.target === ref.current) close() }}>{children}</dialog>
}

function ShipmentFacts({detail}: {detail: Detail}) {
  const shipment = detail.shipment
  return <dl className="shipment-facts">
    {detail.product ? <div className="shipment-products"><dt>Order contents</dt><dd>{detail.product}</dd></div>
      : <div><dt>Brand</dt><dd>{shipment?.brand || '—'}</dd></div>}
    <div><dt>City</dt><dd>{shipment?.city || '—'}</dd></div>
    <div><dt>Payment</dt><dd>{shipment?.payment_mode || '—'}</dd></div>
    <div><dt>Attempt</dt><dd>{shipment?.attempt_no ?? '—'}</dd></div>
    <div><dt>Last attempt · IST</dt><dd>{lastAttempt(detail.attempted_at || shipment?.attempted_at)}</dd></div>
    <div><dt>Case ID</dt><dd>{detail.ndr_id}</dd></div>
  </dl>
}

function Badge({ state }: { state: string }) {
  return <span className={`badge ${state}`}>{statuses[state] || state}</span>
}

function CaseDetail({ detail, close, busy, onAction, openCall }: {
  openCall: () => void
  detail: Detail; close: () => void; busy: boolean; onAction: (name: string, body?: object) => Promise<boolean>
}) {
  const [tab, setTab] = useState<'messages' | 'timeline'>('messages')
  const [draft, setDraft] = useState('')
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState('')
  const [checked, setChecked] = useState<{status: string; at: string} | null>(null)
  const feed = useRef<HTMLDivElement>(null)
  const status = checked?.status ?? detail.delivery_status
  const canTakeOver = ['open', 'needs_staff', 'reminded'].includes(detail.state)
  async function checkDelivery() {
    setChecking(true)
    setCheckError('')
    try {
      const result = await api<{delivery_status: string}>('/cases/' + detail.id + '/check-delivery', {})
      setChecked({status: result.delivery_status, at: time(new Date().toISOString().slice(0, -1))})
    } catch (error) {
      setCheckError((error as Error).message)
    } finally {
      setChecking(false)
    }
  }
  useEffect(() => {
    if (feed.current) feed.current.scrollTop = feed.current.scrollHeight
  }, [tab, detail.messages.length, detail.timeline.length])
  const entries: Entry[] = tab === 'messages'
    ? detail.messages.map((message, index) => ({
      key: String(index), label: actors[message.actor] || message.actor, tone: message.actor, text: message.text, created_at: message.created_at,
    }))
    : detail.timeline.map(event => ({ key: event.event, label: event.event.replace(/_/g, ' '), text: event.detail, created_at: event.created_at }))
  return <section className="panel detail case-workspace" aria-label="Case details">
    <header className="detail-heading">
      <div className="detail-identity">
        <span className={`case-mark ${detail.reason || ''}`} aria-hidden="true">{reasonMarks[detail.reason || ''] || '·'}</span>
        <div><h2>{detail.awb}</h2><small>{reasons[detail.reason || 'UNKNOWN'] || detail.reason}</small></div>
      </div>
      <div className="detail-status">
        <Badge state={detail.state} />
        <button className="quiet close-case" onClick={close} aria-label="Close case">×</button>
      </div>
    </header>
    <ShipmentFacts detail={detail}/>
    <div className="delivery-check">
      <div role="status">
        <small>Delivery status{checked && ' · Checked ' + checked.at}</small>
        <strong>{status === 'NDR' ? 'Delivery unsuccessful (NDR)' : status?.replace(/_/g, ' ') || 'Unchecked'}</strong>
      </div>
      <button type="button" className="secondary" disabled={busy || checking} onClick={checkDelivery}>
        {checking ? 'Checking…' : 'Check delivery'}
      </button>
    </div>
    {detail.local_outcomes && detail.local_outcomes.length > 0 && <fieldset className="local-courier">
      <legend>Simulate courier outcome</legend>
      {detail.local_outcomes.map(outcome => {
        const label = outcome === 'DELIVERED' ? 'Delivered' : outcome === 'ATTEMPT_FAILED' ? 'Attempt failed' : 'Returned to origin'
        return <button key={outcome} type="button" className="secondary" disabled={busy || checking}
          onClick={async () => {
            if (await onAction('local-outcome', {status: outcome})) setChecked(null)
          }}>{label}</button>
      })}
    </fieldset>}
    {checkError && <p role="alert" className="error">{checkError}</p>}
    <nav className="detail-tabs" aria-label="Case views">
      <button type="button" aria-pressed={tab === 'messages'} onClick={() => { setTab('messages') }}>Conversation</button>
      <button type="button" aria-pressed={tab === 'timeline'} onClick={() => { setTab('timeline') }}>Timeline</button>
    </nav>
    <div className={'case-feed ' + tab} ref={feed}>
      {entries.map((entry, index) =>
        <article key={index} className={'case-event ' + (entry.tone || '')}>
          <header><strong>{entry.label}</strong><time>{time(entry.created_at)}</time></header>
          <p>{entry.text}</p>
        </article>)}
      {!entries.length && <p className="empty">Nothing recorded yet.</p>}
    </div>
    <div className="case-handoff">
      <div className={detail.address_review ? 'address-review' : undefined}>
      {detail.address_review ? <>
        <strong>Address change requires approval</strong>
        <p className="dispatch-help">Current · {Object.values(detail.address_review.original).filter(Boolean).join(', ') || 'Unavailable'}</p>
        <p className="dispatch-help">Requested · {Object.values(detail.address_review.proposed).join(', ')}</p>
      </> : detail.state === 'needs_staff' && <strong>{detail.handoff_reason === 'brand_policy' ? 'Brand requires staff review'
        : detail.call_phase === 'missed' ? 'Customer missed the call'
        : detail.call_phase === 'declined' ? 'Customer declined the call'
        : detail.call_phase ? 'Call ended without a resolution'
        : detail.handoff_reason === 'no_reply' ? 'No reply after the reminder' : 'Delivery update failed'}</strong>}
    <p className="dispatch-help">{detail.address_review ? 'Check routing eligibility before approving. Take over to clarify the request.'
      : detail.state === 'call_due' ? 'Customer replied but the delivery is unresolved. Open the chat to call.'
      : detail.state === 'reminded' ? 'No reply after the reminder. Open the chat to call.'
      : detail.state === 'calling' ? 'A browser call is in progress.'
      : detail.state === 'staff' ? 'You control this conversation. Automated replies are paused.'
      : detail.state === 'needs_staff' ? 'Assistant paused. Take over to reply to the customer.'
      : detail.state === 'verifying' ? 'Waiting for delivery system verification.'
      : detail.state === 'open' ? 'Taking over pauses automated replies and reminders.' : 'This conversation is read only.'}</p>
      </div>
      {['call_due', 'reminded'].includes(detail.state) && <button onClick={openCall}>Open call</button>}
      {detail.address_review && <button disabled={busy} onClick={() => void onAction('approve-address', {cursor: detail.address_review?.cursor})}>Approve address</button>}
      {canTakeOver && <button disabled={busy} onClick={() => void onAction('takeover')}>Take over</button>}
    </div>
    {detail.state === 'staff' && <form className="reply" onSubmit={async event => {
      event.preventDefault()
      if (!draft.trim()) return
      if (await onAction('messages', { text: draft.trim() })) setDraft('')
    }}>
      <input aria-label="Reply to customer" value={draft} onChange={event => setDraft(event.target.value)} placeholder="Reply to customer…" maxLength={600} />
      <button disabled={busy || !draft.trim()}>Send reply</button>
    </form>}
  </section>
}

function ShipmentDetail({detail, close, busy, start}: {
  detail: Detail; close: () => void; busy: boolean; start: () => Promise<boolean>
}) {
  const [confirm, setConfirm] = useState(false)
  return <section className="panel detail shipment-preview" aria-label="Shipment details">
    <header className="detail-heading">
      <div className="detail-identity">
        <span className={`case-mark ${detail.reason || ''}`} aria-hidden="true">{reasonMarks[detail.reason || ''] || '·'}</span>
        <div><h2>{detail.awb}</h2><small>{reasons[detail.reason || 'UNKNOWN'] || detail.reason}</small></div>
      </div>
      <div className="detail-status"><Badge state={detail.state} />
        <button type="button" className="quiet close-case" onClick={close} aria-label="Close case">×</button></div>
    </header>
    <ShipmentFacts detail={detail}/>
    <div className="dispatch-intro">
      <h3>{detail.state === 'sample' ? 'Pilot sample' : detail.state === 'closed' ? 'Shipment closed' : 'Start a conversation'}</h3>
      {detail.state === 'not_contacted' ? <>
        <p>The assistant will open a sandbox chat about this delivery. The customer can then reply in the chat.</p>
        {confirm ? <div className="dispatch-confirm">
          <strong>Start a chat for {detail.awb}?</strong>
          <p>This sends the opening message and starts the reminder timer.</p>
          <button disabled={busy} onClick={() => void start()}>{busy ? 'Checking eligibility…' : 'Confirm and start'}</button>
          <button className="quiet" disabled={busy} onClick={() => setConfirm(false)}>Cancel</button>
        </div> : <button onClick={() => setConfirm(true)}>Start sandbox chat</button>}
      </> : <p>{detail.state === 'sample' ? 'Read-only sample. Live actions are disabled.' : 'No further outreach is available.'}</p>}
    </div>
  </section>
}

function SignInScreen({ signedIn, busy, error, onLogin }: {
  signedIn: boolean | null; busy: boolean; error: string
  onLogin: (username: string, password: string) => Promise<void>
}) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [copied, setCopied] = useState<'user' | 'pass' | null>(null)
  const demoDialog = useRef<HTMLDialogElement>(null)
  const demoUser = typeof __DEMO_USERNAME__ === 'string' && __DEMO_USERNAME__ ? __DEMO_USERNAME__ : 'admin'
  const demoPass = typeof __DEMO_PASSWORD__ === 'string' ? __DEMO_PASSWORD__ : ''

  async function copyValue(value: string, field: 'user' | 'pass') {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(field)
      window.setTimeout(() => setCopied(current => (current === field ? null : current)), 1600)
    } catch {
      // Clipboard may be unavailable outside secure contexts.
    }
  }

  return <main className="signin-shell">
    <aside className="signin-brand">
      <a className="brand" href="/"><span className="brand-symbol" aria-hidden="true">d</span>dellivery<span className="brand-dot">.</span></a>
      <div className="brand-graphic" aria-hidden="true"><span /><span /><span /></div>
    </aside>
    <section className="signin">
      <a className="sign-back" href="/">‹ Back to home</a>
      <h1>Admin sign-in</h1>
      <p>Manage failed deliveries and customer conversations.</p>
      <div className="signin-demo-bar">
        <div>
          <strong>Hackathon judge or reviewer?</strong>
          <span>View demo credentials &amp; auth architecture</span>
        </div>
        <button type="button" className="secondary demo-open-btn" onClick={() => demoDialog.current?.showModal()}>
          Click here
        </button>
      </div>
      <form onSubmit={async event => {
        event.preventDefault()
        await onLogin(username.trim(), password)
      }}>
        <label htmlFor="username">Username</label>
        <input id="username" name="username" autoComplete="username" maxLength={80}
          value={username} onChange={event => setUsername(event.target.value)} required />
        <label htmlFor="password">Password</label>
        <input id="password" name="password" type="password" autoComplete="current-password" maxLength={256}
          value={password} onChange={event => setPassword(event.target.value)} required />
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit" disabled={busy || signedIn === null}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
      <footer className="workspace-copyright">© 2026 Dellivery</footer>
    </section>

    <dialog ref={demoDialog} className="demo-dialog" aria-labelledby="demo-dialog-title"
      onClick={event => { if (event.target === demoDialog.current) demoDialog.current?.close() }}>
      <div className="demo-dialog-head">
        <div>
          <span className="demo-pill">Sandbox Access</span>
          <h2 id="demo-dialog-title">Demo Admin Login</h2>
        </div>
        <button type="button" className="quiet close-case" aria-label="Close demo credentials"
          onClick={() => demoDialog.current?.close()}>×</button>
      </div>

      {demoPass ? <div className="demo-cred-list">
        <div className="demo-cred-row">
          <div><span>Username</span><code>{demoUser}</code></div>
          <button type="button" className="secondary" onClick={() => void copyValue(demoUser, 'user')}>
            {copied === 'user' ? 'Copied ✓' : 'Copy'}
          </button>
        </div>
        <div className="demo-cred-row">
          <div><span>Password</span><code>{demoPass}</code></div>
          <button type="button" className="secondary" onClick={() => void copyValue(demoPass, 'pass')}>
            {copied === 'pass' ? 'Copied ✓' : 'Copy'}
          </button>
        </div>
        <div className="demo-dialog-actions">
          <button type="button" className="demo-fill-btn" onClick={() => {
            setUsername(demoUser)
            setPassword(demoPass)
            demoDialog.current?.close()
          }}>Auto-fill credentials →</button>
        </div>
      </div> : <p className="demo-missing">Use the login details provided with the submission.</p>}

      <aside className="demo-security-note" aria-label="Security architecture note">
        <div className="demo-sec-head">
          <span className="demo-sec-badge">Security Note</span>
          <span>Sandbox-only credentials</span>
        </div>
        <ul>
          <li><strong>Why here:</strong> Zero-friction access for hackathon judging.</li>
          <li><strong>Production:</strong> OAuth 2.0 / OIDC SSO + short-lived JWTs &amp; RBAC.</li>
          <li><strong>Active now:</strong> <code>HttpOnly</code> / <code>SameSite=Strict</code> cookies, SHA-256 sessions &amp; <code>compare_digest</code>.</li>
        </ul>
      </aside>
    </dialog>
  </main>
}

function Ops() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null)
  const [view, setView] = useState<OpsView>('overview')
  const tourSeen = 'ops-tour-seen-v1'
  const [tourIndex, setTourIndex] = useState<number | null>(null)
  const [simulation, setSimulation] = useState(false)
  const [source, setSource] = useState<Source>('sandbox')
  const [auditCase, setAuditCase] = useState<number | null>(null)
  function showAudit(id: number | null) {
    setError('')
    close()
    setAuditCase(id)
    setView('audit')
  }
  function showCosts() {
    setError('')
    close()
    setCosts(null)
    setConversation(null)
    setView('costs')
    setReload(n => n + 1)
  }
  const [costs, setCosts] = useState<Costs | null>(null)
  const [conversation, setConversation] = useState<number | null>(null)
  const [overview, setOverview] = useState<OverviewData | null>(null)
  const [queueResult, setQueueResult] = useState<{ key: string; data: Queue } | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [state, setState] = useState('')
  const [reason, setReason] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [capacity, setCapacity] = useState(10)
  const [notice, setNotice] = useState('')
  const resizeQueue = React.useCallback((next: number) => {
    setPage(old => Math.floor((old - 1) * capacity / next) + 1)
    setCapacity(next)
  }, [capacity])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [callCase, setCallCase] = useState<Detail | null>(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    if (view !== 'scenarios') setCallCase(null)
  }, [view])

  const filterKey = new URLSearchParams({ source, state, reason, search }).toString()
  const queryKey = `${filterKey}&page=${page}&page_size=${capacity}`
  const queue = queueResult?.key === queryKey ? queueResult.data : null
  const options = queueResult?.data.filters
  const counts = queueResult?.data.state_counts ?? {}
  const priorities = ['needs_staff','call_due','staff','verifying','not_contacted','open','reminded','guardrails','stopped','resolved','closed']
    .filter(key => counts[key]).slice(0,4)
  const byReason = priorities.length < 2
  const shortcuts = byReason ? Object.keys(queueResult?.data.reason_counts ?? {}) : priorities
  function filterOptions(values: Record<string, number> | undefined, labels: Record<string, string>) {
    return Object.entries(values ?? {}).sort(([a], [b]) => (labels[a] || a).localeCompare(labels[b] || b))
      .map(([key, total]) => <option key={key} value={key}>{labels[key] || key} ({number.format(total)})</option>)
  }

  useEffect(() => {
    if (signedIn === false || view === 'brands' || view === 'scenarios' || view === 'audit') return
    let active = true
    let loading = false
    async function update() {
      if (loading) return
      loading = true
      try {
        if (view === 'costs') {
          const filter = conversation === null ? '' : '&conversation=' + conversation
          const next = await api<Costs>('/costs?page=1' + filter)
          if (active) setCosts(next)
        } else if (view === 'overview') {
          const next = await api<OverviewData>(`/overview?source=${source}`)
          if (active) {
            setSimulation(Boolean(next.local_simulation))
            setOverview(next)
          }
        } else {
          const [next, current] = await Promise.all([
            api<Queue>(`/cases?${queryKey}`),
            selected === null ? null : api<Detail>(`/shipment?${new URLSearchParams({ source, ndr_id: selected })}`),
          ])
          if (active) {
            setQueueResult({ key: queryKey, data: next })
            setDetail(current)
            if (state && !next.filters.states[state]) { setState(''); setPage(1) }
            if (reason && !next.filters.reasons[reason]) { setReason(''); setPage(1) }
          }
        }
        if (active) setSignedIn(true)
      } catch (error) {
        if (!active) return
        if (error instanceof OpsError && error.status === 401) {
          setSignedIn(false); setCosts(null); setOverview(null); setQueueResult(null); setDetail(null); setSelected(null)
        } else {
          if (signedIn === null) setSignedIn(false)
          setError((error as Error).message)
        }
      } finally {
        loading = false
      }
    }
    void update()
    const timer = window.setInterval(update, 5000)
    return () => { active = false; window.clearInterval(timer) }
  }, [signedIn, view, source, queryKey, selected, reload, conversation])

  async function action(path: string, body = {}) {
    if (busy) return false
    setBusy(true)
    setError('')
    try {
      await api(path, body)
      setReload(value => value + 1)
      return true
    } catch (error) {
      setError((error as Error).message)
      return false
    } finally {
      setBusy(false)
    }
  }

  function close() { setSelected(null); setDetail(null); setNotice('') }

  async function caseAction(path: string, body: object | undefined, success: string) {
    setNotice('')
    if (!await action(path, body)) return false
    setNotice(success)
    return true
  }

  function openQueue(filter: { reason?: string; state?: string; ndrId?: string } = {}) {
    setReason(filter.reason || ''); setState(filter.state || ''); setSearch(''); setPage(1)
    setError(''); setDetail(null); setSelected(filter.ndrId || null); setView('queue')
  }

  useEffect(() => {
    if (!signedIn) return
    try {
      if (!sessionStorage.getItem(tourSeen)) setTourIndex(0)
      sessionStorage.setItem(tourSeen, '1')
    } catch {
      // Explicit sign-in and replay still work when browser storage is blocked.
    }
  }, [signedIn])

  function tourStep(index: number) {
    const step = tourSteps[index]
    setTourIndex(step ? index : null)
    setError('')
    close()
    if (step?.view === 'queue') openQueue()
    else if (step?.view === 'audit') showAudit(null)
    else if (step?.view === 'costs') showCosts()
    else setView(step?.view ?? 'overview')
  }

  if (signedIn !== true) return <SignInScreen signedIn={signedIn} busy={busy} error={error}
    onLogin={async (username, password) => {
      if (await action('/login', { username, password })) {
        setSource('sandbox'); tourStep(0); setSignedIn(true)
      }
    }} />

  return <div className="workspace">
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="Dellivery home"><span className="brand-symbol" aria-hidden="true">d</span><span className="brand-name">dellivery<span className="brand-dot">.</span></span></a>
      <nav aria-label="Workspace navigation">
        <button type="button" className={view === 'overview' ? 'active' : ''} aria-current={view === 'overview' ? 'page' : undefined}
          aria-label="Overview" onClick={() => { setError(''); close(); setView('overview') }}><span className="nav-icon nav-overview" aria-hidden="true" /><span>Overview</span></button>
        <button type="button" className={view === 'queue' ? 'active' : ''} aria-current={view === 'queue' ? 'page' : undefined}
          aria-label="Case queue" onClick={() => { if (view !== 'queue') openQueue() }}><span className="nav-icon nav-queue" aria-hidden="true" /><span>Case queue</span></button>
        <button type="button" className={view === 'scenarios' ? 'active' : ''} aria-current={view === 'scenarios' ? 'page' : undefined}
          aria-label="Scenarios" onClick={() => { setError(''); close(); setView('scenarios') }}><span className="nav-icon nav-chat" aria-hidden="true" /><span>Scenarios</span></button>
        <button type="button" className={view === 'audit' ? 'active' : ''} aria-current={view === 'audit' ? 'page' : undefined}
          aria-label="Case audit" onClick={() => showAudit(null)}><span className="nav-icon nav-audit" aria-hidden="true"/><span>Case audit</span></button>
        <button type="button" className={view === 'costs' ? 'active' : ''} aria-current={view === 'costs' ? 'page' : undefined}
          aria-label="Costs & usage" onClick={showCosts}><span aria-hidden="true">₹</span><span>Costs &amp; usage</span></button>
        <button type="button" className={view === 'brands' ? 'active' : ''} aria-current={view === 'brands' ? 'page' : undefined}
          onClick={() => { setError(''); close(); setView('brands') }}><span aria-hidden="true">⚙</span><span>Brand rules</span></button>
      </nav>
      {simulation && <strong className="demo-pill">Local simulation</strong>}
      <div className="profile">
        <span className="profile-mark" aria-hidden="true">A</span>
        <div><strong>Admin</strong><small>Operations</small></div>
        <button className="quiet" type="button" aria-label="Sign out" title="Sign out" disabled={busy} onClick={async () => {
          if (await action('/logout')) { setSignedIn(false); setCosts(null); setOverview(null); setQueueResult(null); close() }
        }}>
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5M9 12h12m-5-5 5 5-5 5"/>
          </svg>
        </button>
      </div>
    </aside>
    <main className={`board ${view === 'overview' ? 'overview-board' : view === 'costs' ? 'cost-board' : ''}`}>
      <header className="board-heading">
        <div><h1>{view === 'brands' ? 'Brand rules' : view === 'audit' ? 'Case audit' : view === 'costs' ? 'Costs & usage' : view === 'overview' ? 'Operations overview' : view === 'scenarios' ? 'Demo scenarios' : 'Case queue'}</h1></div>
        <div className="board-actions">
          {(view === 'queue' || (view === 'overview' && source === 'pilot')) && <select aria-label="Case data source" value={source} onChange={event => {
            setSource(event.target.value as Source); setOverview(null); setQueueResult(null)
            setReason(''); setState(''); setSearch(''); setPage(1); setError(''); close()
          }}>
            <option value="sandbox">{simulation ? 'Local simulator' : 'Live sandbox'}</option>
            {!simulation && <option value="pilot">Pilot dataset</option>}
          </select>}
          {view === 'overview' && overview?.ai_usage && <FinanceWarning usage={overview.ai_usage}/>}
          {view === 'overview' && <button type="button" className="replay-tour" onClick={() => tourStep(0)}>
            <span aria-hidden="true">▷</span> Take tour
          </button>}
        </div>
      </header>
      {error && !(view === 'queue' && selected !== null) && <p role="alert" className="error">{error}</p>}
      {view === 'brands' && <OpsBrands api={api} />}
      {view === 'costs' && (costs || !error) && <OpsCosts data={costs} conversation={conversation}
        loadPage={(page, id) => api<Costs>('/costs?page=' + page + (id === null ? '' : '&conversation=' + id))}
        save={async body => { await api('/costs/rates', body); setReload(n => n + 1) }}
        select={id => {
          if (conversation !== id) { setCosts(null); setConversation(id) }
        }}
        />}
      {view === 'overview' ? (overview
        ? <OpsOverview key={source} overview={overview} pilot={source === 'pilot'} reasons={reasons} statuses={statuses}
          showCosts={showCosts} openQueue={openQueue} retrySync={() => void action('/sync')} busy={busy} />
        : !error && <OverviewSkeleton />)
        : view === 'queue' && <>
          <CaseQueue queue={queue} loading={!queue && !error}
            onPage={setPage} onSize={resizeQueue} choose={row => {
              setNotice(''); setDetail(null); setSelected(row.ndr_id); setError('')
            }}
            shortcuts={<nav className="dispatch-shortcuts" aria-label="Quick filters">
              <button aria-pressed={!state && !reason && !search} onClick={() => openQueue()}>
                <span>All cases</span><b>{number.format(queueResult?.data.metrics.total_cases ?? 0)}</b>
              </button>
              {shortcuts.map(key => <button key={key} className={key}
                aria-pressed={byReason ? key === reason : key === state}
                onClick={() => openQueue(byReason ? {reason: key === reason ? '' : key} : {state: key === state ? '' : key})}>
                <span>{byReason ? reasons[key] || key : statuses[key] || key}</span>
                <b>{number.format((byReason ? queueResult?.data.reason_counts[key] : counts[key]) || 0)}</b>
              </button>)}
            </nav>}
            filters={<div className="filters">
              <input aria-label="Search AWB, case ID or product" placeholder="Search AWB, case ID or product" value={search} onChange={event => {
                setSearch(event.target.value); setPage(1)
              }} />
              {source === 'sandbox' && <select aria-label="Filter by status" value={state} onChange={event => {
                setState(event.target.value); setPage(1)
              }}>
                <option value="">All statuses</option>{filterOptions(options?.states, statuses)}
              </select>}
              <select aria-label="Filter by reason" value={reason} onChange={event => {
                setReason(event.target.value); setPage(1)
              }}>
                <option value="">All reasons</option>{filterOptions(options?.reasons, reasons)}
              </select>
              {(state || reason || search) && <button type="button" className="quiet clear-queue" onClick={() => {
                setReason(''); setState(''); setSearch(''); setPage(1)
              }}>Clear</button>}
            </div>} />
          {selected !== null && <CaseDrawer close={close}>
            {error && <p role="alert" className="error">{error}</p>}
            {notice && <p role="status" className="dispatch-notice">{notice}</p>}
            {detail ? (detail.id === null
              ? <ShipmentDetail detail={detail} close={close} busy={busy}
                  start={() => caseAction('/shipment/start', {ndr_id: detail.ndr_id}, 'Sandbox chat started. The assistant sent the opening message.')} />
              : <CaseDetail key={detail.ndr_id} detail={detail} close={close} busy={busy}
                  openCall={() => { setCallCase(detail); close(); setView('scenarios') }}
                  onAction={(name, body) => caseAction('/cases/' + detail.id + '/' + name, body,
                    name === 'local-outcome' ? 'Simulated delivery outcome saved.' : name === 'approve-address' ? 'Approval recorded. Check the case status for verification.' : name === 'takeover' ? 'Assistant paused. You can now reply.' : 'Staff reply sent.')} />)
              : <div className="detail-placeholder"><h2>{error ? 'Case unavailable' : 'Opening case…'}</h2>
                <button className="quiet" onClick={close}>Back to queue</button></div>}
          </CaseDrawer>}
        </>}
      {view === 'audit' && <OpsAudit key={auditCase ?? 'all'} api={api} initial={auditCase} reasons={reasons}
        expired={() => setSignedIn(false)} costs={id => { showCosts(); setConversation(id) }}/>}
      {callCase && view === 'scenarios' && <QueueCall caseId={callCase.id!} reason={callCase.reason || ''}
        api={api} back={() => { setCallCase(null); setView('queue') }} audit={showAudit} />}
      <OpsScenarios onAudit={showAudit} api={api} active={view === 'scenarios' && !callCase} />
      <footer className="workspace-copyright">© 2026 Dellivery</footer>
    </main>
    {tourIndex !== null && <OpsTour index={tourIndex} move={tourStep} dismiss={() => setTourIndex(null)} />}
  </div>
}

createRoot(document.getElementById('root')!).render(<Ops />)
