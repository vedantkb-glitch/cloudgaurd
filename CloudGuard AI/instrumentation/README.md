# CloudGuard application instrumentation

This directory adds application-level telemetry without changing the existing dashboard. Host-agent telemetry remains separate from application telemetry and the API merges the latest valid values.

## Credential setup

Create a credential from the authenticated API:

```http
POST /applications/{app_id}/instrumentation/token?runtime=python&framework=fastapi
Authorization: Bearer <CloudGuard user token>
```

The returned credential is displayed once. Store it as `CLOUDGUARD_INSTRUMENTATION_TOKEN`; it is not stored in plaintext by CloudGuard. Revoke it with:

```http
POST /applications/{app_id}/instrumentation/revoke
```

## Supported frameworks

The examples cover Python FastAPI, Flask, and Django plus Node.js Express and NestJS. They use OpenTelemetry-compatible concepts and send normalized application measurements to `/application/telemetry`. Existing OpenTelemetry SDKs can use the same per-application credential with the `/v1/metrics`, `/v1/logs`, and `/v1/traces` gateway paths.

Required application fields are measured, not invented:

- `requests_per_min`: requests observed during the last measurement interval, normalized to one minute
- `exceptions`: exceptions observed during that interval
- `request_duration_ms`: measured request duration
- `http_4xx` and `http_5xx`: response counts observed by the application

`N/A` remains correct until the application actually sends a field. Host metrics never overwrite application fields and application metrics never overwrite host fields.

## Run examples

```bash
pip install -r python/requirements.txt
# Configure CLOUDGUARD_URL and CLOUDGUARD_INSTRUMENTATION_TOKEN
python python/fastapi_example.py
node node/express_example.js
```

For automatic OpenTelemetry instrumentation in a real deployment, install the framework-specific instrumentor and configure its OTLP endpoint to the application-specific CloudGuard gateway. Do not use a single credential across applications.
