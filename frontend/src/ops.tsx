import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { OpsOverview, OverviewSkeleton, type OverviewData } from './ops-overview'
import { OpsScenarios } from './ops-scenarios'
import './ops.css'

const statuses: Record<string, string> = {
  needs_staff: 'Needs staff', staff: 'With staff', open: 'Open', reminded: 'Reminded',
  verifying: 'Verifying', resolved: 'Resolved', stopped: 'Stopped', not_contacted: 'Not contacted',
  closed: 'Closed in TMS', sample: 'Pilot sample',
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
type Case = { id: number | null; ndr_id: string; awb: string; reason: string | null; state: string; delivery_status: string | null }
type Entry = { label: string; text: string; created_at: string; tone?: string; key: string }
type Detail = Case & {
  messages: { actor: string; text: string; created_at: string }[]
  timeline: { event: string; detail: string; created_at: string }[]
  shipment?: { brand: string | null; city: string | null; payment_mode: string | null; attempt_no: number | null }
}
type Queue = {
  cases: Case[]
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
    const message = response.status === 404 && path === '/login' ? 'Admin sign-in is unavailable. Restart the frontend and backend.' : data.detail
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

function CaseQueue({ queue, selected, choose, filters, onPage, filterKey, loading }: {
  queue: Queue | null; selected: string | null; choose: (row: Case) => void; filters: React.ReactNode
  onPage: (page: number) => void; filterKey: string; loading: boolean
}) {
  const list = useRef<HTMLDivElement>(null)
  const rows = queue?.cases ?? []
  const page = queue?.page ?? 1
  const total = queue?.total ?? 0
  const size = queue?.page_size ?? 50
  useEffect(() => { if (list.current) list.current.scrollTop = 0 }, [page, filterKey])
  return <section className="panel case-list" aria-label="Delivery queue">
    <div className="panel-heading"><h2>Case queue</h2><span className="count">{number.format(total)}</span></div>
    {filters}
    <div className="case-cards queue-scroll" ref={list} aria-busy={loading}>
      {rows.map(row =>
        <button key={row.ndr_id} type="button" className={`case-card ${selected === row.ndr_id ? 'selected' : ''}`}
          aria-pressed={selected === row.ndr_id} onClick={() => choose(row)}>
          <span className={`case-mark ${row.reason || ''}`} aria-hidden="true">{reasonMarks[row.reason || ''] || '·'}</span>
          <div className="case-name"><strong>{row.awb}</strong><small>{reasons[row.reason || 'UNKNOWN'] || row.reason}</small></div>
          <Badge state={row.state} />
        </button>)}
      {!rows.length && <p className="empty">{loading ? 'Loading cases…' : 'No cases match these filters.'}</p>}
    </div>
    <footer className="pager" aria-label="Case pages">
      <span>{total ? `${number.format((page - 1) * size + 1)}–${number.format(Math.min(page * size, total))} of ${number.format(total)}` : '0 results'}</span>
      <div><span className="page-number">Page {page} / {queue?.total_pages ?? 1}</span>
        <button type="button" className="quiet" aria-label="Previous case page" disabled={loading || page <= 1} onClick={() => onPage(page - 1)}>‹</button>
        <button type="button" className="quiet" aria-label="Next case page" disabled={loading || page >= (queue?.total_pages ?? 1)} onClick={() => onPage(page + 1)}>›</button>
      </div>
    </footer>
  </section>
}

function Badge({ state }: { state: string }) {
  return <span className={`badge ${state}`}>{statuses[state] || state}</span>
}

function CaseDetail({ detail, close, busy, onAction }: {
  detail: Detail; close: () => void; busy: boolean; onAction: (name: string, body?: object) => Promise<boolean>
}) {
  const [tab, setTab] = useState<'messages' | 'timeline'>('messages')
  const [page, setPage] = useState(0)
  const [draft, setDraft] = useState('')
  const [expanded, setExpanded] = useState<Entry | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const { element, size } = useFitRows(68)
  const entries: Entry[] = tab === 'messages'
    ? detail.messages.map((message, index) => ({
      key: String(index), label: actors[message.actor] || message.actor, tone: message.actor, text: message.text, created_at: message.created_at,
    }))
    : detail.timeline.map(event => ({ key: event.event, label: event.event.replace(/_/g, ' '), text: event.detail, created_at: event.created_at }))
  const current = Math.min(page, Math.max(0, Math.ceil(entries.length / size) - 1))
  const end = entries.length - current * size
  return <section className="panel detail" aria-label="Case details">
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
    <div className="case-actions">
      {!['staff', 'resolved', 'verifying', 'stopped'].includes(detail.state) &&
        <button disabled={busy} onClick={() => void onAction('takeover')}>Take over</button>}
      <button className="secondary" disabled={busy} onClick={() => void onAction('check-delivery')}>Check delivery</button>
      {detail.delivery_status && <span className="delivery-label">{detail.delivery_status.replace(/_/g, ' ')}</span>}
    </div>
    <nav className="detail-tabs" aria-label="Case views">
      <button type="button" aria-pressed={tab === 'messages'} onClick={() => { setTab('messages'); setPage(0) }}>Conversation</button>
      <button type="button" aria-pressed={tab === 'timeline'} onClick={() => { setTab('timeline'); setPage(0) }}>Timeline</button>
    </nav>
    <div className="detail-entries" ref={element}>
      {entries.slice(Math.max(0, end - size), end).reverse().map(entry =>
        <button type="button" key={entry.key} className={`entry ${entry.tone ?? ''}`}
          onClick={() => { setExpanded(entry); dialog.current?.showModal() }}>
          <span className="entry-avatar" aria-hidden="true">{tab === 'timeline' ? '·' : entry.label.charAt(0)}</span>
          <span className="entry-content"><span><strong>{entry.label}</strong><time>{time(entry.created_at)}</time></span>
            <span className="entry-text">{entry.text}</span></span>
        </button>)}
      {!entries.length && <p className="empty">Nothing recorded yet.</p>}
    </div>
    <Pager count={entries.length} size={size} page={current} onPage={setPage} label={tab} />
    {detail.state === 'staff' && <form className="reply" onSubmit={async event => {
      event.preventDefault()
      if (!draft.trim()) return
      if (await onAction('messages', { text: draft.trim() })) setDraft('')
    }}>
      <input aria-label="Reply to customer" value={draft} onChange={event => setDraft(event.target.value)} placeholder="Reply to customer…" maxLength={600} />
      <button disabled={busy || !draft.trim()}>Send reply</button>
    </form>}
    <dialog ref={dialog} className="entry-dialog" onClose={() => setExpanded(null)}>
      {expanded && <><div className="panel-heading"><h2>{expanded.label}</h2>
        <button type="button" className="quiet" onClick={() => dialog.current?.close()}>Close</button></div>
        <time>{time(expanded.created_at)}</time><p>{expanded.text}</p></>}
    </dialog>
  </section>
}

function ShipmentDetail({ detail, close }: { detail: Detail; close: () => void }) {
  const shipment = detail.shipment
  const fields = [
    ['Brand', shipment?.brand], ['City', shipment?.city],
    ['Payment mode', shipment?.payment_mode], ['Delivery attempt', shipment?.attempt_no],
  ]
  return <section className="panel detail shipment-preview" aria-label="Shipment details">
    <header className="detail-heading">
      <div className="detail-identity">
        <span className={`case-mark ${detail.reason || ''}`} aria-hidden="true">{reasonMarks[detail.reason || ''] || '·'}</span>
        <div><h2>{detail.awb}</h2><small>{reasons[detail.reason || 'UNKNOWN'] || detail.reason}</small></div>
      </div>
      <div className="detail-status"><Badge state={detail.state} />
        <button type="button" className="quiet close-case" onClick={close} aria-label="Close case">×</button></div>
    </header>
    <dl>{fields.filter(([, value]) => value != null).map(([label, value]) =>
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <p>{detail.state === 'sample' ? 'Pilot sample. No live conversation or shipment actions.' : 'No customer conversation has started for this case.'}</p>
  </section>
}

function Ops() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null)
  const [view, setView] = useState<'overview' | 'queue' | 'scenarios'>('overview')
  const [source, setSource] = useState<Source>('sandbox')
  const [overview, setOverview] = useState<OverviewData | null>(null)
  const [queueResult, setQueueResult] = useState<{ key: string; data: Queue } | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [state, setState] = useState('')
  const [reason, setReason] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)

  const filterKey = new URLSearchParams({ source, state, reason, search }).toString()
  const queryKey = `${filterKey}&page=${page}`
  const queue = queueResult?.key === queryKey ? queueResult.data : null

  useEffect(() => {
    if (signedIn === false || view === 'scenarios') return
    let active = true
    let loading = false
    async function update() {
      if (loading) return
      loading = true
      try {
        if (view === 'overview') {
          const next = await api<OverviewData>(`/overview?source=${source}`)
          if (active) setOverview(next)
        } else {
          const [next, current] = await Promise.all([
            api<Queue>(`/cases?${queryKey}`),
            selected === null ? null : api<Detail>(`/shipment?${new URLSearchParams({ source, ndr_id: selected })}`),
          ])
          if (active) { setQueueResult({ key: queryKey, data: next }); setDetail(current) }
        }
        if (active) setSignedIn(true)
      } catch (error) {
        if (!active) return
        if (error instanceof OpsError && error.status === 401) {
          setSignedIn(false); setOverview(null); setQueueResult(null); setDetail(null); setSelected(null)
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
  }, [signedIn, view, source, queryKey, selected, reload])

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

  function close() { setSelected(null); setDetail(null) }

  function openQueue(filter: { reason?: string; state?: string; ndrId?: string } = {}) {
    setReason(filter.reason || ''); setState(filter.state || ''); setSearch(''); setPage(1)
    setError(''); setDetail(null); setSelected(filter.ndrId || null); setView('queue')
  }

  if (signedIn !== true) return <main className="signin-shell">
    <aside className="signin-brand">
      <a className="brand" href="/"><span className="brand-symbol" aria-hidden="true">d</span>dellivery<span className="brand-dot">.</span></a>
      <div className="brand-graphic" aria-hidden="true"><span /><span /><span /></div>
    </aside>
    <section className="signin">
      <a className="sign-back" href="/">‹ Choose workspace</a>
      <h1>Admin sign-in</h1>
      <p>Manage failed deliveries and customer conversations.</p>
      <form onSubmit={async event => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        if (await action('/login', { username: String(form.get('username')).trim(), password: form.get('password') })) {
          setView('overview'); setSignedIn(true)
        }
      }}>
        <label htmlFor="username">Username</label>
        <input id="username" name="username" autoComplete="username" maxLength={80} required />
        <label htmlFor="password">Password</label>
        <input id="password" name="password" type="password" autoComplete="current-password" maxLength={256} required />
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit" disabled={busy || signedIn === null}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
      <footer className="workspace-copyright">© 2026 Dellivery</footer>
    </section>
  </main>

  return <div className={`workspace ${view === 'queue' && selected !== null ? 'case-open' : ''}`}>
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="Dellivery home"><span className="brand-symbol" aria-hidden="true">d</span><span className="brand-name">dellivery<span className="brand-dot">.</span></span></a>
      <nav aria-label="Workspace navigation">
        <button type="button" className={view === 'overview' ? 'active' : ''} aria-current={view === 'overview' ? 'page' : undefined}
          aria-label="Overview" onClick={() => { setError(''); close(); setView('overview') }}><span className="nav-icon nav-overview" aria-hidden="true" /><span>Overview</span></button>
        <button type="button" className={view === 'queue' ? 'active' : ''} aria-current={view === 'queue' ? 'page' : undefined}
          aria-label="Case queue" onClick={() => { if (view !== 'queue') openQueue() }}><span className="nav-icon nav-queue" aria-hidden="true" /><span>Case queue</span></button>
        <button type="button" className={view === 'scenarios' ? 'active' : ''} aria-current={view === 'scenarios' ? 'page' : undefined}
          aria-label="Scenarios" onClick={() => { setError(''); close(); setView('scenarios') }}><span className="nav-icon nav-chat" aria-hidden="true" /><span>Scenarios</span></button>
      </nav>
      <div className="profile">
        <span className="profile-mark" aria-hidden="true">A</span>
        <div><strong>Admin</strong><small>Delivery operations</small></div>
        <button className="quiet" type="button" disabled={busy} onClick={async () => {
          if (await action('/logout')) { setSignedIn(false); setOverview(null); setQueueResult(null); close() }
        }}>Sign out</button>
      </div>
    </aside>
    <main className={`board ${view === 'overview' ? 'overview-board' : ''}`}>
      <header className="board-heading">
        <div><h1>{view === 'overview' ? 'Operations overview' : view === 'scenarios' ? 'Demo scenarios' : 'Failed deliveries'}</h1></div>
        <div className="board-actions">
          {view === 'scenarios' ? <span className="badge verifying">Live sandbox</span> : <select aria-label="Case data source" value={source} onChange={event => {
            setSource(event.target.value as Source); setOverview(null); setQueueResult(null)
            setReason(''); setState(''); setSearch(''); setPage(1); setError(''); close()
          }}>
            <option value="sandbox">Live sandbox</option><option value="pilot">Pilot dataset</option>
          </select>}
          {view === 'overview' && <button type="button" onClick={() => openQueue()}>Open case queue <span aria-hidden="true">↗</span></button>}
        </div>
      </header>
      {error && <p role="alert" className="error">{error}</p>}
      {view === 'overview' ? (overview
        ? <OpsOverview key={source} overview={overview} pilot={source === 'pilot'} reasons={reasons} statuses={statuses}
          openQueue={openQueue} retrySync={() => void action('/sync')} busy={busy} />
        : !error && <OverviewSkeleton />)
        : view === 'queue' && <div className="queue-layout">
          <CaseQueue queue={queue} selected={selected} filterKey={filterKey} loading={!queue && !error}
            onPage={setPage} choose={row => {
              if (selected !== row.ndr_id) { setDetail(null); setSelected(row.ndr_id); setError('') }
            }}
            filters={<div className="filters">
              <input aria-label="Search AWB or case ID" placeholder="Search AWB or case ID" value={search} onChange={event => {
                setSearch(event.target.value); setPage(1)
              }} />
              {source === 'sandbox' && <select aria-label="Filter by status" value={state} onChange={event => {
                setState(event.target.value); setPage(1)
              }}>
                <option value="">All statuses</option>{Object.entries(statuses).filter(([key]) => key !== 'sample').map(([key, label]) =>
                  <option key={key} value={key}>{label}</option>)}
              </select>}
              <select aria-label="Filter by reason" value={reason} onChange={event => {
                setReason(event.target.value); setPage(1)
              }}>
                <option value="">All reasons</option>{Object.entries(reasons).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </div>} />
          {detail ? (detail.id === null ? <ShipmentDetail detail={detail} close={close} />
            : <CaseDetail key={detail.ndr_id} detail={detail} close={close} busy={busy}
              onAction={(name, body) => action(`/cases/${detail.id}/${name}`, body)} />)
            : <section className="panel detail-placeholder">
              <h2>{selected === null ? 'Select a case' : error ? 'Case unavailable' : 'Loading case…'}</h2>
              {selected === null ? <p>Open a shipment to see its details.</p> : <button className="quiet" onClick={close}>Back to queue</button>}
            </section>}
        </div>}
      <OpsScenarios api={api} active={view === 'scenarios'} />
      <footer className="workspace-copyright">© 2026 Dellivery</footer>
    </main>
  </div>
}

createRoot(document.getElementById('root')!).render(<Ops />)
