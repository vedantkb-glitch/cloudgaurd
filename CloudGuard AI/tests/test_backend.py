import os, sys, asyncio, tempfile
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
db_path = Path(tempfile.gettempdir()) / "cloudguard_pytest.db"
if db_path.exists(): db_path.unlink()
os.environ["DATABASE_URL"] = "sqlite:///" + db_path.as_posix()
os.environ["SECRET_KEY"] = "pytest-secret-key-not-for-production"
os.environ["AGENT_TOKEN_PEPPER"] = "pytest-agent-pepper-not-for-production"
import main

@pytest.fixture()
def client(monkeypatch):
    main.Base.metadata.drop_all(main.engine)
    main.Base.metadata.create_all(main.engine)
    async def fake_probe(app, session):
        row = main.Check(app_id=app.id, checked_at=main.datetime.now(main.timezone.utc),
                         status_code=200, response_ms=35.0, success=True, error=None)
        session.add(row); session.commit()
        return row
    monkeypatch.setattr(main, "probe", fake_probe)
    with TestClient(main.app) as c:
        yield c

def signup(c, email="owner@example.com"):
    r=c.post("/auth/signup",json={"name":"Test Owner","email":email,"password":"LongTestPassword123"})
    assert r.status_code==201
    return {"Authorization":"Bearer "+r.json()["access_token"]}

def test_health_and_static_frontend(client):
    assert client.get("/health").json()["status"]=="ok"
    assert client.get("/").status_code==200

def test_signup_login_and_application_monitoring(client):
    headers=signup(client)
    r=client.post("/applications",headers=headers,json={"name":"My App","url":"http://8.8.8.8"})
    assert r.status_code==201
    app_id=r.json()["id"]
    assert next(a for a in client.get("/applications",headers=headers).json() if a["id"] == str(app_id))["availability"]==100
    points=client.get(f"/applications/{app_id}/telemetry?minutes=5",headers=headers)
    assert points.status_code==200 and points.json()[0]["resp"]==35
    login=client.post("/auth/token",data={"username":"owner@example.com","password":"LongTestPassword123"})
    assert login.status_code==200

def test_agent_token_and_real_metric_persistence(client):
    headers=signup(client)
    app=client.post("/applications",headers=headers,json={"name":"Agent App","url":"http://8.8.8.8"}).json()
    token=client.post(f"/applications/{app['id']}/agent/token",headers=headers).json()["agent_token"]
    r=client.post("/agent/telemetry",headers={"Authorization":"Bearer "+token},
                  json={"cpu":31.5,"memory":52.0,"disk":44.0,"network_in":100,"network_out":90})
    assert r.status_code==202
    rows=client.get(f"/applications/{app['id']}/telemetry?minutes=5",headers=headers).json()
    assert rows[0]["cpu"]==31.5 and rows[0]["mem"]==52.0

def test_ssrf_and_tenant_isolation(client):
    owner=signup(client,"first@example.com")
    app=client.post("/applications",headers=owner,json={"name":"Owned","url":"http://8.8.8.8"}).json()
    other=signup(client,"second@example.com")
    assert client.get(f"/applications/{app['id']}/telemetry",headers=other).status_code==404
    bad=client.post("/applications",headers=owner,json={"name":"Loopback","url":"http://127.0.0.1"})
    assert bad.status_code==422


def test_ml_training_on_persisted_application_checks(client):
    import numpy as np
    headers=signup(client,"ml-owner@example.com")
    app=client.post("/applications",headers=headers,json={"name":"ML Site","url":"http://8.8.8.8"}).json()
    app_id=int(app["id"])
    rng=np.random.default_rng(4)
    now=main.datetime.now(main.timezone.utc)
    with main.SessionLocal() as session:
        for i in range(70):
            normal=i<60
            response=float(rng.normal(180,20)) if normal else float(rng.normal(1100,50))
            session.add(main.Check(app_id=app_id,checked_at=now-main.timedelta(minutes=70-i),
                status_code=200 if normal else 503,response_ms=response,success=normal))
        session.commit()
    report=client.post("/adaptive/train",headers=headers)
    assert report.status_code==200
    trained=next(x for x in report.json()["reports"] if x["app_id"]==app_id)
    assert trained["status"]=="trained" and trained["artifact_persisted"] is True
    anomalies=client.get(f"/applications/{app_id}/anomalies",headers=headers)
    assert anomalies.status_code==200
    # Outliers are candidates, not asserted as confirmed incidents.
    assert len(anomalies.json())>=1
    artifact=main.Path(__file__).resolve().parents[1]/"backend"/"model_artifacts"/f"user_1_app_{app_id}.joblib"
    if artifact.exists(): artifact.unlink()


def test_application_instrumentation_and_telemetry_merge(client):
    headers=signup(client,"instrumented@example.com")
    app=client.post("/applications",headers=headers,json={"name":"Instrumented","url":"http://8.8.8.8"}).json()
    app_id=app["id"]
    issued=client.post(f"/applications/{app_id}/instrumentation/token?runtime=python&framework=fastapi",headers=headers)
    assert issued.status_code==200
    token=issued.json()["instrumentation_token"]
    assert client.get(f"/applications/{app_id}/instrumentation/status",headers=headers).json()["status"]=="configured"
    payload={"requests_per_min":120.0,"exceptions":3,"request_duration_ms":85.0,"http_4xx":2,"http_5xx":1,"runtime":"python","framework":"fastapi"}
    assert client.post("/application/telemetry",headers={"Authorization":"Bearer "+token},json=payload).status_code==202
    rows=client.get(f"/applications/{app_id}/telemetry?minutes=5",headers=headers).json()
    assert rows[-1]["req"]==120.0 and rows[-1]["exc"]==3
    assert client.post("/application/telemetry",headers={"Authorization":"Bearer invalid"},json=payload).status_code==401
    assert client.post(f"/applications/{app_id}/instrumentation/revoke",headers=headers).json()["revoked"] is True
    assert client.post("/application/telemetry",headers={"Authorization":"Bearer "+token},json=payload).status_code==401


def test_cloudcart_native_app_registration_routes_and_shop_api(client):
    headers = signup(client, "cloudcart-owner@example.com")
    first = client.get("/applications", headers=headers)
    second = client.get("/applications", headers=headers)
    builtins = [row for row in second.json() if row.get("builtin_key") == "cloudcart"]
    assert first.status_code == second.status_code == 200
    assert len(builtins) == 1
    app_id = int(builtins[0]["id"])
    assert builtins[0]["type"] == "Built-in Demo Application"
    assert builtins[0]["category"] == "E-commerce"

    dashboard = client.get("/applications/cloudcart")
    storefront = client.get("/cloudcart/")
    storefront_script = client.get("/cloudcart/static/app.js")
    assets = [client.get(path).status_code for path in ("/dashboard.css", "/dashboard.js", "/cloudcart.css", "/cloudcart.js")]
    embed = client.get("/cloudcart/embed")
    products = client.get("/cloudcart/api/products?q=headphones")
    assert dashboard.status_code == 200 and b'id="view-cloudcart"' in dashboard.content
    assert assets == [200, 200, 200, 200] and embed.status_code == 200
    assert storefront.status_code == 200 and b"CloudCart" in storefront.content
    assert storefront_script.status_code == 200 and b"sendCloudGuardEvent" in storefront_script.content
    assert b"application_id" in storefront_script.content and b"tokenKey" in storefront_script.content
    assert products.status_code == 200 and products.json()["count"] == 1

    order = client.post("/cloudcart/api/checkout", json={
        "session_id": "session_checkout_1",
        "items": [{"id": "p101", "qty": 2}],
        "name": "Demo Buyer", "email": "buyer@example.test", "city": "Example City"
    })
    assert order.status_code == 200 and order.json()["success"] is True
    assert order.json()["order"]["total"] == 179.98
    assert "email" not in order.json()["order"]

    event_names = ["session.started", "catalog.loaded", "product.search", "product.viewed", "cart.add",
                   "cart.viewed", "cart.quantity_changed", "cart.item_removed", "checkout.started",
                   "payment.attempted", "checkout.completed", "order.completed"]
    for index, event_name in enumerate(event_names):
        payload = {"event_id": f"cloudcart-event-{index:03d}", "event": event_name,
                   "session_id": "session_checkout_1", "detail": "p101", "value": 1,
                   "attributes": {"source": "test"}}
        saved = client.post(f"/applications/{app_id}/cloudcart/events", headers=headers, json=payload)
        assert saved.status_code == 202 and saved.json()["accepted"] is True
    duplicate = client.post(f"/applications/{app_id}/cloudcart/events", headers=headers, json={
        "event_id": "cloudcart-event-000", "event": "session.started", "session_id": "session_checkout_1"
    })
    assert duplicate.status_code == 202 and duplicate.json()["duplicate"] is True

    events = client.get(f"/applications/{app_id}/cloudcart/events", headers=headers)
    overview = client.get(f"/applications/{app_id}/cloudcart/overview", headers=headers)
    history = client.get(f"/applications/{app_id}/telemetry?minutes=60", headers=headers)
    assert events.status_code == overview.status_code == history.status_code == 200
    assert len(events.json()) == len(event_names)
    assert overview.json()["total_events"] == len(event_names)
    assert overview.json()["successful_orders"] == 1
    assert len(history.json()) == len(event_names)
    assert client.get(f"/applications/{app_id}/cloudcart/events").status_code == 401

    other = signup(client, "cloudcart-other@example.com")
    assert client.get(f"/applications/{app_id}/cloudcart/events", headers=other).status_code == 404
    assert len([a for a in client.get("/applications", headers=other).json() if a.get("builtin_key") == "cloudcart"]) == 1


def test_cloudcart_preserves_external_monitoring_and_otlp_signals_persist(client):
    headers = signup(client, "cloudcart-otel@example.com")
    external = client.post("/applications", headers=headers, json={
        "name": "Existing External", "url": "http://8.8.8.8"
    })
    assert external.status_code == 201
    ext_id = external.json()["id"]
    assert any(a["id"] == str(ext_id) and a["url"] == "http://8.8.8.8/"
               for a in client.get("/applications", headers=headers).json())

    token = client.post(f"/applications/{ext_id}/instrumentation/token?runtime=python&framework=fastapi",
                        headers=headers).json()["instrumentation_token"]
    otel_headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    signals = [
        ("metrics", "/v1/metrics", {"requests_per_min": 4, "request_duration_ms": 12.5, "http_5xx": 0}),
        ("logs", "/v1/logs", {"resourceLogs": [{"scopeLogs": []}]}),
        ("traces", "/v1/traces", {"resourceSpans": [{"scopeSpans": []}]})
    ]
    for signal, path, body in signals:
        response = client.post(path, headers=otel_headers, json=body)
        assert response.status_code == 202 and response.json()["persisted"] is True
        stored = client.get(f"/applications/{ext_id}/otel/{signal}", headers=headers)
        assert stored.status_code == 200 and stored.json()[0]["persisted"] is True
        assert stored.json()[0]["payload_bytes"] > 0


def test_cloudcart_reuses_isolation_forest_cep_and_connection_status(client, monkeypatch):
    from cloudcart.app import main as cloudcart_service
    headers = signup(client, "cloudcart-ml@example.com")
    app = next(a for a in client.get("/applications", headers=headers).json() if a.get("builtin_key") == "cloudcart")
    app_id = int(app["id"])
    now = main.datetime.now(main.timezone.utc)
    with main.SessionLocal() as session:
        for i in range(60):
            slow = i >= 48
            session.add(main.ApplicationTelemetry(
                app_id=app_id, recorded_at=now - main.timedelta(minutes=60-i),
                requests_per_min=20.0 if not slow else 90.0,
                exceptions=0 if not slow else 2,
                request_duration_ms=30.0 + i if not slow else 900.0 + i * 8,
                http_4xx=0, http_5xx=0 if not slow else 2,
                endpoint="cloudcart.shopping", runtime="python", framework="fastapi",
                source="cloudcart", cpu_percent=22.0 if not slow else 92.0,
                memory_percent=12.0 if not slow else 80.0
            ))
        session.commit()
    training = client.post("/adaptive/train", headers=headers)
    assert training.status_code == 200
    report = next(row for row in training.json()["reports"] if row["app_id"] == app_id)
    assert report["status"] == "trained"
    assert report["training_method"].startswith("existing per-application IsolationForest")
    assert client.get(f"/applications/{app_id}/anomalies", headers=headers).status_code == 200
    cep = client.get(f"/applications/{app_id}/cep?minutes=120", headers=headers)
    assert cep.status_code == 200
    assert any("measured CloudCart process" in f["detail"] for f in cep.json()["factors"] if f["name"] in {"CPU usage", "Memory usage"})

    monkeypatch.setattr(cloudcart_service, "service_health", lambda: {"status": "unavailable"})
    overview = client.get(f"/applications/{app_id}/cloudcart/overview", headers=headers)
    summary = next(a for a in client.get("/applications", headers=headers).json() if a["id"] == str(app_id))
    assert overview.json()["service_status"] == "disconnected"
    assert summary["serviceStatus"] == "disconnected"
    artifact = main.Path(__file__).resolve().parents[1] / "backend" / "model_artifacts" / f"user_1_app_{app_id}_cloudcart.joblib"
    if artifact.exists(): artifact.unlink()



def test_cloudcart_agent_status_host_telemetry_and_assistant(client):
    headers = signup(client, "cloudcart-agent@example.com")
    app = next(a for a in client.get("/applications", headers=headers).json() if a.get("builtin_key") == "cloudcart")
    app_id = int(app["id"])
    assert app["agentStatus"] == "not_installed" and app["agentConnected"] is False

    token_response = client.post(f"/applications/{app_id}/agent/token", headers=headers)
    assert token_response.status_code == 200 and token_response.json()["agent_token"]
    token = token_response.json()["agent_token"]
    pending = next(a for a in client.get("/applications", headers=headers).json() if a["id"] == str(app_id))
    assert pending["agentStatus"] == "pending"

    now = main.datetime.now(main.timezone.utc)
    # Process/application measurements retain their original names and values.
    with main.SessionLocal() as session:
        session.add(main.ApplicationTelemetry(app_id=app_id, recorded_at=now,
            requests_per_min=12, exceptions=0, request_duration_ms=45,
            http_4xx=0, http_5xx=0, endpoint="/", runtime="python", framework="fastapi",
            source="cloudcart", cpu_percent=17, memory_percent=22, status_codes='{"200":12}'))
        session.commit()
    heartbeat = client.post("/agent/telemetry", headers={"Authorization": "Bearer " + token}, json={
        "cpu": 38.5, "memory": 61.2, "disk": 49.0, "network_in": 123.0, "network_out": 87.0,
        "uptime": 3600, "host_info": "test-host"
    })
    assert heartbeat.status_code == 202

    refreshed = next(a for a in client.get("/applications", headers=headers).json() if a["id"] == str(app_id))
    assert refreshed["agentStatus"] == "connected" and refreshed["agentConnected"] is True
    assert client.get(f"/applications/{app_id}/agent/status", headers=headers).json()["status"] == "connected"
    assert refreshed["hostTelemetry"]["cpu"] == 38.5

    history = client.get(f"/applications/{app_id}/telemetry?minutes=5", headers=headers)
    assert history.status_code == 200
    app_point = next(point for point in history.json() if point["source"] == "cloudcart_process")
    host_point = next(point for point in history.json() if point["source"] == "cloudguard_agent")
    assert app_point["cpu"] == 17 and app_point["mem"] == 22
    assert host_point["cpu"] == host_point["agent_cpu"] == 38.5
    assert host_point["mem"] == host_point["agent_memory"] == 61.2
    assert host_point["disk"] == 49.0 and host_point["network_in"] == 123.0

    overview = client.get(f"/applications/{app_id}/cloudcart/overview", headers=headers).json()
    assert overview["agent"]["status"] == "connected"
    assert overview["agent"]["cpu"] == 38.5 and overview["agent"]["memory"] == 61.2
    assert overview["metrics"][-1]["cpu_percent"] == 17
    assert overview["metrics"][-1]["agent_cpu"] == 38.5
    cep = client.get(f"/applications/{app_id}/cep?minutes=60", headers=headers)
    assert cep.status_code == 200
    assert any("CloudGuard agent host" in factor["detail"] for factor in cep.json()["factors"] if factor["name"] == "CPU usage")
    answer = client.post(f"/applications/{app_id}/assistant", headers=headers, json={"question": "What is the host CPU and memory?"})
    assert answer.status_code == 200 and "38.5%" in answer.json()["text"] and "61.2%" in answer.json()["text"]


def test_dashboard_exposes_cloudcart_actions_and_safe_empty_metrics(client):
    headers = signup(client, "dashboard-options@example.com")
    app = next(a for a in client.get("/applications", headers=headers).json() if a.get("builtin_key") == "cloudcart")
    assert app["availability"] is None or isinstance(app["availability"], (int, float))
    assert app["avgResponse"] is None or isinstance(app["avgResponse"], (int, float))
    js = client.get("/dashboard.js").text
    html = client.get("/dashboard.html").text
    assert 'data-cloudcart-open' in js and 'View Dashboard' in js and 'View Website' in js
    assert 'data-agent' in js and 'Install Agent' in js and 'CloudCart process CPU' in js
    assert 'id="ccInstallAgent"' in html and 'id="ccNewTab"' in html
    assert 'id="addFormError"' in html and 'id="addCancel"' in html
    # The ordinary-app registration path remains an authenticated public-URL POST.
    created = client.post("/applications", headers=headers, json={"name": "Added Site", "url": "http://8.8.8.8"})
    assert created.status_code == 201 and created.json()["name"] == "Added Site"
    assert any(row["name"] == "Added Site" for row in client.get("/applications", headers=headers).json())
