import React, { useEffect, useState } from 'react'

const actions = { reattempt: 'Re-attempt', address_update: 'Address update', prepaid: 'Switch to prepaid', rto: 'Return to origin' }
const languages = { en: 'English', hinglish: 'Hinglish', hi: 'Hindi', ta: 'Tamil' }
const tones = { concise_professional: 'Concise & professional', warm_casual: 'Warm & casual', empathetic_formal: 'Empathetic & formal' }

const previews = {
  concise_professional: 'Which day and time work for delivery?',
  warm_casual: 'What day and time work best for you?',
  empathetic_formal: 'Sorry we missed you. When would another delivery be convenient?',
}
function mark(brand: string) {
  const initials = brand.split(/\s+/).slice(0, 2).map(word => word[0]).join('').toUpperCase()
  return <span className={'rule-mark hue-' + (brand.charCodeAt(0) % 5)} aria-hidden="true">{initials}</span>
}

type Rule = { brand: string; customized: boolean; tone: keyof typeof tones; allowed_actions: string[]; languages: string[] }
type Api = <T>(path: string, body?: object) => Promise<T>

export function OpsBrands({ api }: { api: Api }) {
  const [rules, setRules] = useState<Rule[]>([])
  const [selected, select] = useState(0)
  const [draft, setDraft] = useState<Rule>()
  const [query, search] = useState('')
  const [status, notify] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let active = true
    api<Rule[]>('/brands').then(data => {
      if (active) { setRules(data); setDraft(data[0]) }
    }).catch(() => { if (active) notify('Could not load brand rules. Check your admin session.') })
    return () => { active = false }
  }, [api])

  if (!draft) return <p role="status">{status || 'Loading brands…'}</p>
  const saved = rules[selected]
  const dirty = draft.tone !== saved.tone || draft.languages[0] !== saved.languages[0] ||
    [actions, languages].some((labels, index) => {
      const key = index ? 'languages' : 'allowed_actions'
      return Object.keys(labels).some(value => draft[key].includes(value) !== saved[key].includes(value))
    })
  const visible = rules.filter(rule => rule.brand.toLowerCase().includes(query.trim().toLowerCase()))
  function choices(rule: Rule, key: 'allowed_actions' | 'languages', labels: Record<string, string>) {
    const values = rule[key]
    return <div className="rule-options">{Object.entries(labels).map(([value, label]) => {
      const on = values.includes(value)
      const primary = key === 'languages' && values[0] === value
      return <button key={value} type="button" aria-pressed={on} disabled={saving}
        onClick={() => {
          if (on && values.length === 1) {
            notify(key === 'languages' ? 'Keep at least one language selected.' : 'Keep at least one action selected.')
            return
          }
          notify('')
          setDraft({ ...rule, [key]: on ? values.filter(item => item !== value) : [...values, value] })
        }}><span>{label}</span>
          {key === 'allowed_actions' ? <i className="rule-switch" aria-hidden="true"/> :
            <i className="rule-check" aria-hidden="true">{on ? '✓' : '+'}</i>}
          <small>{primary ? 'Fallback' : on ? 'Enabled' : key === 'languages' ? 'Disabled' : 'Needs staff'}</small>
        </button>
    })}</div>
  }
  async function save(rule: Rule) {
    setSaving(true)
    notify('')
    try {
      const { brand, tone, allowed_actions, languages } = rule
      const saved = await api<Rule>('/brands', { brand, tone, allowed_actions, languages })
      setRules(rules.map((item, i) => i === selected ? saved : item))
      setDraft(saved)
      notify('Saved policy for ' + brand)
    } catch { notify('Could not save. Check your session and try again.') }
    finally { setSaving(false) }
  }
  return <div className="brand-layout">
    <section className="brand-list">
      <header><b>Brands</b><span>{visible.length}</span></header>
      <label><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
        <input type="search" aria-label="Search brands" placeholder="Search brands" value={query} onChange={e => search(e.target.value)} /></label>
      <div>{visible.map(rule => <button key={rule.brand} disabled={saving} aria-pressed={rule === saved}
        onClick={() => {
          if (rule === saved || (dirty && !window.confirm('Discard unsaved edits for ' + draft.brand + '?'))) return
          select(rules.indexOf(rule)); setDraft(rule); notify('')
        }}>{mark(rule.brand)}<b>{rule.brand}</b><small>{rule === saved && dirty ? 'Edited' : rule.customized ? 'Custom' : 'Default'}</small></button>)}
        {!visible.length && <p>No matching brands</p>}</div>
    </section>
    <section className="brand-editor">
      <header>{mark(draft.brand)}<div><h2>{draft.brand}</h2>
        <span>{draft.allowed_actions.length} automated actions · {draft.languages.length} reply languages</span></div>
        <strong>{dirty ? 'Unsaved changes' : draft.customized ? 'Custom rules' : 'Default rules'}</strong></header>
      <div className="rule-body">
        <section><h3>Reply tone</h3>
          <div className="rule-tones">{(Object.keys(tones) as Rule['tone'][]).map(tone =>
            <button key={tone} disabled={saving} aria-pressed={draft.tone === tone}
              onClick={() => { setDraft({ ...draft, tone }); notify('') }}>{tones[tone]}</button>)}</div>
          <p className="rule-preview"><span aria-hidden="true">“</span>{previews[draft.tone]}</p>
        </section>
        <section><h3>Automated actions</h3>{choices(draft, 'allowed_actions', actions)}</section>
        <section><h3>Reply languages</h3>{choices(draft, 'languages', languages)}
          <p>Use <b>{languages[draft.languages[0] as keyof typeof languages]}</b> for unsupported languages.
            {draft.languages.length > 1 && <label>Fallback<select aria-label="Fallback language" disabled={saving} value={draft.languages[0]}
              onChange={e => {
                const first = e.target.value
                setDraft({ ...draft, languages: [first, ...draft.languages.filter(code => code !== first)] })
                notify('')
              }}>{draft.languages.map(code => <option key={code} value={code}>{languages[code as keyof typeof languages]}</option>)}</select></label>}</p>
        </section>
      </div>
      <footer><span role="status">{status}</span>
        {dirty && <button disabled={saving} onClick={() => { setDraft(saved); notify('') }}>Discard</button>}
        <button disabled={!dirty || saving} onClick={() => void save(draft)}>{saving ? 'Saving…' : 'Save rules'}</button>
      </footer>
    </section>
  </div>
}
