# G2 Spec — Per-Brand Configuration (`tone`, `allowed_actions`, `languages`)

Implementation blueprint for Codex to add **G2 (Config per brand)** cleanly on top of the existing architecture, without breaking `G1` or evaluator hooks.

---

## 1. Domain Context (Verified in `ndr_events.jsonl`)
- Every NDR event belongs to **one** `brand` string (`2,000` events, `2,000` unique AWBs/NDRs, `1` brand per AWB).
- Pilot dataset brands: `Bewakoof`, `Bombay Shaving Co`, `Lenskart Lite`, `Mamaearth`, `Plum`, `Snitch`, `Sugar Cosmetics`, `The Souled Store`, `Wakefit`, `boAt`.
- `sample_conversations.jsonl` uses: `Bewakoof`, `Mamaearth`, `Plum`, `Snitch`, `boAt`.

---

## 2. Data Model & Defaults (`app/agent/brand_config.py`)

Create `app/agent/brand_config.py`:

```python
ACTIONS = ("reattempt", "address_update", "prepaid", "rto")
LANGUAGES = ("en", "hinglish", "hi", "ta")
TONES = ("warm_casual", "concise_professional", "empathetic_formal")
```

- Mapping from NDR `reason_code` to action:
  - `FUTURE_DELIVERY_REQUESTED`, `CUSTOMER_NOT_REACHABLE` → `"reattempt"`
  - `ADDRESS_ISSUE` → `"address_update"`
  - `COD_NOT_READY` → `"prepaid"`
  - `CUSTOMER_REFUSED` → `"rto"`
- Default policy for any unconfigured / unknown brand (backward-compatible with all existing tests & `sample_conversations.jsonl`):
  - `tone`: `"concise_professional"`
  - `allowed_actions`: `("reattempt", "address_update", "prepaid", "rto")`
  - `languages`: `("en", "hinglish", "hi", "ta")`
- Optional seed override via env var `BRAND_CONFIG_JSON` in `app/config.py` (added to `read_settings()`), plus per-tenant persistence in SQLite (`brand_configs`).
- Keep lookup case-insensitive (`brand.strip().casefold()`), while preserving display names for the 10 known pilot brands.

---

## 3. SQLite Schema (`app/db/schema.py`)

Add to `API_SCHEMA` (same `tenant_hash` isolation pattern as `ops_rates`):

```sql
CREATE TABLE IF NOT EXISTS brand_configs (
    tenant_hash TEXT NOT NULL,
    brand_key TEXT NOT NULL,
    brand_name TEXT NOT NULL,
    tone TEXT NOT NULL,
    allowed_actions TEXT NOT NULL,
    languages TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_hash, brand_key)
);
```

---

## 4. Runtime Enforcement (`Orchestrator`, `dialogue.py`, `returns.py`)

In `app/agent/orchestrator.py`:
1. **Read brand policy** from `event.get("brand")` (using `ndrs.tms_payload` + `tenant_hash`):
   - **Action check (`allowed_actions`):**
     - On `open_ndr_conversation(...)` (or before executing an automated action in `automated_reply(...)`):
       - Check whether the action required by `reason_code` is in `policy.allowed_actions`.
       - If **disallowed** (for example, `boAt` disables automated `rto` or `prepaid`):
         - Do **not** offer or write that TMS update.
         - Send a polite message letting the customer know a delivery specialist will assist them shortly, save `ops_handoff` (`"brand_policy"`), and record a `demo_timeline` entry (e.g., `"Automated action '<action>' disabled for brand '<brand>'"`).
         - Case immediately surfaces in Ops Queue under **Needs staff**.
   - **Language constraint (`languages`):**
     - If customer replies in a language not in `policy.languages`:
       - Select the brand's primary fallback language (`policy.languages[0]`, usually `"en"`) when drafting replies or selecting localized `returns.PROMPTS`.
       - **Never** block `STOP` opt-outs (`customer_stop`) or abuse guardrails (`abuse_closed`) regardless of language settings.
   - **Tone (`tone`):**
     - Pass `tone=policy.tone` into `dialogue.draft_reply(...)` (in `context = {..., "tone": tone}` and instructions: *"Match the requested brand tone (`warm_casual`, `concise_professional`, or `empathetic_formal`) without adding promises or breaking rules."*).
     - Existing `protect=True` and `UNSAFE_DRAFT` guardrails remain strictly enforced so no refund/discount/guarantee claims can ever be drafted.

---

## 5. Ops API & Admin UI (`app/api/ops.py` + `frontend/src/`)

1. **Backend endpoints in `app/api/ops.py`** (guarded by `staff_database`):
   - `GET /api/ops/brands` — returns the tenant's known brands (union of configured brands, pilot brand list, and distinct `json_extract(tms_payload, '$.brand')` from `ndrs`) with effective `tone`, `allowed_actions`, `languages`, and whether customized vs default.
   - `POST /api/ops/brands` — validates `brand`, `tone in TONES`, non-empty subset of `ACTIONS` (`allowed_actions`), non-empty subset of `LANGUAGES` (`languages`), upserts into `brand_configs`, and returns updated policy.
2. **Proxy route in `frontend/server.mjs`**:
   - Allow `/api/ops/brands` in `opsRead` and `opsWrite` regexes (`server.mjs` + `frontend/server.test.mjs`).
3. **Admin UI (`frontend/src/ops.tsx` + `frontend/src/ops-brands.tsx` + `frontend/src/ops.css`)**:
   - Add a **Brand rules** (or **Brands**) navigation item in `Ops` sidebar.
   - Show each brand card/row with:
     - Tone selector (`warm_casual`, `concise_professional`, `empathetic_formal`)
     - Toggle chips for `allowed_actions` (`reattempt`, `address_update`, `prepaid`, `rto`)
     - Toggle chips for `languages` (`en`, `hinglish`, `hi`, `ta`)
     - Save button + clear status confirmation (`"Saved policy for boAt"`).

---

## 6. Verification Checklist

1. **Backend unit tests (`tests/test_brand_config.py`):**
   - Unknown brand uses permissive defaults (`4` actions, `4` languages, `concise_professional`).
   - Disallowed action (`rto` or `prepaid`) prevents TMS write and creates `ops_handoff` (`needs_staff`) + timeline record.
   - `STOP` still opts out cleanly even if the customer's language is disabled for that brand.
   - `tone` reaches `dialogue.draft_reply()` while `UNSAFE_DRAFT` still rejects discount/refund wording.
   - `/api/ops/brands` GET/POST auth, validation (`422`), and tenant isolation.
2. **Frontend tests & build:**
   - Update `frontend/server.test.mjs` to cover `/api/ops/brands` GET & POST proxying.
   - Run:
     ```bash
     source .venv/bin/activate
     python -m unittest discover -v
     npm --prefix frontend run build
     npm --prefix frontend test
     ```
