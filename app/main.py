import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager, suppress
from http.client import HTTPException
from threading import Lock
from urllib.error import URLError

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.agent.llm import configured_slot_model
from app.agent import brand_config
from app.agent.orchestrator import ConversationError, Orchestrator
from app.api.customer import router as customer_router
from app.api.webhooks import router as webhook_router
from app.worker.outreach import outreach_loop
from app.api.eval import router
from app.api.ops import router as ops_router
from app.config import read_settings
from app.db.ai_usage import configured_pricing
from app.db.repo import tenant_hash
from app.tms.client import TmsClient, TmsError
from app.worker.ndr_sync import process_sync_page
from app.worker.opt_out import process_opt_out
from app.worker.recovery import recover_due_booking
from app.worker.reminders import check_reminders


async def reminder_loop(db_path, tenant, reminder_seconds, handoff_seconds):
    while True:
        try:
            await asyncio.to_thread(check_reminders, db_path, tenant, reminder_seconds, handoff_seconds)
        except sqlite3.Error:
            logging.getLogger("uvicorn.error").warning("Could not check chat reminders. Will retry.")
        await asyncio.sleep(2)


async def ndr_sync_loop(client, refresh_seconds, outreach=False):
    while True:
        more = False
        try:
            more = await asyncio.to_thread(process_sync_page, client, refresh_seconds=refresh_seconds, outreach=outreach)
        except sqlite3.Error:
            logging.getLogger("uvicorn.error").warning("Could not sync sandbox cases. Will retry.")
        # Pace bulk reads so the shared request budget also serves live chats.
        await asyncio.sleep(3 if more else 2)


async def opt_out_loop(agent, configured_key):
    while True:
        keys = agent.keys.copy()
        if configured_key:
            keys[tenant_hash(configured_key)] = configured_key
        for key in keys.values():
            try:
                await asyncio.to_thread(process_opt_out, TmsClient(agent.base_url, key, agent.db_path))
            except sqlite3.Error:
                logging.getLogger("uvicorn.error").warning("Could not check pending opt-outs. Will retry.")
        await asyncio.sleep(2)


async def verification_loop(client):
    while True:
        try:
            await asyncio.to_thread(recover_due_booking, client)
        except (sqlite3.Error, ValueError):
            logging.getLogger("uvicorn.error").warning("Could not verify pending update. Will retry.")
        await asyncio.sleep(2)


def create_app(settings=None, *, db_path=None, wait_seconds=20):
    config = settings if settings is not None else read_settings()
    customer_enabled = config.get("ENABLE_CUSTOMER_DEMO", "").lower() in {"1", "true", "yes"}
    ops_enabled = config.get("ENABLE_OPS_API", "").lower() in {"1", "true", "yes"}
    ops_key = config.get("TMS_API_KEY")
    ops_password = config.get("OPS_ADMIN_PASSWORD")
    if ops_enabled and (not ops_key or not ops_password):
        raise ValueError("Set TMS_API_KEY and OPS_ADMIN_PASSWORD when ENABLE_OPS_API is enabled.")

    secret = config.get("NDR_WEBHOOK_SECRET", "").strip()
    if secret and (not ops_enabled or not config.get("TMS_BASE_URL") or len(secret) < 32):
        raise ValueError("NDR webhook requires ops, TMS_BASE_URL and a secret of at least 32 characters.")

    @asynccontextmanager
    async def lifespan(app):
        tasks = []
        if app.state.agent.base_url:
            tasks.append(asyncio.create_task(opt_out_loop(app.state.agent, ops_key)))
            if ops_key and (ops_enabled or customer_enabled):
                client = TmsClient(app.state.agent.base_url, ops_key, db_path)
                tasks.append(asyncio.create_task(verification_loop(client)))
        if ops_enabled:
            tasks.append(asyncio.create_task(reminder_loop(
                db_path, app.state.ops_tenant,
                max(1, int(config.get("OPS_REMINDER_SECONDS") or "900")),
                max(1, int(config.get("OPS_HANDOFF_SECONDS") or "900")),
            )))
            if config.get("TMS_BASE_URL"):
                client = TmsClient(config["TMS_BASE_URL"], ops_key, db_path)
                refresh_seconds = max(1, int(config.get("OPS_SYNC_INTERVAL_SECONDS") or "300"))
                tasks.append(asyncio.create_task(ndr_sync_loop(client, refresh_seconds, bool(secret))))
                if secret:
                    tasks.append(asyncio.create_task(outreach_loop(app.state.agent, client)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
    app.state.llm_pricing = configured_pricing(config)
    app.state.agent = Orchestrator(
        config.get("TMS_BASE_URL", ""), db_path, wait_seconds, configured_slot_model(config),
        pricing=app.state.llm_pricing, llm_dialogue=config.get("ENABLE_LLM_DIALOGUE", "").lower() not in {"0", "false", "no"},
    )

    app.state.agent.brand_defaults = brand_config.seeds(config.get("BRAND_CONFIG_JSON"))

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error):
        return JSONResponse(status_code=422, content={"detail": "Invalid request."})

    @app.exception_handler(ConversationError)
    async def conversation_error(request: Request, error):
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        return JSONResponse(status_code=error.status, content={"detail": str(error)}, headers=headers)

    @app.exception_handler(TmsError)
    async def tms_error(request: Request, error):
        status = 503 if error.status in (408, 429) or error.status >= 500 else 502
        return JSONResponse(status_code=status, content={"detail": "Delivery system request failed."})

    @app.exception_handler(URLError)
    @app.exception_handler(TimeoutError)
    @app.exception_handler(HTTPException)
    async def connection_error(request: Request, error):
        return JSONResponse(status_code=503, content={"detail": "Delivery system unavailable."})

    if config.get("ENABLE_EVAL_API", "").lower() in {"1", "true", "yes"}:
        app.include_router(router)
    if ops_enabled:
        app.state.ops_tenant = tenant_hash(ops_key)
        app.state.ops_tms_key = ops_key
        app.state.ops_admin_user = config.get("OPS_ADMIN_USER") or "admin"
        app.state.ops_admin_password = ops_password
        app.include_router(ops_router)
        if secret:
            app.state.ndr_secret = secret
            app.include_router(webhook_router)
    if customer_enabled:
        app.state.customer_shipment = (
            config.get("TMS_API_KEY", ""), config.get("CUSTOMER_DEMO_AWB", ""),
        )
        app.state.customer_reason = config.get("CUSTOMER_DEMO_REASON") or None
        app.state.customer_selection_lock = Lock()
        app.include_router(customer_router)
    return app


app = create_app()
