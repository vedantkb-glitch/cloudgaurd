# CloudGuard AI + CloudCart — Final Integration Report

## Delivery summary

CloudCart is integrated as a built-in, owner-scoped CloudGuard application. Authenticated accounts receive one stable CloudCart registration automatically. The native dashboard route is `/applications/cloudcart`; the real storefront is loaded into the existing dashboard through a style-isolated Shadow DOM, not an iframe. `/cloudcart/` remains available as a same-origin standalone/new-tab view.

The existing URL-monitoring flow, authentication, application dashboards, telemetry, alerts, CEP, anomaly detection, agent installation and worker architecture remain in place. CloudCart can use the same authenticated host-agent flow; its app summary now derives real agent status and its telemetry route preserves process metrics while also returning separately labeled host-agent readings. The deliverable makes no claim of universal 100% uptime or error-free operation; see the tested scope and limitations below.

## Architecture and data flow

```mermaid
flowchart LR
  U[Authenticated user] --> D[CloudGuard dashboard]
  D -->|native route / Shadow DOM| S[CloudCart storefront]
  S -->|same-origin shopping APIs| C[Mounted CloudCart FastAPI subapp]
  S -->|Bearer-authenticated event + stable IDs| A[CloudGuard FastAPI API]
  C -->|measured request/status/process resource snapshot| A
  G[CloudGuard host agent] -->|authenticated CPU/memory/disk/network| A
  A --> E[(cloudcart_events)]
  A --> T[(application_telemetry)]
  A --> O[(otel_signal_payloads)]
  D -->|5-second polling| A
  T --> CEP[Existing CEP]
  T --> ML[Existing per-application IsolationForest]
  T --> D
  A --> AL[Existing alerts]
  X[Existing external URL applications] -->|unchanged monitoring flow| A
```

Shopping actions emit business events. The browser sends them to the authenticated CloudGuard event endpoint, attaching an application ID, timestamped server receipt, session ID, request ID, trace ID and attributes. The browser keeps a bounded retry queue (up to 500 entries) and retries with the same event ID; a database uniqueness constraint makes delivery idempotent. CloudGuard persists events and measured metric snapshots in its existing database. The dashboard reads those persisted records with ordinary owner-scoped APIs and polls for updates.

## What changed

**Backend and persistence:** `backend/main.py` now registers CloudCart idempotently for each account, enforces owner scope, accepts and lists CloudCart events, stores metric snapshots, exposes the CloudCart overview, routes actual CloudCart samples into the existing CEP and IsolationForest paths, and raises/resolves alerts only from observed HTTP 5xx or process-resource thresholds. Existing OTLP HTTP metrics, logs and traces are persisted for their owning application; OTLP metric data also feeds the existing application telemetry model.

**Storefront:** `backend/cloudcart/app/` contains the mounted CloudCart FastAPI app and original shopping interface. Its product search, categories, details, cart, quantity changes, remove action, checkout and order confirmation are functional. The payment is explicitly simulated and does not charge a card. Checkout contact data is not copied into CloudGuard events.

**Dashboard:** `frontend/cloudcart.js` and `frontend/cloudcart.css` add Overview, Shopping Website, Live Telemetry, Application Metrics, Events and Logs, and AI Insights panels. The application row exposes View Dashboard, View Website, and Install Agent. CloudGuard’s main overview was made null-safe for CloudCart before any traffic exists; previously its attempt to call `toFixed()` on `availability: null` threw before rendering the application table. Application-add errors now display inline, and the async form no longer relies on native `method=dialog` submission behavior. The existing dashboard retains its navigation and application list, with CloudCart selectable there as well as in the sidebar.

**Other files:** the project `README.md`, `run_local.ps1`, `docker-compose.yml`/backend requirements as required by the integration, migration `backend/migrations/versions/0004_cloudcart_builtin_telemetry.py`, and `tests/test_backend.py` document and test the changes. No CloudGuard user-facing files were removed.

## Database changes

Migration `0004_cloudcart_builtin_telemetry` adds:

- `applications.builtin_key` and an owner-scoped uniqueness guard for the built-in application.
- `cloudcart_events` for deduplicated business events with session/request/trace IDs, details and attributes.
- CPU, memory and HTTP status-code distribution fields on `application_telemetry`.
- `otel_signal_payloads` for durable, application-scoped raw OTLP metrics/logs/traces, with a 1 MiB ingestion limit.

The migration checks existing schemas and is additive. It was tested on a clean SQLite database, on a simulated existing database stamped at `0003_application_instrumentation`, and through downgrade/re-upgrade. PostgreSQL Compose deployment was not executed in this environment.

## Endpoints

New CloudCart endpoints include:

- `GET /applications/{app_id}/cloudcart/overview`
- `POST /applications/{app_id}/cloudcart/events`
- `GET /applications/{app_id}/cloudcart/events`
- Same-origin storefront routes under `/cloudcart/`, including `/cloudcart/`, `/cloudcart/embed`, and its shopping API/static files.
- `GET /applications/cloudcart` for the native dashboard route.

Existing authenticated `/applications`, application telemetry, agent lifecycle, anomaly, CEP, alert, and adaptive-training APIs are reused. For CloudCart, `GET /applications/{app_id}/telemetry` includes separately labeled `source=cloudguard_agent` samples with CPU, memory, disk and network counters; `/applications` reports real agent lifecycle state, and CloudCart overview shows latest host metrics. OTLP HTTP ingestion remains at `/v1/metrics`, `/v1/logs` and `/v1/traces`; `GET /applications/{app_id}/otel/{signal}` reports persisted payload metadata.

## Intelligence and alerts

CloudCart process samples and recent host-agent samples are available separately in the normal application telemetry response; CEP uses measured resource values with an explicit host/process distinction. The grounded assistant reports recent persisted agent host readings when available, including before storefront events exist. The existing per-application IsolationForest uses persisted CloudCart telemetry and waits for at least 40 samples; its findings are explicitly presented as anomaly candidates, not proof of an incident or a calibrated failure probability. No synthetic telemetry or alerts are inserted. Actual measured HTTP 5xx and high process CPU/memory can create or resolve ordinary CloudGuard alerts.

Business events such as `product.search`, `cart.add`, `checkout.started`, `payment.attempted`, `checkout.completed` and `order.completed` are displayed as business events, not mislabeled as infrastructure anomalies. Search/payment free text is omitted from CloudGuard event details, common sensitive attribute keys are rejected, and the event interface shows correlation IDs without copying checkout contact fields.

## Verification performed

### Automated

- `python -m pytest -q`: **11 passed** (one upstream Starlette/httpx deprecation warning; no test failures).
- Python compilation: all backend Python files and the Python agent compiled successfully.
- `node --check`: the main dashboard, CloudCart dashboard module, CloudCart storefront script and Node agent all passed.
- Clean SQLite migration through revision 0004: passed.
- Upgrade from a simulated existing 0003 schema, including the status-code column: passed.
- Migration downgrade to 0003 and upgrade to head again: passed.
- Tests exercise application registration and external URL creation, native dashboard/storefront/assets, shopping APIs, event persistence and duplicate suppression, authentication/tenant isolation, telemetry agents, CloudCart agent states (not installed/pending/connected), distinct host/process readings, assistant responses, OTLP metrics/logs/traces persistence, CEP/IsolationForest reuse, and service-disconnect reporting.

### Live API and browser

- Live CloudGuard `GET /health` and CloudCart `/cloudcart/health`: `200`, status `ok`.
- `/applications/cloudcart`, dashboard assets and `/cloudcart/embed`: `200`.
- Authenticated browser loaded CloudCart, saw View Dashboard/View Website/Install Agent controls, opened the embedded storefront catalog in Shadow DOM, and confirmed no iframe is used. It also added a public HTTPS app through the actual Add Application dialog.
- Live user journey: search returned one matching product; product detail, add-to-cart, cart display, quantity change to 2 and simulated checkout were exercised. The final checkout showed an order-confirmation screen and persisted `checkout.completed` plus `order.completed`.
- CloudGuard API/database verification on the disposable test database: one CloudCart application (`id=1`), 47 correlated persisted events, 47 persisted metric samples, and one successful order. Direct SQLite inspection confirmed the event/sample rows and persisted status-code distribution. Earlier deliberately repeated diagnostic attempts recorded `checkout.failed` events; those were useful for discovering and fixing a checkout UI bug and are in the disposable test database only.
- The standalone `/cloudcart/?application_id=1` route rendered all eight products and forwarded a new correlated event to the same CloudGuard application.
- API process restart against that same test database: login succeeded, the CloudCart ID stayed `1`, exactly one CloudCart row remained, and previously persisted events were still readable.
- Agent setup was opened in the browser, an authenticated host heartbeat was accepted, the app summary changed to `connected`, the history/overview APIs returned host CPU/memory/disk/network distinctly from CloudCart process values, and the assistant answered a host CPU/memory question from that stored sample.
- A service-health failure was injected in an automated test and the API/dashboard reported the disconnected state.

## Run instructions

### Windows / VS Code PowerShell

From the extracted `CloudGuard AI` project directory:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\run_local.ps1
```

The helper creates `.venv`, installs `backend/requirements.txt`, applies database migrations, starts the worker and API using local SQLite, and stops its worker when the API exits. To start manually, apply `alembic upgrade head` from `backend/`, run `python worker.py` in one PowerShell window and `python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000` in another. Sign up/log in at `http://127.0.0.1:8000`, then open `http://127.0.0.1:8000/applications/cloudcart` or choose CloudCart in the dashboard.

### Docker Compose

After copying `backend/.env.example` to `backend/.env` and setting strong secrets:

```bash
docker compose build api worker
docker compose up -d db redis
docker compose run --rm api python -m alembic -c alembic.ini upgrade head
docker compose up -d api worker
```

Check `/health`, sign in, then open `/applications/cloudcart`. `docker compose down` stops the stack; retain the PostgreSQL volume if the database should persist.

## Known limitations and untested scope

- The checkout/payment is a demo only; it does not process payments.
- CloudCart is a same-process ASGI subapplication, not a separately stoppable service. Its health status reflects the shared CloudGuard process. The disconnect behavior was tested by injecting a failing health check, not by independently stopping a CloudCart process.
- CPU and memory percentages from CloudCart middleware describe its process when `psutil` is available. CloudGuard agent metrics describe the agent runtime/host, have their own fields and source label, and are not merged into the CloudCart process columns. Request/error rates are rolling-window observations. Persisted technical metric snapshots are created with actual shopping-event ingestion, not synthesized during idle periods. The dashboard refreshes by polling (no WebSocket).
- The Events and Logs view shows persisted shopping events, attributes and correlation identifiers plus measured request/metric summaries. It does not fabricate a CloudCart application log stream. OTLP log/trace ingestion is durable for instrumented applications and the API exposes receipt metadata, not raw payloads through that listing endpoint.
- Docker and Windows PowerShell were not installed here, so Compose and `run_local.ps1` were reviewed but not executed. SQLite migration, API and browser tests were executed.
- Production still needs strong deployment secrets, HTTPS, appropriate egress controls, database backup/retention policy and operational monitoring. The supplied tests cannot guarantee behavior on every hosting platform or target application.
