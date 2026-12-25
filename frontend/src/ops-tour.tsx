import React, { useLayoutEffect, useRef } from 'react'

export const tourSteps = [
  {
    view: 'overview', page: 'Overview', title: 'Start with failed deliveries',
    text: 'Each case starts with a failed delivery attempt. Check how many customers we contacted, how many updates the transport system verified, and how many parcels were delivered.',
    tip: 'Look for Needs staff to find cases waiting for a person.',
  },
  {
    view: 'queue', page: 'Case queue', title: 'Find the next case to handle',
    text: 'Search by shipment number or filter by failure reason. Open a case to see the order, the customer’s replies and the timeline.',
    tip: 'Call pending means the customer replied but the issue is still open. Choose Take over to pause the assistant and reply yourself.',
  },
  {
    view: 'scenarios', page: 'Scenarios', title: 'Try a customer conversation',
    text: 'Choose a scenario to open a fresh sandbox shipment. Try “Customer unreachable”, reply “Tomorrow evening”, then confirm the proposed slot. Confirmation updates the sandbox.',
    tip: 'To try voice, wait 15 seconds without replying, then click Call and Answer.',
  },
  {
    view: 'audit', page: 'Case audit', title: 'Check what actually happened',
    text: 'Open a closed case to compare the customer’s messages with the action recorded in the transport system.',
    tip: 'For a disputed booking, check the requested slot, the confirmation and the verified update in order.',
  },
  {
    view: 'costs', page: 'Costs & usage', title: 'See what each rescue costs',
    text: 'Review model calls, token usage and estimated spend. A rescue counts once delivery is confirmed. A booked slot alone doesn’t count.',
    tip: 'Open a conversation’s call log to see which model handled each task and where retries added cost.',
  },
  {
    view: 'brands', page: 'Brand rules', title: 'Check what each brand allows',
    text: 'Choose a brand to review its tone, languages and allowed actions. If a brand blocks an action, the assistant sends the case to staff.',
    tip: 'You can replay this tour from Overview whenever you need it.',
  },
] as const

export type OpsView = typeof tourSteps[number]['view']

export function OpsTour({ index, move, dismiss }: {
  index: number; move: (index: number) => void; dismiss: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const step = tourSteps[index]
  const next = tourSteps[index + 1]

  useLayoutEffect(() => {
    const card = dialog.current!
    const target = document.querySelector<HTMLElement>('.sidebar nav [aria-current="page"]')!
    function position() {
      const box = target.getBoundingClientRect()
      const center = box.top + box.height / 2
      const top = Math.max(12, Math.min(center - 40, window.innerHeight - card.offsetHeight - 12))
      card.style.setProperty('--tour-left', (box.right + 22) + 'px')
      card.style.setProperty('--tour-top', top + 'px')
    }
    card.showModal()
    card.querySelector<HTMLButtonElement>('footer button:last-child')?.focus()
    position()
    const observer = new ResizeObserver(position)
    observer.observe(card)
    observer.observe(target)
    window.addEventListener('resize', position)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', position)
      card.close()
    }
  }, [index])

  return <dialog ref={dialog} className="ops-tour" aria-labelledby="tour-heading" aria-describedby="tour-body"
    onCancel={event => { event.preventDefault(); dismiss() }}>
    <header><span>{step.page} · {index + 1} of {tourSteps.length}</span>
      <button className="quiet" onClick={dismiss}>Skip tour</button></header>
    <div className="tour-progress" aria-hidden="true">
      {tourSteps.map((item, i) => <i key={item.view} className={i <= index ? 'filled' : ''} />)}
    </div>
    <div aria-live="polite" aria-atomic="true">
      <h2 id="tour-heading">{step.title}</h2>
      <p id="tour-body">{step.text}</p>
      <p className="tour-tip">{step.tip}</p>
    </div>
    <footer>
      <button className="quiet" disabled={!index} onClick={() => move(index - 1)}>← Back</button>
      <button onClick={() => move(index + 1)}>{next ? 'Next · ' + next.page + ' →' : 'Finish tour'}</button>
    </footer>
  </dialog>
}
