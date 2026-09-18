import asyncio
from contextlib import asynccontextmanager
import os
import time
import structlog
from prometheus_client import Counter, Gauge, generate_latest, CONTENT_TYPE_LATEST
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from routers import livekit_token, voice_upload, omnichannel, personas, chat, spotify_status, tts, voice_status, email, photos, notion, internal, jobs, voice_studio, songs, avatars, memories, takeover, ingest, flywheel, consent, killswitch, billing, interview, analytics, device_auth
from services.telemetry import telemetry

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


@asynccontextmanager
async def lifespan(_app: FastAPI):
    flush_task: asyncio.Task[None] | None = None
    if os.environ.get("AXIOM_TOKEN", "").strip():
        telemetry.emit_log({
            "event": "backend_startup",
            "service": "parame-backend",
            "environment": os.environ.get("ENVIRONMENT", "development"),
        })
        flush_task = asyncio.create_task(_axiom_flush_loop())
    try:
        yield
    finally:
        if flush_task is not None:
            flush_task.cancel()
            try:
                await flush_task
            except asyncio.CancelledError:
                pass
            try:
                await telemetry.flush_once()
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

@app.middleware("http")
async def log_requests(request, call_next):
    method = request.method
    raw_path = request.url.path
    t0 = time.monotonic()
    # Use matched route template (available after routing) to bound Prometheus label cardinality.
    response = None
    in_prog_label = raw_path if raw_path in ("/", "/health", "/metrics") else "route"
    REQUEST_IN_PROGRESS.labels(method, in_prog_label).inc()
    try:
        response = await call_next(request)
        route = request.scope.get("route")
        metric_endpoint = getattr(route, "path", None) or "unmatched"
        REQUEST_COUNT.labels(method, metric_endpoint, str(response.status_code)).inc()
        if raw_path not in ("/health", "/metrics"):
            telemetry.emit_log({
                "event": "http_request",
                "service": "parame-backend",
                "method": method,
                "path": metric_endpoint,
                "status": response.status_code,
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
            })
        return response
    finally:
        REQUEST_IN_PROGRESS.labels(method, in_prog_label).dec()

@app.get("/metrics")
async def metrics():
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

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
