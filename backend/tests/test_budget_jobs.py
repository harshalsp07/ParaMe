from __future__ import annotations

import asyncio
import json
import logging
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _generate_rsa_keypair(kid: str = "jobs-kid-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


TEST_ISSUER = "https://clerk.jobs.example.test"
TEST_JWKS_URL = f"{TEST_ISSUER}/.well-known/jwks.json"
PRIVATE_KEY, PUBLIC_JWK = _generate_rsa_keypair("jobs-kid-1")


def _sign_clerk_jwt(sub: str = "user_owner_1") -> str:
    payload = {
        "sub": sub,
        "email": f"{sub}@example.com",
        "iss": TEST_ISSUER,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    return jwt.encode(payload, PRIVATE_KEY, algorithm="RS256", headers={"kid": "jobs-kid-1"})


class _FakeResult:
    def __init__(self, rows: list[Any]):
        self._rows = rows

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar(self) -> Any:
        if not self._rows:
            return None
        row = self._rows[0]
        if isinstance(row, SimpleNamespace):
            vals = list(vars(row).values())
            return vals[0] if vals else None
        if isinstance(row, (tuple, list)):
            return row[0]
        return row


class _FakeDB:
    """In-memory AsyncSession double supporting jobs, personas, and usage_ledger."""

    def __init__(
        self,
        *,
        personas: dict[uuid.UUID, dict[str, Any]] | None = None,
        jobs: dict[uuid.UUID, dict[str, Any]] | None = None,
        usage_ledger: list[dict[str, Any]] | None = None,
        opened_sessions: list["_FakeDB"] | None = None,
        all_executed: list[tuple[str, dict[str, Any]]] | None = None,
        on_insert_hook: Any | None = None,
    ):
        self.personas: dict[uuid.UUID, dict[str, Any]] = personas if personas is not None else {}
        self.jobs: dict[uuid.UUID, dict[str, Any]] = jobs if jobs is not None else {}
        self.usage_ledger: list[dict[str, Any]] = usage_ledger if usage_ledger is not None else []
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.all_executed: list[tuple[str, dict[str, Any]]] = (
            all_executed if all_executed is not None else []
        )
        self.opened_sessions: list[_FakeDB] = opened_sessions if opened_sessions is not None else []
        self.on_insert_hook = on_insert_hook
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def spawn_session(self) -> "_FakeDB":
        session = _FakeDB(
            personas=self.personas,
            jobs=self.jobs,
            usage_ledger=self.usage_ledger,
            opened_sessions=self.opened_sessions,
            all_executed=self.all_executed,
            on_insert_hook=self.on_insert_hook,
        )
        self.opened_sessions.append(session)
        return session

    async def __aenter__(self) -> "_FakeDB":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        await self.close()
        return False

    async def close(self) -> None:
        self.closed = True

    def _ensure_open(self) -> None:
        if self.closed:
            raise AssertionError("Operation attempted on a closed AsyncSession")

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        self._ensure_open()
        sql = str(statement)
        bound = dict(params or {})
        self.executed.append((sql, bound))
        self.all_executed.append((sql, bound))
        normalized = " ".join(sql.lower().split())

        # budget.monthly_spend_cents
        if "sum(est_cost_cents)" in normalized and "from usage_ledger" in normalized:
            provider = bound["provider"]
            month = bound["month"]
            total = sum(
                float(row["est_cost_cents"])
                for row in self.usage_ledger
                if row["provider"] == provider and row["month"] == month
            )
            return _FakeResult([SimpleNamespace(total_cents=total)])

        # budget.record (atomic ON CONFLICT (provider, job_id) WHERE job_id IS NOT NULL DO NOTHING)
        if "insert into usage_ledger" in normalized:
            if self.on_insert_hook is not None:
                await self.on_insert_hook()
            has_on_conflict = (
                "on conflict (provider, job_id) where job_id is not null do nothing"
                in normalized
            )
            job_id = bound["job_id"]
            provider = bound["provider"]
            if has_on_conflict and job_id is not None:
                for row in self.usage_ledger:
                    if row.get("provider") == provider and row.get("job_id") == job_id:
                        return _FakeResult([])
            entry = {
                "id": len(self.usage_ledger) + 1,
                "provider": provider,
                "job_id": job_id,
                "units": float(bound["units"]),
                "est_cost_cents": float(bound["est_cost_cents"]),
                "month": bound["month"],
                "created_at": datetime.now(timezone.utc),
            }
            self.usage_ledger.append(entry)
            return _FakeResult([SimpleNamespace(id=entry["id"])])

        # JobManager.spawn INSERT
        if "insert into jobs" in normalized:
            job_id = bound["id"]
            now = datetime.now(timezone.utc)
            payload_val = bound.get("payload", "{}")
            if isinstance(payload_val, str):
                payload_val = json.loads(payload_val)
            self.jobs[job_id] = {
                "id": job_id,
                "persona_id": bound["persona_id"],
                "type": bound["type"],
                "status": bound.get("status", "queued"),
                "progress": float(bound.get("progress", 0.0)),
                "stage": bound.get("stage", "queued"),
                "payload": payload_val,
                "result": None,
                "error": None,
                "modal_call_id": None,
                "created_at": now,
                "updated_at": now,
            }
            return _FakeResult([SimpleNamespace(id=job_id)])

        # JobManager.get SELECT
        if "from jobs" in normalized and "where j.id =" in normalized:
            job_id = bound["job_id"]
            job = self.jobs.get(job_id)
            if not job:
                return _FakeResult([])
            persona = self.personas.get(job["persona_id"])
            merged = dict(job)
            merged["clerk_user_id"] = persona["clerk_user_id"] if persona else None
            return _FakeResult([SimpleNamespace(**merged)])

        # UPDATE jobs modal_call_id
        if "update jobs" in normalized and "set modal_call_id =" in normalized:
            job_id = bound["job_id"]
            job = self.jobs.get(job_id)
            if not job:
                return _FakeResult([])
            job["modal_call_id"] = bound["modal_call_id"]
            job["updated_at"] = datetime.now(timezone.utc)
            return _FakeResult([SimpleNamespace(id=job_id)])

        # UPDATE jobs progress
        if "update jobs" in normalized and "status = 'running'" in normalized:
            job_id = bound["job_id"]
            job = self.jobs.get(job_id)
            if not job or job["status"] in ("completed", "failed"):
                return _FakeResult([])
            job["status"] = "running"
            job["stage"] = bound["stage"]
            job["progress"] = float(bound["progress"])
            if "partial" in bound and bound["partial"] is not None:
                partial_obj = json.loads(bound["partial"]) if isinstance(bound["partial"], str) else bound["partial"]
                merged_result = dict(job["result"] or {})
                merged_result.update(partial_obj)
                job["result"] = merged_result
            job["updated_at"] = datetime.now(timezone.utc)
            return _FakeResult([SimpleNamespace(**job)])

        # UPDATE jobs complete
        if "update jobs" in normalized and "status = 'completed'" in normalized:
            job_id = bound["job_id"]
            job = self.jobs.get(job_id)
            if not job or job["status"] in ("completed", "failed"):
                return _FakeResult([])
            result_obj = json.loads(bound["result"]) if isinstance(bound["result"], str) else bound["result"]
            job["status"] = "completed"
            job["progress"] = 1.0
            job["stage"] = "completed"
            job["result"] = result_obj
            job["error"] = None
            job["updated_at"] = datetime.now(timezone.utc)
            return _FakeResult([SimpleNamespace(**job)])

        # UPDATE jobs fail
        if "update jobs" in normalized and "status = 'failed'" in normalized:
            job_id = bound["job_id"]
            job = self.jobs.get(job_id)
            if not job or job["status"] in ("completed", "failed"):
                return _FakeResult([])
            job["status"] = "failed"
            job["stage"] = "failed"
            job["error"] = bound["error"]
            job["updated_at"] = datetime.now(timezone.utc)
            return _FakeResult([SimpleNamespace(**job)])

        # UPDATE songs completion (used by sing webhook)
        if normalized.startswith("update songs"):
            return _FakeResult([])

        # SELECT persona by handle (used by require_persona_owner)
        if "from personas" in normalized and "where handle = :handle" in normalized:
            match = [p for p in self.personas.values() if p.get("handle") == bound.get("handle")]
            return _FakeResult([SimpleNamespace(**p) for p in match[:1]])

        # SELECT active jobs for persona
        if "from jobs" in normalized and "status in ('queued', 'running')" in normalized:
            rows = [
                SimpleNamespace(**j)
                for j in self.jobs.values()
                if j["persona_id"] == bound.get("persona_id") and j["status"] in ("queued", "running")
            ]
            return _FakeResult(rows)

        raise AssertionError(f"Unexpected SQL: {sql}")

    async def commit(self) -> None:
        self._ensure_open()
        self.commits += 1

    async def rollback(self) -> None:
        self._ensure_open()
        self.rollbacks += 1


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _build_app(fake_db: _FakeDB, manager: Any) -> FastAPI:
    from db.session import get_db
    from routers import jobs as jobs_router

    app = FastAPI()
    app.include_router(jobs_router.router)
    app.include_router(jobs_router.internal_router)

    async def _override_db():
        async with fake_db.spawn_session() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[jobs_router.get_job_manager] = lambda: manager
    app.dependency_overrides[jobs_router.get_session_factory] = lambda: fake_db.spawn_session
    return app


def _make_persona(clerk_user_id: str = "user_owner_1") -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "clerk_user_id": clerk_user_id,
        "handle": "harshal",
    }


def _make_job(
    persona_id: uuid.UUID,
    *,
    job_type: str = "build_face",
    status: str = "queued",
    progress: float = 0.0,
    stage: str = "queued",
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "id": uuid.uuid4(),
        "persona_id": persona_id,
        "type": job_type,
        "status": status,
        "progress": progress,
        "stage": stage,
        "payload": {},
        "result": result,
        "error": error,
        "modal_call_id": "fc-test-123",
        "created_at": now,
        "updated_at": now,
    }


def _mock_clerk_jwks(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import auth

    auth.clear_jwks_cache()
    monkeypatch.setenv("CLERK_JWKS_URL", TEST_JWKS_URL)
    monkeypatch.setenv("CLERK_ISSUER", TEST_ISSUER)

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str):
            assert url == TEST_JWKS_URL
            request = httpx.Request("GET", url)
            return httpx.Response(200, json={"keys": [PUBLIC_JWK]}, request=request)

    monkeypatch.setattr(auth.httpx, "AsyncClient", _MockAsyncClient)


@pytest.mark.asyncio
async def test_budget_allows_under_90pct_blocks_at_90pct(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    from services import budget

    monkeypatch.setenv("MODAL_BUDGET_CENTS", "2500")
    now = datetime.now(timezone.utc)
    month_start = date(now.year, now.month, 1)

    db = _FakeDB(
        usage_ledger=[
            {"provider": "modal", "job_id": None, "units": 100.0, "est_cost_cents": 1500.0, "month": month_start},
            # Previous month row must be ignored
            {"provider": "modal", "job_id": None, "units": 999.0, "est_cost_cents": 9999.0, "month": date(2020, 1, 1)},
            # Other provider row must be ignored
            {"provider": "other", "job_id": None, "units": 999.0, "est_cost_cents": 9999.0, "month": month_start},
        ]
    )

    assert await budget.monthly_spend_cents(db, "modal") == pytest.approx(1500.0)

    # 1500 + 250 = 1750 / 2500 = 70% -> allowed, no warning
    with caplog.at_level(logging.WARNING, logger="services.budget"):
        allowed, pct = await budget.allow(db, "modal", 250.0)
    assert allowed is True
    assert pct == pytest.approx(70.0)
    assert not caplog.records

    # 1500 + 500 = 2000 / 2500 = 80% -> allowed, warning logged (>= 75%)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="services.budget"):
        allowed, pct = await budget.allow(db, "modal", 500.0)
    assert allowed is True
    assert pct == pytest.approx(80.0)
    assert any("75" in r.message or "80" in r.message or "budget" in r.message.lower() for r in caplog.records)

    # 1500 + 750 = 2250 / 2500 = 90.0% -> allowed (strictly > cap * 0.90 blocks)
    allowed, pct = await budget.allow(db, "modal", 750.0)
    assert allowed is True
    assert pct == pytest.approx(90.0)

    # 1500 + 751 = 2251 / 2500 = 90.04% -> blocked
    allowed, pct = await budget.allow(db, "modal", 751.0)
    assert allowed is False
    assert pct == pytest.approx(2251.0 / 2500.0 * 100.0)


@pytest.mark.asyncio
async def test_budget_rejects_negative_and_non_finite_values():
    from services import budget

    db = _FakeDB()
    with pytest.raises(ValueError):
        await budget.allow(db, "modal", -1.0)
    with pytest.raises(ValueError):
        await budget.allow(db, "modal", float("nan"))
    with pytest.raises(ValueError):
        await budget.record(db, "modal", -0.5, 1.0)
    with pytest.raises(ValueError):
        await budget.record(db, "modal", 1.0, -5.0)
    with pytest.raises(ValueError):
        await budget.record(db, "modal", float("inf"), 1.0)


@pytest.mark.asyncio
async def test_hmac_invalid_webhook_returns_401(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager, sign_payload

    secret = "test-modal-secret-value"
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", secret)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="build_face")
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    app = _build_app(db, JobManager(hub=JobEventHub()))

    body = json.dumps({"stage": "encoding", "progress": 0.4}).encode("utf-8")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Missing signature
        r1 = await client.post(
            f"/internal/jobs/{job['id']}/progress",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert r1.status_code == 401

        # Wrong signature
        r2 = await client.post(
            f"/internal/jobs/{job['id']}/progress",
            content=body,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": "deadbeef"},
        )
        assert r2.status_code == 401

        # Valid sha256=<hex> prefix accepted
        sig = sign_payload(secret, body)
        r3 = await client.post(
            f"/internal/jobs/{job['id']}/progress",
            content=body,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": f"sha256={sig}"},
        )
        assert r3.status_code == 200
        assert db.jobs[job["id"]]["stage"] == "encoding"
        assert db.jobs[job["id"]]["progress"] == pytest.approx(0.4)


@pytest.mark.asyncio
async def test_hmac_non_ascii_signature_returns_401(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager, verify_signature

    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", "test-modal-secret-value")
    persona = _make_persona()
    job = _make_job(persona["id"])
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    app = _build_app(db, JobManager(hub=JobEventHub()))

    body = b'{"stage":"encoding","progress":0.5}'
    assert verify_signature("test-modal-secret-value", body, "tëst-ñon-åscii-sig") is False
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"/internal/jobs/{job['id']}/progress",
            content=body,
            headers=[
                (b"content-type", b"application/json"),
                (b"x-parame-signature", "tëst-ñon-åscii-sig".encode("latin-1")),
            ],
        )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_hmac_unset_secret_returns_503(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager

    monkeypatch.delenv("MODAL_WEBHOOK_SECRET", raising=False)
    persona = _make_persona()
    job = _make_job(persona["id"])
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    app = _build_app(db, JobManager(hub=JobEventHub()))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_prog = await client.post(
            f"/internal/jobs/{job['id']}/progress",
            content=b'{"stage":"s","progress":0.2}',
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": "abc"},
        )
        r_done = await client.post(
            f"/internal/jobs/{job['id']}/complete",
            content=b'{"status":"completed"}',
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": "abc"},
        )
    assert r_prog.status_code == 503
    assert r_done.status_code == 503


@pytest.mark.asyncio
async def test_hmac_tampered_body_returns_401(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager, sign_payload

    secret = "test-modal-secret-value"
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", secret)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="build_face")
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    app = _build_app(db, JobManager(hub=JobEventHub()))

    original_body = json.dumps({"status": "completed", "est_cost_cents": 5.0}).encode("utf-8")
    tampered_body = json.dumps({"status": "completed", "est_cost_cents": 500.0}).encode("utf-8")
    whitespace_tampered = original_body + b" "
    sig = sign_payload(secret, original_body)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post(
            f"/internal/jobs/{job['id']}/complete",
            content=tampered_body,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": sig},
        )
        r2 = await client.post(
            f"/internal/jobs/{job['id']}/complete",
            content=whitespace_tampered,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": sig},
        )
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert db.jobs[job["id"]]["status"] == "queued"
    assert db.usage_ledger == []


@pytest.mark.asyncio
async def test_job_progress_sse_replays_terminal_state_from_db():
    from services.jobs import JobEventHub, JobManager

    persona = _make_persona()
    completed_job = _make_job(
        persona["id"],
        job_type="sing",
        status="completed",
        progress=1.0,
        stage="completed",
        result={"mix_key": "songs/abc/mix.mp3"},
    )
    failed_job = _make_job(
        persona["id"],
        job_type="sing",
        status="failed",
        progress=0.3,
        stage="failed",
        error="Traceback: SECRET_DB_PATH=/internal/secret.py CUDA OOM",
    )
    db = _FakeDB(
        personas={persona["id"]: persona},
        jobs={completed_job["id"]: completed_job, failed_job["id"]: failed_job},
    )
    app = _build_app(db, JobManager(hub=JobEventHub()))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_done = await client.get(f"/api/jobs/{completed_job['id']}/events")
        assert r_done.status_code == 200
        assert r_done.headers["content-type"].startswith("text/event-stream")
        done_events = _parse_sse(r_done.text)
        assert len(done_events) == 1
        assert done_events[0][0] == "done"
        assert done_events[0][1]["result"] == {"mix_key": "songs/abc/mix.mp3"}

        r_fail = await client.get(f"/api/jobs/{failed_job['id']}/events")
        assert r_fail.status_code == 200
        fail_events = _parse_sse(r_fail.text)
        assert len(fail_events) == 1
        assert fail_events[0][0] == "error"
        assert "SECRET_DB_PATH" not in r_fail.text
        assert "Traceback" not in r_fail.text

        # GET status also redacts raw exception text
        r_status = await client.get(f"/api/jobs/{failed_job['id']}")
        assert r_status.status_code == 200
        assert "SECRET_DB_PATH" not in r_status.text
        assert r_status.json()["status"] == "failed"
        assert r_status.json()["error"] == "Job failed."


@pytest.mark.asyncio
async def test_job_complete_records_usage_ledger_and_is_idempotent(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager, sign_payload

    secret = "test-modal-secret-value"
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", secret)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="sing", status="running", progress=0.8, stage="mixing")
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    hub = JobEventHub()
    manager = JobManager(hub=hub)
    app = _build_app(db, manager)

    # Pre-subscribe live SSE listener to confirm terminal event fan-out
    queue = hub.subscribe(str(job["id"]))
    payload = {
        "status": "completed",
        "result": {"mix_key": "songs/1/mix.mp3"},
        "provider": "modal",
        "units": 42.5,
        "est_cost_cents": 12.75,
    }
    raw_body = json.dumps(payload).encode("utf-8")
    sig = sign_payload(secret, raw_body)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post(
            f"/internal/jobs/{job['id']}/complete",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": sig},
        )
        assert r1.status_code == 200
        assert r1.json()["duplicate"] is False

        # Retried webhook must NOT double-bill usage_ledger or even run ledger INSERT
        executed_before_retry = len(db.all_executed)
        r2 = await client.post(
            f"/internal/jobs/{job['id']}/complete",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": sig},
        )
        assert r2.status_code == 200
        assert r2.json()["duplicate"] is True
        retry_sql = [" ".join(sql.lower().split()) for sql, _ in db.all_executed[executed_before_retry:]]
        assert retry_sql and not any("insert into usage_ledger" in sql for sql in retry_sql)

    now = datetime.now(timezone.utc)
    expected_month = date(now.year, now.month, 1)
    assert len(db.usage_ledger) == 1
    row = db.usage_ledger[0]
    assert row["provider"] == "modal"
    assert row["job_id"] == job["id"]
    assert row["units"] == pytest.approx(42.5)
    assert row["est_cost_cents"] == pytest.approx(12.75)
    assert row["month"] == expected_month

    live_event = queue.get_nowait()
    assert live_event["event"] == "done"
    assert live_event["data"]["result"] == {"mix_key": "songs/1/mix.mp3"}
    hub.unsubscribe(str(job["id"]), queue)
    assert str(job["id"]) not in hub._subscribers


@pytest.mark.asyncio
async def test_private_job_auth_vs_public_sing_job(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager

    _mock_clerk_jwks(monkeypatch)
    owner = _make_persona(clerk_user_id="user_owner_1")
    private_job = _make_job(owner["id"], job_type="build_face", status="completed", progress=1.0, stage="completed")
    public_sing_job = _make_job(owner["id"], job_type="sing", status="completed", progress=1.0, stage="completed")

    db = _FakeDB(
        personas={owner["id"]: owner},
        jobs={private_job["id"]: private_job, public_sing_job["id"]: public_sing_job},
    )
    app = _build_app(db, JobManager(hub=JobEventHub()))

    owner_token = _sign_clerk_jwt("user_owner_1")
    other_token = _sign_clerk_jwt("user_intruder_2")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Public sing job requires no auth on both status and SSE
        assert (await client.get(f"/api/jobs/{public_sing_job['id']}")).status_code == 200
        assert (await client.get(f"/api/jobs/{public_sing_job['id']}/events")).status_code == 200

        # Private job without auth -> 401
        assert (await client.get(f"/api/jobs/{private_job['id']}")).status_code == 401
        assert (await client.get(f"/api/jobs/{private_job['id']}/events")).status_code == 401

        # Private job with different user -> 403
        assert (
            await client.get(
                f"/api/jobs/{private_job['id']}",
                headers={"Authorization": f"Bearer {other_token}"},
            )
        ).status_code == 403
        assert (
            await client.get(
                f"/api/jobs/{private_job['id']}/events",
                headers={"Authorization": f"Bearer {other_token}"},
            )
        ).status_code == 403

        # Private job with owner -> 200
        assert (
            await client.get(
                f"/api/jobs/{private_job['id']}",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
        ).status_code == 200
        assert (
            await client.get(
                f"/api/jobs/{private_job['id']}/events",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
        ).status_code == 200


@pytest.mark.asyncio
async def test_malformed_job_id_returns_422(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager

    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", "test-secret")
    app = _build_app(_FakeDB(), JobManager(hub=JobEventHub()))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/jobs/not-a-uuid")).status_code == 422
        assert (await client.get("/api/jobs/not-a-uuid/events")).status_code == 422
        assert (await client.post("/internal/jobs/not-a-uuid/progress", content=b"{}")).status_code == 422
        assert (await client.post("/internal/jobs/not-a-uuid/complete", content=b"{}")).status_code == 422


@pytest.mark.asyncio
async def test_job_manager_spawn_injectable_and_missing_modal_error():
    from services.jobs import JobDispatchError, JobEventHub, JobManager

    persona = _make_persona()
    db = _FakeDB(personas={persona["id"]: persona})
    calls: list[tuple[str | None, str, dict[str, Any]]] = []

    async def fake_spawn(modal_fn_ref: str | None, job_id: str, payload: dict[str, Any]) -> str:
        calls.append((modal_fn_ref, job_id, payload))
        return "fc-mocked-999"

    manager = JobManager(hub=JobEventHub(), modal_spawn_fn=fake_spawn)
    job_id = await manager.spawn(db, str(persona["id"]), "sing", {"prompt": "hello"}, "parame-audio:sing")
    parsed_id = uuid.UUID(job_id)
    assert db.jobs[parsed_id]["modal_call_id"] == "fc-mocked-999"
    assert db.jobs[parsed_id]["status"] == "queued"
    assert calls == [("parame-audio:sing", job_id, {"prompt": "hello"})]

    # Without modal_spawn_fn and without modal installed/configured -> clean JobDispatchError + failed DB row
    no_modal_manager = JobManager(hub=JobEventHub())
    with pytest.raises(JobDispatchError):
        await no_modal_manager.spawn(db, str(persona["id"]), "build_face", {}, "parame-gpu:build_face")
    failed_jobs = [j for j in db.jobs.values() if j["status"] == "failed"]
    assert len(failed_jobs) == 1


@pytest.mark.asyncio
async def test_sse_live_fanout_and_db_poll_fallback(monkeypatch: pytest.MonkeyPatch):
    from routers import jobs as jobs_router
    from services.jobs import JobEventHub, JobManager

    monkeypatch.setattr(jobs_router, "SSE_POLL_INTERVAL_SECONDS", 0.05)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="sing", status="running", progress=0.2, stage="lyrics")
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    hub = JobEventHub()
    manager = JobManager(hub=hub)
    app = _build_app(db, manager)

    # Simulate DB-only completion (as if another worker updated DB after restart)
    async def _complete_in_db_only():
        await asyncio.sleep(0.08)
        db.jobs[job["id"]]["status"] = "completed"
        db.jobs[job["id"]]["progress"] = 1.0
        db.jobs[job["id"]]["stage"] = "completed"
        db.jobs[job["id"]]["result"] = {"mix_key": "songs/poll/mix.mp3"}

    task = asyncio.create_task(_complete_in_db_only())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(f"/api/jobs/{job['id']}/events")
    await task

    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    assert events[-1][0] == "done"
    assert events[-1][1]["result"] == {"mix_key": "songs/poll/mix.mp3"}
    # Subscriber queue cleaned up in finally
    assert str(job["id"]) not in hub._subscribers


@pytest.mark.asyncio
async def test_failed_complete_webhook_logs_and_redacts_error(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    from services.jobs import JobEventHub, JobManager, sign_payload

    secret = "test-modal-secret-value"
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", secret)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="sing", status="running", progress=0.5, stage="converting")
    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    hub = JobEventHub()
    app = _build_app(db, JobManager(hub=hub))
    queue = hub.subscribe(str(job["id"]))

    raw_error = "RuntimeError: secret token leak sk-12345 at /app/worker.py:88"
    raw_body = json.dumps({"status": "failed", "error": raw_error}).encode("utf-8")
    sig = sign_payload(secret, raw_body)

    with caplog.at_level(logging.ERROR, logger="routers.jobs"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                f"/internal/jobs/{job['id']}/complete",
                content=raw_body,
                headers={"Content-Type": "application/json", "X-ParaMe-Signature": sig},
            )
    assert resp.status_code == 200
    assert any("sk-12345" in r.message for r in caplog.records)

    evt = queue.get_nowait()
    assert evt["event"] == "error"
    assert "sk-12345" not in json.dumps(evt)
    hub.unsubscribe(str(job["id"]), queue)


def test_main_mounts_jobs_routers():
    import ast
    from routers import jobs as jobs_router

    # Parse main.py via AST without importing legacy routers/omnichannel.py (migrated in Task 24)
    main_source = (BACKEND_DIR / "main.py").read_text()
    compile(main_source, str(BACKEND_DIR / "main.py"), "exec")
    tree = ast.parse(main_source)

    imported_routers = {
        alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "routers"
        for alias in node.names
    }
    assert "jobs" in imported_routers

    included = {
        ast.unparse(node.value.args[0])
        for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "app"
        and node.value.func.attr == "include_router"
        and node.value.args
    }
    assert "jobs.router" in included
    assert "jobs.internal_router" in included

    app = FastAPI()
    app.include_router(jobs_router.router)
    app.include_router(jobs_router.internal_router)
    paths = {route.path for route in app.routes}
    assert "/api/jobs/{job_id}" in paths
    assert "/api/jobs/{job_id}/events" in paths
    assert "/internal/jobs/{job_id}/progress" in paths
    assert "/internal/jobs/{job_id}/complete" in paths


@pytest.mark.asyncio
async def test_sse_uses_fresh_short_lived_sessions_not_closed_request_db(monkeypatch: pytest.MonkeyPatch):
    from routers import jobs as jobs_router
    from services.jobs import JobEventHub, JobManager

    monkeypatch.setattr(jobs_router, "SSE_POLL_INTERVAL_SECONDS", 0.03)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="sing", status="running", progress=0.1, stage="queued")
    request_db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    hub = JobEventHub()
    manager = JobManager(hub=hub)

    class _FakeRequest:
        async def is_disconnected(self) -> bool:
            return False

    streaming_resp = await jobs_router.stream_job_events(
        job["id"],
        _FakeRequest(),  # type: ignore[arg-type]
        authorization=None,
        db=request_db,
        manager=manager,
        session_factory=request_db.spawn_session,
    )
    # Simulate FastAPI closing Depends(get_db) before iterating StreamingResponse.body_iterator
    await request_db.close()
    assert len(request_db.executed) == 1

    async def _complete_later():
        await asyncio.sleep(0.05)
        request_db.jobs[job["id"]]["status"] = "completed"
        request_db.jobs[job["id"]]["progress"] = 1.0
        request_db.jobs[job["id"]]["stage"] = "completed"
        request_db.jobs[job["id"]]["result"] = {"ok": True}

    task = asyncio.create_task(_complete_later())
    chunks = [
        chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        async for chunk in streaming_resp.body_iterator
    ]
    await task

    events = _parse_sse("".join(chunks))
    assert events[-1][0] == "done"
    assert events[-1][1]["result"] == {"ok": True}
    # Request-scoped DB was never queried after close()
    assert len(request_db.executed) == 1
    # At least initial post-subscribe read + DB poll fallback opened fresh sessions, all closed
    assert len(request_db.opened_sessions) >= 2
    assert all(s.closed for s in request_db.opened_sessions)
    assert str(job["id"]) not in hub._subscribers


@pytest.mark.asyncio
async def test_budget_record_concurrent_on_conflict_idempotent():
    from services import budget

    async def _yield():
        await asyncio.sleep(0)

    shared_db = _FakeDB(on_insert_hook=_yield)
    s1 = shared_db.spawn_session()
    s2 = shared_db.spawn_session()
    job_id = uuid.uuid4()

    await asyncio.gather(
        budget.record(s1, "modal", 10.0, 5.0, job_id=job_id),
        budget.record(s2, "modal", 10.0, 5.0, job_id=job_id),
    )

    assert len(shared_db.usage_ledger) == 1
    insert_sql = " ".join(s1.executed[0][0].lower().split())
    assert "on conflict (provider, job_id) where job_id is not null do nothing" in insert_sql

    # Multiple non-job (job_id=None) rows remain allowed under the partial unique index
    await budget.record(s1, "modal", 1.0, 2.0, job_id=None)
    await budget.record(s2, "modal", 1.0, 3.0, job_id=None)
    assert len(shared_db.usage_ledger) == 3


@pytest.mark.asyncio
async def test_default_modal_spawn_offloads_sync_spawn_and_prefers_aio(monkeypatch: pytest.MonkeyPatch):
    import threading
    import time
    import types
    from services.jobs import _default_modal_spawn

    loop_thread_id = threading.get_ident()
    sync_thread_ids: list[int] = []
    aio_thread_ids: list[int] = []
    tick_ran_during_sync = False

    class _SyncSpawnFn:
        def spawn(self, *, job_id: str, payload: dict[str, Any]):
            sync_thread_ids.append(threading.get_ident())
            time.sleep(0.05)
            return SimpleNamespace(object_id=f"fc-sync-{job_id}")

    fake_sync_modal = types.SimpleNamespace(
        Function=types.SimpleNamespace(from_name=lambda app, name: _SyncSpawnFn())
    )
    monkeypatch.setitem(sys.modules, "modal", fake_sync_modal)

    async def _ticker():
        nonlocal tick_ran_during_sync
        await asyncio.sleep(0.01)
        tick_ran_during_sync = True

    call_id, _ = await asyncio.gather(
        _default_modal_spawn("parame-voice:train_voice", "job-1", {"k": "v"}),
        _ticker(),
    )
    assert call_id == "fc-sync-job-1"
    assert sync_thread_ids and sync_thread_ids[0] != loop_thread_id
    assert tick_ran_during_sync is True

    class _AioSpawnCallable:
        def __call__(self, *, job_id: str, payload: dict[str, Any]):
            raise AssertionError("sync spawn must not be called when .aio is available")

        async def aio(self, *, job_id: str, payload: dict[str, Any]):
            aio_thread_ids.append(threading.get_ident())
            await asyncio.sleep(0)
            return SimpleNamespace(object_id=f"fc-aio-{job_id}")

    fake_aio_modal = types.SimpleNamespace(
        Function=types.SimpleNamespace(
            from_name=lambda app, name: types.SimpleNamespace(spawn=_AioSpawnCallable())
        )
    )
    monkeypatch.setitem(sys.modules, "modal", fake_aio_modal)

    aio_call_id = await _default_modal_spawn("parame-voice:train_voice", "job-2", {"k": "v"})
    assert aio_call_id == "fc-aio-job-2"
    assert aio_thread_ids == [loop_thread_id]


@pytest.mark.asyncio
async def test_sse_flushes_initial_progress_and_emits_keepalive_heartbeat(monkeypatch: pytest.MonkeyPatch):
    from routers import jobs as jobs_router
    from services.jobs import JobEventHub, JobManager

    monkeypatch.setattr(jobs_router, "SSE_POLL_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(jobs_router, "SSE_HEARTBEAT_INTERVAL_SECONDS", 0.04)

    persona = _make_persona()
    job = _make_job(persona["id"], job_type="sing", status="running", progress=0.25, stage="composing")
    request_db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    hub = JobEventHub()
    manager = JobManager(hub=hub)

    class _FakeRequest:
        async def is_disconnected(self) -> bool:
            return False

    streaming_resp = await jobs_router.stream_job_events(
        job["id"],
        _FakeRequest(),  # type: ignore[arg-type]
        authorization=None,
        db=request_db,
        manager=manager,
        session_factory=request_db.spawn_session,
    )
    await request_db.close()

    async def _finish_later():
        await asyncio.sleep(0.09)
        request_db.jobs[job["id"]]["status"] = "completed"
        request_db.jobs[job["id"]]["progress"] = 1.0
        request_db.jobs[job["id"]]["stage"] = "completed"
        request_db.jobs[job["id"]]["result"] = {"mix_key": "songs/test/mix.opus"}

    task = asyncio.create_task(_finish_later())
    chunks = [
        chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        async for chunk in streaming_resp.body_iterator
    ]
    await task

    raw = "".join(chunks)
    assert ": keepalive\n\n" in raw
    events = _parse_sse(raw)
    assert events[0][0] == "progress"
    assert events[0][1]["stage"] == "composing"
    assert events[0][1]["progress"] == 0.25
    assert events[-1][0] == "done"


def test_job_error_code_allowlist_redacts_arbitrary_tracebacks():
    from services.jobs import classify_safe_job_error, serialize_job, terminal_event_for_job

    code, hint = classify_safe_job_error("photo_not_found")
    assert code == "photo_not_found"
    assert hint is not None and "portrait" in hint.lower()

    code_fbx, hint_fbx = classify_safe_job_error("ModuleNotFoundError: No module named 'fbx'")
    assert code_fbx == "fbx_sdk_missing"
    assert hint_fbx is not None

    code_secret, hint_secret = classify_safe_job_error("RuntimeError: secret sk-12345 at /etc/passwd")
    assert code_secret is None
    assert hint_secret is None

    persona_id = uuid.uuid4()
    job = _make_job(persona_id, status="failed", stage="failed", error="head_zip_over_budget")
    serialized = serialize_job(job)
    assert serialized["error"] == "Job failed."
    assert serialized["error_code"] == "head_zip_over_budget"
    assert serialized["error_hint"] is not None

    evt_name, evt_data = terminal_event_for_job(job)  # type: ignore[misc]
    assert evt_name == "error"
    assert evt_data["error"] == "Job failed."
    assert evt_data["error_code"] == "head_zip_over_budget"
    assert evt_data["error_hint"] is not None

    secret_job = _make_job(persona_id, status="failed", stage="failed", error="Traceback SECRET_PATH")
    secret_ser = serialize_job(secret_job)
    assert secret_ser["error"] == "Job failed."
    assert secret_ser["error_code"] is None
    assert secret_ser["error_hint"] is None
    assert "SECRET_PATH" not in json.dumps(secret_ser)


@pytest.mark.asyncio
async def test_sing_complete_invalidates_songs_public_cache(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager, sign_payload
    from services.ttl_cache import public_cache

    secret = "test-modal-cache-secret"
    monkeypatch.setenv("MODAL_WEBHOOK_SECRET", secret)

    persona = _make_persona()
    persona["handle"] = "alice"
    song_id = uuid.uuid4()
    job = _make_job(
        persona["id"],
        job_type="sing",
        status="running",
        progress=0.8,
        stage="animating",
    )
    job["payload"] = {"song_id": str(song_id), "handle": "alice"}
    public_cache.set(("songs_public", "bind1", "alice", 12, "newest"), {"songs": [], "count": 0}, ttl_s=60.0)
    public_cache.set(("songs_public", "bind1", "*", 4, "newest"), {"songs": [], "count": 0}, ttl_s=60.0)
    public_cache.set(("avatar_public", "bind1", "alice"), {"active": None}, ttl_s=60.0)

    db = _FakeDB(personas={persona["id"]: persona}, jobs={job["id"]: job})
    app = _build_app(db, JobManager(hub=JobEventHub()))

    body = json.dumps({"status": "completed", "result": {"mix_key": "songs/alice/x/mix.opus"}}).encode("utf-8")
    sig = sign_payload(secret, body)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            f"/internal/jobs/{job['id']}/complete",
            content=body,
            headers={"Content-Type": "application/json", "X-ParaMe-Signature": sig},
        )
    assert resp.status_code == 200
    assert public_cache.get(("songs_public", "bind1", "alice", 12, "newest"))[0] is False
    assert public_cache.get(("songs_public", "bind1", "*", 4, "newest"))[0] is False
    assert public_cache.get(("avatar_public", "bind1", "alice"))[0] is True


@pytest.mark.asyncio
async def test_active_jobs_endpoint_scopes_to_owner(monkeypatch: pytest.MonkeyPatch):
    from services.jobs import JobEventHub, JobManager

    monkeypatch.setenv("CLERK_JWKS_URL", TEST_JWKS_URL)
    monkeypatch.setenv("CLERK_ISSUER", TEST_ISSUER)

    import services.auth as auth_svc

    auth_svc.clear_jwks_cache()

    async def _fake_get_jwks(_url: str):
        return {"keys": [PUBLIC_JWK]}

    monkeypatch.setattr(auth_svc, "_get_jwks", _fake_get_jwks)

    owner_persona = _make_persona(clerk_user_id="user_owner_1")
    owner_persona["handle"] = "alice"
    active_job = _make_job(owner_persona["id"], job_type="build_face", status="running", progress=0.4, stage="running_lam")
    done_job = _make_job(owner_persona["id"], job_type="build_face", status="completed", progress=1.0, stage="completed")

    db = _FakeDB(
        personas={owner_persona["id"]: owner_persona},
        jobs={active_job["id"]: active_job, done_job["id"]: done_job},
    )
    app = _build_app(db, JobManager(hub=JobEventHub()))

    owner_tok = _sign_clerk_jwt("user_owner_1")
    other_tok = _sign_clerk_jwt("user_intruder_2")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/jobs/active?handle=alice")).status_code == 401
        assert (
            await client.get("/api/jobs/active?handle=alice", headers={"Authorization": f"Bearer {other_tok}"})
        ).status_code == 403
        res = await client.get("/api/jobs/active?handle=alice", headers={"Authorization": f"Bearer {owner_tok}"})
        assert res.status_code == 200
        jobs_list = res.json()["jobs"]
        assert len(jobs_list) == 1
        assert jobs_list[0]["id"] == str(active_job["id"])
