import React from 'react'

type Estimate = { estimated_per_resolved_inr: number | null; unknown: number }

export function FinanceWarning({ usage }: { usage: Estimate }) {
  const cost = usage.estimated_per_resolved_inr
  if (cost === null || cost <= 10) return null
  return <small role="status" className="finance-warning"
    title="Estimated model spend per verified case. Total operating cost per rescued delivery requires confirmed delivery data.">
    <span aria-hidden="true">!</span> {usage.unknown ? 'Partial LLM cost' : 'LLM cost'} above ₹10
  </small>
}
