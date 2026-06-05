"""Contract tests for Modal serverless voice endpoints (Piper CPU + OpenAudio S1-mini).

Runs purely in Python without requiring `modal`, GPU access, or network credentials.
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for path_entry in (str(REPO_ROOT), str(BACKEND_DIR)):
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
VALID_OCULUS_VISEMES = frozenset(
    {
        "sil",
        "PP",
        "FF",
        "TH",
        "DD",
        "kk",
        "CH",
        "SS",
        "nn",
        "RR",
        "aa",
        "E",
        "I",
        "O",
        "U",
    }
)


def _make_fake_wav(payload: bytes = b"\x00\x01" * 160) -> bytes:
    """Minimal valid RIFF/WAVE header wrapper for ref-audio contract tests."""
    return b"RIFF" + (36 + len(payload)).to_bytes(4, "little") + b"WAVEfmt " + payload


def _make_fake_r2(objects: dict[tuple[str, str], bytes] | None = None):
    store = dict(objects or {})

    class _Body:
        def __init__(self, data: bytes) -> None:
            self._data = data
            self.closed = False

        def read(self) -> bytes:
            return self._data

        def close(self) -> None:
            self.closed = True

    class _FakeS3:
        def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            if (Bucket, Key) not in store:
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "GetObject",
                )
            return {"Body": _Body(store[(Bucket, Key)])}

        def put_object(
            self,
            Bucket: str,
            Key: str,
            Body: bytes,
            ContentType: str = "application/octet-stream",
        ) -> dict[str, Any]:
            store[(Bucket, Key)] = Body
            return {"ETag": "fake"}

    return _FakeS3(), store


def test_phoneme_to_viseme_maps_all_ipa_classes():
    from gpu.speak_piper import OCULUS_VISEMES, phoneme_to_viseme

    assert OCULUS_VISEMES == VALID_OCULUS_VISEMES

    expected_samples = {
        # Silence / prosody / punctuation / unknown
        "": "sil",
        " ": "sil",
        "_": "sil",
        ".": "sil",
        ",": "sil",
        "ˈ": "sil",
        "ˌ": "sil",
        "ː": "sil",
        "<unk>": "sil",
        # Bilabials -> PP
        "p": "PP",
        "b": "PP",
        "m": "PP",
        "pʰ": "PP",
        # Labiodentals -> FF
        "f": "FF",
        "v": "FF",
        "ɱ": "FF",
        # Dentals -> TH
        "θ": "TH",
        "ð": "TH",
        # Alveolar / retroflex stops & laterals -> DD
        "t": "DD",
        "d": "DD",
        "l": "DD",
        "ɾ": "DD",
        "ʈ": "DD",
        "ɖ": "DD",
        # Velar / uvular / glottal -> kk
        "k": "kk",
        "g": "kk",
        "ɡ": "kk",
        "q": "kk",
        "x": "kk",
        "h": "kk",
        "ʔ": "kk",
        # Postalveolar affricates & fricatives -> CH
        "tʃ": "CH",
        "dʒ": "CH",
        "t͡ʃ": "CH",
        "ʃ": "CH",
        "ʒ": "CH",
        "tɕ": "CH",
        # Alveolar sibilants & affricates -> SS
        "s": "SS",
        "z": "SS",
        "ts": "SS",
        "dz": "SS",
        # Nasals -> nn
        "n": "nn",
        "ŋ": "nn",
        "ɲ": "nn",
        "ɳ": "nn",
        # Rhotics -> RR
        "r": "RR",
        "ɹ": "RR",
        "ɻ": "RR",
        "ʀ": "RR",
        # Low / open vowels -> aa
        "a": "aa",
        "ɑ": "aa",
        "æ": "aa",
        "ʌ": "aa",
        "ɐ": "aa",
        "ˈaː": "aa",
        # Mid vowels -> E
        "e": "E",
        "ɛ": "E",
        "ə": "E",
        "ɜ": "E",
        "ɚ": "E",
        "ɝ": "E",
        # Close-front vowels & palatal glide -> I
        "i": "I",
        "ɪ": "I",
        "j": "I",
        "y": "I",
        "iː": "I",
        # Rounded mid/back vowels -> O
        "o": "O",
        "ɔ": "O",
        "ɒ": "O",
        # Close-back rounded vowels & labiovelar glide -> U
        "u": "U",
        "ʊ": "U",
        "w": "U",
        "uː": "U",
    }

    for symbol, expected_viseme in expected_samples.items():
        actual = phoneme_to_viseme(symbol)
        assert actual in VALID_OCULUS_VISEMES, f"{symbol!r} mapped outside Oculus 15: {actual!r}"
        assert actual == expected_viseme, f"{symbol!r}: expected {expected_viseme!r}, got {actual!r}"


def test_piper_response_schema_valid():
    from gpu.speak_piper import extract_phoneme_timings, validate_piper_response

    timings = extract_phoneme_timings(
        ["h", "ə", "l", "oʊ", " "],
        [1024, 2048, 1024, 3072, 1024],
        sample_rate=22050,
        total_duration_ms=372,
    )
    assert len(timings) == 5
    assert timings[0]["t_ms"] == 0
    assert timings[0]["viseme"] == "kk"
    assert timings[1]["viseme"] == "E"
    assert timings[2]["viseme"] == "DD"
    assert timings[3]["viseme"] == "O"
    assert timings[4]["viseme"] == "sil"
    assert all(t["t_ms"] >= 0 and t["dur_ms"] >= 0 for t in timings)
    assert sum(t["dur_ms"] for t in timings) == 372

    # Fallback proportional timing when ONNX does not emit duration tensors
    fallback_timings = extract_phoneme_timings(
        ["p", "a", "t"],
        None,
        sample_rate=22050,
        total_duration_ms=300,
    )
    assert len(fallback_timings) == 3
    assert [t["viseme"] for t in fallback_timings] == ["PP", "aa", "DD"]
    assert sum(t["dur_ms"] for t in fallback_timings) == 300

    valid_payload = {
        "audio_b64": base64.b64encode(b"OggS-fake-opus-payload").decode("ascii"),
        "media_type": "audio/ogg; codecs=opus",
        "phonemes": timings,
        "duration_ms": 372,
    }
    checked = validate_piper_response(valid_payload)
    assert checked["media_type"] == "audio/ogg; codecs=opus"
    assert checked["duration_ms"] == 372

    # Reject bad viseme, bad base64, missing key, bool duration
    for bad in (
        {**valid_payload, "phonemes": [{"t_ms": 0, "dur_ms": 10, "viseme": "BOGUS"}]},
        {**valid_payload, "audio_b64": "!!!not-base64!!!"},
        {**valid_payload, "duration_ms": True},
        {k: v for k, v in valid_payload.items() if k != "phonemes"},
        {**valid_payload, "media_type": ""},
    ):
        with pytest.raises(ValueError):
            validate_piper_response(bad)


@pytest.mark.asyncio
async def test_s1mini_auth_rejects_missing_secret(monkeypatch):
    from gpu.common import R2Client
    from gpu.speak_s1mini import ReferenceCache, S1MiniService, create_s1mini_app

    s3, _ = _make_fake_r2(
        {
            ("parame-private", "voice/harshal/refs/ref_1.wav"): _make_fake_wav(),
            ("parame-private", "voice/harshal/refs/ref_1.txt"): b"Hello, this is Harshal.",
        }
    )
    service = S1MiniService(
        ref_cache=ReferenceCache(r2=R2Client(client=s3)),
        synth_backend=lambda _refs, _text: (b"OggS-fake-s1mini", "audio/ogg; codecs=opus", 240),
        ready=True,
        cold_ms=42,
    )
    app = create_s1mini_app(service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1. Fail closed with 503 when INTERNAL_API_SECRET is unset/empty
        monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
        assert (await client.post("/synth", json={"handle": "harshal", "version": 1, "text": "hi"})).status_code == 503
        assert (await client.post("/warm", json={})).status_code == 503
        assert (await client.get("/health")).status_code == 503

        # 2. Reject missing, wrong, and non-ASCII secrets with 401
        from gpu.common import verify_internal_secret

        assert verify_internal_secret("tökén-nôn-ascii", expected="top-secret-token") == (
            401,
            "Invalid internal secret",
        )
        assert verify_internal_secret("sëcret", expected="sëcret") is None

        monkeypatch.setenv("INTERNAL_API_SECRET", "top-secret-token")
        for headers in (
            {},
            {"X-Internal-Secret": ""},
            {"X-Internal-Secret": "wrong-token"},
            [(b"x-internal-secret", "tökén-nôn-ascii".encode("latin-1"))],
        ):
            r_synth = await client.post(
                "/synth",
                headers=headers,
                json={"handle": "harshal", "version": 1, "text": "hi"},
            )
            assert r_synth.status_code == 401
            assert (await client.post("/warm", headers=headers, json={})).status_code == 401
            assert (await client.get("/health", headers=headers)).status_code == 401

        # 3. Valid secret succeeds on /health, /warm, and /synth
        good = {"X-Internal-Secret": "top-secret-token"}
        r_health = await client.get("/health", headers=good)
        assert r_health.status_code == 200
        assert r_health.json() == {"ok": True, "ready": True, "cold_ms": 42}

        r_warm = await client.post("/warm", headers=good, json={"handle": "harshal", "version": 1})
        assert r_warm.status_code == 200
        assert r_warm.json() == {"ready": True, "cold_ms": 42}

        r_synth = await client.post(
            "/synth",
            headers=good,
            json={"handle": "harshal", "version": 1, "text": "Hello twin"},
        )
        assert r_synth.status_code == 200
        body = r_synth.json()
        assert base64.b64decode(body["audio_b64"]) == b"OggS-fake-s1mini"
        assert body["media_type"] == "audio/ogg; codecs=opus"
        assert body["duration_ms"] == 240


@pytest.mark.asyncio
async def test_piper_endpoint_caching_auth_and_error_handling(monkeypatch, tmp_path):
    from gpu.common import R2Client
    from gpu.speak_piper import PiperModelCache, PiperService, create_piper_app, validate_piper_response

    s3, _ = _make_fake_r2(
        {
            ("parame-private", "voice/harshal/piper/v2/model.onnx"): b"fake-onnx-model",
            ("parame-private", "voice/harshal/piper/v2/model.onnx.json"): json.dumps(
                {"audio": {"sample_rate": 22050}}
            ).encode("utf-8"),
            ("parame-private", "voice/corrupt/piper/v1/model.onnx"): b"onnx-bytes",
            ("parame-private", "voice/corrupt/piper/v1/model.onnx.json"): b"{not valid json",
        }
    )

    loads: list[tuple[str, int]] = []

    def _loader(onnx_path: Path, cfg: dict[str, Any], handle: str, version: int) -> Any:
        assert onnx_path.read_bytes() == b"fake-onnx-model"
        assert cfg["audio"]["sample_rate"] == 22050
        loads.append((handle, version))
        return {"loaded": (handle, version), "sample_rate": 22050}

    def _synth_backend(_entry: Any, _text: str):
        return (
            b"OggS-piper-audio",
            "audio/ogg; codecs=opus",
            ["p", "a", "t"],
            [1102, 2205, 1102],
            22050,
            200,
        )

    cache = PiperModelCache(
        r2=R2Client(client=s3),
        cache_dir=tmp_path / "piper",
        model_loader=_loader,
        max_models=2,
    )
    service = PiperService(model_cache=cache, synth_backend=_synth_backend, cold_ms=17)
    app = create_piper_app(service)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Fail closed when secret unset
        monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
        assert (await client.post("/synth", json={"handle": "harshal", "version": 2, "text": "hi"})).status_code == 503

        monkeypatch.setenv("INTERNAL_API_SECRET", "piper-secret")
        assert (
            await client.post(
                "/synth",
                headers=[(b"x-internal-secret", "nön-ascii".encode("latin-1"))],
                json={"handle": "harshal", "version": 2, "text": "hi"},
            )
        ).status_code == 401

        good = {"X-Internal-Secret": "piper-secret"}
        r1 = await client.post(
            "/synth",
            headers=good,
            json={"handle": "Harshal", "version": 2, "text": "pat"},
        )
        assert r1.status_code == 200
        payload = validate_piper_response(r1.json())
        assert base64.b64decode(payload["audio_b64"]) == b"OggS-piper-audio"
        assert [p["viseme"] for p in payload["phonemes"]] == ["PP", "aa", "DD"]
        assert loads == [("harshal", 2)]

        # Second request hits (handle, version) cache without reloading from R2
        r2 = await client.post(
            "/synth",
            headers=good,
            json={"handle": "harshal", "version": 2, "text": "pat again"},
        )
        assert r2.status_code == 200
        assert loads == [("harshal", 2)]

        # Missing model -> 404
        r_missing = await client.post(
            "/synth",
            headers=good,
            json={"handle": "ghost", "version": 1, "text": "hello"},
        )
        assert r_missing.status_code == 404

        # Corrupt JSON config -> 502 with sanitized detail
        r_corrupt = await client.post(
            "/synth",
            headers=good,
            json={"handle": "corrupt", "version": 1, "text": "hello"},
        )
        assert r_corrupt.status_code == 502
        assert "Traceback" not in r_corrupt.text

        # /warm returns ready + cold_ms
        r_warm = await client.post("/warm", headers=good, json={})
        assert r_warm.status_code == 200
        assert r_warm.json() == {"ready": True, "cold_ms": 17}


@pytest.mark.asyncio
async def test_path_traversal_rejected_in_helpers_and_endpoints(monkeypatch):
    from gpu.common import R2Client, piper_model_keys, s1mini_ref_keys, validate_handle, validate_version
    from gpu.speak_piper import PiperModelCache, PiperService, create_piper_app
    from gpu.speak_s1mini import ReferenceCache, S1MiniService, create_s1mini_app

    for bad_handle in ("../evil", "a/b", "a\\b", "has space", "", "a\x00b", "..", ".hidden"):
        with pytest.raises(ValueError):
            validate_handle(bad_handle)
        with pytest.raises(ValueError):
            piper_model_keys(bad_handle, 1)
        with pytest.raises(ValueError):
            s1mini_ref_keys(bad_handle)

    for bad_version in (0, -1, True, False, "1", "../2", None):
        with pytest.raises(ValueError):
            validate_version(bad_version)  # type: ignore[arg-type]

    assert piper_model_keys("Harshal", 3) == (
        "voice/harshal/piper/v3/model.onnx",
        "voice/harshal/piper/v3/model.onnx.json",
    )
    assert s1mini_ref_keys("Harshal") == [
        ("voice/harshal/refs/ref_1.wav", "voice/harshal/refs/ref_1.txt"),
        ("voice/harshal/refs/ref_2.wav", "voice/harshal/refs/ref_2.txt"),
        ("voice/harshal/refs/ref_3.wav", "voice/harshal/refs/ref_3.txt"),
    ]

    s3, _ = _make_fake_r2()
    monkeypatch.setenv("INTERNAL_API_SECRET", "s")
    headers = {"X-Internal-Secret": "s"}
    piper_app = create_piper_app(PiperService(model_cache=PiperModelCache(r2=R2Client(client=s3))))
    s1_app = create_s1mini_app(S1MiniService(ref_cache=ReferenceCache(r2=R2Client(client=s3))))

    for app in (piper_app, s1_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            r1 = await client.post(
                "/synth",
                headers=headers,
                json={"handle": "../escape", "version": 1, "text": "hello"},
            )
            assert r1.status_code in (400, 422)
            r2 = await client.post(
                "/synth",
                headers=headers,
                json={"handle": "harshal", "version": -1, "text": "hello"},
            )
            assert r2.status_code in (400, 422)


def test_webhook_poster_matches_backend_hmac_verifier():
    from gpu.common import post_webhook
    from services.jobs import verify_signature

    secret = "modal-webhook-shared-secret"
    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        sig = request.headers.get("X-ParaMe-Signature")
        assert verify_signature(secret, request.content, sig) is True
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        resp = post_webhook(
            "https://api.example.test/internal/jobs/123/complete",
            {"status": "completed", "result": {"voice_version": 2}},
            secret=secret,
            client=client,
        )

    assert resp.status_code == 200
    assert len(captured) == 1
    assert captured[0].headers["x-parame-signature"].startswith("sha256=")

    with pytest.raises(ValueError, match="MODAL_WEBHOOK_SECRET"):
        post_webhook("https://api.example.test/hook", {"ok": True}, secret="")


@pytest.mark.asyncio
async def test_s1mini_missing_and_corrupt_refs_handled_safely(monkeypatch):
    from gpu.common import R2Client
    from gpu.speak_s1mini import ReferenceCache, S1MiniService, create_s1mini_app

    s3, _ = _make_fake_r2(
        {
            ("parame-private", "voice/broken/refs/ref_1.wav"): b"not-a-wav",
            ("parame-private", "voice/broken/refs/ref_1.txt"): b"broken ref",
        }
    )
    service = S1MiniService(
        ref_cache=ReferenceCache(r2=R2Client(client=s3)),
        synth_backend=lambda _refs, _text: (b"OggS-x", "audio/ogg; codecs=opus", 100),
        ready=True,
        cold_ms=10,
    )
    app = create_s1mini_app(service)
    monkeypatch.setenv("INTERNAL_API_SECRET", "s1-key")
    headers = {"X-Internal-Secret": "s1-key"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (
            await client.post(
                "/synth",
                headers=headers,
                json={"handle": "nobody", "version": 1, "text": "hi"},
            )
        ).status_code == 404
        assert (
            await client.post(
                "/synth",
                headers=headers,
                json={"handle": "broken", "version": 1, "text": "hi"},
            )
        ).status_code == 404


def test_app_config_and_pinned_shas():
    from gpu import app as gpu_app
    from gpu.speak_piper import PIPER_COMMIT_SHA, PIPER_REPO_URL
    from gpu.speak_s1mini import FISH_SPEECH_COMMIT_SHA, FISH_SPEECH_REPO_URL

    assert gpu_app.PIPER_CONFIG == {"cpu": 2.0, "memory": 1024, "scaledown_window": 300}
    assert gpu_app.S1MINI_CONFIG == {"gpu": "L4", "scaledown_window": 300}
    assert PIPER_REPO_URL == "https://github.com/OHF-Voice/piper1-gpl.git"
    assert FISH_SPEECH_REPO_URL == "https://github.com/fishaudio/fish-speech.git"
    assert HEX40_RE.match(PIPER_COMMIT_SHA), f"Expected 40-char SHA, got {PIPER_COMMIT_SHA!r}"
    assert HEX40_RE.match(FISH_SPEECH_COMMIT_SHA), (
        f"Expected 40-char SHA, got {FISH_SPEECH_COMMIT_SHA!r}"
    )


@pytest.mark.asyncio
async def test_t1_warm_timeout_and_unready_fall_back_to_t2(monkeypatch):
    from services import tts

    monkeypatch.delenv("VOICE_T1_PROVIDER", raising=False)
    monkeypatch.setenv("MODAL_BUDGET_CENTS", "1000")
    monkeypatch.setenv("MODAL_S1MINI_URL", "https://s1mini.example.test")
    monkeypatch.setenv("INTERNAL_API_SECRET", "internal-tok")

    assert tts.T1_WARM_TIMEOUT_S == 1.8

    # 1. Cold/unready JSON {"ready": False} on HTTP 200 -> returns False
    def _unready(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ready": False, "cold_ms": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_unready)) as client:
        assert await tts.t1_endpoint_warm(client=client) is False

    # 2. Timeout (>1.8s) in warm check causes resolve_session_tier to fall back cleanly to t2
    seen_timeouts: list[Any] = []

    def _timeout(request: httpx.Request) -> httpx.Response:
        seen_timeouts.append(request.extensions.get("timeout"))
        raise httpx.ReadTimeout("cold start exceeded 1.8s")

    persona = SimpleNamespace(id="p1", active_voice_version=1, handle="harshal")
    snapshot = tts.VoiceModelSnapshot(t1_ref_version=1, t2_piper_version=1)

    orig_async_client = httpx.AsyncClient

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs):
            self._inner = orig_async_client(
                transport=httpx.MockTransport(_timeout),
                *args,
                **kwargs,
            )

        async def get(self, *args, **kwargs):
            return await self._inner.get(*args, **kwargs)

        async def aclose(self):
            await self._inner.aclose()

    monkeypatch.setattr(tts.httpx, "AsyncClient", _MockAsyncClient)
    monkeypatch.setattr(tts.budget, "allow", _always_allow_budget)

    tier = await tts.TTSRouter().resolve_session_tier(
        db=None,  # type: ignore[arg-type]
        persona=persona,
        voice_models=snapshot,
    )
    assert tier == "t2"
    assert seen_timeouts and seen_timeouts[0]["read"] == 1.8


async def _always_allow_budget(_db: Any, _provider: str, _cents: float) -> tuple[bool, float]:
    return True, 0.0
