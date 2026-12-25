# Deployment Guide — Free Public Hosting & Evaluator Verification

Step-by-step runbook to host the full Dellivery NDR Rescue app (Frontend UI + FastAPI Backend + `spacy`/`presidio` PII masking + `/api/eval/*` test hooks) on a **single free HTTPS URL**.

---

## 1. Why Hugging Face Docker Space is Recommended (Free, 16 GB RAM, No Card)

1. **`spacy` + `presidio-analyzer` RAM footprint:** [requirements.txt](../requirements.txt) loads `en_core_web_sm` + `presidio-analyzer` (~300–450 MB RAM at runtime), which can OOM on 512 MB free tiers (like Render Free). Hugging Face Spaces gives **16 GB RAM / 2 vCPU free**.
2. **Two processes + `/api/eval/*` routing:** [frontend/server.mjs](../frontend/server.mjs) serves `/`, `/chat`, `/ops` on port `5173` and intentionally blocks `/api/eval/*` (`404`). Put a tiny reverse proxy (`nginx`) in front on HF's required port `7860`:
   - `/api/eval`, `/api/webhooks`, `/health` → FastAPI (`127.0.0.1:8000`)
   - Everything else (`/`, `/chat`, `/ops`, `/assets/*`, `/api/ops/*`, `/api/customer/*`) → Node (`127.0.0.1:5173`)
3. **Sleep policy:** Free HF Spaces sleep only after **48 hours** of zero traffic (vs 15 minutes on Render).

---

## 2. Files Needed for Hugging Face Docker Space

Keep these ready to add when deploying:

### A. `deploy/nginx.conf`
```nginx
worker_processes 1;
events { worker_connections 1024; }

http {
  server {
    listen 7860;

    location /api/eval {
      proxy_pass http://127.0.0.1:8000;
      proxy_set_header Host $host;
      proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;
      proxy_read_timeout 60s;
    }

    location /api/webhooks {
      proxy_pass http://127.0.0.1:8000;
      proxy_set_header Host $host;
      proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;
    }

    location = /health {
      proxy_pass http://127.0.0.1:8000;
    }

    location / {
      proxy_pass http://127.0.0.1:5173;
      proxy_set_header Host $host;
      proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;
      proxy_read_timeout 60s;
    }
  }
}
```

### B. `deploy/start.sh`
Rebuilding `frontend` on boot takes ~200 ms and lets [frontend/build.mjs](../frontend/build.mjs) read `OPS_ADMIN_PASSWORD` / `PUBLIC_DEMO_*` from HF Space Secrets at runtime instead of baking secrets into the image:

```bash
#!/usr/bin/env sh
set -eu

export PUBLIC_DEMO_USERNAME="${PUBLIC_DEMO_USERNAME:-${OPS_ADMIN_USER:-admin}}"
export PUBLIC_DEMO_PASSWORD="${PUBLIC_DEMO_PASSWORD:-${OPS_ADMIN_PASSWORD:-}}"

npm --prefix frontend run build

python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips='127.0.0.1' --no-access-log &
HOST=127.0.0.1 PORT=5173 BACKEND_URL=http://127.0.0.1:8000 node frontend/server.mjs &
exec nginx -c /app/deploy/nginx.conf -g "daemon off;"
```

### C. `Dockerfile` (at repo root for HF Docker Space)
```dockerfile
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm nginx \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY frontend/package*.json ./frontend/
RUN npm --prefix frontend ci

COPY . .
RUN chmod +x deploy/start.sh

EXPOSE 7860
CMD ["./deploy/start.sh"]
```

*(In Hugging Face Space `README.md` YAML frontmatter, set `sdk: docker` and `app_port: 7860`.)*

---

## 3. Environment Variables & Secrets Checklist

Set these in **Hugging Face Space → Settings → Variables and secrets** (never commit `.env.local` to git):

| Variable | Value / Notes | Required? |
| :--- | :--- | :--- |
| `ENABLE_EVAL_API` | `1` (must be enabled for automated grading hooks) | **Yes** |
| `ENABLE_OPS_API` | `1` | **Yes** |
| `ENABLE_CUSTOMER_DEMO` | `1` | **Yes** |
| `CUSTOMER_DEMO_AWB` | `auto` (picks fresh open sandbox shipment) | **Yes** |
| `TMS_BASE_URL` | `https://d2fx6o52qv8n2b.cloudfront.net` | **Yes** |
| `TMS_API_KEY` | Your sandbox tenant API key (`POST /v1/sandbox/tenants`) | **Yes (Secret)** |
| `OPS_ADMIN_USER` | `admin` (default) | Recommended |
| `OPS_ADMIN_PASSWORD` | Strong demo admin password | **Yes (Secret)** |
| `NDR_DB_PATH` | `/tmp/ndr.sqlite3` (writable inside HF container) | Recommended |
| `LLM_PROVIDER` | `gemini`, `groq`, `openai`, or `auto` | Recommended |
| `GEMINI_API_KEY` / `GROQ_API_KEY` | Your provider key | Recommended **(Secret)** |
| `GEMINI_MODEL` / `GROQ_MODEL` | e.g. `gemini-3.1-flash-lite` or `openai/gpt-oss-20b` | Optional |
| `USD_INR_RATE` / `LLM_PRICING_JSON` | Cost estimation rates for Ops dashboard | Optional |
| `OPS_REMINDER_SECONDS` | `900` (or `20` if you want quick live-demo reminder triggers) | Optional |
| `OPS_HANDOFF_SECONDS` | `900` (or `20` for quick live-demo handoff) | Optional |
| `NDR_WEBHOOK_SECRET` | `>= 32` char random secret (enables `POST /api/webhooks/ndr`) | Optional **(Secret)** |
| `BRAND_CONFIG_JSON` | Optional JSON seed overrides for G2 brand rules | Optional |

> **Important check on cookies over HTTPS:** [app/api/ops.py](../app/api/ops.py) sets `secure=request.url.scheme == "https"`. Behind HF's TLS reverse proxy, FastAPI sees `http://127.0.0.1:8000` unless `--proxy-headers` is passed or `secure` stays compatible—keep an eye on `/ops` login cookies after deploying and pass `--proxy-headers --forwarded-allow-ips='*'` to `uvicorn` if needed so cookies behave consistently behind HTTPS!

---

## 4. Alternative: Local Mac + Cloudflare Tunnel (Live Demo Fallback)

If you ever need a zero-cloud live URL while your Mac stays awake:
1. Run backend (`8000`) and frontend (`5173`) locally.
2. Put a local `nginx` or Caddy proxy on port `7860` routing `/api/eval`, `/api/webhooks`, `/health` → `8000` and `/` → `5173`.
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

### Step B — Smoke-test your live deployed URL (`APP_URL`)
```bash
export APP_URL="https://YOUR-SPACE-URL.hf.space"

# 1. Health & Landing & Ops pages
curl -fsS "$APP_URL/health"
curl -fsSI "$APP_URL/"
curl -fsSI "$APP_URL/chat"
curl -fsSI "$APP_URL/ops"

# 2. Evaluator hook check (with a fresh sandbox AWB + TMS key)
python3 -c 'import json, os; print(json.dumps({"awb": os.environ["AWB"], "tms_api_key": os.environ["TMS_API_KEY"]}))' |
  curl -fsS "$APP_URL/api/eval/conversations" -H 'Content-Type: application/json' --data-binary @-
```
Then open `$APP_URL/ops` in an **incognito** window → test **Demo credentials popup** → **Sign in** → **Scenarios** → **Brand rules** → **Costs & usage** → **Case audit**, and open `$APP_URL/chat` to verify the customer flow end-to-end.
