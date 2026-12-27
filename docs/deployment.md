# Deployment Guide — Vercel Frontend + Railway Free Backend

Step-by-step runbook to deploy Dellivery NDR Rescue for **free (no credit card)**:
- **Backend only on Railway Free** (`$5/mo` usage credits, `0.5 GB` RAM, `0.5 GB` persistent volume for SQLite).
- **Frontend on Vercel Free (Hobby)** (CDN-hosted `frontend/dist` + external rewrites to your Railway backend, saving all Railway credits & RAM for FastAPI).

---

## 1. Architecture Overview

1. **Railway (1 service — Python FastAPI):** Runs `uvicorn app.main:app` with a `0.5 GB` persistent volume mounted at `/data` (`NDR_DB_PATH=/data/ndr.sqlite3`). Gets the full `0.5 GB` RAM budget for `presidio-analyzer` + `en_core_web_sm`.
2. **Vercel (1 project — Frontend + Proxy Rewrites):** Runs `npm run build` inside `frontend/`, serves `/`, `/chat`, `/ops`, `/assets/*` from Vercel CDN, and proxies `/api/*` + `/health` to your Railway backend via `frontend/vercel.json`.
   - Because `/api/ops/*` stays same-origin on `https://<your-app>.vercel.app` (and [app/api/ops.py](../app/api/ops.py) sets `path="/api/ops"`, `samesite="strict"` without a `Domain=` override), admin login cookies work seamlessly in the browser.

---

## 2. Step 1 — Deploy Backend Only on Railway

Create **one** Railway service from your GitHub repo root (`/`):

- **Builder:** [Dockerfile](../Dockerfile) as configured in [railway.toml](../railway.toml)
- **Volume:** Mount a persistent volume at `/data`
- **Public Networking:** Generate a Railway domain (`https://<your-backend>.up.railway.app`)
- **Healthcheck Path:** `/health`
- **Start Command:**
  ```bash
  python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --no-access-log
  ```

### Railway Backend Environment Variables

| Variable | Value / Notes | Required? |
| :--- | :--- | :--- |
| `ENABLE_EVAL_API` | `1` (must be enabled for automated grading hooks) | **Yes** |
| `ENABLE_OPS_API` | `1` | **Yes** |
| `ENABLE_CUSTOMER_DEMO` | `1` | **Yes** |
| `CUSTOMER_DEMO_AWB` | `auto` (picks a fresh open sandbox shipment) | **Yes** |
| `TMS_BASE_URL` | `https://d2fx6o52qv8n2b.cloudfront.net` | **Yes** |
| `TMS_API_KEY` | Your sandbox tenant API key (`POST /v1/sandbox/tenants`) | **Yes** |
| `OPS_ADMIN_USER` | `admin` (default) | Recommended |
| `OPS_ADMIN_PASSWORD` | Strong demo admin password | **Yes** |
| `NDR_DB_PATH` | `/data/ndr.sqlite3` (on the mounted Railway volume) | **Yes** |
| `LLM_PROVIDER` | `gemini`, `groq`, `openai`, or `auto` | Recommended |
| `GEMINI_API_KEY` / `GROQ_API_KEY` | Your provider key | Recommended |
| `GEMINI_MODEL` / `GROQ_MODEL` | e.g. `gemini-3.1-flash-lite` or `openai/gpt-oss-20b` | Optional |
| `USD_INR_RATE` / `LLM_PRICING_JSON` | Cost estimation rates for Ops dashboard | Optional |
| `OPS_REMINDER_SECONDS` | `900` (or `20` for quick live-demo reminders) | Optional |
| `OPS_HANDOFF_SECONDS` | `900` (or `20` for quick live-demo handoff) | Optional |
| `NDR_WEBHOOK_SECRET` | `>= 32` char random secret (enables `POST /api/webhooks/ndr`) | Optional |
| `BRAND_CONFIG_JSON` | Optional JSON seed overrides for G2 brand rules | Optional |

---

## 3. Step 2 — Deploy Frontend on Vercel Free

1. Add `frontend/vercel.json` (replace `YOUR-BACKEND.up.railway.app` with your Railway backend domain):

```json
{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "buildCommand": "npm run build",
  "outputDirectory": "dist",
  "rewrites": [
    { "source": "/", "destination": "/start.html" },
    { "source": "/chat", "destination": "/index.html" },
    { "source": "/ops", "destination": "/ops.html" },
    { "source": "/api/customer/:path*", "destination": "https://YOUR-BACKEND.up.railway.app/api/customer/:path*" },
    { "source": "/api/ops/:path*", "destination": "https://YOUR-BACKEND.up.railway.app/api/ops/:path*" },
    { "source": "/api/eval/:path*", "destination": "https://YOUR-BACKEND.up.railway.app/api/eval/:path*" },
    { "source": "/api/webhooks/:path*", "destination": "https://YOUR-BACKEND.up.railway.app/api/webhooks/:path*" },
    { "source": "/health", "destination": "https://YOUR-BACKEND.up.railway.app/health" }
  ]
}
```

*(Note: only keep `/api/eval/:path*` in `vercel.json` if you want one single Vercel URL for both the UI and automated tests; otherwise judges can call `/api/eval/*` directly on your Railway backend URL.)*

2. In **Vercel → Add New Project**, import your GitHub repo with:
   - **Framework Preset:** Other
   - **Root Directory:** `frontend`
   - **Build Command:** `npm run build`
   - **Output Directory:** `dist`

### Optional Vercel Environment Variables

| Variable | Value / Notes |
| :--- | :--- |
| `PUBLIC_DEMO_USERNAME` | *See security note below* |
| `PUBLIC_DEMO_PASSWORD` | *See security note below* |

> **Security note on demo credentials:** Only set `PUBLIC_DEMO_USERNAME` and `PUBLIC_DEMO_PASSWORD` for a dedicated judging sandbox. These values are embedded into the browser bundle at build time by [frontend/build.mjs](../frontend/build.mjs). Leave both unset for private sign-in, and never copy private admin or provider credentials into these variables.

---

## 4. Alternative: Local Mac + Cloudflare Tunnel (Live Demo Fallback)

If you ever need a zero-cloud live URL while your Mac stays awake:
1. Run backend (`8000`) and frontend (`5173`) locally.
2. Proxy `/api/eval`, `/api/webhooks`, `/health` → `8000` and `/` → `5173` on port `7860` (e.g. via local Caddy or Nginx).
3. Run:
   ```bash
   cloudflared tunnel --url http://127.0.0.1:7860
   ```
   *(Quick tunnel URLs change when restarted; keep your Mac awake until evaluation finishes.)*

---

## 5. Pre-Submit & Post-Deploy Verification

### Step A — Local checks before pushing to public GitHub
```bash
source .venv/bin/activate
python -m unittest discover -v
python -m scripts.eval_harness --failures
npm --prefix frontend run build
npm --prefix frontend test
git status   # verify no .env.local or temporary screenshots are tracked
```

### Step B — Smoke-test your live URLs + verify Railway `0.5 GB` Memory
```bash
export APP_URL="https://YOUR-APP.vercel.app"
export API_URL="https://YOUR-BACKEND.up.railway.app"   # or same as APP_URL if /api/eval is in vercel.json

# 1. Health & UI pages
curl -fsS "$API_URL/health"
curl -fsSI "$APP_URL/"
curl -fsSI "$APP_URL/chat"
curl -fsSI "$APP_URL/ops"

# 2. Evaluator hook check (with a fresh sandbox AWB + TMS key)
python3 -c 'import json, os; print(json.dumps({"awb": os.environ["AWB"], "tms_api_key": os.environ["TMS_API_KEY"]}))' |
  curl -fsS "$API_URL/api/eval/conversations" -H 'Content-Type: application/json' --data-binary @-
```
Then open `$APP_URL/ops` in an **incognito** window → test **Sign in** → **Scenarios** (run a full multi-turn chat so `presidio-analyzer` + `en_core_web_sm` load) → **Brand rules** → **Costs & usage** → **Case audit**, open `$APP_URL/chat`, and check **Railway → Backend → Metrics → Memory** to confirm usage stays safely below `512 MB`.
