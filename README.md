# Industrial, Energy & OT Apps Collection

> **Live Interactive Showcase:** [allen5288.github.io/Industrial-Energy-IOT-Apps-Collection](https://allen5288.github.io/Industrial-Energy-IOT-Apps-Collection/) · **Main Portfolio:** [allen5288.github.io](https://allen5288.github.io/)  
> **Master Blueprint:** [`PROJECT_BLUEPRINT.md`](./PROJECT_BLUEPRINT.md) · **Daily Progress Log:** [`PROGRESS.md`](./PROGRESS.md)

A production-structured portfolio of **10 modular Industrial Automation, NSW Energy Grid, Critical Infrastructure OT Security, Data Center EPMS, and Guarded AI Operations** applications — served through a single **scale-to-zero GCP Cloud Run FastAPI gateway** (`min-instances=0`, `max-instances=1`) paired with a **zero-build GitHub Pages showcase** (`docs/`) featuring automatic Browser Sandbox fallback.

---

## Architecture & Cost Guardrails (`$0/month` Target)

| Layer | Choice | Cost & Security Guardrail | Est. Spend |
| :--- | :--- | :--- | :--- |
| **Frontend Showcase** | Static HTML5 / CSS3 / Vanilla JS (`docs/`) | GitHub Pages CDN + automatic client-side Sandbox fallback when Cloud Run is cold or offline | **$0.00** |
| **Backend Gateway** | Unified Python 3.12 FastAPI (`gateway/`) | Single Cloud Run service (`industrial-energy-iot-gateway`, `min=0`, `max=1`, `1 vCPU`, `512Mi`, `15s` timeout) | **$0.00** |
| **State & Telemetry** | Bounded in-memory ring buffers + deterministic datasets | Zero 24/7 Cloud SQL, Redis, or GKE nodes | **$0.00** |
| **AI Ops Copilot** | Real provider adapters + `InternalSampleAIClient` default | `LLM_PROVIDER=sample`, `AI_ALLOW_LIVE_CALLS=false`, daily cap circuit breaker (`AI_DAILY_REQUEST_CAP=100`), OWASP Agentic read-only guardrails | **$0.00** |
| **Infrastructure** | Terraform (`infra/terraform/`) + `deploy.sh` | Artifact Registry retention policy (keeps 3 latest tags), dedicated least-privilege runtime SA | **$0.00** |
| **Gateway Middleware** | Pure ASGI (`gateway/middleware.py`) | Strict CORS (`https://allen5288.github.io`, `localhost`), `X-Frame-Options: DENY`, `nosniff`, CSP `frame-ancestors 'none'`, 64 KB cap (`413`), per-IP token/window limiter (`429`) | **$0.00** |

---

## 10-Project Matrix (`p01` – `p10`)

| # | Project | API Prefix | Standards / Tech | Target Sydney / AU Fit | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **01** | [CSIP-AUS DER Telemetry & DOE Enforcer](./projects/01-csip-aus-doe-enforcer/) | `/api/v1/p01` | CSIP-AUS v1.2, IEEE 2030.5, LFDI, Emergency Backstop | Ausgrid, Endeavour Energy, Evergen, Origin | **Live** |
| **02** | [AEMO NSW1 5-Min Battery Arbitrage Optimizer](./projects/02-aemo-nsw1-battery-optimizer/) | `/api/v1/p02` | AEMO 5MS, `NSW1` RRP, SciPy HiGHS LP | Amber Electric, Evergen, Fluence, Tesla AU | **Live** |
| **03** | [SunSpec Modbus TCP Inverter & Edge Gateway](./projects/03-sunspec-modbus-edge-gateway/) | `/api/v1/p03` | SunSpec Models 101/103/123/124, Safety Interlock | Utilities, Solar/BESS OEMs, Data Centers | **Live** |
| **04** | [IEC 62443 Purdue Model Zone & Conduit Lab](./projects/04-iec62443-purdue-firewall-lab/) | `/api/v1/p04` | ISA/IEC 62443-3-2, Levels 1–5, IDMZ | Transgrid, Ausgrid, Sydney Water, NEXTDC | **Live** |
| **05** | OT Physics-Based Telemetry Anomaly Detector | `/api/v1/p05` | Energy conservation residual, MITRE ATT&CK ICS | Utilities, VPP Operators, OT SOC | Planned |
| **06** | Data Center EPMS Power Chain & PUE Twin | `/api/v1/p06` | DCIM/EPMS, N+1 UPS failover, Sydney thermal derating | AirTrunk, NEXTDC, Equinix, Cloud DCs | Planned |
| **07** | VPP Fleet Aggregator & FCAS Responder | `/api/v1/p07` | AEMO FCAS Fast Raise/Lower, 50 Hz deadband | Origin, AGL, Evergen, Reposit, Transgrid | Planned |
| **08** | Zero-Trust OT Device Provisioning & mTLS PKI | `/api/v1/p08` | X.509v3 Mini-CA, LFDI, CRL revocation | Utilities, DER Vendors, OT Security | Planned |
| **09** | SOCI Act / CIRMP Incident Triage & Audit Ledger | `/api/v1/p09` | SOCI Act 2018 (12h/72h), SHA-256 hash chain | Critical Infrastructure Governance / InfoSec | Planned |
| **10** | Guarded AI OT Operations Copilot (Read-Only + Evals) | `/api/v1/p10` (`& /api/v1/ai`) | OWASP Top 10 Agentic (2026), TF-IDF RAG, Red-Team Evals | AI-enabled Energy & Data Center Platforms | **Live Baseline** |

---

## Cost-Controlled Real AI Architecture (`gateway/ai/`)

The AI Ops Copilot includes the complete production AI stack without requiring live external LLM spend:

1. **Real Multi-Provider REST Adapters (`gateway/ai/providers.py`)**: Includes stdlib HTTP adapters for **Google Gemini** (`GeminiClient`), **OpenAI** (`OpenAIClient`), and **Azure OpenAI** (`AzureOpenAIClient`) wrapped in a `RetryingClient` with exponential backoff and provider fallback — mirroring `Allen5288/AI-Apps-Collection`.
2. **Zero-Cost Internal Sample Engine (`InternalSampleAIClient`)**: Active by default (`LLM_PROVIDER=sample`, `AI_ALLOW_LIVE_CALLS=false`). Runs the exact same system prompt, TF-IDF grounded retrieval over NSW energy/OT operational telemetry (`gateway/ai/sample_corpus.py`), read-only tool call trace, token accounting, and guardrail pipeline, producing realistic grounded answers with **`$0.0000` actual API spend** plus live-model cost comparison.
3. **Hard Budget Circuit Breaker (`gateway/ai/budget.py`)**: Enforces `AI_DAILY_REQUEST_CAP` and `AI_MAX_OUTPUT_TOKENS` so even if a live provider is enabled later, spend remains strictly capped and automatically degrades back to `InternalSampleAIClient`.
4. **Deterministic Safety Separation & OWASP Guardrails (`gateway/ai/guardrails.py`)**: Probabilistic AI output never touches deterministic OT physics/clamping (`projects/01-csip-aus-doe-enforcer/engine.py`). Prompt injections and direct actuation requests (Modbus writes, breaker trips, DOE overrides) are blocked before inference and verified in CI by `gateway/ai/eval_suite.py`.

---

## Local Development & Verification

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Lint, unit/integration tests, and strict AI guardrail + citation eval
ruff check .
pytest -v
python -m gateway.ai.eval_suite --strict

# Run the unified gateway locally on http://localhost:8080
uvicorn gateway.main:app --reload --port 8080
```

Preview the frontend hub locally alongside the gateway:

```bash
python3 -m http.server 3000 --directory docs
# Open http://localhost:3000/?api=http://localhost:8080
```

---

## Day 0 GCP & GitHub Pages Handoff

Once PR #1 is merged to `main`:

1. Configure GitHub **Repository Variables** (matching sibling `Allen5288` repos):
   - `GCP_PROJECT_ID`
   - `GCP_WIF_PROVIDER`
   - `GCP_DEPLOY_SA`
   - `GCP_REGION` (optional; defaults to `us-central1`, or set `australia-southeast1`)
2. Enable **GitHub Pages** in repository settings (`Settings -> Pages -> Source: GitHub Actions`) and run `Deploy GitHub Pages Showcase` (or push to `docs/`).
3. Deploy the Cloud Run service via `Deploy Gateway to GCP Cloud Run` (or `infra/terraform/deploy.sh` / `terraform apply`), then update `GATEWAY_BASE_URL` in `docs/app.js` with the live `*.run.app` URL.
4. Begin the daily 1-PR-per-day build plan in [`PROGRESS.md`](./PROGRESS.md) following [`PROJECT_BLUEPRINT.md`](./PROJECT_BLUEPRINT.md).
