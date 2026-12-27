import asyncio
from collections import deque
from contextlib import asynccontextmanager
import hmac
import os
import time
import uuid
import structlog
from prometheus_client import Counter, Gauge, generate_latest, CONTENT_TYPE_LATEST
from sqlalchemy import text
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from db.session import AsyncSessionLocal
from routers import livekit_token, voice_upload, omnichannel, personas, chat, spotify_status, tts, voice_status, email, photos, notion, internal, jobs, voice_studio, songs, avatars, memories, takeover, ingest, flywheel, consent, killswitch, billing, interview, analytics, device_auth, privacy, assets3d, postcards, stages, pulse
from services.dead_letter import prune_dead_letters, replay_due_dead_letters
from services.env import extract_client_ip, get_env_name, is_production
from services.redis_cache import shared_redis
from services.telemetry import current_request_id, telemetry

structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(),
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()

async def _axiom_flush_loop() -> None:
    while True:
        await asyncio.sleep(15.0)
        try:
            await telemetry.flush_once()
        except Exception:
            pass


async def _dlq_worker_loop() -> None:
    last_prune = 0.0
    interval_s = max(10.0, float(os.environ.get("DLQ_WORKER_INTERVAL_S", "60") or "60"))
    while True:
        await asyncio.sleep(interval_s)
        try:
            acquired = await shared_redis.acquire_lock("dlq:worker:leader", ttl_s=55)
            if not acquired:
                continue
            async with AsyncSessionLocal() as db:
                await replay_due_dead_letters(db, limit=20)
                now = time.monotonic()
                if now - last_prune >= 86_400.0:
                    await prune_dead_letters(db, resolved_days=30, abandoned_days=90)
                    last_prune = now
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("dlq_worker_tick_failed", error=type(exc).__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    flush_task: asyncio.Task[None] | None = None
    dlq_task: asyncio.Task[None] | None = None
    if os.environ.get("AXIOM_TOKEN", "").strip():
        telemetry.emit_log({
            "event": "backend_startup",
            "service": "parame-backend",
            "environment": get_env_name(),
        })
        flush_task = asyncio.create_task(_axiom_flush_loop())
    if os.environ.get("DLQ_WORKER_ENABLED", "true").strip().lower() in ("1", "true", "yes"):
        dlq_task = asyncio.create_task(_dlq_worker_loop())
    try:
        yield
    finally:
        for task in (dlq_task, flush_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        if flush_task is not None:
            try:
                await telemetry.flush_once()
            except Exception:
                pass
        try:
            await shared_redis.aclose()
        except Exception:
            pass


app = FastAPI(
    title="ParaMe - Omnichannel AI Digital Twin & Persona API",
    description="Backend API Gateway & Real-Time WebRTC Media Token Provisioner",
    version="1.0.0",
    lifespan=lifespan,
)

REQUEST_COUNT = Counter("http_requests_total", "Total HTTP requests", ["method", "endpoint", "status"])
REQUEST_IN_PROGRESS = Gauge("http_requests_in_progress", "HTTP requests currently in progress", ["method", "endpoint"])

_RATE_LIMIT_BUCKETS: dict[str, deque[float]] = {}
_RATE_LIMIT_RPM = max(0, int(os.environ.get("API_RATE_LIMIT_RPM", "180") or "180"))
_RATE_LIMIT_EXEMPT = frozenset({"/", "/health", "/ready", "/metrics"})
_DISTRIBUTED_RL_PREFIXES = (
    "/api/twin/chat",
    "/api/songs",
    "/api/voice",
    "/api/billing",
    "/api/device/pair",
    "/api/livekit/token",
    "/api/privacy",
)


def _allow_ip_request(client_ip: str, now: float) -> bool:
    if _RATE_LIMIT_RPM <= 0:
        return True
    bucket = _RATE_LIMIT_BUCKETS.setdefault(client_ip, deque())
    cutoff = now - 60.0
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()
    if len(bucket) >= _RATE_LIMIT_RPM:
        return False
    bucket.append(now)
    # Prevent unbounded dict growth on long-running 1 GB VMs.
    if len(_RATE_LIMIT_BUCKETS) > 10_000:
        stale = [k for k, v in _RATE_LIMIT_BUCKETS.items() if not v or v[-1] <= cutoff]
        for k in stale:
            _RATE_LIMIT_BUCKETS.pop(k, None)
    return True


def _extract_client_ip(request: Request) -> str:
    """Resolve client IP safely without letting spoofed forwarding headers bypass rate limits."""
    return extract_client_ip(request)


async def _allow_distributed_request(client_ip: str, raw_path: str, method: str) -> bool:
    """Enforce fast local RPM limit everywhere plus atomic Redis limit on sensitive mutations."""
    if _RATE_LIMIT_RPM <= 0:
        return True
    if not _allow_ip_request(client_ip, time.time()):
        return False
    if (
        shared_redis.enabled
        and method in ("POST", "PUT", "PATCH", "DELETE")
        and any(raw_path.startswith(prefix) for prefix in _DISTRIBUTED_RL_PREFIXES)
    ):
        allowed = await shared_redis.incr_sliding_window(
            f"rl:ip:{client_ip}",
            limit=_RATE_LIMIT_RPM,
            window_s=60,
        )
        if not allowed:
            return False
    return True


@app.middleware("http")
async def log_requests(request: Request, call_next):
    method = request.method
    raw_path = request.url.path
    t0 = time.monotonic()
    req_id = (request.headers.get("x-request-id") or "").strip()[:64] or uuid.uuid4().hex
    request.state.request_id = req_id
    ctx_token = current_request_id.set(req_id)
    client_ip = _extract_client_ip(request)

    if raw_path not in _RATE_LIMIT_EXEMPT and not await _allow_distributed_request(client_ip, raw_path, method):
        current_request_id.reset(ctx_token)
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded. Please retry shortly."},
            headers={"Retry-After": "60", "X-Request-ID": req_id},
        )

    # Use matched route template (available after routing) to bound Prometheus label cardinality.
    response = None
    in_prog_label = raw_path if raw_path in ("/", "/health", "/ready", "/metrics") else "route"
    REQUEST_IN_PROGRESS.labels(method, in_prog_label).inc()
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        route = request.scope.get("route")
        metric_endpoint = getattr(route, "path", None) or "unmatched"
        REQUEST_COUNT.labels(method, metric_endpoint, str(response.status_code)).inc()
        if raw_path not in _RATE_LIMIT_EXEMPT:
            telemetry.emit_log({
                "event": "http_request",
                "service": "parame-backend",
                "request_id": req_id,
                "method": method,
                "path": metric_endpoint,
                "status": response.status_code,
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
            })
        return response
    finally:
        current_request_id.reset(ctx_token)
        REQUEST_IN_PROGRESS.labels(method, in_prog_label).dec()

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    req_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex
    telemetry.emit_log({
        "event": "unhandled_exception",
        "service": "parame-backend",
        "request_id": req_id,
        "method": request.method,
        "path": request.url.path,
        "error_type": type(exc).__name__,
    })
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error.", "request_id": req_id},
        headers={"X-Request-ID": req_id},
    )


@app.get("/metrics")
async def metrics(request: Request):
    expected = os.environ.get("METRICS_AUTH_TOKEN", "").strip()
    if not expected:
        if is_production(fail_closed=False):
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    auth_header = (request.headers.get("authorization") or "").strip()
    bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    provided = (request.headers.get("x-metrics-token") or "").strip() or bearer
    if not provided or not hmac.compare_digest(provided, expected):
        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

def parse_cors_origins() -> list[str]:
    """Parse allowed CORS origins from env; never allow '*' with credentials."""
    raw = os.environ.get("CORS_ORIGINS", "")
    if raw.strip():
        candidates = raw.split(",")
    else:
        frontend_origin = os.environ.get("NEXT_PUBLIC_APP_URL", "http://localhost:3000").strip()
        candidates = [frontend_origin]
        if frontend_origin == "http://localhost:3000":
            candidates.append("http://localhost:3001")

    origins: list[str] = []
    for item in candidates:
        origin = item.strip()
        if not origin or origin == "*":
            continue
        if origin not in origins:
            origins.append(origin)
    return origins


allow_origins = parse_cors_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(livekit_token.router)
app.include_router(voice_upload.router)
app.include_router(omnichannel.router)
app.include_router(personas.router)
app.include_router(chat.router)
app.include_router(internal.router)
app.include_router(internal.public_metrics_router)
app.include_router(jobs.router)
app.include_router(jobs.internal_router)
app.include_router(spotify_status.router)
app.include_router(tts.router)
app.include_router(tts.voice_router)
app.include_router(voice_status.router)
app.include_router(voice_studio.router)
app.include_router(songs.router)
app.include_router(avatars.router)
app.include_router(device_auth.router)
app.include_router(memories.router)
app.include_router(takeover.router)
app.include_router(email.router)
app.include_router(photos.router)
app.include_router(notion.router)
app.include_router(ingest.router)
app.include_router(flywheel.router)
app.include_router(consent.router)
app.include_router(killswitch.router)
app.include_router(billing.router)
app.include_router(interview.router)
app.include_router(analytics.router)
app.include_router(privacy.router)
app.include_router(assets3d.router)
app.include_router(postcards.router)
app.include_router(stages.router)
app.include_router(pulse.router)

from mcp_server import mount_mcp_if_available
mount_mcp_if_available(app)

@app.get("/")
async def root():
    logger.info("health_check", service="parame")
    return {
        "status": "online",
        "service": "ParaMe Omnichannel Persona Engine",
        "docs": "/docs"
    }

@app.get("/health")
async def health():
    return {"status": "healthy"}

@app.get("/ready")
async def ready():
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        redis_status = await shared_redis.ping()
        r2_configured = bool(
            (os.environ.get("R2_ENDPOINT", "") or os.environ.get("R2_ENDPOINT_URL", "")).strip()
            and os.environ.get("R2_ACCESS_KEY_ID", "").strip()
        )
        return {
            "status": "ready",
            "db": "ok",
            "redis": redis_status,
            "r2": "configured" if r2_configured else "unconfigured",
        }
    except Exception:
        return JSONResponse(status_code=503, content={"status": "not_ready", "db": "unreachable"})

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
