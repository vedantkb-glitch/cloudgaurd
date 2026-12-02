from __future__ import annotations
import asyncio, ipaddress, logging, secrets, socket, ssl, time, os, base64, hashlib, hmac, json
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from urllib.parse import urlparse, urlunparse
from typing import Optional
from pathlib import Path

import numpy as np
import joblib
import httpx
from fastapi import FastAPI, Depends, HTTPException, status, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field, HttpUrl
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, String, Integer, Float, Boolean, DateTime, ForeignKey, Text, select, desc, UniqueConstraint, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker, Session
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("cloudguard")

class Settings(BaseSettings):
    database_url: str = "sqlite:///./cloudguard.db"
    secret_key: str = "CHANGE_THIS_SECRET_BEFORE_DEPLOYMENT"
    access_token_minutes: int = 720
    probe_interval_seconds: int = 60
    probe_timeout_seconds: float = 10
    cors_origins: str = "http://localhost:5500,http://127.0.0.1:5500"
    agent_token_pepper: str = "CHANGE_THIS_AGENT_PEPPER"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
settings = Settings()
if settings.secret_key.startswith("CHANGE_THIS") or settings.agent_token_pepper.startswith("CHANGE_THIS"):
    log.warning("Development secrets are active. Set SECRET_KEY and AGENT_TOKEN_PEPPER in production.")

engine = create_engine(settings.database_url, connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
class Base(DeclarativeBase): pass

class User(Base):
    __tablename__="users"
    id: Mapped[int]=mapped_column(primary_key=True)
    name: Mapped[str]=mapped_column(String(120))
    email: Mapped[str]=mapped_column(String(255),unique=True,index=True)
    password_hash: Mapped[str]=mapped_column(String(255))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc))
class Application(Base):
    __tablename__="applications"
    __table_args__=(UniqueConstraint("owner_id","builtin_key",name="uq_app_owner_builtin"),)
    id: Mapped[int]=mapped_column(primary_key=True)
    owner_id: Mapped[int]=mapped_column(ForeignKey("users.id"),index=True)
    name: Mapped[str]=mapped_column(String(120))
    url: Mapped[str]=mapped_column(String(2048))
    description: Mapped[Optional[str]]=mapped_column(Text,nullable=True)
    interval_seconds: Mapped[int]=mapped_column(Integer,default=60)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc))
    enabled: Mapped[bool]=mapped_column(Boolean,default=True)
    builtin_key: Mapped[Optional[str]]=mapped_column(String(80),nullable=True,index=True)
class Check(Base):
    __tablename__="checks"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),index=True)
    checked_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    status_code: Mapped[Optional[int]]=mapped_column(Integer,nullable=True)
    response_ms: Mapped[float]=mapped_column(Float,default=0)
    success: Mapped[bool]=mapped_column(Boolean,default=False)
    error: Mapped[Optional[str]]=mapped_column(Text,nullable=True)
    ssl_days_left: Mapped[Optional[int]]=mapped_column(Integer,nullable=True)
class Agent(Base):
    __tablename__="agents"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),unique=True,index=True)
    token_hash: Mapped[str]=mapped_column(String(128))
    last_seen: Mapped[Optional[datetime]]=mapped_column(DateTime(timezone=True),nullable=True)
    token_expires_at: Mapped[Optional[datetime]]=mapped_column(DateTime(timezone=True),nullable=True)
    revoked_at: Mapped[Optional[datetime]]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc))
class Telemetry(Base):
    __tablename__="telemetry"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),index=True)
    recorded_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    cpu: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    memory: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    disk: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    network_in: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    network_out: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    requests_per_min: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    exceptions: Mapped[Optional[int]]=mapped_column(Integer,nullable=True)
    logs: Mapped[Optional[str]]=mapped_column(Text,nullable=True)
    disk_read: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    disk_write: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    uptime: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    host_info: Mapped[Optional[str]]=mapped_column(Text,nullable=True)
class InstrumentationCredential(Base):
    __tablename__="instrumentation_credentials"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),unique=True,index=True)
    token_hash: Mapped[str]=mapped_column(String(128))
    runtime: Mapped[Optional[str]]=mapped_column(String(40),nullable=True)
    framework: Mapped[Optional[str]]=mapped_column(String(80),nullable=True)
    last_seen: Mapped[Optional[datetime]]=mapped_column(DateTime(timezone=True),nullable=True)
    revoked_at: Mapped[Optional[datetime]]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc))
class ApplicationTelemetry(Base):
    __tablename__="application_telemetry"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),index=True)
    recorded_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    requests_per_min: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    exceptions: Mapped[Optional[int]]=mapped_column(Integer,nullable=True)
    request_duration_ms: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    http_4xx: Mapped[Optional[int]]=mapped_column(Integer,nullable=True)
    http_5xx: Mapped[Optional[int]]=mapped_column(Integer,nullable=True)
    endpoint: Mapped[Optional[str]]=mapped_column(String(500),nullable=True)
    runtime: Mapped[Optional[str]]=mapped_column(String(40),nullable=True)
    framework: Mapped[Optional[str]]=mapped_column(String(80),nullable=True)
    source: Mapped[str]=mapped_column(String(30),default="application")
    cpu_percent: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    memory_percent: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    status_codes: Mapped[Optional[str]]=mapped_column(Text,nullable=True)
class Alert(Base):
    __tablename__="alerts"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),index=True)
    title: Mapped[str]=mapped_column(String(200))
    severity: Mapped[str]=mapped_column(String(20))
    metric: Mapped[str]=mapped_column(String(80))
    description: Mapped[str]=mapped_column(Text)
    status: Mapped[str]=mapped_column(String(30),default="Open")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc),index=True)
    fingerprint: Mapped[str]=mapped_column(String(200),index=True)
class CloudCartEvent(Base):
    __tablename__="cloudcart_events"
    __table_args__=(UniqueConstraint("app_id","event_id",name="uq_cloudcart_event_app_id"),)
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),index=True)
    event_id: Mapped[str]=mapped_column(String(80))
    event_name: Mapped[str]=mapped_column(String(80),index=True)
    recorded_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    session_id: Mapped[str]=mapped_column(String(80),index=True)
    request_id: Mapped[Optional[str]]=mapped_column(String(80),nullable=True)
    trace_id: Mapped[Optional[str]]=mapped_column(String(80),nullable=True)
    detail: Mapped[Optional[str]]=mapped_column(String(180),nullable=True)
    value: Mapped[Optional[float]]=mapped_column(Float,nullable=True)
    attributes: Mapped[str]=mapped_column(Text,default="{}")
class TelemetrySignal(Base):
    __tablename__="otel_signal_payloads"
    id: Mapped[int]=mapped_column(primary_key=True)
    app_id: Mapped[int]=mapped_column(ForeignKey("applications.id"),index=True)
    signal: Mapped[str]=mapped_column(String(16),index=True)
    received_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    content_type: Mapped[str]=mapped_column(String(120))
    payload_b64: Mapped[str]=mapped_column(Text)
# Schema is managed by Alembic migrations (alembic upgrade head).

class PasswordHasher:
    @staticmethod
    def hash(password:str)->str:
        salt=secrets.token_bytes(16)
        digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,310000)
        return "pbkdf2_sha256$310000$"+base64.urlsafe_b64encode(salt).decode()+"$"+base64.urlsafe_b64encode(digest).decode()
    @staticmethod
    def verify(password:str,stored:str)->bool:
        try:
            scheme,rounds,salt,digest=stored.split("$")
            if scheme!="pbkdf2_sha256":return False
            actual=hashlib.pbkdf2_hmac("sha256",password.encode(),base64.urlsafe_b64decode(salt),int(rounds))
            return hmac.compare_digest(actual,base64.urlsafe_b64decode(digest))
        except Exception:return False
pwd=PasswordHasher()
oauth=OAuth2PasswordBearer(tokenUrl="/auth/token")
def db():
    s=SessionLocal()
    try: yield s
    finally: s.close()
def b64u(raw:bytes)->str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
def token_for(user: User):
    header=b64u(json.dumps({"alg":"HS256","typ":"JWT"},separators=(",",":")).encode())
    payload=b64u(json.dumps({"sub":str(user.id),"exp":int((datetime.now(timezone.utc)+timedelta(minutes=settings.access_token_minutes)).timestamp())},separators=(",",":")).encode())
    body=header+"."+payload
    sig=b64u(hmac.new(settings.secret_key.encode(),body.encode(),hashlib.sha256).digest())
    return body+"."+sig
def current_user(token:str=Depends(oauth),s:Session=Depends(db)):
    try:
        h,p,sig=token.split(".")
        body=h+"."+p
        expected=b64u(hmac.new(settings.secret_key.encode(),body.encode(),hashlib.sha256).digest())
        if not hmac.compare_digest(sig,expected):raise ValueError("signature")
        payload=json.loads(base64.urlsafe_b64decode(p+"="*((4-len(p)%4)%4)))
        if int(payload["exp"])<int(time.time()):raise ValueError("expired")
        uid=int(payload["sub"])
    except Exception: raise HTTPException(401,"Invalid or expired token")
    u=s.get(User,uid)
    if not u: raise HTTPException(401,"User not found")
    return u
def owned_app(app_id:int,u:User,s:Session):
    a=s.get(Application,app_id)
    if not a or a.owner_id!=u.id: raise HTTPException(404,"Application not found")
    return a

class Signup(BaseModel):
    name:str=Field(min_length=2,max_length=120)
    email:EmailStr
    password:str=Field(min_length=10,max_length=128)
class AppIn(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    url:str=Field(min_length=8,max_length=2048)
    description:Optional[str]=None
    interval_seconds:int=Field(default=60,ge=30,le=3600)
class AgentMetric(BaseModel):
    cpu:float=Field(ge=0,le=100)
    memory:float=Field(ge=0,le=100)
    disk:Optional[float]=Field(default=None,ge=0,le=100)
    network_in:Optional[float]=Field(default=None,ge=0)
    network_out:Optional[float]=Field(default=None,ge=0)
    requests_per_min:Optional[float]=Field(default=None,ge=0)
    exceptions:Optional[int]=Field(default=None,ge=0)
    logs:Optional[str]=Field(default=None,max_length=12000)
    disk_read:Optional[float]=Field(default=None,ge=0)
    disk_write:Optional[float]=Field(default=None,ge=0)
    uptime:Optional[float]=Field(default=None,ge=0)
    host_info:Optional[str]=Field(default=None,max_length=4000)
class ApplicationMetric(BaseModel):
    requests_per_min:Optional[float]=Field(default=None,ge=0)
    exceptions:Optional[int]=Field(default=None,ge=0)
    request_duration_ms:Optional[float]=Field(default=None,ge=0)
    http_4xx:Optional[int]=Field(default=None,ge=0)
    http_5xx:Optional[int]=Field(default=None,ge=0)
    endpoint:Optional[str]=Field(default=None,max_length=500)
    runtime:Optional[str]=Field(default=None,max_length=40)
    framework:Optional[str]=Field(default=None,max_length=80)
    recorded_at:Optional[datetime]=None
    cpu_percent:Optional[float]=Field(default=None,ge=0,le=100)
    memory_percent:Optional[float]=Field(default=None,ge=0,le=100)
class CloudCartEventIn(BaseModel):
    event_id:str=Field(min_length=8,max_length=80)
    event:str=Field(min_length=2,max_length=80)
    session_id:str=Field(min_length=4,max_length=80)
    detail:Optional[str]=Field(default=None,max_length=180)
    value:Optional[float]=Field(default=None,ge=0)
    attributes:dict[str,str|int|float|bool|None]=Field(default_factory=dict)
    request_id:Optional[str]=Field(default=None,max_length=80)
    trace_id:Optional[str]=Field(default=None,max_length=80)
class ChatIn(BaseModel): question:str=Field(min_length=1,max_length=2000)

@asynccontextmanager
async def lifespan(application):
    # Scheduling is owned by worker.py so multiple API replicas never duplicate probes.
    yield
app=FastAPI(title="CloudGuard AI API",version="1.0.0",lifespan=lifespan)
origins=[x.strip() for x in settings.cors_origins.split(",") if x.strip()]
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=True,allow_methods=["*"],allow_headers=["*"])

def validate_public_url(raw:str)->str:
    try: p=urlparse(raw)
    except Exception: raise HTTPException(422,"Invalid URL")
    if p.scheme not in ("http","https") or not p.hostname or p.username or p.password:
        raise HTTPException(422,"Enter a valid public HTTP or HTTPS URL")
    try: port=p.port
    except ValueError: raise HTTPException(422,"Invalid URL port")
    if port and not (1<=port<=65535): raise HTTPException(422,"Invalid port")
    host=p.hostname.rstrip(".").lower()
    if host in ("localhost",) or host.endswith((".localhost",".local",".internal")):
        raise HTTPException(422,"Private or local hosts cannot be monitored")
    try:
        infos=socket.getaddrinfo(host,p.port or (443 if p.scheme=="https" else 80),type=socket.SOCK_STREAM)
        ips={ipaddress.ip_address(x[4][0]) for x in infos}
        if not ips or any(not ip.is_global for ip in ips):
            raise HTTPException(422,"URL resolves to a private, reserved or non-public address")
    except socket.gaierror: raise HTTPException(422,"Hostname could not be resolved")
    return urlunparse((p.scheme, p.netloc, p.path or "/", p.params, p.query, ""))

def read_ssl_days(host:str,port:int)->Optional[int]:
    ctx=ssl.create_default_context()
    ctx.check_hostname=False
    ctx.verify_mode=ssl.CERT_NONE
    with socket.create_connection((host,port),timeout=settings.probe_timeout_seconds) as raw:
        with ctx.wrap_socket(raw,server_hostname=host) as sock:
            cert=sock.getpeercert()
    expiry=ssl.cert_time_to_seconds(cert["notAfter"])
    return int((expiry-time.time())/86400)

async def probe(a:Application,s:Session):
    url=validate_public_url(a.url)
    start=time.perf_counter(); code=None; error=None; ssl_days=None
    if urlparse(url).scheme == "https":
        try:
            ssl_days = await asyncio.to_thread(read_ssl_days, urlparse(url).hostname, urlparse(url).port or 443)
            if ssl_days is not None and ssl_days <= 14:
                create_alert(s,a,"SSL certificate expiring soon","High","SSL certificate",f"TLS certificate expires in {ssl_days} days.","ssl-expiry")
            elif ssl_days is not None:
                old_ssl=s.scalar(select(Alert).where(Alert.app_id==a.id,Alert.fingerprint=="ssl-expiry",Alert.status=="Open"))
                if old_ssl: old_ssl.status="Resolved"; s.commit()
        except Exception as e:
            log.warning("SSL inspection failed for %s: %s", a.url, e)
    try:
        async with httpx.AsyncClient(timeout=settings.probe_timeout_seconds,follow_redirects=False,headers={"User-Agent":"CloudGuardAI-Monitor/1.0"}) as client:
            r=await client.get(url)
            code=r.status_code
            if 300<=code<400 and r.headers.get("location"):
                from urllib.parse import urljoin
                target=validate_public_url(urljoin(url,r.headers["location"]))
                r=await client.get(target); code=r.status_code
        success=200<=code<400
    except Exception as e:
        success=False; error=type(e).__name__+": "+str(e)[:400]
    elapsed=(time.perf_counter()-start)*1000
    row=Check(app_id=a.id,checked_at=datetime.now(timezone.utc),status_code=code,response_ms=elapsed,success=success,error=error,ssl_days_left=ssl_days)
    s.add(row); s.commit()
    if not success: create_alert(s,a,"Application unavailable","Critical","Availability",f"HTTP check failed ({code or 'no response'}): {error or 'non-success status'}","down")
    else:
        old_5xx=s.scalar(select(Alert).where(Alert.app_id==a.id,Alert.fingerprint=="http5xx",Alert.status=="Open"))
        if old_5xx: old_5xx.status="Resolved"; s.commit()
        # Resolve an open downtime alert on successful recovery.
        old=s.scalar(select(Alert).where(Alert.app_id==a.id,Alert.fingerprint=="down",Alert.status=="Open"))
        if old:
            old.status="Resolved"; s.add(Alert(app_id=a.id,title="Application recovered",severity="Low",metric="Availability",description="A successful HTTP check confirmed recovery.",status="Open",fingerprint="recovery-"+str(int(time.time())))); s.commit()
    if code and code>=500:
        create_alert(s,a,"HTTP server errors detected","High","HTTP 5xx",f"Endpoint returned HTTP {code}.","http5xx")
    return row

def create_alert(s,a,title,severity,metric,description,fingerprint):
    exists=s.scalar(select(Alert).where(Alert.app_id==a.id,Alert.fingerprint==fingerprint,Alert.status=="Open"))
    if not exists:
        s.add(Alert(app_id=a.id,title=title,severity=severity,metric=metric,description=description,status="Open",fingerprint=fingerprint)); s.commit()

async def monitor_all():
    with SessionLocal() as s:
        apps=list(s.scalars(select(Application).where(Application.enabled==True)))
        now=datetime.now(timezone.utc)
        for a in apps:
            if a.builtin_key=="cloudcart": continue
            agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
            if agent and agent.last_seen and (now-agent.last_seen.replace(tzinfo=timezone.utc)).total_seconds()>180:
                create_alert(s,a,"Monitoring agent disconnected","High","Agent telemetry","No authenticated telemetry has arrived for more than three minutes.","agent-disconnected")
            latest=s.scalar(select(Check).where(Check.app_id==a.id).order_by(desc(Check.checked_at)).limit(1))
            if latest and (now-latest.checked_at.replace(tzinfo=timezone.utc)).total_seconds()<a.interval_seconds:
                continue
            try: await probe(a,s)
            except Exception: log.exception("Probe failed for app %s",a.id)

async def monitoring_loop():
    while True:
        try:
            await monitor_all()
        except Exception:
            log.exception("Monitoring cycle failed")
        await asyncio.sleep(max(30,settings.probe_interval_seconds))

@app.get("/health")
def health(): return {"status":"ok","service":"cloudguard-api","time":datetime.now(timezone.utc).isoformat()}
def ensure_cloudcart_registration(owner_id:int,s:Session)->Application:
    existing=s.scalar(select(Application).where(Application.owner_id==owner_id,Application.builtin_key=="cloudcart"))
    if existing:return existing
    row=Application(owner_id=owner_id,name="CloudCart",url="/cloudcart/",description="Shopping application with automatic live application telemetry.",interval_seconds=60,enabled=True,builtin_key="cloudcart")
    s.add(row)
    try:
        s.commit();s.refresh(row);return row
    except IntegrityError:
        s.rollback()
        existing=s.scalar(select(Application).where(Application.owner_id==owner_id,Application.builtin_key=="cloudcart"))
        if existing:return existing
        raise

@app.post("/auth/signup",status_code=201)
def signup(data:Signup,s:Session=Depends(db)):
    email=data.email.lower()
    if s.scalar(select(User).where(User.email==email)): raise HTTPException(409,"Email already registered")
    u=User(name=data.name,email=email,password_hash=pwd.hash(data.password)); s.add(u); s.commit(); s.refresh(u)
    ensure_cloudcart_registration(u.id,s)
    return {"access_token":token_for(u),"token_type":"bearer","user":{"id":u.id,"name":u.name,"email":u.email}}
@app.post("/auth/token")
def login(form:OAuth2PasswordRequestForm=Depends(),s:Session=Depends(db)):
    u=s.scalar(select(User).where(User.email==form.username.lower()))
    if not u or not pwd.verify(form.password,u.password_hash): raise HTTPException(401,"Incorrect email or password")
    return {"access_token":token_for(u),"token_type":"bearer"}
@app.get("/auth/me")
def me(u:User=Depends(current_user)): return {"id":u.id,"name":u.name,"email":u.email}

@app.post("/applications",status_code=201)
async def add_app(data:AppIn,u:User=Depends(current_user),s:Session=Depends(db)):
    url=validate_public_url(data.url)
    a=Application(owner_id=u.id,name=data.name,url=url,description=data.description,interval_seconds=data.interval_seconds)
    s.add(a); s.commit(); s.refresh(a)
    # Run an immediate check when possible, but do not report creation as failed
    # after the application row is already committed; the worker will retry.
    try:
        await probe(a,s)
    except Exception as exc:
        log.warning("Application %s was registered; first HTTP check will be retried: %s", a.id, exc)
    return app_summary(a,s)
def app_summary(a,s):
    if a.builtin_key=="cloudcart":
        last=s.scalar(select(CloudCartEvent).where(CloudCartEvent.app_id==a.id).order_by(desc(CloudCartEvent.recorded_at)).limit(1))
        latest=s.scalar(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==a.id).order_by(desc(ApplicationTelemetry.recorded_at)).limit(1))
        agent=s.scalar(select(Agent).where(Agent.app_id==a.id)); host=s.scalar(select(Telemetry).where(Telemetry.app_id==a.id).order_by(desc(Telemetry.recorded_at)).limit(1))
        now=datetime.now(timezone.utc)
        if not agent: agent_status="not_installed"
        elif agent.revoked_at or (agent.token_expires_at and agent.token_expires_at.replace(tzinfo=timezone.utc)<=now): agent_status="authentication_failed"
        elif not agent.last_seen: agent_status="pending"
        elif (now-agent.last_seen.replace(tzinfo=timezone.utc)).total_seconds()<180: agent_status="connected"
        else: agent_status="disconnected"
        try:
            from cloudcart.app.main import service_health,metrics_snapshot
            service=service_health()["status"]=="ok";runtime=metrics_snapshot()
        except Exception: service=False;runtime={}
        last_at=last.recorded_at if last else (latest.recorded_at if latest else None)
        observed_requests=runtime.get("requests_last_minute",0);observed_5xx=runtime.get("http_5xx",0)
        availability=round(100*(1-observed_5xx/max(observed_requests,1)),2) if observed_requests else None
        host_summary={"recorded_at":host.recorded_at.isoformat(),"cpu":host.cpu,"memory":host.memory,"disk":host.disk,"network_in":host.network_in,"network_out":host.network_out,"disk_read":host.disk_read,"disk_write":host.disk_write,"uptime":host.uptime,"host_info":host.host_info} if host else None
        return {"id":str(a.id),"name":a.name,"url":a.url,"description":a.description,"type":"Built-in Demo Application","category":"E-commerce","builtin_key":"cloudcart","status":"healthy" if service else "critical","availability":availability,"avgResponse":round(latest.request_duration_ms,1) if latest and latest.request_duration_ms is not None else None,"lastTelemetryMs":int((now-last_at.replace(tzinfo=timezone.utc)).total_seconds()*1000) if last_at else None,"agentConnected":agent_status=="connected","agentStatus":agent_status,"agentLastSeen":agent.last_seen.isoformat() if agent and agent.last_seen else None,"hostTelemetry":host_summary,"instrumentationStatus":"connected" if last_at and (now-last_at.replace(tzinfo=timezone.utc)).total_seconds()<180 else "waiting_for_telemetry","lastApplicationTelemetry":last_at.isoformat() if last_at else None,"lastCheckAt":None,"serviceStatus":"connected" if service else "disconnected"}
    since=datetime.now(timezone.utc)-timedelta(days=30)
    checks=list(s.scalars(select(Check).where(Check.app_id==a.id,Check.checked_at>=since).order_by(desc(Check.checked_at))))
    latest=checks[0] if checks else None
    avail=sum(1 for c in checks if c.success)/len(checks)*100 if checks else 0
    tel=s.scalar(select(Telemetry).where(Telemetry.app_id==a.id).order_by(desc(Telemetry.recorded_at)).limit(1))
    agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
    instrumentation=s.scalar(select(InstrumentationCredential).where(InstrumentationCredential.app_id==a.id))
    app_tel=s.scalar(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==a.id).order_by(desc(ApplicationTelemetry.recorded_at)).limit(1))
    now=datetime.now(timezone.utc)
    connected=bool(agent and agent.last_seen and (now-agent.last_seen.replace(tzinfo=timezone.utc)).total_seconds()<180)
    agent_status="connected" if connected else ("pending" if agent and not agent.last_seen else ("disconnected" if agent else "not_installed"))
    app_fresh=bool(app_tel and (now-app_tel.recorded_at.replace(tzinfo=timezone.utc)).total_seconds()<=180)
    instrumentation_status="revoked" if instrumentation and instrumentation.revoked_at else "connected" if app_fresh else "configured" if instrumentation else "not_configured"
    return {"id":str(a.id),"name":a.name,"url":a.url,"status":"healthy" if latest and latest.success else "critical" if latest else "degraded","availability":round(avail,2),"avgResponse":round(sum(c.response_ms for c in checks)/len(checks),1) if checks else 0,"lastTelemetryMs":int((now-latest.checked_at.replace(tzinfo=timezone.utc)).total_seconds()*1000) if latest else None,"agentConnected":connected,"agentStatus":agent_status,"instrumentationStatus":instrumentation_status,"lastApplicationTelemetry":app_tel.recorded_at.isoformat() if app_tel else None,"lastCheckAt":latest.checked_at.isoformat() if latest else None}
@app.get("/applications")
def list_apps(u:User=Depends(current_user),s:Session=Depends(db)):
    ensure_cloudcart_registration(u.id,s)
    return [app_summary(a,s) for a in s.scalars(select(Application).where(Application.owner_id==u.id).order_by(Application.id))]
@app.get("/applications/{app_id}/telemetry")
def telemetry(app_id:int,minutes:int=60,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); since=datetime.now(timezone.utc)-timedelta(minutes=min(max(minutes,1),10080))
    checks=list(s.scalars(select(Check).where(Check.app_id==a.id,Check.checked_at>=since).order_by(Check.checked_at)))
    tel=list(s.scalars(select(Telemetry).where(Telemetry.app_id==a.id,Telemetry.recorded_at>=since).order_by(Telemetry.recorded_at)))
    app_tel=list(s.scalars(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==a.id,ApplicationTelemetry.recorded_at>=since).order_by(ApplicationTelemetry.recorded_at)))
    if a.builtin_key=="cloudcart":
        out=[]
        for x in app_tel:
            tstamp=x.recorded_at.replace(tzinfo=timezone.utc)
            out.append({"t":int(tstamp.timestamp()*1000),"resp":x.request_duration_ms,"lat":x.request_duration_ms,"cpu":x.cpu_percent,"mem":x.memory_percent,"process_cpu":x.cpu_percent,"process_memory":x.memory_percent,"agent_cpu":None,"agent_memory":None,"disk":None,"network_in":None,"network_out":None,"req":x.requests_per_min,"e4":x.http_4xx or 0,"e5":x.http_5xx or 0,"app_e4":x.http_4xx,"app_e5":x.http_5xx,"status_codes":json.loads(x.status_codes or "{}"),"exc":x.exceptions,"app_duration":x.request_duration_ms,"avail":0 if (x.http_5xx or 0)>0 else 100,"status_code":500 if (x.http_5xx or 0)>0 else 200,"success":(x.http_5xx or 0)==0,"source":"cloudcart_process"})
        # Preserve CloudCart process measurements above and append the separately
        # collected host-agent samples; never relabel process values as host values.
        for x in tel:
            tstamp=x.recorded_at.replace(tzinfo=timezone.utc)
            nearest=min(app_tel,key=lambda row:abs((row.recorded_at.replace(tzinfo=timezone.utc)-tstamp).total_seconds()),default=None)
            if nearest and abs((nearest.recorded_at.replace(tzinfo=timezone.utc)-tstamp).total_seconds())>180: nearest=None
            out.append({"t":int(tstamp.timestamp()*1000),"resp":nearest.request_duration_ms if nearest else None,"lat":nearest.request_duration_ms if nearest else None,"cpu":x.cpu,"mem":x.memory,"process_cpu":nearest.cpu_percent if nearest else None,"process_memory":nearest.memory_percent if nearest else None,"agent_cpu":x.cpu,"agent_memory":x.memory,"disk":x.disk,"network_in":x.network_in,"network_out":x.network_out,"disk_read":x.disk_read,"disk_write":x.disk_write,"uptime":x.uptime,"host_info":x.host_info,"req":nearest.requests_per_min if nearest else None,"e4":(nearest.http_4xx or 0) if nearest else 0,"e5":(nearest.http_5xx or 0) if nearest else 0,"app_e4":nearest.http_4xx if nearest else None,"app_e5":nearest.http_5xx if nearest else None,"status_codes":json.loads(nearest.status_codes or "{}") if nearest else {},"exc":nearest.exceptions if nearest else None,"app_duration":nearest.request_duration_ms if nearest else None,"avail":(0 if (nearest.http_5xx or 0)>0 else 100) if nearest else None,"status_code":500 if nearest and (nearest.http_5xx or 0)>0 else 200 if nearest else None,"success":(nearest.http_5xx or 0)==0 if nearest else None,"source":"cloudguard_agent"})
        return sorted(out,key=lambda row:row["t"])
    out=[]
    for c in checks:
        nearest=min(tel,key=lambda x:abs((x.recorded_at.replace(tzinfo=timezone.utc)-c.checked_at.replace(tzinfo=timezone.utc)).total_seconds()),default=None)
        if nearest and abs((nearest.recorded_at.replace(tzinfo=timezone.utc)-c.checked_at.replace(tzinfo=timezone.utc)).total_seconds())>180: nearest=None
        app_nearest=min(app_tel,key=lambda x:abs((x.recorded_at.replace(tzinfo=timezone.utc)-c.checked_at.replace(tzinfo=timezone.utc)).total_seconds()),default=None)
        if app_nearest and abs((app_nearest.recorded_at.replace(tzinfo=timezone.utc)-c.checked_at.replace(tzinfo=timezone.utc)).total_seconds())>180: app_nearest=None
        out.append({"t":int(c.checked_at.replace(tzinfo=timezone.utc).timestamp()*1000),"resp":c.response_ms,"lat":c.response_ms,"cpu":nearest.cpu if nearest else None,"mem":nearest.memory if nearest else None,"disk":nearest.disk if nearest else None,"network_in":nearest.network_in if nearest else None,"network_out":nearest.network_out if nearest else None,"req":app_nearest.requests_per_min if app_nearest else None,"e4":1 if c.status_code and 400<=c.status_code<500 else 0,"e5":1 if c.status_code and c.status_code>=500 else 0,"app_e4":app_nearest.http_4xx if app_nearest else None,"app_e5":app_nearest.http_5xx if app_nearest else None,"exc":app_nearest.exceptions if app_nearest else None,"app_duration":app_nearest.request_duration_ms if app_nearest else None,"avail":100 if c.success else 0,"status_code":c.status_code,"success":c.success})
    # Preserve a recent agent sample even when it arrived between HTTP probes or
    # the browser was closed. It is still bounded by the requested history window.
    if (tel or app_tel) and checks:
        latest_check=checks[-1]; latest_tel=tel[-1] if tel else None; latest_app=app_tel[-1] if app_tel else None; latest_time=max([x.recorded_at for x in (latest_tel,latest_app) if x],default=None)
        delta=abs((latest_time.replace(tzinfo=timezone.utc)-latest_check.checked_at.replace(tzinfo=timezone.utc)).total_seconds()) if latest_time else 0
        freshness=(datetime.now(timezone.utc)-latest_time.replace(tzinfo=timezone.utc)).total_seconds() if latest_time else 999999
        if delta>180 and freshness<=180:
            out.append({"t":int(latest_time.replace(tzinfo=timezone.utc).timestamp()*1000),"resp":latest_check.response_ms,"lat":latest_check.response_ms,"cpu":latest_tel.cpu if latest_tel else None,"mem":latest_tel.memory if latest_tel else None,"disk":latest_tel.disk if latest_tel else None,"network_in":latest_tel.network_in if latest_tel else None,"network_out":latest_tel.network_out if latest_tel else None,"req":latest_app.requests_per_min if latest_app else None,"e4":0,"e5":0,"app_e4":latest_app.http_4xx if latest_app else None,"app_e5":latest_app.http_5xx if latest_app else None,"exc":latest_app.exceptions if latest_app else None,"app_duration":latest_app.request_duration_ms if latest_app else None,"avail":100 if latest_check.success else 0,"status_code":latest_check.status_code,"success":latest_check.success})
            out.sort(key=lambda row: row["t"])
    return out
ML_FEATURES=["response_ms","success","status_code","cpu","memory","disk","network_in","network_out"]
def ml_feature_matrix(app_id:int,rows:list[Check],s:Session):
    since=datetime.now(timezone.utc)-timedelta(days=30)
    telemetry_rows=list(s.scalars(select(Telemetry).where(Telemetry.app_id==app_id,Telemetry.recorded_at>=since).order_by(Telemetry.recorded_at)))
    matrix=[]
    for check in rows:
        nearest=min(telemetry_rows,key=lambda x:abs((x.recorded_at.replace(tzinfo=timezone.utc)-check.checked_at.replace(tzinfo=timezone.utc)).total_seconds()),default=None)
        if nearest and abs((nearest.recorded_at.replace(tzinfo=timezone.utc)-check.checked_at.replace(tzinfo=timezone.utc)).total_seconds())>180:
            nearest=None
        matrix.append([float(check.response_ms),1.0 if check.success else 0.0,float(check.status_code or 0),
            nearest.cpu if nearest else None,nearest.memory if nearest else None,nearest.disk if nearest else None,
            nearest.network_in if nearest else None,nearest.network_out if nearest else None])
    return np.asarray(matrix,dtype=object)

def cloudcart_anomalies(app_id:int,user_id:int,s:Session):
    rows=list(s.scalars(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==app_id).order_by(ApplicationTelemetry.recorded_at).limit(5000)))
    if len(rows)<40:return []
    path=Path(__file__).resolve().parent/"model_artifacts"/f"user_{user_id}_app_{app_id}_cloudcart.joblib"
    path.parent.mkdir(exist_ok=True)
    artifact=joblib.load(path) if path.exists() else None
    matrix=np.asarray([[x.requests_per_min,x.request_duration_ms,x.exceptions,x.http_4xx,x.http_5xx,x.cpu_percent,x.memory_percent] for x in rows],dtype=object)
    if artifact is None:
        split=max(30,int(len(rows)*0.7));imputer=SimpleImputer(strategy="median",keep_empty_features=True);filled=imputer.fit_transform(matrix[:split]);scaler=StandardScaler();train=scaler.fit_transform(filled);model=IsolationForest(n_estimators=200,contamination=0.05,random_state=42);model.fit(train)
        artifact={"imputer":imputer,"scaler":scaler,"model":model,"trained_until":rows[split-1].recorded_at.isoformat(),"training_samples":split,"features":["requests_per_min","request_duration_ms","exceptions","http_4xx","http_5xx","cpu_percent","memory_percent"]};joblib.dump(artifact,path);candidates=rows[split:]
    else:
        cutoff=datetime.fromisoformat(artifact["trained_until"]);candidates=[x for x in rows if x.recorded_at.replace(tzinfo=timezone.utc)>cutoff.replace(tzinfo=timezone.utc)]
    if not candidates:return []
    vals=np.asarray([[x.requests_per_min,x.request_duration_ms,x.exceptions,x.http_4xx,x.http_5xx,x.cpu_percent,x.memory_percent] for x in candidates],dtype=object);trans=artifact["scaler"].transform(artifact["imputer"].transform(vals));labels=artifact["model"].predict(trans);scores=artifact["model"].decision_function(trans);out=[]
    for row,label,score in zip(candidates,labels,scores):
        if label==-1:out.append({"id":str(row.id),"app":str(app_id),"sev":"High" if score<-.15 else "Medium","metric":"CloudCart application telemetry","why":f"IsolationForest flagged unusual measured request/latency/error/resource telemetry (average latency {row.request_duration_ms or 0:.1f} ms). Anomaly candidate, not proof of an incident.","ts":int(row.recorded_at.replace(tzinfo=timezone.utc).timestamp()*1000)})
    return out[-30:]

@app.get("/applications/{app_id}/anomalies")
def anomalies(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    application=owned_app(app_id,u,s)
    if application.builtin_key=="cloudcart":return cloudcart_anomalies(app_id,u.id,s)
    rows=list(s.scalars(select(Check).where(Check.app_id==app_id).order_by(Check.checked_at).limit(5000)))
    # The model is trained on this app's real HTTP checks and persisted locally.
    if len(rows)<40:
        return []
    artifact_dir=Path(__file__).resolve().parent/"model_artifacts"
    artifact_dir.mkdir(exist_ok=True)
    artifact_path=artifact_dir/f"user_{u.id}_app_{app_id}.joblib"
    artifact=joblib.load(artifact_path) if artifact_path.exists() else None
    if artifact is None:
        values=ml_feature_matrix(app_id,rows,s)
        split=max(30,int(len(values)*0.7))
        imputer=SimpleImputer(strategy="median",keep_empty_features=True)
        filled=imputer.fit_transform(values[:split])
        scaler=StandardScaler(); x_train=scaler.fit_transform(filled)
        model=IsolationForest(n_estimators=200,contamination=0.05,random_state=42)
        model.fit(x_train)
        artifact={"imputer":imputer,"scaler":scaler,"model":model,"trained_until":rows[split-1].checked_at.isoformat(),"training_samples":split,"features":ML_FEATURES}
        joblib.dump(artifact,artifact_path)
        candidates=rows[split:]
    else:
        trained_until=datetime.fromisoformat(artifact["trained_until"])
        candidates=[x for x in rows if x.checked_at.replace(tzinfo=timezone.utc)>trained_until.replace(tzinfo=timezone.utc)]
    if not candidates:return []
    values=ml_feature_matrix(app_id,candidates,s)
    x_recent=artifact["scaler"].transform(artifact["imputer"].transform(values))
    labels=artifact["model"].predict(x_recent)
    scores=artifact["model"].decision_function(x_recent)
    output=[]
    for row,label,score in zip(candidates,labels,scores):
        if label==-1:
            sev="Critical" if not row.success else "High" if score < -0.15 else "Medium"
            output.append({"id":str(row.id),"app":str(app_id),"sev":sev,"metric":"HTTP response / availability","why":f"IsolationForest flagged an unusual real check (HTTP {row.status_code or 'no response'}, {row.response_ms:.0f} ms). This is an anomaly candidate, not proof of an incident.","ts":int(row.checked_at.replace(tzinfo=timezone.utc).timestamp()*1000)})
    return output[-30:]

def risk_for(app_id,minutes,s):
    application=s.get(Application,app_id)
    points=telemetry_internal(app_id,minutes,s)
    if not points:return {"pct":0,"category":"Low","minutes":minutes,"factors":[],"patterns":["No monitoring samples have been collected yet."],"action":"Wait for the first monitoring checks.","simulated":False,"points":[]}
    host_cpu=[p["agent_cpu"] for p in points if p.get("agent_cpu") is not None]
    host_memory=[p["agent_memory"] for p in points if p.get("agent_memory") is not None]
    has_host_metrics=bool(host_cpu or host_memory)
    resource_source="CloudGuard agent host" if has_host_metrics else "measured CloudCart process" if application and application.builtin_key=="cloudcart" else "agent-reported"
    recent=points[-max(1,len(points)//3):]; old=points[:max(1,len(points)//3)]
    factors=[]; patterns=[]
    for key,label,weight,threshold in [("resp","Response time",30,1.8),("e5","HTTP 5xx",20,1.0)]:
        x=np.mean([p[key] for p in old]); y=np.mean([p[key] for p in recent]); ratio=(y-x)/max(abs(x),1)
        score=min(1,max(0,ratio/threshold))*weight
        factors.append({"name":label,"weight":weight,"score":score,"detail":f"{ratio*100:.0f}% change"})
        if ratio>.5:patterns.append(f"{label} increased by {ratio*100:.0f}% compared with the earlier window.")
    old_avail=float(np.mean([p["avail"] for p in old])); recent_avail=float(np.mean([p["avail"] for p in recent]))
    avail_drop=max(0.0,old_avail-recent_avail)
    factors.append({"name":"Availability","weight":15,"score":min(1,avail_drop/50)*15,"detail":f"{avail_drop:.1f} percentage-point drop"})
    if avail_drop>1:patterns.append(f"Observed availability dropped by {avail_drop:.1f} percentage points.")
    cpu=host_cpu if host_cpu else [p["cpu"] for p in points if p["cpu"] is not None]
    mem=host_memory if host_memory else [p["mem"] for p in points if p["mem"] is not None]
    if cpu:
        now=float(np.mean(cpu[-max(1,len(cpu)//3):])); score=min(1,max(0,(now-70)/30))*20
        factors.append({"name":"CPU usage","weight":20,"score":score,"detail":f"{now:.1f}% current {resource_source}"})
        if now>=80:patterns.append(f"{resource_source.capitalize()} CPU is elevated at {now:.1f}%.")
    if mem:
        now=float(np.mean(mem[-max(1,len(mem)//3):])); score=min(1,max(0,(now-80)/20))*20
        factors.append({"name":"Memory usage","weight":15,"score":score,"detail":f"{now:.1f}% current {resource_source}"})
        if now>=90:patterns.append(f"{resource_source.capitalize()} memory is elevated at {now:.1f}%.")
    total_weight=sum(x["weight"] for x in factors)
    pct=round(min(100,100*sum(x["score"] for x in factors)/total_weight)) if total_weight else 0
    cat="Critical" if pct>=75 else "High" if pct>=50 else "Moderate" if pct>=25 else "Low"
    if not patterns:patterns=["No abnormal trend was identified in the available monitoring samples."]
    return {"pct":pct,"category":cat,"minutes":minutes,"factors":sorted(factors,key=lambda x:x["score"],reverse=True),"patterns":patterns,"action":"Review the highest contributing observed metric and correlate it with deployment and application logs." if pct>=25 else "Continue monitoring; no immediate action is indicated by current samples.","simulated":False,"points":points}
def telemetry_internal(app_id,minutes,s):
    since=datetime.now(timezone.utc)-timedelta(minutes=min(max(minutes,1),10080))
    application=s.get(Application,app_id)
    if application and application.builtin_key=="cloudcart":
        rows=list(s.scalars(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==app_id,ApplicationTelemetry.recorded_at>=since).order_by(ApplicationTelemetry.recorded_at)))
        host_rows=list(s.scalars(select(Telemetry).where(Telemetry.app_id==app_id,Telemetry.recorded_at>=since).order_by(Telemetry.recorded_at)))
        result=[]
        for x in rows:
            stamp=x.recorded_at.replace(tzinfo=timezone.utc)
            host=min(host_rows,key=lambda h:abs((h.recorded_at.replace(tzinfo=timezone.utc)-stamp).total_seconds()),default=None)
            if host and abs((host.recorded_at.replace(tzinfo=timezone.utc)-stamp).total_seconds())>180: host=None
            result.append({"t":int(stamp.timestamp()*1000),"resp":x.request_duration_ms or 0,"lat":x.request_duration_ms or 0,"cpu":host.cpu if host and host.cpu is not None else x.cpu_percent,"mem":host.memory if host and host.memory is not None else x.memory_percent,"agent_cpu":host.cpu if host else None,"agent_memory":host.memory if host else None,"process_cpu":x.cpu_percent,"process_memory":x.memory_percent,"req":x.requests_per_min,"e4":x.http_4xx or 0,"e5":x.http_5xx or 0,"exc":x.exceptions,"avail":0 if (x.http_5xx or 0)>0 else 100})
        return result
    checks=list(s.scalars(select(Check).where(Check.app_id==app_id,Check.checked_at>=since).order_by(Check.checked_at)))
    tel=list(s.scalars(select(Telemetry).where(Telemetry.app_id==app_id,Telemetry.recorded_at>=since).order_by(Telemetry.recorded_at)))
    result=[]
    for c in checks:
        nearest=min(tel,key=lambda x:abs((x.recorded_at.replace(tzinfo=timezone.utc)-c.checked_at.replace(tzinfo=timezone.utc)).total_seconds()),default=None)
        if nearest and abs((nearest.recorded_at.replace(tzinfo=timezone.utc)-c.checked_at.replace(tzinfo=timezone.utc)).total_seconds())>180: nearest=None
        result.append({"t":int(c.checked_at.replace(tzinfo=timezone.utc).timestamp()*1000),"resp":c.response_ms,"lat":c.response_ms,"cpu":nearest.cpu if nearest else None,"mem":nearest.memory if nearest else None,"req":nearest.requests_per_min if nearest and nearest.requests_per_min is not None else None,"e4":1 if c.status_code and 400<=c.status_code<500 else 0,"e5":1 if c.status_code and c.status_code>=500 else 0,"exc":nearest.exceptions if nearest and nearest.exceptions is not None else None,"avail":100 if c.success else 0})
    return result
@app.get("/applications/{app_id}/cep")
def cep(app_id:int,minutes:int=60,u:User=Depends(current_user),s:Session=Depends(db)):
    owned_app(app_id,u,s);return risk_for(app_id,minutes,s)
@app.get("/alerts")
def alerts(u:User=Depends(current_user),s:Session=Depends(db)):
    ids=list(s.scalars(select(Application.id).where(Application.owner_id==u.id)))
    rows=list(s.scalars(select(Alert).where(Alert.app_id.in_(ids)).order_by(desc(Alert.created_at)).limit(200))) if ids else []
    return [{"id":str(x.id),"title":x.title,"sev":x.severity,"app":str(x.app_id),"desc":x.description,"ts":int(x.created_at.replace(tzinfo=timezone.utc).timestamp()*1000),"metric":x.metric,"status":x.status} for x in rows]
@app.post("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    x=s.get(Alert,alert_id)
    if not x or not s.get(Application,x.app_id) or s.get(Application,x.app_id).owner_id!=u.id:raise HTTPException(404,"Alert not found")
    x.status="Resolved";s.commit();return {"ok":True}
@app.post("/applications/{app_id}/agent/token")
def create_agent_token(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); now=datetime.now(timezone.utc)
    agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
    if agent and not agent.revoked_at and (not agent.token_expires_at or agent.token_expires_at.replace(tzinfo=timezone.utc)>now):
        connected=bool(agent.last_seen and (now-agent.last_seen.replace(tzinfo=timezone.utc)).total_seconds()<180)
        return {"agent_token":None,"expires_at":agent.token_expires_at.isoformat() if agent.token_expires_at else None,"status":"connected" if connected else ("pending" if not agent.last_seen else "disconnected"),"already_installed":True,"install":"An active token already exists. Use Rotate Agent Token only if the existing token is lost or compromised."}
    raw=secrets.token_urlsafe(32); digest=hashlib.sha256((raw+settings.agent_token_pepper).encode()).hexdigest(); expires=now+timedelta(days=30)
    if agent:
        agent.token_hash=digest; agent.token_expires_at=expires; agent.revoked_at=None; agent.last_seen=None
    else:s.add(Agent(app_id=a.id,token_hash=digest,token_expires_at=expires))
    s.commit();return {"agent_token":raw,"expires_at":expires.isoformat(),"install":"Set CLOUDGUARD_URL and CLOUDGUARD_TOKEN in the monitored environment. This token is shown only once."}

@app.post("/applications/{app_id}/agent/token/rotate")
def rotate_agent_token(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); raw=secrets.token_urlsafe(32); digest=hashlib.sha256((raw+settings.agent_token_pepper).encode()).hexdigest(); expires=datetime.now(timezone.utc)+timedelta(days=30)
    agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
    if agent: agent.token_hash=digest; agent.token_expires_at=expires; agent.revoked_at=None; agent.last_seen=None
    else: s.add(Agent(app_id=a.id,token_hash=digest,token_expires_at=expires))
    s.commit(); return {"agent_token":raw,"expires_at":expires.isoformat(),"rotated":True,"install":"The previous token is invalid. Store this replacement as a secret."}
@app.get("/applications/{app_id}/agent/status")
def agent_status(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
    if not agent:return {"status":"not_installed","last_seen":None,"expires_at":None}
    now=datetime.now(timezone.utc); seen=agent.last_seen.replace(tzinfo=timezone.utc) if agent.last_seen else None
    state="authentication_failed" if agent.revoked_at or (agent.token_expires_at and agent.token_expires_at.replace(tzinfo=timezone.utc)<=now) else ("connected" if seen and (now-seen).total_seconds()<180 else ("pending" if not seen else "disconnected"))
    return {"status":state,"last_seen":agent.last_seen.isoformat() if agent.last_seen else None,"expires_at":agent.token_expires_at.isoformat() if agent.token_expires_at else None}

@app.post("/applications/{app_id}/agent/revoke")
def revoke_agent(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
    if agent: agent.revoked_at=datetime.now(timezone.utc); s.commit()
    return {"revoked":True}

@app.post("/applications/{app_id}/instrumentation/token")
def create_instrumentation_token(app_id:int,runtime:Optional[str]=None,framework:Optional[str]=None,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); raw=secrets.token_urlsafe(32); digest=hashlib.sha256((raw+settings.agent_token_pepper).encode()).hexdigest(); now=datetime.now(timezone.utc)
    cred=s.scalar(select(InstrumentationCredential).where(InstrumentationCredential.app_id==a.id))
    if cred: cred.token_hash=digest; cred.runtime=runtime; cred.framework=framework; cred.revoked_at=None; cred.last_seen=None
    else: s.add(InstrumentationCredential(app_id=a.id,token_hash=digest,runtime=runtime,framework=framework))
    s.commit()
    return {"instrumentation_token":raw,"runtime":runtime,"framework":framework,"install":"Use this token only in the monitored application. It is shown once."}

@app.post("/applications/{app_id}/instrumentation/revoke")
def revoke_instrumentation(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); cred=s.scalar(select(InstrumentationCredential).where(InstrumentationCredential.app_id==a.id))
    if cred: cred.revoked_at=datetime.now(timezone.utc); s.commit()
    return {"revoked":True}

@app.get("/applications/{app_id}/instrumentation/status")
def instrumentation_status(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s); cred=s.scalar(select(InstrumentationCredential).where(InstrumentationCredential.app_id==a.id))
    if not cred: return {"status":"not_configured","runtime":None,"framework":None,"last_telemetry":None}
    last=s.scalar(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==a.id).order_by(desc(ApplicationTelemetry.recorded_at)).limit(1)); now=datetime.now(timezone.utc)
    fresh=bool(last and (now-last.recorded_at.replace(tzinfo=timezone.utc)).total_seconds()<=180)
    status_value="revoked" if cred.revoked_at else "connected" if fresh else "configured"
    return {"status":status_value,"runtime":cred.runtime,"framework":cred.framework,"last_telemetry":last.recorded_at.isoformat() if last else None}

def instrumentation_credential(raw:str,s:Session):
    digest=hashlib.sha256((raw+settings.agent_token_pepper).encode()).hexdigest()
    cred=s.scalar(select(InstrumentationCredential).where(InstrumentationCredential.token_hash==digest))
    if not cred or cred.revoked_at: raise HTTPException(401,"Invalid or revoked instrumentation credential")
    return cred

def store_application_metric(data:ApplicationMetric,cred:InstrumentationCredential,s:Session):
    row=ApplicationTelemetry(app_id=cred.app_id,recorded_at=data.recorded_at or datetime.now(timezone.utc),**data.model_dump(exclude={"recorded_at"}))
    s.add(row); cred.last_seen=datetime.now(timezone.utc); s.commit(); return row

@app.post("/application/telemetry",status_code=202)
def receive_application_telemetry(data:ApplicationMetric,authorization:Optional[str]=Header(default=None),s:Session=Depends(db)):
    raw=authorization.removeprefix("Bearer ").strip() if authorization else ""
    cred=instrumentation_credential(raw,s); store_application_metric(data,cred,s)
    return {"accepted":True,"source":"application","application_id":cred.app_id}

async def decode_otlp_metric(request:Request)->ApplicationMetric:
    raw=await request.body(); content_type=request.headers.get("content-type","")
    if "json" in content_type or not raw.startswith(b"\x0a"):
        try: return ApplicationMetric.model_validate(json.loads(raw or b"{}"))
        except Exception as exc: raise HTTPException(422,"Invalid OTLP JSON metrics payload") from exc
    try:
        from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
        msg=ExportMetricsServiceRequest(); msg.ParseFromString(raw); values={}
        for resource in msg.resource_metrics:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    data=metric.sum if metric.HasField("sum") else metric.gauge if metric.HasField("gauge") else None
                    if not data or not data.data_points: continue
                    point=data.data_points[-1]; value=float(point.as_double if point.HasField("as_double") else point.as_int)
                    name=metric.name.lower()
                    if "exception" in name: values["exceptions"]=int(value)
                    elif "duration" in name or "latency" in name: values["request_duration_ms"]=value
                    elif "4xx" in name: values["http_4xx"]=int(value)
                    elif "5xx" in name: values["http_5xx"]=int(value)
                    elif "request" in name: values["requests_per_min"]=value
        return ApplicationMetric.model_validate(values)
    except Exception as exc: raise HTTPException(422,"Invalid OTLP protobuf metrics payload") from exc

def persist_otlp_payload(signal:str,body:bytes,content_type:str,cred:InstrumentationCredential,s:Session):
    if not body:raise HTTPException(422,"Empty OTLP payload")
    if len(body)>1_048_576:raise HTTPException(413,"OTLP payload exceeds the 1 MiB ingestion limit")
    row=TelemetrySignal(app_id=cred.app_id,signal=signal,received_at=datetime.now(timezone.utc),content_type=content_type[:120],payload_b64=base64.b64encode(body).decode("ascii"))
    s.add(row);cred.last_seen=datetime.now(timezone.utc);s.commit();return row

@app.post("/v1/metrics",status_code=202)
async def receive_otlp_metrics(request:Request,authorization:Optional[str]=Header(default=None),s:Session=Depends(db)):
    raw=authorization.removeprefix("Bearer ").strip() if authorization else ""
    cred=instrumentation_credential(raw,s);body=await request.body();data=await decode_otlp_metric(request);store_application_metric(data,cred,s);persist_otlp_payload("metrics",body,request.headers.get("content-type","application/octet-stream"),cred,s)
    return {"accepted":True,"persisted":True,"protocol":"otlp-http","signal":"metrics"}

@app.post("/v1/logs",status_code=202)
async def receive_otlp_logs(request:Request,authorization:Optional[str]=Header(default=None),s:Session=Depends(db)):
    raw=authorization.removeprefix("Bearer ").strip() if authorization else ""
    cred=instrumentation_credential(raw,s);row=persist_otlp_payload("logs",await request.body(),request.headers.get("content-type","application/octet-stream"),cred,s)
    return {"accepted":True,"persisted":True,"signal":"logs","record_id":row.id}

@app.post("/v1/traces",status_code=202)
async def receive_otlp_traces(request:Request,authorization:Optional[str]=Header(default=None),s:Session=Depends(db)):
    raw=authorization.removeprefix("Bearer ").strip() if authorization else ""
    cred=instrumentation_credential(raw,s);row=persist_otlp_payload("traces",await request.body(),request.headers.get("content-type","application/octet-stream"),cred,s)
    return {"accepted":True,"persisted":True,"signal":"traces","record_id":row.id}

@app.get("/applications/{app_id}/otel/{signal}")
def list_persisted_otel_signal(app_id:int,signal:str,limit:int=50,u:User=Depends(current_user),s:Session=Depends(db)):
    owned_app(app_id,u,s)
    if signal not in {"metrics","logs","traces"}:raise HTTPException(422,"Unsupported signal")
    rows=list(s.scalars(select(TelemetrySignal).where(TelemetrySignal.app_id==app_id,TelemetrySignal.signal==signal).order_by(desc(TelemetrySignal.received_at)).limit(min(max(limit,1),200))))
    return [{"id":r.id,"signal":r.signal,"received_at":r.received_at.isoformat(),"content_type":r.content_type,"payload_bytes":len(base64.b64decode(r.payload_b64)),"persisted":True} for r in rows]

CLOUDCART_EVENTS={"session.started","catalog.loaded","catalog.filtered","product.search","product.viewed","cart.add","cart.viewed","cart.quantity_changed","cart.item_removed","checkout.started","payment.attempted","checkout.completed","order.completed","checkout.failed","checkout.validation_failed"}

@app.post("/applications/{app_id}/cloudcart/events",status_code=202)
def ingest_cloudcart_event(app_id:int,data:CloudCartEventIn,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s)
    if a.builtin_key!="cloudcart":raise HTTPException(404,"CloudCart application not found")
    if data.event not in CLOUDCART_EVENTS:raise HTTPException(422,"Unsupported CloudCart event")
    if len(json.dumps(data.attributes,ensure_ascii=False))>2000:raise HTTPException(422,"Event attributes are too large")
    if any(any(term in key.lower() for term in ("email","name","address","phone","card","password")) for key in data.attributes):raise HTTPException(422,"Sensitive customer attributes are not accepted")
    # Omit potentially sensitive free text on search/payment events; the event type and aggregate metrics remain useful.
    detail=None if data.event in {"product.search","payment.attempted","checkout.validation_failed"} else data.detail
    event=CloudCartEvent(app_id=a.id,event_id=data.event_id,event_name=data.event,recorded_at=datetime.now(timezone.utc),session_id=data.session_id,request_id=data.request_id,trace_id=data.trace_id,detail=detail,value=data.value,attributes=json.dumps(data.attributes,ensure_ascii=False,separators=(",",":")))
    s.add(event)
    try:s.flush()
    except IntegrityError:
        s.rollback()
        return {"accepted":True,"duplicate":True,"application_id":a.id,"event_id":data.event_id}
    try:
        from cloudcart.app.main import metrics_snapshot
        metrics=metrics_snapshot()
    except Exception:
        metrics={}
    s.add(ApplicationTelemetry(app_id=a.id,recorded_at=event.recorded_at,requests_per_min=metrics.get("requests_per_min"),exceptions=metrics.get("http_5xx"),request_duration_ms=metrics.get("average_latency_ms"),http_4xx=metrics.get("http_4xx"),http_5xx=metrics.get("http_5xx"),endpoint="cloudcart.shopping",runtime="python",framework="fastapi",source="cloudcart",cpu_percent=metrics.get("cpu_percent"),memory_percent=metrics.get("memory_percent"),status_codes=json.dumps(metrics.get("status_codes",{}),separators=(",",":"))))
    observed_5xx=int(metrics.get("http_5xx") or 0)
    if observed_5xx:create_alert(s,a,"CloudCart HTTP server errors detected","High","HTTP 5xx",f"CloudCart measured {observed_5xx} HTTP 5xx responses in the rolling 60-second window.","cloudcart-http5xx")
    else:
        active=s.scalar(select(Alert).where(Alert.app_id==a.id,Alert.fingerprint=="cloudcart-http5xx",Alert.status=="Open"))
        if active:active.status="Resolved"
    for key,limit,fp,label in [("cpu_percent",85,"cloudcart-cpu","CPU usage"),("memory_percent",90,"cloudcart-memory","Memory usage")]:
        value=metrics.get(key);active=s.scalar(select(Alert).where(Alert.app_id==a.id,Alert.fingerprint==fp,Alert.status=="Open"))
        if value is not None and value>=limit:create_alert(s,a,f"High CloudCart process {label.lower()} detected","High",label,f"CloudCart process metrics measured {value:.1f}% (threshold {limit}%).",fp)
        elif active:active.status="Resolved"
    s.commit()
    return {"accepted":True,"duplicate":False,"application_id":a.id,"event_id":data.event_id,"recorded_at":event.recorded_at.isoformat()}

@app.get("/applications/{app_id}/cloudcart/events")
def list_cloudcart_events(app_id:int,limit:int=100,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s)
    if a.builtin_key!="cloudcart":raise HTTPException(404,"CloudCart application not found")
    limit=min(max(limit,1),500)
    rows=list(s.scalars(select(CloudCartEvent).where(CloudCartEvent.app_id==a.id).order_by(desc(CloudCartEvent.recorded_at)).limit(limit)))
    return [{"event_id":x.event_id,"event":x.event_name,"at":x.recorded_at.isoformat(),"session_id":x.session_id,"request_id":x.request_id,"trace_id":x.trace_id,"detail":x.detail,"value":x.value,"attributes":json.loads(x.attributes or "{}")} for x in rows]

@app.get("/applications/{app_id}/cloudcart/overview")
def cloudcart_overview(app_id:int,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s)
    if a.builtin_key!="cloudcart":raise HTTPException(404,"CloudCart application not found")
    grouped=s.execute(select(CloudCartEvent.event_name,func.count(CloudCartEvent.id)).where(CloudCartEvent.app_id==a.id).group_by(CloudCartEvent.event_name)).all()
    counts={name:int(count) for name,count in grouped}
    event_total=int(s.scalar(select(func.count(CloudCartEvent.id)).where(CloudCartEvent.app_id==a.id)) or 0)
    last=s.scalar(select(CloudCartEvent.recorded_at).where(CloudCartEvent.app_id==a.id).order_by(desc(CloudCartEvent.recorded_at)).limit(1))
    samples=list(s.scalars(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==a.id).order_by(desc(ApplicationTelemetry.recorded_at)).limit(120)))
    host_samples=list(s.scalars(select(Telemetry).where(Telemetry.app_id==a.id).order_by(desc(Telemetry.recorded_at)).limit(120)))
    agent=s.scalar(select(Agent).where(Agent.app_id==a.id))
    sample_total=int(s.scalar(select(func.count(ApplicationTelemetry.id)).where(ApplicationTelemetry.app_id==a.id)) or 0)
    now=datetime.now(timezone.utc)
    if not agent: agent_state="not_installed"
    elif agent.revoked_at or (agent.token_expires_at and agent.token_expires_at.replace(tzinfo=timezone.utc)<=now): agent_state="authentication_failed"
    elif not agent.last_seen: agent_state="pending"
    elif (now-agent.last_seen.replace(tzinfo=timezone.utc)).total_seconds()<180: agent_state="connected"
    else: agent_state="disconnected"
    latest_host=host_samples[0] if host_samples else None
    agent_summary={"status":agent_state,"last_seen":agent.last_seen.isoformat() if agent and agent.last_seen else None,"cpu":latest_host.cpu if latest_host else None,"memory":latest_host.memory if latest_host else None,"disk":latest_host.disk if latest_host else None,"network_in":latest_host.network_in if latest_host else None,"network_out":latest_host.network_out if latest_host else None,"disk_read":latest_host.disk_read if latest_host else None,"disk_write":latest_host.disk_write if latest_host else None,"uptime":latest_host.uptime if latest_host else None,"host_info":latest_host.host_info if latest_host else None}
    try:
        from cloudcart.app.main import metrics_snapshot,service_health
        runtime=metrics_snapshot();service=service_health()
    except Exception:
        runtime={};service={"status":"unavailable"}
    metric_points=[]
    for x in reversed(samples):
        stamp=x.recorded_at.replace(tzinfo=timezone.utc)
        host=min(host_samples,key=lambda h:abs((h.recorded_at.replace(tzinfo=timezone.utc)-stamp).total_seconds()),default=None)
        if host and abs((host.recorded_at.replace(tzinfo=timezone.utc)-stamp).total_seconds())>180: host=None
        metric_points.append({"t":int(stamp.timestamp()*1000),"requests_per_min":x.requests_per_min,"latency_ms":x.request_duration_ms,"http_4xx":x.http_4xx,"http_5xx":x.http_5xx,"cpu_percent":x.cpu_percent,"memory_percent":x.memory_percent,"agent_cpu":host.cpu if host else None,"agent_memory":host.memory if host else None,"agent_disk":host.disk if host else None,"agent_network_in":host.network_in if host else None,"agent_network_out":host.network_out if host else None,"status_codes":json.loads(x.status_codes or "{}")} )
    return {"application_id":a.id,"name":a.name,"service_status":"connected" if service.get("status")=="ok" else "disconnected","health":"healthy" if service.get("status")=="ok" else "critical","telemetry_status":"connected" if last and (now-last.replace(tzinfo=timezone.utc)).total_seconds()<180 else "waiting_for_telemetry","last_telemetry":last.isoformat() if last else None,"total_events":event_total,"successful_orders":counts.get("order.completed",0),"checkout_attempts":counts.get("checkout.started",0),"cart_additions":counts.get("cart.add",0),"cart_removals":counts.get("cart.item_removed",0),"products_viewed":counts.get("product.viewed",0),"conversion_rate":round(100*counts.get("order.completed",0)/max(counts.get("checkout.started",0),1),1) if counts.get("checkout.started",0) else 0,"event_counts":counts,"telemetry_samples":sample_total,"runtime":runtime,"agent":agent_summary,"metrics":metric_points}

@app.post("/agent/telemetry",status_code=202)
def receive_telemetry(data:AgentMetric,authorization:Optional[str]=Header(default=None),s:Session=Depends(db)):
    import hashlib
    raw=authorization.removeprefix("Bearer ").strip() if authorization else ""
    digest=hashlib.sha256((raw+settings.agent_token_pepper).encode()).hexdigest()
    agent=s.scalar(select(Agent).where(Agent.token_hash==digest))
    now=datetime.now(timezone.utc)
    if not agent or agent.revoked_at or (agent.token_expires_at and agent.token_expires_at.replace(tzinfo=timezone.utc) <= now):
        raise HTTPException(401,"Invalid, expired or revoked agent token")
    agent.last_seen=now
    s.add(Telemetry(app_id=agent.app_id,recorded_at=datetime.now(timezone.utc),**data.model_dump()))
    s.commit()
    monitored=s.get(Application,agent.app_id)
    for metric,value,limit in [("CPU usage",data.cpu,85),("Memory usage",data.memory,90),("Disk usage",data.disk,90)]:
        if value is not None and value>=limit:
            create_alert(s,monitored,f"High {metric} detected","High",metric,f"Agent reported {value:.1f}% {metric.lower()} (threshold {limit}%).",metric.lower().replace(" ","-"))
    disconnected=s.scalar(select(Alert).where(Alert.app_id==agent.app_id,Alert.fingerprint=="agent-disconnected",Alert.status=="Open"))
    if disconnected: disconnected.status="Resolved"; s.commit()
    return {"accepted":True}
@app.post("/applications/{app_id}/assistant")
def assistant(app_id:int,data:ChatIn,u:User=Depends(current_user),s:Session=Depends(db)):
    a=owned_app(app_id,u,s);r=risk_for(app_id,60,s)
    q=data.question.lower(); pts=r["points"]
    avg_resp=sum(x["resp"] for x in pts)/len(pts) if pts else None
    cpus=[x["cpu"] for x in pts if x["cpu"] is not None]
    if any(w in q for w in ["cpu","ram","memory","disk"]):
        host_cpus=[x.get("agent_cpu") for x in pts if x.get("agent_cpu") is not None]
        host_mems=[x.get("agent_memory") for x in pts if x.get("agent_memory") is not None]
        latest_host=s.scalar(select(Telemetry).where(Telemetry.app_id==a.id).order_by(desc(Telemetry.recorded_at)).limit(1)) if a.builtin_key=="cloudcart" else None
        if latest_host and latest_host.recorded_at.replace(tzinfo=timezone.utc)>=datetime.now(timezone.utc)-timedelta(minutes=60):
            age=int((datetime.now(timezone.utc)-latest_host.recorded_at.replace(tzinfo=timezone.utc)).total_seconds())
            cpu_text=f"CPU {latest_host.cpu:.1f}%";mem_text=f"memory {latest_host.memory:.1f}%";disk_text=f", disk {latest_host.disk:.1f}%" if latest_host.disk is not None else ""
            freshness="current" if age<180 else f"last reported {age}s ago"
            msg=f"CloudGuard agent host metrics for {a.name} ({freshness}): {cpu_text}, {mem_text}{disk_text}."
        elif host_cpus or host_mems:
            cpu_text=f"CPU {host_cpus[-1]:.1f}%" if host_cpus else "CPU unavailable"
            mem_text=f"memory {host_mems[-1]:.1f}%" if host_mems else "memory unavailable"
            msg=f"Latest CloudGuard agent-reported host metrics for {a.name}: {cpu_text}, {mem_text}."
        elif cpus:
            source="measured CloudCart process" if a.builtin_key=="cloudcart" else "agent-reported"
            msg=f"Latest available {source} CPU is {cpus[-1]:.1f}% and memory is {next((x['mem'] for x in reversed(pts) if x['mem'] is not None),0):.1f}%."
        else: msg="Host metrics are unavailable until the CloudGuard agent is installed and sends its first heartbeat."
    elif any(w in q for w in ["slow","latency","response"]):
        msg=f"Measured average HTTP response time over the available 60-minute window is {avg_resp:.0f} ms." if avg_resp is not None else "No HTTP monitoring samples are available yet."
    elif "risk" in q or "cep" in q:msg=f"Observed-data risk score is {r['pct']}% ({r['category']}). " + " ".join(r["patterns"])
    elif "health" in q or "status" in q:msg=f"{a.name} currently has {len(pts)} recorded checks. Latest result: {'online' if pts and pts[-1]['avail']==100 else 'not confirmed online'}."
    else:msg=f"For {a.name}, the current observed risk is {r['pct']}% ({r['category']}). " + " ".join(r["patterns"]) + " " + r["action"]
    return {"text":msg,"sample":False}

# Adaptive UI compatibility: these endpoints report no learned rules until sufficient per-app history exists.
@app.get("/adaptive/status")
def adaptive_status(u:User=Depends(current_user),s:Session=Depends(db)):
    artifact_dir=Path(__file__).resolve().parent/"model_artifacts"
    artifacts=list(artifact_dir.glob(f"user_{u.id}_app_*.joblib")) if artifact_dir.exists() else []
    sample_count=0; trained_at=None
    for path in artifacts:
        try:
            item=joblib.load(path); sample_count+=int(item.get("training_samples",0))
            stamp=path.stat().st_mtime
            trained_at=max(trained_at or 0,int(stamp*1000))
        except Exception: log.exception("Could not read model metadata: %s",path)
    return {"engine":"Per-application IsolationForest","learning":f"{len(artifacts)} model(s) trained" if artifacts else "Collecting real telemetry","lastTraining":trained_at,"totalRules":0,"autoRules":0,"pending":0,"confidence":None,"lastAdaptation":None,"samples":sample_count,"anomalies":0,"rulesUpdated":0,"newRules":0,"progress":100 if artifacts else 0}
@app.get("/adaptive/rules")
def adaptive_rules(u:User=Depends(current_user)):return []
@app.get("/adaptive/recommendations")
def adaptive_recs(u:User=Depends(current_user)):return []
@app.get("/adaptive/thresholds")
def adaptive_thresholds(u:User=Depends(current_user),s:Session=Depends(db),rule_id:Optional[str]=None,minutes:int=60,app_id:Optional[int]=None):
    return {"points":[],"previous":None,"current":None,"recommended":None}
@app.post("/adaptive/train")
def train_model(u:User=Depends(current_user),s:Session=Depends(db)):
    ids=list(s.scalars(select(Application.id).where(Application.owner_id==u.id)))
    reports=[]
    artifact_dir=Path(__file__).resolve().parent/"model_artifacts"; artifact_dir.mkdir(exist_ok=True)
    for aid in ids:
        application=s.get(Application,aid)
        if application and application.builtin_key=="cloudcart":
            samples=list(s.scalars(select(ApplicationTelemetry).where(ApplicationTelemetry.app_id==aid).order_by(ApplicationTelemetry.recorded_at).limit(5000)))
            if len(samples)<40:reports.append({"app_id":aid,"status":"insufficient_data","samples":len(samples),"minimum":40,"signal":"CloudCart application telemetry"});continue
            matrix=np.asarray([[x.requests_per_min,x.request_duration_ms,x.exceptions,x.http_4xx,x.http_5xx,x.cpu_percent,x.memory_percent] for x in samples],dtype=object);split=max(30,int(len(matrix)*0.7));imputer=SimpleImputer(strategy="median",keep_empty_features=True);filled=imputer.fit_transform(matrix[:split]);scaler=StandardScaler();train=scaler.fit_transform(filled);model=IsolationForest(n_estimators=200,contamination=0.05,random_state=42);model.fit(train);artifact={"imputer":imputer,"scaler":scaler,"model":model,"trained_until":samples[split-1].recorded_at.isoformat(),"training_samples":split,"features":["requests_per_min","request_duration_ms","exceptions","http_4xx","http_5xx","cpu_percent","memory_percent"]};joblib.dump(artifact,artifact_dir/f"user_{u.id}_app_{aid}_cloudcart.joblib");holdout=scaler.transform(imputer.transform(matrix[split:]));reports.append({"app_id":aid,"status":"trained","samples":len(samples),"training_samples":split,"holdout_samples":len(samples)-split,"features":artifact["features"],"training_method":"existing per-application IsolationForest on persisted CloudCart application telemetry","holdout_anomalies":int((model.predict(holdout)==-1).sum()),"artifact_persisted":True});continue
        rows=list(s.scalars(select(Check).where(Check.app_id==aid).order_by(Check.checked_at).limit(5000)))
        if len(rows)<40:
            reports.append({"app_id":aid,"status":"insufficient_data","samples":len(rows),"minimum":40});continue
        vals=ml_feature_matrix(aid,rows,s)
        split=max(30,int(len(vals)*0.7)); imputer=SimpleImputer(strategy="median",keep_empty_features=True)
        filled=imputer.fit_transform(vals[:split]); scaler=StandardScaler();x=scaler.fit_transform(filled)
        model=IsolationForest(n_estimators=200,contamination=0.05,random_state=42);model.fit(x)
        artifact={"imputer":imputer,"scaler":scaler,"model":model,"trained_until":rows[split-1].checked_at.isoformat(),"training_samples":split,"features":ML_FEATURES}
        joblib.dump(artifact,artifact_dir/f"user_{u.id}_app_{aid}.joblib")
        holdout=scaler.transform(imputer.transform(vals[split:])); anomalies=int((model.predict(holdout)==-1).sum())
        reports.append({"app_id":aid,"status":"trained","samples":len(rows),"training_samples":split,"holdout_samples":len(rows)-split,"features":artifact["features"],"training_method":"per-application unsupervised IsolationForest","holdout_anomalies":anomalies,"artifact_persisted":True})
    return {"reports":reports,"note":"Each model is trained on persisted real HTTP checks and nearby agent metrics when available. At least 40 checks are required; new checks after the training cutoff are scored."}
@app.post("/adaptive/analyze")
def analyze(u:User=Depends(current_user),s:Session=Depends(db)):
    ids=list(s.scalars(select(Application.id).where(Application.owner_id==u.id)))
    return {"analyzed_applications":len(ids),"results":[{"app_id":i,**risk_for(i,60,s)} for i in ids]}

# CloudCart is an internal same-origin ASGI subapplication; no iframe or second user-facing service.
from cloudcart.app.main import app as cloudcart_app
app.mount("/cloudcart",cloudcart_app,name="cloudcart")

# Native deep link uses the existing authenticated dashboard shell.
@app.get("/applications/cloudcart")
def cloudcart_dashboard_route():
    return FileResponse(FRONTEND_DIR/"dashboard.html")

# Serve the preserved static frontend from the same origin as the API.
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"
@app.get("/agent-assets/{runtime}/{filename}")
def agent_asset(runtime:str,filename:str):
    allowed={"python":{"agent.py","requirements.txt","cloudguard_launcher.pyw"},"node":{"agent.js","package.json"}}
    if runtime not in allowed or filename not in allowed[runtime]: raise HTTPException(404,"Agent asset not found")
    path=AGENTS_DIR/runtime/filename
    if not path.is_file(): raise HTTPException(404,"Agent asset not found")
    return FileResponse(path)
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
