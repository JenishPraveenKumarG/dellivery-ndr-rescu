"""Provider-neutral LLM usage and estimates for the ops dashboard."""

import json
import logging
import sqlite3
from decimal import Decimal, InvalidOperation
from math import isfinite

from app.agent.llm import DEFAULT_GEMINI_MODEL


def record_call(
    database, conversation, provider, model, input_tokens, output_tokens, reasoning_tokens, latency_ms, succeeded,
    *, cached_input_tokens=None,
):
    try:
        with database:
            database.execute(
                """INSERT INTO llm_calls
                   (conversation_id, provider, model, input_tokens, output_tokens, reasoning_tokens,
                    latency_ms, succeeded, cached_input_tokens)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (conversation, provider, model, input_tokens, output_tokens, reasoning_tokens,
                 latency_ms, succeeded, cached_input_tokens),
            )
    except sqlite3.Error:
        logging.getLogger("uvicorn.error").warning("Could not save LLM usage metadata.")


def nonnegative_rate(value):
    try:
        rate = Decimal(str(value))
        return rate if rate.is_finite() and isfinite(rate) and rate >= 0 else None
    except InvalidOperation:
        return None


def configured_pricing(settings):
    rates = {}
    exchange_rate = nonnegative_rate(settings.get("USD_INR_RATE"))
    gemini = (
        nonnegative_rate(settings.get("GEMINI_INPUT_USD_PER_MTOK")),
        nonnegative_rate(settings.get("GEMINI_OUTPUT_USD_PER_MTOK")),
        None,
    )
    if None not in gemini[:2]:
        model = settings.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        rates[f"gemini:{model}"] = gemini
    try:
        models = json.loads(settings.get("LLM_PRICING_JSON") or "{}")
    except (ValueError, TypeError):
        models = {}
    if isinstance(models, dict):
        for name, value in models.items():
            if ":" in name and isinstance(value, dict):
                rates_for_model = (
                    nonnegative_rate(value.get("input_usd_per_mtok")),
                    nonnegative_rate(value.get("output_usd_per_mtok")),
                    nonnegative_rate(value.get("cached_input_usd_per_mtok")),
                )
                if None not in rates_for_model[:2]:
                    rates[name] = rates_for_model
    return exchange_rate, rates


def summarize(database, tenant, pricing):
    by_model = database.execute(
        """SELECT g.provider, g.model, COUNT(*) AS calls, SUM(g.succeeded = 0) AS failed_calls,
                  SUM(g.input_tokens) AS input_tokens, SUM(g.output_tokens) AS output_tokens,
                  SUM(g.reasoning_tokens) AS reasoning_tokens,
                  SUM(CASE WHEN g.cached_input_tokens BETWEEN 0 AND g.input_tokens
                           THEN g.cached_input_tokens END) AS cached_input_tokens,
                  SUM(g.input_tokens IS NOT NULL OR g.output_tokens IS NOT NULL) AS reported_calls,
                  SUM(g.input_tokens IS NULL OR g.output_tokens IS NULL) AS incomplete_usage,
                  json_group_array(DISTINCT CASE
                      WHEN job.state = 'verified' AND (g.input_tokens IS NOT NULL OR g.output_tokens IS NOT NULL)
                      THEN c.ndr_id END) AS resolved_cases
           FROM llm_usage_events g JOIN conversations c ON c.id = g.conversation_id
           LEFT JOIN booking_jobs job ON job.conversation_id = c.id
           WHERE c.tenant_hash = ? GROUP BY g.provider, g.model
           ORDER BY calls DESC, g.provider, g.model""", (tenant,),
    ).fetchall()
    exchange_rate, rates = pricing
    counted = ("calls", "failed_calls", "input_tokens", "output_tokens", "reasoning_tokens", "reported_calls", "incomplete_usage")
    totals = {field: sum(row[field] or 0 for row in by_model) for field in counted}
    total_cost = None
    resolved_cases = set()
    unpriced_calls = 0
    models = []
    for row in by_model:
        key = f"{row['provider']}:{row['model']}"
        model_rates = rates.get(key)
        cost = None
        if exchange_rate and model_rates and row["reported_calls"]:
            input_rate, output_rate, cached_rate = model_rates
            cached = row["cached_input_tokens"] or 0
            input_cost = ((row["input_tokens"] or 0) - cached) * input_rate + cached * (
                input_rate if cached_rate is None else cached_rate
            )
            cost = (input_cost + (row["output_tokens"] or 0) * output_rate) * exchange_rate / 1_000_000
            if isfinite(cost):
                total_cost = (total_cost or Decimal(0)) + cost
                resolved_cases.update(case for case in json.loads(row["resolved_cases"]) if case is not None)
            else:
                cost = None
        if cost is None:
            unpriced_calls += row["reported_calls"]
        models.append({
            "provider": row["provider"], "model": row["model"],
            "calls": row["calls"], "failed_calls": row["failed_calls"],
            "input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"],
            "cached_input_tokens": row["cached_input_tokens"],
            "estimated_cost_inr": float(cost) if cost is not None else None,
        })
    totals.update(
        pricing_configured=bool(exchange_rate and rates), models=models, unpriced_calls=unpriced_calls,
        estimated_cost_inr=float(total_cost) if total_cost is not None else None,
        estimated_per_resolved_inr=float(total_cost / len(resolved_cases)) if total_cost is not None and resolved_cases else None,
    )
    return totals
