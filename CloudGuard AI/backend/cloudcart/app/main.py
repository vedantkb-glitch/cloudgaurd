from __future__ import annotations
import os, time, uuid, asyncio, threading
from collections import deque, Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT.parent / ".env")
CG_URL = os.getenv("CLOUDGUARD_URL", "").strip().rstrip("/")
CG_TOKEN = os.getenv("CLOUDGUARD_INSTRUMENTATION_TOKEN", "").strip()

app = FastAPI(title="CloudCart Telemetry Store", version="1.0.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

PRODUCTS = [
 {"id":"p101","name":"Sonic Wireless Headphones","category":"Electronics","price":89.99,"oldPrice":119.99,"rating":4.8,"reviews":324,"emoji":"🎧","color":"lavender","tag":"BESTSELLER","description":"Immersive sound, soft memory-foam cushions and 40-hour battery life."},
 {"id":"p102","name":"Minimal Ceramic Desk Lamp","category":"Home","price":42.00,"oldPrice":55.00,"rating":4.7,"reviews":186,"emoji":"💡","color":"sand","tag":"−24%","description":"A warm, dimmable glow with a clean silhouette for focused evenings."},
 {"id":"p103","name":"Everyday Runner Sneakers","category":"Fashion","price":74.50,"oldPrice":94.50,"rating":4.9,"reviews":512,"emoji":"👟","color":"mint","tag":"POPULAR","description":"Lightweight cushioning and breathable knit for all-day comfort."},
 {"id":"p104","name":"Pour-over Coffee Kit","category":"Home","price":36.00,"oldPrice":None,"rating":4.6,"reviews":98,"emoji":"☕","color":"peach","tag":"NEW","description":"A simple ritual: precision dripper, glass carafe and reusable filter."},
 {"id":"p105","name":"Studio Everyday Backpack","category":"Fashion","price":58.00,"oldPrice":72.00,"rating":4.8,"reviews":241,"emoji":"🎒","color":"blue","tag":"−19%","description":"A roomy, water-resistant carry-all with a padded laptop sleeve."},
 {"id":"p106","name":"Smart Fitness Watch","category":"Electronics","price":129.00,"oldPrice":159.00,"rating":4.7,"reviews":403,"emoji":"⌚","color":"slate","tag":"TRENDING","description":"Track workouts, daily movement and notifications with a bright display."},
 {"id":"p107","name":"Soft Knit Throw Blanket","category":"Home","price":49.00,"oldPrice":None,"rating":4.9,"reviews":155,"emoji":"🧶","color":"rose","tag":"COZY PICK","description":"A textured, wonderfully soft layer for your sofa or reading nook."},
 {"id":"p108","name":"Insulated Travel Bottle","category":"Accessories","price":24.00,"oldPrice":30.00,"rating":4.5,"reviews":276,"emoji":"🧴","color":"yellow","tag":"−20%","description":"Double-wall insulation keeps drinks cold or hot while you move."},
]
events = deque(maxlen=500)
counters = Counter()
cloudguard_results = deque(maxlen=100)
orders = deque(maxlen=100)
started = datetime.now(timezone.utc)
_metric_lock=threading.Lock()
_http_samples=deque(maxlen=10000)
_latency_samples=deque(maxlen=500)
_http_total=0
try:
    import psutil as _psutil
    _process=_psutil.Process()
    _process.cpu_percent(interval=None)
except Exception:
    _psutil=None;_process=None

async def measure_http(request,call_next):
    global _http_total
    begin=time.perf_counter();status_code=500
    try:
        response=await call_next(request);status_code=response.status_code;return response
    finally:
        elapsed=(time.perf_counter()-begin)*1000
        path=request.scope.get("path",request.url.path)
        if path.startswith("/api/") or path in {"/health","/"} or request.url.path.startswith("/cloudcart/api/"):
            stamp=time.monotonic()
            with _metric_lock:
                _http_total+=1;_http_samples.append((stamp,status_code));_latency_samples.append(elapsed)

app.middleware("http")(measure_http)

def metrics_snapshot():
    now_mono=time.monotonic()
    with _metric_lock:
        recent=[x for x in _http_samples if now_mono-x[0]<=60]
        lat=list(_latency_samples)
        total=_http_total
    try:
        cpu=round(min(100.0,float(_process.cpu_percent(interval=None))),2) if _process else None
        memory=round(float(_process.memory_percent()),3) if _process else None
    except Exception:
        cpu=memory=None
    return {"request_count":total,"requests_last_minute":len(recent),"requests_per_min":float(len(recent)),"average_latency_ms":round(sum(lat)/len(lat),2) if lat else 0.0,"http_4xx":sum(1 for _,code in recent if 400<=code<500),"http_5xx":sum(1 for _,code in recent if code>=500),"status_codes":{str(code):sum(1 for _,observed in recent if observed==code) for code in sorted({observed for _,observed in recent})},"uptime_seconds":round((datetime.now(timezone.utc)-started).total_seconds()),"cpu_percent":cpu,"memory_percent":memory}

def service_health():
    return {"status":"ok","service":"cloudcart","uptime_seconds":metrics_snapshot()["uptime_seconds"]}

class EventIn(BaseModel):
    event: str = Field(min_length=2, max_length=80)
    detail: Optional[str] = Field(default=None, max_length=180)
    value: Optional[float] = Field(default=None, ge=0)
    session_id: str = Field(min_length=4, max_length=80)

class CheckoutIn(BaseModel):
    session_id: str
    items: list[dict]
    name: str = Field(min_length=2, max_length=100)
    email: str = Field(min_length=5, max_length=160)
    city: str = Field(min_length=2, max_length=100)

async def forward_cloudguard(event_name: str, elapsed_ms: float, is_error: bool = False):
    """Optional standalone bridge; integrated CloudGuard persists authenticated events directly."""
    if not CG_URL or not CG_TOKEN:
        cloudguard_results.appendleft({"at": now(), "event": event_name, "status":"not_configured"})
        return
    measured=metrics_snapshot()
    payload={"requests_per_min":measured["requests_per_min"],"exceptions":measured["http_5xx"],"request_duration_ms":measured["average_latency_ms"],"http_4xx":measured["http_4xx"],"http_5xx":measured["http_5xx"],"endpoint":"cloudcart.shopping","runtime":"python","framework":"fastapi","recorded_at":now(),"cpu_percent":measured["cpu_percent"],"memory_percent":measured["memory_percent"]}
    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            res=await client.post(f"{CG_URL}/application/telemetry",json=payload,headers={"Authorization":f"Bearer {CG_TOKEN}"})
        cloudguard_results.appendleft({"at":now(),"event":event_name,"status":"sent" if res.status_code==202 else "rejected","http_status":res.status_code})
    except Exception as exc:
        cloudguard_results.appendleft({"at":now(),"event":event_name,"status":"unreachable","error":str(exc)[:120]})

def now():
    return datetime.now(timezone.utc).isoformat()

@app.get("/", response_class=HTMLResponse)
async def home():
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/embed", response_class=HTMLResponse)
async def embed_page():
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/telemetry", response_class=HTMLResponse)
async def telemetry_page():
    return (ROOT / "static" / "telemetry.html").read_text(encoding="utf-8")

@app.get("/health")
async def health():
    return service_health()

@app.get("/api/health")
async def health_api():
    return {**service_health(),"cloudguard_configured":bool(CG_URL and CG_TOKEN)}

@app.get("/api/metrics")
async def metrics_api():
    return metrics_snapshot()

@app.get("/api/products")
async def products(q: str = "", category: str = "All"):
    t0=time.perf_counter()
    found=[p for p in PRODUCTS if (not q or q.lower() in (p["name"]+" "+p["category"]+" "+p["description"]).lower()) and (category=="All" or p["category"]==category)]
    elapsed=(time.perf_counter()-t0)*1000
    # Catalogue load/search events are measured by the explicit client event, not double counted here.
    return {"products":found,"count":len(found),"duration_ms":round(elapsed,2)}

@app.post("/api/events", status_code=202)
async def receive_event(data: EventIn):
    t0=time.perf_counter()
    item={"id":str(uuid.uuid4()),"event":data.event,"detail":data.detail or "",
          "value":data.value,"session_id":data.session_id,"at":now(),"_ts":time.time()}
    events.appendleft(item); counters[data.event]+=1
    elapsed=(time.perf_counter()-t0)*1000
    # Do not block shopping UX on an external monitoring outage.
    asyncio.create_task(forward_cloudguard(data.event,elapsed))
    return {"accepted":True,"event_id":item["id"],"duration_ms":round(elapsed,2)}

@app.post("/api/checkout")
async def checkout(data: CheckoutIn):
    t0=time.perf_counter()
    if not data.items:
        raise HTTPException(400,"Your cart is empty")
    valid=[]
    for row in data.items:
        product=next((p for p in PRODUCTS if p["id"]==row.get("id")),None)
        qty=int(row.get("qty",0))
        if not product or qty<1 or qty>20:
            raise HTTPException(422,"Invalid cart item")
        valid.append({"id":product["id"],"name":product["name"],"qty":qty,"price":product["price"]})
    total=round(sum(x["price"]*x["qty"] for x in valid),2)
    order={"order_id":"CC-"+uuid.uuid4().hex[:8].upper(),"total":total,"items":valid,"at":now()}
    orders.appendleft(order)
    elapsed=(time.perf_counter()-t0)*1000
    return {"success":True,"order":order,"duration_ms":round(elapsed,2)}

@app.get("/api/telemetry")
async def get_telemetry():
    public_events=[{k:v for k,v in e.items() if k!="_ts"} for e in list(events)[:80]]
    last60=sum(1 for e in events if time.time()-e["_ts"]<=60)
    return {"events":public_events,"counts":dict(counters),"requests_last_minute":last60,
            "orders":len(orders),"cloudguard_configured":bool(CG_URL and CG_TOKEN),
            "cloudguard_delivery":list(cloudguard_results)[:30],
            "uptime_seconds":round((datetime.now(timezone.utc)-started).total_seconds()),
            "products":len(PRODUCTS)}
