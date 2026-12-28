import React, { useState } from 'react'

const colors = ['#4a58e9', '#24a894', '#a070e4', '#ed943d', '#e46584', '#7d8ca8']
const lookup = new Intl.NumberFormat('en-IN')
const dayLabel = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' })
export type OverviewData = {
  local_simulation?: boolean
  metrics: {
    total_cases: number; contacted: number; resolved: number; rescued_percent: number | null
    delivered: number; known_outcomes: number; contacted_shipments: number; unsuccessful: number
    pending_outcomes: number; unchecked: number; median_resolution_seconds: number | null
  }
  reasons: Record<string, number>
  states: Record<string, number>
  sync: { state: 'idle' | 'queued' | 'running' | 'complete' | 'failed'; pages: number; fetched: number; total: number | null; issue: string | null } | null
  attention: { ndr_id: string; awb: string; reason: string | null }[]
  daily_attempts: { day: string; count: number }[]
  ai_usage: {
    unknown: number; calls: number; blocks: {abuse: number; redirects: number}
    estimated_cost_inr: number | null; estimated_per_rescue_inr: number | null
  } | null
}
type QueueFilter = { reason?: string; state?: string; ndrId?: string }

function duration(seconds: number | null) {
  if (seconds === null) return '—'
  if (seconds < 60) return `${Math.round(seconds)}s`
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`
  return `${Math.floor(seconds / 3600)}h ${Math.floor(seconds % 3600 / 60)}m`
}

function ReasonChart({ values, labels, onReason }: {
  values: Record<string, number>; labels: Record<string, string>; onReason: (reason: string) => void
}) {
  const total = Object.values(values).reduce((sum, count) => sum + count, 0)
  if (!total) return <p className="empty">No failure records to chart.</p>
  return <div className="reason-bars">
    {Object.entries(values).sort((a, b) => b[1] - a[1]).map(([key, count], index) => {
      const share = count / total * 100
      return <button type="button" key={key} onClick={() => onReason(key)}>
        <span className="reason-name"><span style={{ background: colors[index % colors.length] }} aria-hidden="true" />
          <span>{labels[key] || key}</span></span>
        <span className="reason-track" aria-hidden="true"><span style={{ width: `${share}%`, background: colors[index % colors.length] }} /></span>
        <strong>{lookup.format(count)}</strong><small>{share.toFixed(1)}%</small>
      </button>
    })}
  </div>
}

function CaseStatus({ workflow, labels, onState }: {
  workflow: [string, number][]; labels: Record<string, string>; onState: (state: string) => void
}) {
  if (!workflow.length) return <p className="empty">No cases have been loaded.</p>
  return <div className="case-status-summary">
    {workflow.map(([state, count]) => <button type="button" className={state} key={state} onClick={() => onState(state)}>
      <span>{labels[state] || state}</span><strong>{lookup.format(count)}</strong>
    </button>)}
  </div>
}

function DailyAttempts({ days }: { days: OverviewData['daily_attempts'] }) {
  const max = Math.max(1, ...days.map(item => item.count))
  return <div className="daily-insight" aria-label="Failed attempts by day in India time">
    {days.length ? <ol className="attempt-chart">
      {days.map(({ day, count }) => <li key={day}>
        <div className="attempt-column">
          <div style={{ '--bar-height': `${count * 100 / max}%` } as React.CSSProperties}>
            <strong>{lookup.format(count)}</strong><span aria-hidden="true" />
          </div>
        </div>
        <time dateTime={day}>{dayLabel.format(new Date(day))}</time>
      </li>)}
    </ol> : <p className="empty">No dated attempts in this feed yet.</p>}
  </div>
}

const rupees = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 4 })

function estimatedAmount(value: number | null) {
  if (value === null) return '—'
  if (value > 0 && value < 0.0001) return `< ${rupees.format(0.0001)}`
  return rupees.format(value)
}

export function OverviewSkeleton() {
  return <div className="overview-loading" role="status" aria-label="Loading delivery overview">
    <div className="metrics overview-metrics" aria-hidden="true">
      {Array.from({ length: 4 }, (_, index) => <div key={index}><span className="shimmer" /><span className="shimmer" /></div>)}
    </div>
    <div className="overview-grid" aria-hidden="true">
      <div className="panel shimmer-panel"><span className="shimmer" /><span className="shimmer" /></div>
      <div className="panel shimmer-panel"><span className="shimmer" /><span className="shimmer" /></div>
    </div>
  </div>
}

export function OpsOverview({ overview, pilot, reasons, statuses, openQueue, retrySync, busy, showCosts }: {
  overview: OverviewData; pilot: boolean; reasons: Record<string, string>; statuses: Record<string, string>
  showCosts: () => void
  openQueue: (filter?: QueueFilter) => void; retrySync: () => void; busy: boolean
}) {
  const [chart, setChart] = useState<'reasons' | 'daily' | 'status' | 'spend'>('reasons')
  const usage = overview.ai_usage
  const { metrics, sync, attention } = overview
  const workflow = Object.entries(overview.states).sort((a, b) => b[1] - a[1])
  const syncing = sync?.state === 'queued' || sync?.state === 'running'
  const loadingFirstCases = !pilot && metrics.total_cases === 0 && (syncing || sync?.state === 'idle')
  const coverage = syncing && sync.pages > 0 && sync.total ? Math.min(100, sync.fetched / sync.total * 100) : null
  const feedStatus = pilot ? 'Read-only pilot records'
    : sync?.state === 'failed' ? 'Sync paused. Retry to continue from the last saved page.'
    : syncing && sync?.issue === 'quota' ? 'Waiting for Dellivery’s request limit'
    : syncing && sync?.issue ? 'Dellivery is temporarily unavailable. Retrying…'
    : syncing && sync.total ? `${lookup.format(sync.fetched)} of ${lookup.format(sync.total)} reports read`
    : syncing && sync.pages ? `${lookup.format(sync.fetched)} reports read · ${sync.pages} pages synced`
    : syncing ? 'Loading the first page…'
    : sync?.state === 'complete' ? `${lookup.format(sync.fetched)} returned by the latest sync · ${sync.pages} pages`
    : 'Waiting for the first sandbox check'
  return <>
    <div className="overview-lead">
      <section className="feed-card" aria-label={pilot ? 'Pilot dataset' : 'Sandbox feed'}>
        <div className="feed-heading">
          <h2>{pilot ? 'Pilot dataset' : 'Sandbox feed'}</h2>
          {syncing && <span className="sync-indicator">Syncing</span>}
        </div>
        <div className="feed-value"><strong>{loadingFirstCases ? '—' : lookup.format(metrics.total_cases)}</strong>
          <span>{pilot ? 'pilot cases' : 'saved cases'}</span>
        </div>
        {coverage !== null && <progress value={coverage} max={100} aria-label="Current sandbox sync progress" />}
        <footer>
          <p role="status">{feedStatus}</p>
          {pilot && <button type="button" onClick={() => openQueue()}>Browse pilot cases ↗</button>}
          {sync?.state === 'failed' && <button type="button" disabled={busy} onClick={retrySync}>Retry sync <span aria-hidden="true">↻</span></button>}
        </footer>
      </section>
      {!pilot && !loadingFirstCases && <section className="panel attention-card" aria-label="Cases needing staff">
        <header className="panel-heading"><h2>Needs staff</h2>
          <button type="button" className="quiet" onClick={() => openQueue({ state: 'needs_staff' })}>
            View all <span className="count">{lookup.format(overview.states.needs_staff ?? 0)}</span>
          </button>
        </header>
        {attention.length ? <div className="attention-list">
          {attention.map(item => <button key={item.ndr_id} type="button" onClick={() => openQueue({ ndrId: item.ndr_id, state: 'needs_staff' })}>
            <span className="attention-awb">{item.awb}</span><small>{reasons[item.reason || 'UNKNOWN'] || item.reason}</small>
            <span className="attention-arrow" aria-hidden="true">↗</span>
          </button>)}
        </div> : <p className="empty">No cases waiting for staff.</p>}
      </section>}
    </div>
    {loadingFirstCases ? <OverviewSkeleton /> : <><section className="metrics overview-metrics" aria-label="Delivery metrics">
      <div><span>Contacted</span><strong>{pilot ? '—' : lookup.format(metrics.contacted)}</strong><small>Customer chats started</small></div>
      <div><span>Resolved</span><strong>{pilot ? '—' : lookup.format(metrics.resolved)}</strong><small>Verified TMS updates</small></div>
      <div><span>Rescued</span><strong>{metrics.rescued_percent == null ? '—' : `${metrics.rescued_percent}%`}</strong><small>{pilot ? 'Sandbox only' : `${lookup.format(metrics.known_outcomes)} of ${lookup.format(metrics.contacted_shipments)} outcomes known`}</small></div>
      <div><span>Median resolution</span><strong>{duration(metrics.median_resolution_seconds)}</strong><small>From first contact</small></div>
    </section>
    <div className="overview-panels">
      <section className="case-insights" aria-label="Case insights">
        <nav className="insights-tabs" aria-label="Case insight charts">
          <button type="button" aria-pressed={chart === 'reasons'} onClick={() => setChart('reasons')}>Failure reasons</button>
          <button type="button" aria-pressed={chart === 'daily'} onClick={() => setChart('daily')}>Daily attempts</button>
          {!pilot && <button type="button" aria-pressed={chart === 'status'} onClick={() => setChart('status')}>Case status</button>}
          {usage && <button type="button" aria-pressed={chart === 'spend'} onClick={() => setChart('spend')}>Spend</button>}
        </nav>
        <div className="insight-grid">
          <div className={`panel insight-section reasons-section ${chart === 'reasons' ? 'active' : ''}`}>
            <header className="insight-heading"><h3>Failure reasons</h3><small>Case share</small></header>
            <ReasonChart values={overview.reasons} labels={reasons} onReason={reason => openQueue({ reason })} />
          </div>
          <div className={`panel insight-section daily-section ${chart === 'daily' ? 'active' : ''}`}>
            <header className="insight-heading"><h3>Daily failed attempts</h3><small>IST</small></header>
            <DailyAttempts days={overview.daily_attempts} />
          </div>
          {!pilot && <div className={`panel insight-section status-section ${chart === 'status' ? 'active' : ''}`}>
            <header className="insight-heading"><h3>Case status</h3></header>
            <CaseStatus workflow={workflow} labels={statuses} onState={state => openQueue({ state })} />
          </div>}
          {usage && <section className={`panel insight-section ops-spend ${chart === 'spend' ? 'active' : ''}`} aria-label="Spend and guardrails">
            <header className="insight-heading"><h3>Spend &amp; guardrails</h3><small>All time</small></header>
            <button className="spend-total" onClick={showCosts}>
              <span>{usage.unknown ? 'Partial LLM spend' : 'Est. LLM spend'}</span>
              <strong>{estimatedAmount(usage.estimated_cost_inr)}</strong>
              <small>{usage.unknown ? usage.unknown + ' calls missing cost' : 'View costs & usage ↗'}</small>
            </button>
            <button onClick={showCosts}><span>LLM per rescue</span><strong>{estimatedAmount(usage.estimated_per_rescue_inr)}</strong></button>
            <button onClick={showCosts}><span>Guardrail blocks</span><strong>{lookup.format(usage.blocks.abuse + usage.blocks.redirects)}</strong>
              <small>{usage.blocks.abuse} abuse closures · {usage.blocks.redirects} redirects</small></button>
          </section>}
          {usage && <section className="panel delivery-results" aria-label="Delivery outcomes">
            <header className="insight-heading"><h3>Delivery outcomes</h3><small>{metrics.unchecked} unchecked</small></header>
            <div className="delivery-counts">
              <span><strong>{lookup.format(metrics.delivered)}</strong>Delivered</span>
              <span><strong>{lookup.format(metrics.unsuccessful)}</strong>Unsuccessful</span>
              <span><strong>{lookup.format(metrics.pending_outcomes)}</strong>Pending</span>
            </div>
            <div className="delivery-track" aria-hidden="true">
              <span style={{width: (metrics.known_outcomes ? 100 * metrics.delivered / metrics.known_outcomes : 0) + '%'}} />
            </div>
          </section>}
        </div>
      </section>

    </div>
    </>}
  </>
}
