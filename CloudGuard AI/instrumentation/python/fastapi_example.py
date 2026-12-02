import asyncio, os, time
from collections import deque
import httpx
from fastapi import FastAPI, Request
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

app=FastAPI()
FastAPIInstrumentor.instrument_app(app)
URL=os.environ["CLOUDGUARD_URL"].rstrip("/")
TOKEN=os.environ["CLOUDGUARD_INSTRUMENTATION_TOKEN"]
window=deque(); exceptions=0; durations=deque(); status_counts={4:0,5:0}

@app.middleware("http")
async def measure(request:Request, call_next):
    global exceptions
    started=time.perf_counter(); window.append(time.monotonic())
    try: response=await call_next(request)
    except Exception:
        exceptions+=1; raise
    finally:
        durations.append((time.perf_counter()-started)*1000)
    bucket=response.status_code//100
    if bucket in status_counts: status_counts[bucket]+=1
    return response

async def export():
    global exceptions
    while True:
        await asyncio.sleep(30); cutoff=time.monotonic()-60
        while window and window[0]<cutoff: window.popleft()
        request_rate=len(window)*2
        duration=sum(durations)/len(durations) if durations else None
        payload={"requests_per_min":request_rate,"exceptions":exceptions,"request_duration_ms":duration,"http_4xx":status_counts[4],"http_5xx":status_counts[5],"runtime":"python","framework":"fastapi"}
        exceptions=0; status_counts[4]=status_counts[5]=0; durations.clear()
        try:
            async with httpx.AsyncClient(timeout=10) as client: await client.post(URL+"/application/telemetry",json=payload,headers={"Authorization":"Bearer "+TOKEN})
        except Exception: pass

@app.on_event("startup")
async def startup(): asyncio.create_task(export())

@app.get("/")
def root(): return {"ok":True}
