# CloudGuard AI — integrated monitoring project

This package preserves the supplied CloudGuard HTML/CSS/vanilla-JS frontend and adds a FastAPI backend, PostgreSQL persistence, scheduled HTTP checks, authenticated telemetry agents, an on-demand per-application IsolationForest model, and a data-grounded diagnostic assistant.

## What is real, and what requires an agent

### URL-only monitoring
When a user registers an authorized public HTTP/HTTPS URL, the backend validates it, stores it, and runs an immediate check. A background scheduler repeats checks. It stores check timestamps, HTTP status, response duration, success/failure, and TLS certificate expiry information. Availability is calculated from persisted checks (rolling 30-day window).

### Infrastructure metrics
A URL does **not** reveal host CPU, RAM, disk, or network counters. For normal URL-monitored applications, CloudGuard never invents those values and displays `N/A` until the user installs an agent inside the monitored runtime. The Python agent collects CPU, memory, disk, and host network byte rates with `psutil`. CloudCart also measures its own process CPU/memory separately; an installed CloudGuard host agent adds distinct host CPU, memory, disk, and network readings rather than overwriting the process values. The Node.js agent collects CPU and memory; disk and network are currently unavailable in that implementation. Application request counts, application exceptions, and structured logs require application instrumentation and are not inferred from host counters.

### ML and AI
- The anomaly detector is an unsupervised `IsolationForest` model trained per application on actual stored HTTP check history (`response_ms`, success flag, HTTP status code, and (when an agent is installed) nearby CPU, memory, disk, and network metrics). It requires at least 40 checks, uses the earliest 70% for fitting and a later holdout for scoring, with median imputation and standardization for optional agent fields, and persists the model artifact locally.
- The model does not combine unrelated public datasets with incompatible schemas. The right training data for a given deployment is telemetry measured from that application's actual runtime. As history grows, retrain after deployments or major workload changes.
- CEP risk is an explainable evidence score over observed response-time/error trends and agent-reported resource values. It is not a calibrated probability of future failure.
- The chatbot is a grounded diagnostic assistant using persisted metrics and deterministic response templates. It is not an LLM and does not claim access to data that was not collected.

## Project structure

```text
CloudGuard AI/
├── frontend/                 # Original visual frontend, preserved
│   ├── index.html            # fixed landing-page filename
│   ├── idex.html             # original filename retained as alias
│   ├── dashboard.html
│   ├── dashboard.js
│   ├── dashboard.css
│   ├── cloudcart.js            # native CloudCart dashboard panels
│   ├── cloudcart.css
│   ├── login.html
│   ├── signup.html
│   ├── script.js
│   └── style.css
├── backend/
│   ├── cloudcart/app/         # mounted FastAPI storefront and static assets
│   ├── main.py               # API, database models, probes, scheduler, ML
│   ├── requirements.txt
│   ├── alembic.ini
│   ├── migrations/
│   └── model_artifacts/
├── agents/
│   ├── python/
│   └── node/
├── docker-compose.yml
└── README.md
```

## Run locally on Windows (PowerShell)

Install Python 3.11+ and Node.js 18+ (Node is only needed for the Node agent). From the project root, you can run the included helper:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\\run_local.ps1
```

It creates a virtual environment, installs dependencies, applies migrations, starts the monitoring worker and API with a local SQLite database, and stops the worker when the API exits. Alternatively, follow the manual setup below.

1. Open PowerShell in the project root.
2. Create and activate a virtual environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
```

3. Configure secrets and database. For a local SQLite development run:

```powershell
Copy-Item backend\.env.example backend\.env
```

Edit `backend\.env` and set `SECRET_KEY` and `AGENT_TOKEN_PEPPER` to long random values. Set `DATABASE_URL=sqlite:///./cloudguard.db` for local development. Keep `.env` private.

4. Apply database migrations, then start the worker and API in separate PowerShell windows:

```powershell
cd backend
python -m alembic -c alembic.ini upgrade head
# Terminal 1
python worker.py
# Terminal 2 (same backend folder)
python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

5. Open `http://127.0.0.1:8000`. The API documentation is at `http://127.0.0.1:8000/docs`.

Do not open the HTML files with `file://` or Live Server for integrated use. The FastAPI server serves the frontend and API from the same origin.

## Docker deployment

1. Copy `backend/.env.example` to `backend/.env`.
2. Set strong unique `SECRET_KEY`, `AGENT_TOKEN_PEPPER`, and `POSTGRES_PASSWORD` values. Never deploy with the example secrets.
3. From the project root:

```bash
docker compose build api worker
docker compose up -d db redis
docker compose run --rm api python -m alembic -c alembic.ini upgrade head
docker compose up -d api worker
```

4. Check `http://YOUR_HOST:8000/health`.

For production, put the service behind HTTPS using a reverse proxy/load balancer. Use a managed PostgreSQL service or persistent database volume, secure backups, secret management, and a firewall that blocks outbound access to private/link-local/metadata IP ranges. Do not expose the database port publicly.

## Agent installation

1. Sign up and log in.
2. Open **My Applications** and select **Install Agent** for the application.
3. The backend returns a one-time bearer token. Store it as an environment secret. Do not commit it or paste it into frontend source code.
4. Set `CLOUDGUARD_URL` to the CloudGuard base URL and `CLOUDGUARD_TOKEN` to the token.

Python runtime:

```bash
cd agents/python
pip install -r requirements.txt
python agent.py
```

Node.js runtime (Node 18+):

```bash
cd agents/node
npm start
```

The agent reports host-level values for the environment where it runs. If installed in a container, values describe that container's visible resource namespace, not necessarily the entire cloud VM. For serverless hosting platforms that do not allow persistent background processes, use their supported telemetry/export APIs or instrument the application; URL checks still work.

## Security notes

- Signup/login uses bcrypt password hashes and signed JWT access tokens.
- Application access is scoped to the authenticated owner.
- Agent credentials are random bearer tokens; only a peppered SHA-256 digest is stored.
- URL validation rejects localhost/private/reserved IP resolutions and revalidates redirect destinations.
- Redirects are not automatically followed by the HTTP client.
- Production deployments must additionally enforce outbound egress restrictions at the network layer to mitigate DNS rebinding and cloud metadata SSRF. App-level DNS checks alone are not a complete network security boundary.
- Configure CORS to the exact production origin(s), terminate TLS, use strong secrets, and add a distributed rate limiter/WAF before exposing the service publicly.
- Monitoring only targets applications the account owner is authorized to monitor.

## Current verification status and known limitations

The supplied CloudGuard project already included its API, URL-monitoring flow, agents, dashboard, migrations, and worker. This release adds CloudCart without replacing normal external-URL monitoring. It must not be described as “100% error-free” or “unlimited”: correctness depends on deployment configuration, DNS/network reachability, host permissions, provider restrictions, and the target app's behaviour.

Not yet implemented:
- Email delivery and external notification integrations.
- Provider-specific Vercel/Netlify/Render/Railway/AWS/Azure/Replit API integrations (not required for URL checks).
- Browser synthetic journeys, multi-region probes, distributed worker queue, and high availability.
- Generic application-level instrumentation for arbitrary external apps still requires an SDK/middleware; built-in CloudCart is instrumented directly.
- Node agent disk/network collection.
- Persistent cross-instance model registry, drift monitoring, and scheduled ML retraining.
- Calibrated supervised failure prediction; current IsolationForest is anomaly detection, not a failure-probability predictor.
- Distributed rate limiting and a formal security penetration test.
- Complete SSL chain/hostname diagnostics beyond certificate expiry inspection.
- CloudCart is an in-process ASGI subapplication: it shares CloudGuard startup, shutdown, worker deployment, and database; it is not an independently deployable service.

## Test plan

After starting the server, verify:
1. `GET /health` returns `status=ok`.
2. Signup and login return bearer tokens.
3. Authenticated `POST /applications` registers an authorized public URL and immediately records a check.
4. `GET /applications` and `GET /applications/{id}/telemetry` return persisted checks.
5. Wait for at least 40 checks (at 60-second default, about 40 minutes), then `POST /adaptive/train` and inspect per-app training reports.
6. Install an agent and confirm telemetry appears in `GET /applications/{id}/telemetry`.
7. Test with an endpoint you control that returns 500 and one that is unavailable; verify alert creation and recovery.
8. Verify private, loopback, link-local, and metadata URLs are rejected.

The project does not create fabricated telemetry. Each account receives one idempotently registered built-in CloudCart demo app; other accounts and external applications remain isolated. CloudCart telemetry appears only after actual storefront requests/events occur.


## Implementation notes for this release

This release preserves the supplied dashboard visual design while connecting it to backend-only data. Simulated applications, telemetry, anomaly fixtures, adaptive-rule fixtures, and the native `prompt()` installation flow have been removed. **Install Agent** now opens a design-matched wizard with Python, Node.js, and Docker instructions, one-time token display, copy support, token expiry, and heartbeat-backed status (`not_installed`, `pending`, `connected`, `disconnected`, or `authentication_failed`). Plaintext agent tokens are never persisted.

The API no longer runs a monitoring loop in every process. `backend/worker.py` owns scheduled probes, and Docker Compose includes PostgreSQL, Redis, the API, and the worker. Migration `0002_agent_and_telemetry_fields.py` adds safe agent lifecycle fields and extended telemetry fields for disk I/O, uptime, and host information. The Python and Node agents now collect real platform measurements, calculate counter deltas for throughput, handle unavailable metrics as `null`, retry on later intervals, and shut down gracefully.

### Verification performed

- Backend tests: **11 passed** with `python -m pytest -q` (one upstream Starlette/httpx deprecation warning only).
- Python compilation: all backend Python files and the Python agent compiled successfully.
- Node syntax checks: `agents/node/agent.js`, `frontend/dashboard.js`, `frontend/cloudcart.js`, and the CloudCart storefront script all passed.
- Clean SQLite migration through `0004`, upgrade from a simulated existing `0003` schema, and downgrade/re-upgrade all passed.
- Live API/browser smoke test: `/health`, the native dashboard route and its assets returned successfully. On a fresh test database the CloudCart row appeared in My Applications with **View Dashboard**, **View Website**, and **Install Agent**; its storefront catalog rendered in the embedded tab. A standard public URL was added through the real browser form. A test host heartbeat updated the built-in app from `pending` to `connected`, appeared as separate host-agent metrics in the telemetry and overview APIs, and was correctly reported by the assistant. The existing integration checkout API test also verifies a successful demo order.
- API process restart against the same SQLite database retained the same CloudCart application ID, a single registration, the user's login and previously persisted events.
- The standalone `/cloudcart/?application_id=…` route loaded all eight products and forwarded a new event to the same CloudGuard application.

Docker and Windows PowerShell were not installed in the execution environment, so Compose and `run_local.ps1` were configuration-reviewed but not executed here. Production still requires strong secrets, TLS, appropriate database backups/retention, egress controls, and a production Redis locking/queue policy for multiple worker replicas. The deterministic backend assistant remains the safe fallback and only reports persisted measurements.


## CloudCart built-in application integration

CloudGuard mounts the supplied CloudCart storefront as an ASGI subapplication at `/cloudcart` on the same origin. Every authenticated account receives exactly one built-in application record (`builtin_key=cloudcart`) on signup or its first applications-list request. Registration is owner-scoped and idempotent. Existing user applications, URL checks, agent flows, auth and navigation remain available. The native route `/applications/cloudcart` loads the existing dashboard and selects CloudCart; the CloudCart entry in the sidebar and application list opens its Overview. The My Applications row includes explicit **View Dashboard**, **View Website**, and **Install Agent** controls. CloudCart agent status is derived from the same token/heartbeat lifecycle as any other app.

The CloudCart dashboard has Overview, Shopping Website, Live Telemetry, Application Metrics, Events and Logs, and AI Insights panels. The working storefront is loaded into the CloudGuard page using a style-isolated Shadow DOM, not an iframe; `/cloudcart/` can also be opened in a new tab. The cart and simulated checkout remain functional, and the demo checkout does not charge a payment method.

### Data flow and persistence

- The storefront emits session, catalogue, search, product, cart and checkout events. Authenticated events are posted to `/applications/{app_id}/cloudcart/events`, verified against the owning user, deduplicated by `(app_id,event_id)`, and stored in the same SQLAlchemy database as CloudGuard (`cloudcart_events`). Session IDs are generated by the storefront and are not customer identities.
- Accepted business events also produce `application_telemetry` samples. CloudCart's middleware measures actual mounted-app HTTP requests, recent request rate, request durations, status-code counts, and process CPU/memory when `psutil` is available. The metrics UI labels `N/A` when the CloudCart process resource sample is unavailable; it does not claim these are whole-host metrics. Values are not random or fabricated. Authenticated event delivery uses a browser retry queue (maximum 500 events) and stable IDs; backend uniqueness makes retries idempotent.
- `/applications/{app_id}/cloudcart/overview`, `/applications/{app_id}/cloudcart/events` and the existing application telemetry/CEP/anomaly routes read persisted data with normal owner checks. CloudCart telemetry returns measured process samples and authenticated host-agent samples as distinct sources; CEP and the grounded assistant can use recent agent CPU/memory values. The existing per-application IsolationForest also trains and scores CloudCart process telemetry after at least 40 samples; no synthetic incidents are inserted.
- OTLP HTTP metrics, logs and traces (`/v1/metrics`, `/v1/logs`, `/v1/traces`) require an application's instrumentation token. Normalized metric samples are written to `application_telemetry`; each accepted raw OTLP payload is also stored in `otel_signal_payloads` (up to 1 MiB per request). Owner-authenticated `GET /applications/{app_id}/otel/{signal}` returns persisted-payload metadata. Raw operational logs/traces can contain sensitive data; production operators should restrict access, set retention/backups appropriately, and consider encryption at rest.
- Search text is not copied into the CloudGuard event detail; event attributes reject common sensitive customer fields. The demo checkout accepts contact fields for the original checkout interaction but does not persist them in CloudGuard or include them in the returned order record. Do not send real payment data to the demo checkout.

### Migration and tests

The migration `0004_cloudcart_builtin_telemetry.py` adds the built-in-app key, CloudCart events, CPU/memory/status-code metric columns and OTLP payload storage, while checking for existing columns/tables so it can follow the project's earlier migration history. Apply migrations with:

```bash
cd backend
python -m alembic -c alembic.ini upgrade head
```

Run backend tests with `python -m pytest -q` from the project root. Integration tests exercise idempotent registration, same-origin storefront and dashboard routes, product search and checkout APIs, event persistence and duplicate suppression, access-token/tenant isolation, existing external application registration, and persisted metrics/logs/traces. Frontend scripts can also be syntax-checked with `node --check frontend/dashboard.js`, `node --check frontend/cloudcart.js`, and `node --check backend/cloudcart/app/static/app.js`.

CloudCart shares the CloudGuard API process and database; stopping or restarting CloudGuard also stops/restarts the mounted storefront. Service reachability is the health of that shared process, while telemetry connection status separately reflects whether a real event/metric has been received recently. CloudCart is not independently stoppable in this deployment.


## CloudCart dashboard integration update

- The My Applications row and CloudCart panel expose **View Dashboard** and **View Website** actions; they also expose **Install Agent** for CloudCart.
- **View Dashboard** opens the existing CloudGuard AI dashboard with the CloudCart built-in application selected in Live Monitoring. The full CloudGuard navigation remains available (Overview, Live Monitoring, CEP, Adaptive AI, Alerts, and Settings).
- **View Website** opens the standalone CloudCart storefront with its `application_id` context. The storefront now reads that context from the URL and uses the existing signed-in CloudGuard token to persist shopping events to the CloudGuard API.
- CloudCart telemetry includes independently labeled measured process/request metrics and authenticated host-agent samples (`agent_cpu`, `agent_memory`, disk and network); the built-in app status reflects token lifecycle and heartbeat. The AI assistant can answer from those persisted host values. The integration does not add fabricated telemetry.

Validation performed in this environment: backend suite **11 passed**, Python compilation and JavaScript syntax checks passed, clean Alembic migration succeeded, and browser smoke testing confirmed the application row/actions, storefront catalog, a successful public-URL add, agent token dialog/heartbeat/connected status, and a working host-metrics assistant response. Private/local URLs remain blocked by SSRF safeguards, and validation errors are shown inline.
