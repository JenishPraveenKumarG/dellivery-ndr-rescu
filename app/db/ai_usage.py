"""Provider-neutral LLM usage and estimates for the ops dashboard."""

import json
import logging
import sqlite3
from decimal import Decimal, InvalidOperation
from math import isfinite

from app.agent.llm import DEFAULT_GEMINI_MODEL


def record_call(
    database, conversation, provider, model, input_tokens, output_tokens, reasoning_tokens, latency_ms, succeeded,
    *, cached_input_tokens=None, task=None, turn_id=None, pricing=None,
):
    try:
        if pricing:
            tenant = database.execute("SELECT tenant_hash FROM conversations WHERE id = ?", (conversation,)).fetchone()[0]
            pricing, _ = current_rates(database, tenant, pricing)
        rates = price_for(pricing, provider, model)
        snapshot = json.dumps([str(rate) for rate in rates]) if rates else "null"
        with database:
            database.execute(
                """INSERT INTO llm_calls
                   (conversation_id, provider, model, input_tokens, output_tokens, reasoning_tokens,
                    latency_ms, succeeded, cached_input_tokens, task, turn_id, price_snapshot)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (conversation, provider, model, input_tokens, output_tokens, reasoning_tokens,
                 latency_ms, succeeded, cached_input_tokens, task, turn_id, snapshot),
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


def current_rates(database, tenant, defaults):
    saved = database.execute(
        "SELECT exchange_rate, model_rates, updated_at FROM ops_rates WHERE tenant_hash = ?", (tenant,)
    ).fetchone()
    if not saved:
        return defaults, None
    rates = defaults[1].copy()
    for name, values in json.loads(saved[1]).items():
        rates[name] = tuple(Decimal(value) if value is not None else None for value in values)
    return (Decimal(saved[0]), rates), saved[2]


def guardrail_counts(database, tenant, conversation=None):
    counts = database.execute("""
        SELECT COUNT(DISTINCT CASE WHEN t.event = 'abuse_closed' THEN c.id END) AS abuse,
               COUNT(DISTINCT r.turn_id) AS redirects
        FROM conversations c
        LEFT JOIN demo_timeline t ON t.conversation_id = c.id AND t.event = 'abuse_closed'
        LEFT JOIN conversation_history h ON h.conversation_id = c.id AND h.actor = 'customer'
        LEFT JOIN topic_redirects r ON r.turn_id = h.id
        WHERE c.tenant_hash = ? AND (? IS NULL OR c.id = ?)
    """, (tenant, conversation, conversation)).fetchone()
    return {"abuse": counts[0], "redirects": counts[1]}


def price_for(pricing, provider, model):
    if pricing:
        exchange, rates = pricing
        pair = rates.get(f"{provider}:{model}")
        if exchange and pair:
            incoming, outgoing, cached = pair
            return exchange, incoming, outgoing, incoming if cached is None else cached
    return None


def register_estimator(database, pricing):
    """Use the same snapshot and cached-token calculation across Admin reports."""
    def estimate(provider, model, snapshot, incoming, outgoing, cached):
        if incoming is None or outgoing is None:
            return None
        if snapshot is None:
            rates = price_for(pricing, provider, model)
        else:
            rates = json.loads(snapshot)
        if not rates:
            return None
        exchange, input_rate, output_rate, cache_rate = map(Decimal, rates)
        cached = cached if cached and 0 <= cached <= incoming else 0
        cost = ((incoming - cached) * input_rate + cached * cache_rate + outgoing * output_rate) * exchange / 1_000_000
        return float(cost) if isfinite(cost) else None

    database.create_function("estimate_inr", 6, estimate, deterministic=True)


def summarize(database, tenant, pricing, *, details=False, conversation=None, page=1):
    pricing, updated = current_rates(database, tenant, pricing)

    register_estimator(database, pricing)
    query = """
        WITH events AS (
            SELECT g.*, c.ndr_id, job.state = 'verified' AS verified,
                   estimate_inr(g.provider, g.model, g.price_snapshot, g.input_tokens,
                                g.output_tokens, g.cached_input_tokens) AS cost
            FROM llm_usage_events g JOIN conversations c ON c.id = g.conversation_id
            LEFT JOIN booking_jobs job ON job.conversation_id = c.id
            WHERE c.tenant_hash = ?
        )
    """
    params = [tenant]
    if conversation is not None:
        query = query.replace("WHERE c.tenant_hash = ?", "WHERE c.tenant_hash = ? AND c.id = ?")
        params.append(conversation)

    def aggregate(group=""):
        grouping = f"GROUP BY {group} ORDER BY calls DESC, {group}" if group else ""
        return [dict(row) for row in database.execute(query + f"""
            SELECT {group + ',' if group else ''}
                COUNT(*) AS calls, COUNT(DISTINCT conversation_id) AS conversations,
                COUNT(DISTINCT CASE WHEN verified THEN ndr_id END) AS resolved,
                COUNT(*) - COUNT(cost) AS unknown, COUNT(*) - COUNT(price_snapshot) AS legacy,
                COUNT(CASE WHEN succeeded = 0 THEN 1 END) AS failed_calls,
                SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                SUM(reasoning_tokens) AS reasoning_tokens, SUM(cached_input_tokens) AS cached_input_tokens,
                ROUND(AVG(latency_ms)) AS latency_ms, SUM(cost) AS estimated_cost_inr,
                COUNT(COALESCE(input_tokens, output_tokens)) AS reported_calls,
                COUNT(*) - COUNT(input_tokens + output_tokens) AS incomplete_usage,
                COUNT(input_tokens + output_tokens) - COUNT(cost) AS unpriced_calls
            FROM events {grouping}""", params)]

    totals = aggregate()[0]
    for field in ("input_tokens", "output_tokens", "reasoning_tokens"):
        totals[field] = totals[field] or 0
    cost = totals["estimated_cost_inr"]
    totals.update(
        pricing_configured=bool(all(pricing)), models=aggregate("provider, model"),
        estimated_per_resolved_inr=cost / totals["resolved"] if cost is not None and totals["resolved"] else None,
    )
    totals["blocks"] = guardrail_counts(database, tenant, conversation)
    if details:
        exchange, rates = pricing
        totals["pricing"] = {
            "exchange": str(exchange) if exchange else "",
            "updated": updated,
            "rates": {name: [str(rate) if rate is not None else "" for rate in values]
                      for name, values in rates.items()},
        }
        totals["tasks"] = aggregate("task")
        totals["attempts"] = [dict(row) for row in database.execute(query + """
            SELECT conversation_id, turn_id, task, provider, model, created_at, latency_ms, succeeded,
                   input_tokens, output_tokens, cost AS estimated_cost_inr, price_snapshot IS NULL AS legacy
            FROM events ORDER BY created_at DESC, conversation_id DESC, turn_id DESC,
                CASE task WHEN 'guardrail' THEN 1 WHEN 'interpret' THEN 2 ELSE 3 END
            LIMIT 25 OFFSET ?""", [*params, (page - 1) * 25])]
    return totals
