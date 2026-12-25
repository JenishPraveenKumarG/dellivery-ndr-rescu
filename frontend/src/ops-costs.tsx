import { FinanceWarning } from './finance-warning'
import React from 'react'

type Usage = {
  calls: number
  failed_calls: number
  input_tokens: number | null
  output_tokens: number | null
  estimated_cost_inr: number | null
  latency_ms: number
  unknown: number
}
type Attempt = Pick<Usage, 'input_tokens' | 'output_tokens' | 'estimated_cost_inr' | 'latency_ms'> & {
  conversation_id: number
  task: string | null
  provider: string
  model: string
  created_at: string
  succeeded: number
  legacy: number
}
export type Costs = Usage & {
  pricing: Pricing
  blocks: {abuse: number; redirects: number}
  conversations: number
  resolved: number
  estimated_per_resolved_inr: number | null
  estimated_per_rescue_inr: number | null
  rescued_shipments: number
  legacy: number
  models: (Usage & {provider: string; model: string})[]
  tasks: (Usage & {task: string | null})[]
  attempts: Attempt[]
}
const tasks: Record<string, string> = {
  guardrail: 'Topic guardrail', interpret: 'Intent & slot extraction', slot: 'Slot extraction', draft: 'Reply drafting',
}
const taskName = (key: string | null) => key ? tasks[key] || key : 'Other'
const count = (n: number | null) => n == null ? '—' : n.toLocaleString('en-IN')
const money = (n: number | null) => n == null ? 'Unknown' : n > 0 && n < .0001 ? '<₹0.0001'
  : n.toLocaleString('en-IN', {style: 'currency', currency: 'INR', maximumFractionDigits: 4})

function Breakdown({ title, rows, total }: {
  title: string
  rows: (Usage & {label: string; provider?: string})[]
  total: number | null
}) {
  return <section className="cost-panel">
    <h2>{title}</h2>
    <div className="cost-scroll"><table>
      <thead><tr><th>{title === 'By task' ? 'Task' : 'Model'}</th><th>Calls</th><th>Failed</th>
        <th>Input</th><th>Output</th><th>Avg. ms</th><th>Est. spend</th></tr></thead>
      <tbody>{rows.map(row => <tr key={JSON.stringify([row.provider, row.label])}>
        <td>{row.provider && <small>{row.provider}</small>}{row.label}
          <div className="cost-track"><div style={{width: (total ? 100 * (row.estimated_cost_inr ?? 0) / total : 0) + '%'}} /></div>
        </td>
        <td>{count(row.calls)}</td><td>{count(row.failed_calls)}</td><td>{count(row.input_tokens)}</td>
        <td>{count(row.output_tokens)}</td><td>{count(row.latency_ms)}</td>
        <td>{money(row.estimated_cost_inr)}{row.unknown > 0 && <small>{row.unknown} unknown</small>}</td>
      </tr>)}</tbody>
    </table></div>
  </section>
}

type Pricing = {active: string | null; exchange: string; updated: string | null; rates: Record<string, string[]>}
type SaveRates = (body: Record<string, string>) => Promise<void>

function CostDialog({title, close, children}: {
  title: string; close: () => void; children: React.ReactNode
}) {
  const ref = React.useRef<HTMLDialogElement>(null)
  React.useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog className="usage-dialog" ref={ref} aria-labelledby="usage-title" onCancel={close}
    onClick={e => { if (e.target === e.currentTarget) close() }}>
    <div className="usage-window">
      <header><h2 id="usage-title">{title}</h2><button aria-label="Close" onClick={close}>×</button></header>
      {children}
    </div>
  </dialog>
}

function RateEditor({data, save}: {data: Costs; save: SaveRates}) {
  const {pricing, models} = data
  const names = Array.from(new Set([...(pricing.active ? [pricing.active] : []), ...models.map(row => row.provider + ':' + row.model), ...Object.keys(pricing.rates)]))
  const [selected, setSelected] = React.useState('')
  const [saving, setSaving] = React.useState(false)
  const [message, setMessage] = React.useState('')
  if (!names.length) return null
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const split = selected.indexOf(':')
    const fields = Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>
    setSaving(true)
    try {
      await save({...fields, provider: selected.slice(0, split), model: selected.slice(split + 1)})
      setSelected('')
      setMessage('Rates saved.')
    } catch (error) {
      setMessage((error as Error).message)
    } finally {
      setSaving(false)
    }
  }
  const [incoming, outgoing, cached] = pricing.rates[selected] || ['', '', '']
  return <section className="cost-panel rate-editor">
    <button aria-haspopup="dialog" onClick={() => { setSelected(names[0]); setMessage('') }}>Edit model rates</button>
    {selected && <CostDialog title="Edit model rates" close={() => setSelected('')}>
      <form onSubmit={submit}>
      <small>{pricing.exchange ? 'USD 1 = ₹' + pricing.exchange : 'Exchange rate missing'}
        {pricing.updated && ' · Last saved ' + pricing.updated + ' UTC'}</small>
      <fieldset disabled={saving}>
        <label>Provider / model<select value={selected} onChange={e => { setSelected(e.target.value); setMessage('') }}>
          {names.map(name => <option key={name}>{name}</option>)}
        </select></label>
        <label>INR per USD · all models<input name="exchange" required type="number" step="any" min="0.000001" defaultValue={pricing.exchange}/></label>
        <label>Input · USD / 1M<input key={selected + '-in'} name="incoming" type="number" min="0" step="any" required defaultValue={incoming}/></label>
        <label>Cached input · USD / 1M<input key={selected + '-cache'} name="cached" type="number" min="0" step="any" placeholder="Use input rate" defaultValue={cached}/></label>
        <label>Output · USD / 1M<input key={selected + '-out'} name="outgoing" type="number" min="0" step="any" required defaultValue={outgoing}/></label>
      </fieldset>
      <small>Changes apply to future estimates and older calls without saved rates. Calls with saved rates keep their original estimate.</small>
      <button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save rates'}</button>
      <button type="button" disabled={saving} onClick={() => { setSelected(''); setMessage('') }}>Cancel</button>
      {message && <div role="alert">{message}</div>}
      </form></CostDialog>}
    {!selected && message && <div role="status">{message}</div>}
  </section>
}

type LoadPage = (page: number, id: number | null) => Promise<Costs>

function CallTable({attempts, select, full = false}: {
  attempts: Attempt[]; select: (id: number) => void; full?: boolean
}) {
  return (
        <div className="cost-scroll"><table>
          <thead><tr><th>Conversation</th><th>Time (IST)</th><th>Task</th><th>Provider / model</th>
            <th>Status</th><th>Input</th><th>Output</th><th>{full ? 'Latency (ms)' : 'ms'}</th><th>Est. spend</th></tr></thead>
          <tbody>{attempts.map((call, index) => <tr key={index}>
            <td><button onClick={() => select(call.conversation_id)}>#{call.conversation_id}</button></td>
            <td>{new Date(call.created_at.replace(' ', 'T') + 'Z').toLocaleString('en-IN', {timeZone: 'Asia/Kolkata'})}</td>
            <td>{taskName(call.task)}</td><td>{call.provider} / {call.model}</td>
            <td className={call.succeeded ? 'cost-ok' : 'cost-failed'}>{call.succeeded ? 'Success' : 'Failed'}</td>
            <td>{count(call.input_tokens)}</td><td>{count(call.output_tokens)}</td><td>{count(call.latency_ms)}</td>
            <td>{money(call.estimated_cost_inr)}{full && call.legacy ? <small>Current rates</small> : null}</td>
          </tr>)}</tbody>
        </table></div>
  )
}

function History({data, conversation, loadPage, close}: {
  data: Costs; conversation: number | null; loadPage: LoadPage; close: () => void
}) {
  const [filter, setFilter] = React.useState(conversation)
  const [page, setPage] = React.useState(1)
  const [result, setResult] = React.useState(data)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState('')
  async function navigate(next: number, id: number | null) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const report = await loadPage(next, id)
      setResult(report)
      setFilter(id)
      setPage(next)
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return <CostDialog title="Call history" close={close}>
    <div className="history-bar">
      {filter === null ? <span>All conversations</span> : <button disabled={busy} onClick={() => navigate(1, null)}>← All conversations · #{filter}</button>}
      <span>{count(result.calls)} {result.calls === 1 ? 'call' : 'calls'}</span><span>{count(result.failed_calls)} failed</span>
      <strong>{money(result.estimated_cost_inr)} {result.unknown ? 'partial' : 'estimated'}</strong>
    </div>
    {error && <p role="alert">{error}</p>}
    <div className="history-body cost-panel" key={page + '-' + filter} aria-busy={busy}>
      <CallTable attempts={result.attempts} full select={id => navigate(1, id)}/>

      {result.unknown > 0 && <p>Spend estimates exclude calls missing prices or token counts.</p>}
    </div>
    <footer><span>Page {page} of {Math.max(1, Math.ceil(result.calls / 25))}</span>
      <button disabled={busy || page === 1} onClick={() => navigate(page - 1, filter)}>Previous</button>
      <button disabled={busy || page * 25 >= result.calls} onClick={() => navigate(page + 1, filter)}>Next</button>
    </footer>
  </CostDialog>
}

export function OpsCosts({data, conversation, loadPage, select, save}: {
  save: SaveRates
  data: Costs | null
  conversation: number | null
  loadPage: LoadPage
  select: (id: number | null) => void
}) {
  const [section, setSection] = React.useState<'calls' | 'tasks' | 'models'>('calls')
  const [logs, setLogs] = React.useState(false)
  const total = data?.estimated_cost_inr ?? null
  const guard = data?.tasks.find(row => row.task === 'guardrail')
  const controls = data && <section className="cost-panel guard-summary" id="guardrail-summary" aria-label="Guardrails">
    <div><h2>Guardrail blocks</h2><strong>{count(data.blocks.abuse + data.blocks.redirects)}</strong></div>
    <div><span>Abuse closures</span><strong>{count(data.blocks.abuse)}</strong></div>
    <div><span>Topic redirects</span><strong>{count(data.blocks.redirects)}</strong></div>
    <div><span>LLM topic checks</span><strong>{count(guard?.calls ?? 0)}</strong></div>
    <div><span>Topic spend{guard?.unknown ? ' (partial)' : ''}</span><strong>{guard ? money(guard.estimated_cost_inr) : '₹0'}</strong></div>
    {conversation === null ? <RateEditor data={data} save={save}/> :
      <button onClick={() => select(null)}>← All conversations</button>}
  </section>
  return <div className="cost-page">
    {data && !data.calls && controls}
    {!data ? <p role="status">Loading usage…</p> : !data.calls ? <section className="cost-panel">
      <h2>No model calls recorded yet</h2><p>Run a sandbox scenario with a model enabled to see usage here.</p>
    </section> : <>
      <div className="cost-stats">
        <div><span>Estimated LLM spend</span><strong>{money(total)}</strong>
          <small>{data.unknown ? 'Partial · ' + count(data.unknown) + ' calls missing rates or usage' : 'All recorded calls priced'}</small></div>
        <div><span>Per verified case</span><strong>{money(data.estimated_per_resolved_inr)}</strong>
          <small>{count(data.resolved)} verified cases</small></div>
        <div><span>LLM per rescue</span><strong>{money(data.estimated_per_rescue_inr)}</strong><FinanceWarning usage={data}/>
          <small>{count(data.rescued_shipments)} confirmed deliveries</small></div>
        <div><span>Provider calls</span><strong>{count(data.calls)}</strong><small>{count(data.failed_calls)} failed · {money(total === null ? null : total / data.conversations)} per chat</small></div>
      </div>
      {controls}
      <nav className="usage-switch" aria-label="Usage sections">
        <button aria-pressed={section === 'calls'} onClick={() => setSection('calls')}>Recent calls</button>
        <button aria-pressed={section === 'tasks'} onClick={() => setSection('tasks')}>By task</button>
        <button aria-pressed={section === 'models'} onClick={() => setSection('models')}>By model</button>
      </nav>
      <div className="cost-split" data-section={section}>
        <Breakdown title="By task" rows={data.tasks.map(row => ({...row, label: taskName(row.task)}))} total={total}/>
        <Breakdown title="By model" rows={data.models.map(row => ({...row, label: row.model}))} total={total}/>
      </div>
      <section className="cost-panel recent-usage" data-section={section}>
        <header><h2>{conversation === null ? 'Recent calls' : 'Conversation #' + conversation}</h2>
          <button aria-haspopup="dialog" onClick={() => setLogs(true)}>View full logs ↗</button></header>
        <CallTable attempts={data.attempts.slice(0,4)} select={select} />
      </section>
      {logs && <History data={data} conversation={conversation} loadPage={loadPage} close={() => setLogs(false)}/>}
    </>}
  </div>
}
