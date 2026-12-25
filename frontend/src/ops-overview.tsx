import React, { useLayoutEffect, useRef, useState } from 'react'

const colors = ['#4a58e9', '#24a894', '#a070e4', '#ed943d', '#e46584', '#7d8ca8']
const lookup = new Intl.NumberFormat('en-IN')
const dayLabel = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' })
export type OverviewData = {
  metrics: {
    total_cases: number; contacted: number; resolved: number; rescued_percent: number | null
    delivery_checks: number; average_resolution_seconds: number | null
  }
  reasons: Record<string, number>
  states: Record<string, number>
  sync: { state: 'idle' | 'queued' | 'running' | 'complete' | 'failed'; pages: number; fetched: number; total: number | null; issue: string | null } | null
  attention: { ndr_id: string; awb: string; reason: string | null }[]
  daily_attempts: { day: string; count: number }[]
  ai_usage: {
    calls: number; failed_calls: number; input_tokens: number; output_tokens: number; reasoning_tokens: number
    reported_calls: number; incomplete_usage: number; unpriced_calls: number; pricing_configured: boolean
    estimated_cost_inr: number | null; estimated_per_resolved_inr: number | null
    models: {
      provider: string; model: string; calls: number; failed_calls: number
      input_tokens: number | null; output_tokens: number | null; cached_input_tokens: number | null
      estimated_cost_inr: number | null
    }[]
  } | null
}
type QueueFilter = { reason?: string; state?: string; ndrId?: string }

function duration(seconds: number | null) {
  if (seconds === null) return '—'
  if (seconds < 60) return `${seconds}s`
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

function ModelUsageSummary({ usage }: { usage: NonNullable<OverviewData['ai_usage']> }) {
  return <dl className="model-usage-summary">
    <div><dt>Model calls</dt><dd>{lookup.format(usage.calls)}{usage.failed_calls > 0 && <small>{lookup.format(usage.failed_calls)} failed</small>}</dd></div>
    <div><dt>Reported tokens</dt><dd>{usage.reported_calls ? lookup.format(usage.input_tokens + usage.output_tokens) : '—'}</dd></div>
    <div><dt>Est. spend</dt><dd>{estimatedAmount(usage.estimated_cost_inr)}</dd></div>
    <div><dt className="per-resolved-label" title="Estimated cost per resolved case">Per resolved</dt><dd>{estimatedAmount(usage.estimated_per_resolved_inr)}</dd></div>
  </dl>
}

function AiUsage({ usage }: { usage: NonNullable<OverviewData['ai_usage']> }) {
  const slot = useRef<HTMLDivElement>(null)
  const card = useRef<HTMLElement>(null)
  const modelArea = useRef<HTMLDivElement>(null)
  const modelPager = useRef<HTMLDivElement>(null)
  const [capacity, setCapacity] = useState(Infinity)
  const [page, setPage] = useState(1)
  const modelCount = usage.models.length
  useLayoutEffect(() => {
    const available = slot.current
    const panel = card.current
    const area = modelArea.current
    const pager = modelPager.current
    if (!available || !panel || !area || !pager) return
    const measure = () => {
      const header = area.querySelector('thead')
      const row = area.querySelector('tbody tr')
      if (!available.clientHeight || !header || !row?.offsetHeight) return
      const visiblePagerHeight = pager.getAttribute('aria-hidden') === 'true' ? 0 : pager.offsetHeight
      const panelChrome = panel.offsetHeight - area.offsetHeight - visiblePagerHeight
      const availableRows = available.clientHeight - panelChrome - header.offsetHeight
      const allModelsFit = modelCount * row.offsetHeight <= availableRows
      setCapacity(allModelsFit ? modelCount : Math.max(1, Math.floor((availableRows - pager.offsetHeight) / row.offsetHeight)))
    }
    measure()
    const observer = new ResizeObserver(measure)
    for (const element of [available, panel, area]) observer.observe(element)
    return () => observer.disconnect()
  }, [modelCount])
  const pageSize = Math.min(capacity, modelCount) || 1
  const totalPages = Math.max(1, Math.ceil(modelCount / pageSize))
  const hasMorePages = totalPages > 1
  const currentPage = Math.min(page, totalPages)
  const first = (currentPage - 1) * pageSize
  const modelNames: Record<string, string> = { gemini: 'Gemini', openai: 'OpenAI', groq: 'Groq', grok: 'Grok' }
  const needsUsageNote = !usage.pricing_configured || usage.incomplete_usage > 0 || usage.unpriced_calls > 0
  return <div className="ai-usage-slot" ref={slot}>
    <section className="panel ai-usage analytics-card" ref={card} aria-label="LLM usage and estimated cost">
      <div className="panel-heading"><h2>LLM usage</h2><span className="badge verifying">Estimated cost</span></div>
      {usage.calls === 0 ? <p className="empty">No model calls recorded for this sandbox yet.</p> : <>
        <ModelUsageSummary usage={usage} />
        <div className="model-area" ref={modelArea}>
          <table className="model-table" aria-label="Usage breakdown by provider and model">
            <thead><tr><th scope="col">Model</th><th scope="col">Calls</th><th scope="col">Input</th><th scope="col" title="Includes reasoning tokens where reported">Output</th><th scope="col">Est. ₹</th></tr></thead>
            <tbody>{usage.models.slice(first, first + pageSize).map(row =>
              <tr key={`${row.provider}:${row.model}`}>
                <th scope="row" title={row.model}><span>{row.model}</span><small>{modelNames[row.provider] || row.provider}</small></th>
                <td>{lookup.format(row.calls)}{row.failed_calls > 0 && <small>{lookup.format(row.failed_calls)} failed</small>}</td>
                <td>{row.input_tokens === null ? '—' : lookup.format(row.input_tokens)}
                  {!!row.cached_input_tokens && <small>{lookup.format(row.cached_input_tokens)} cached</small>}</td>
                <td>{row.output_tokens === null ? '—' : lookup.format(row.output_tokens)}</td>
                <td>{estimatedAmount(row.estimated_cost_inr)}</td>
              </tr>)}</tbody>
          </table>
        </div>
        <div className="pager model-pager" ref={modelPager} aria-label="Model pages" aria-hidden={!hasMorePages}>
          <span>{first + 1}–{Math.min(first + pageSize, modelCount)} of {modelCount} models</span>
          <div><button type="button" className="quiet" aria-label="Previous model page" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>‹</button>
            <button type="button" className="quiet" aria-label="Next model page" disabled={currentPage >= totalPages} onClick={() => setPage(currentPage + 1)}>›</button></div>
        </div>
        {needsUsageNote && <p className="usage-note">
          {!usage.pricing_configured && 'Add model prices and USD–INR to estimate spend.'}
          {usage.incomplete_usage > 0 && ` ${lookup.format(usage.incomplete_usage)} missing token counts.`}
          {usage.unpriced_calls > 0 && ` ${lookup.format(usage.unpriced_calls)} unpriced calls with reported tokens.`}
        </p>}
      </>}
    </section>
  </div>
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

export function OpsOverview({ overview, pilot, reasons, statuses, openQueue, retrySync, busy }: {
  overview: OverviewData; pilot: boolean; reasons: Record<string, string>; statuses: Record<string, string>
  openQueue: (filter?: QueueFilter) => void; retrySync: () => void; busy: boolean
}) {
  const [chart, setChart] = useState<'reasons' | 'daily' | 'status'>('reasons')
  const [panel, setPanel] = useState<'insights' | 'usage'>('insights')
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
      <div><span>Rescued</span><strong>{metrics.rescued_percent == null ? '—' : `${metrics.rescued_percent}%`}</strong><small>{metrics.delivery_checks} deliveries checked</small></div>
      <div><span>Avg. verified update</span><strong>{duration(metrics.average_resolution_seconds)}</strong><small>From first contact</small></div>
    </section>
    {overview.ai_usage && <nav className="overview-panel-tabs" aria-label="Overview panels">
      <button type="button" aria-pressed={panel === 'insights'} onClick={() => setPanel('insights')}>Case insights</button>
      <button type="button" aria-pressed={panel === 'usage'} onClick={() => setPanel('usage')}>LLM usage</button>
    </nav>}
    <div className="overview-panels" data-panel={panel}>
      <section className="case-insights" aria-label="Case insights">
        <nav className="insights-tabs" aria-label="Case insight charts">
          <button type="button" aria-pressed={chart === 'reasons'} onClick={() => setChart('reasons')}>Failure reasons</button>
          <button type="button" aria-pressed={chart === 'daily'} onClick={() => setChart('daily')}>Daily attempts</button>
          {!pilot && <button type="button" aria-pressed={chart === 'status'} onClick={() => setChart('status')}>Case status</button>}
        </nav>
        <div className="insight-grid">
          <div className={`panel insight-section reasons-section ${chart === 'reasons' ? 'active' : ''}`}>
            <header className="insight-heading"><h3>Failure reasons</h3><small>Share of failed cases</small></header>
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
        </div>
      </section>
      {overview.ai_usage && <AiUsage usage={overview.ai_usage} />}
    </div>
    </>}
  </>
}
