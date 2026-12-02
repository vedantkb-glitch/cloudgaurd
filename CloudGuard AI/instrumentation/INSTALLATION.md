# Application instrumentation installation

1. Create an application instrumentation credential with the authenticated CloudGuard user API:

   ```bash
   curl -X POST "$CLOUDGUARD_URL/applications/$APP_ID/instrumentation/token?runtime=python&framework=fastapi" \
     -H "Authorization: Bearer $CLOUDGUARD_USER_TOKEN"
   ```

2. Store the returned one-time `instrumentation_token` in the monitored application as `CLOUDGUARD_INSTRUMENTATION_TOKEN`.
3. Add the matching framework example or OpenTelemetry auto-instrumentation to the monitored application.
4. Send measured application metrics to `/application/telemetry` or authenticated OTLP metrics to `/v1/metrics`.
5. Check `/applications/{app_id}/instrumentation/status` for `configured`, `connected`, `revoked`, or `not_configured`.

The host agent token and application instrumentation token are separate credentials. Revoking one does not revoke the other. Each credential is hashed in the database and checked against its application, preventing cross-application telemetry.

## What remains N/A

CloudGuard deliberately shows `N/A` when the application has not sent a real value or when the latest value is older than three minutes. External probes cannot determine internal request counts or caught exceptions. The system never replaces missing values with zero.

OpenTelemetry automatic instrumentation depends on the target runtime and deployment access. CloudGuard cannot instrument an arbitrary public URL without access to that application's runtime or source/deployment environment.
