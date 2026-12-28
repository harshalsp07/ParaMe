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
        "ih",
        "oh",
        "ou",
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

    # Cross-check directly against twin-core/src/timeline.rs::VISEME_NAMES
    timeline_rs = (REPO_ROOT / "twin-core" / "src" / "timeline.rs").read_text(encoding="utf-8")
    match = re.search(
        r"pub const VISEME_NAMES: \[&str; VISEME_COUNT\] = \[(.*?)\];",
        timeline_rs,
        flags=re.DOTALL,
    )
    assert match is not None
    twin_core_visemes = frozenset(re.findall(r'"([^"]+)"', match.group(1)))
    assert OCULUS_VISEMES == twin_core_visemes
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
        # Close-front vowels & palatal glide -> ih
        "i": "ih",
        "ɪ": "ih",
        "j": "ih",
        "y": "ih",
        "iː": "ih",
        # Rounded mid/back vowels -> oh
        "o": "oh",
        "ɔ": "oh",
        "ɒ": "oh",
        # Close-back rounded vowels & labiovelar glide -> ou
        "u": "ou",
        "ʊ": "ou",
        "w": "ou",
        "uː": "ou",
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
    assert timings[3]["viseme"] == "oh"
    assert timings[4]["viseme"] == "sil"
    assert all(t["t_ms"] >= 0 and t["dur_ms"] >= 1 for t in timings)
    assert sum(t["dur_ms"] for t in timings) == 372

    # Tiny durations must never emit dur_ms == 0 (twin-core rejects dur_ms <= 0).
    promoted = extract_phoneme_timings(
        ["p", "a", "t"],
        [1, 1000, 1],
        sample_rate=22050,
        total_duration_ms=20,
    )
    assert len(promoted) == 3
    assert all(t["dur_ms"] >= 1 for t in promoted)
    assert sum(t["dur_ms"] for t in promoted) == 20

    # When total_duration_ms < len(phonemes), drop 0 ms entries while keeping sum exact.
    dropped = extract_phoneme_timings(
        ["p", "a", "t", "s"],
        [1, 1, 1, 1],
        sample_rate=22050,
        total_duration_ms=2,
    )
    assert len(dropped) == 2
    assert all(t["dur_ms"] >= 1 for t in dropped)
    assert sum(t["dur_ms"] for t in dropped) == 2
    assert extract_phoneme_timings(["p", "a"], None, sample_rate=22050, total_duration_ms=0) == []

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

    # Reject bad viseme, zero duration, bad base64, missing key, bool duration
    for bad in (
        {**valid_payload, "phonemes": [{"t_ms": 0, "dur_ms": 10, "viseme": "BOGUS"}]},
        {**valid_payload, "phonemes": [{"t_ms": 0, "dur_ms": 10, "viseme": "I"}]},
        {**valid_payload, "phonemes": [{"t_ms": 0, "dur_ms": 0, "viseme": "aa"}]},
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
    assert gpu_app.S1MINI_CONFIG == {"gpu": ["L4", "A10G"], "scaledown_window": 300}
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


def test_piper_default_synth_prefers_synthesize_over_stream_raw(monkeypatch):
    from gpu import speak_piper

    captured_pcm: list[bytes] = []

    def _fake_encode(pcm: bytes, sample_rate: int, channels: int = 1, **_kwargs: Any) -> bytes:
        assert sample_rate == 22050
        assert channels == 1
        captured_pcm.append(pcm)
        return b"OggS-fake-piper"

    monkeypatch.setattr(speak_piper, "encode_pcm_to_ogg_opus", _fake_encode)

    class _DualMethodVoice:
        def __init__(self) -> None:
            self.synthesize_called = False
            self.stream_raw_called = False

        def phonemize(self, _text: str) -> list[list[str]]:
            return [["p", "a", "t"]]

        def synthesize(self, _text: str):
            self.synthesize_called = True
            yield SimpleNamespace(
                audio_int16_bytes=b"\x01\x00" * 441,
                phoneme_durations=[110.0, 220.0, 111.0],
            )

        def synthesize_stream_raw(self, _text: str):
            self.stream_raw_called = True
            yield b"\x02\x00" * 441

    dual = _DualMethodVoice()
    opus, media_type, phonemes, durations, sr, duration_ms = speak_piper._default_synth_backend(
        {"voice": dual, "sample_rate": 22050},
        "pat",
    )
    assert dual.synthesize_called is True
    assert dual.stream_raw_called is False
    assert opus == b"OggS-fake-piper"
    assert media_type == "audio/ogg; codecs=opus"
    assert phonemes == ["p", "a", "t"]
    assert durations == [110.0, 220.0, 111.0]
    assert sr == 22050
    assert duration_ms == 20
    assert captured_pcm == [b"\x01\x00" * 441]

    class _LegacyVoice:
        def __init__(self) -> None:
            self.stream_raw_called = False

        def synthesize_stream_raw(self, _text: str):
            self.stream_raw_called = True
            yield b"\x03\x00" * 220

    legacy = _LegacyVoice()
    _, _, leg_phonemes, leg_durations, _, leg_ms = speak_piper._default_synth_backend(
        {"voice": legacy, "sample_rate": 22050},
        "hi",
    )
    assert legacy.stream_raw_called is True
    assert leg_phonemes == []
    assert leg_durations is None
    assert leg_ms == 10


def test_s1mini_load_checks_sentinel_and_commits_volume(monkeypatch, tmp_path):
    import types

    from gpu import speak_s1mini

    model_dir = tmp_path / "openaudio-s1-mini"
    model_dir.mkdir()
    # Poisoned partial directory (missing codec.pth sentinel)
    (model_dir / "partial.bin").write_bytes(b"incomplete")

    downloads: list[tuple[str, str]] = []
    commits: list[str] = []

    fake_hf = types.ModuleType("huggingface_hub")

    def _snapshot_download(repo_id: str, local_dir: str) -> str:
        downloads.append((repo_id, local_dir))
        (Path(local_dir) / "codec.pth").write_bytes(b"fake-codec-weights")
        return local_dir

    fake_hf.snapshot_download = _snapshot_download  # type: ignore[attr-defined]

    fake_inf = types.ModuleType("fish_speech.inference_engine")
    fake_inf.TTSInferenceEngine = lambda **kwargs: SimpleNamespace(**kwargs)  # type: ignore[attr-defined]

    fake_dac = types.ModuleType("fish_speech.models.dac.inference")
    fake_dac.load_model = lambda **kwargs: SimpleNamespace(**kwargs)  # type: ignore[attr-defined]

    fake_t2s = types.ModuleType("fish_speech.models.text2semantic.inference")
    fake_t2s.launch_thread_safe_queue = lambda **kwargs: SimpleNamespace(**kwargs)  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)
    monkeypatch.setitem(sys.modules, "fish_speech.inference_engine", fake_inf)
    monkeypatch.setitem(sys.modules, "fish_speech.models.dac.inference", fake_dac)
    monkeypatch.setitem(sys.modules, "fish_speech.models.text2semantic.inference", fake_t2s)

    fake_volume = SimpleNamespace(commit=lambda: commits.append("committed"))

    # 1. Partial dir missing codec.pth triggers download AND volume.commit()
    speak_s1mini._load_s1mini_model(str(model_dir), volume=fake_volume)
    assert len(downloads) == 1
    assert commits == ["committed"]

    # 2. Second load with codec.pth present skips download and commit
    speak_s1mini._load_s1mini_model(str(model_dir), volume=fake_volume)
    assert len(downloads) == 1
    assert commits == ["committed"]

    # 3. Download that finishes without creating codec.pth fails loudly without committing
    empty_dir = tmp_path / "broken-s1-mini"
    fake_hf.snapshot_download = lambda repo_id, local_dir: (  # type: ignore[attr-defined]
        Path(local_dir).mkdir(parents=True, exist_ok=True) or local_dir
    )
    with pytest.raises(RuntimeError, match="codec.pth"):
        speak_s1mini._load_s1mini_model(str(empty_dir), volume=fake_volume)
    assert commits == ["committed"]


def _make_fake_numpy():
    """Minimal pure-Python numpy subset for testing waveform dtype/shape normalization."""
    import struct

    class _FakeDtype:
        def __init__(self, name: str) -> None:
            self.name = name
            self.kind = {"int16": "i", "int32": "i", "int8": "i", "uint8": "u", "float32": "f", "float64": "f"}[name]
            self.itemsize = {"int16": 2, "int32": 4, "int8": 1, "uint8": 1, "float32": 4, "float64": 8}[name]

        def __eq__(self, other: object) -> bool:
            if isinstance(other, _FakeDtype):
                return self.name == other.name
            return self.name == other

        def __str__(self) -> str:
            return self.name

    class _FakeArray:
        def __init__(self, data: Any, dtype: _FakeDtype | str = "float32") -> None:
            self.data = data
            self.dtype = dtype if isinstance(dtype, _FakeDtype) else _FakeDtype(dtype)
            self.shape = self._compute_shape(data)
            self.ndim = len(self.shape)
            total = 1
            for dim in self.shape:
                total *= dim
            self.size = total

        @staticmethod
        def _compute_shape(data: Any) -> tuple[int, ...]:
            if not isinstance(data, list):
                return ()
            if len(data) == 0:
                return (0,)
            return (len(data),) + _FakeArray._compute_shape(data[0])

        def _map(self, fn):
            def _walk(node):
                if isinstance(node, list):
                    return [_walk(x) for x in node]
                return fn(node)

            return _walk(self.data)

        def astype(self, target_dtype: _FakeDtype | str) -> _FakeArray:
            dt = target_dtype if isinstance(target_dtype, _FakeDtype) else _FakeDtype(str(target_dtype))
            caster = int if dt.kind in ("i", "u") else float
            return _FakeArray(self._map(caster), dt)

        def __truediv__(self, scalar: float) -> _FakeArray:
            return _FakeArray(self._map(lambda x: float(x) / float(scalar)), "float32")

        def __sub__(self, scalar: float) -> _FakeArray:
            return _FakeArray(self._map(lambda x: float(x) - float(scalar)), "float32")

        def __mul__(self, scalar: float) -> _FakeArray:
            return _FakeArray(self._map(lambda x: float(x) * float(scalar)), "float32")

        def __getitem__(self, key: Any) -> _FakeArray:
            if isinstance(key, int):
                return _FakeArray(self.data[key], self.dtype)
            if isinstance(key, tuple) and key[0] == slice(None) and isinstance(key[1], int):
                return _FakeArray([row[key[1]] for row in self.data], self.dtype)
            raise NotImplementedError(key)

        def tobytes(self) -> bytes:
            assert self.dtype.name == "int16"
            assert self.ndim == 1
            return struct.pack(f"<{len(self.data)}h", *self.data)

    def _asarray(obj: Any) -> _FakeArray:
        if isinstance(obj, _FakeArray):
            return obj
        return _FakeArray(obj, "float32")

    def _clip(arr: _FakeArray, lo: float, hi: float) -> _FakeArray:
        return _FakeArray(arr._map(lambda x: max(lo, min(hi, float(x)))), arr.dtype)

    def _mean(arr: _FakeArray, axis: int = 0) -> _FakeArray:
        assert arr.ndim == 2
        if axis == 0:
            rows = len(arr.data)
            cols = len(arr.data[0])
            return _FakeArray([sum(arr.data[r][c] for r in range(rows)) / rows for c in range(cols)], "float32")
        if axis == 1:
            return _FakeArray([sum(row) / len(row) for row in arr.data], "float32")
        raise ValueError(axis)

    return SimpleNamespace(
        array=lambda data, dtype="float32": _FakeArray(data, dtype),
        asarray=_asarray,
        clip=_clip,
        mean=_mean,
        int8=_FakeDtype("int8"),
        int16=_FakeDtype("int16"),
        int32=_FakeDtype("int32"),
        uint8=_FakeDtype("uint8"),
        float32=_FakeDtype("float32"),
        float64=_FakeDtype("float64"),
    )


def test_s1mini_waveform_normalizes_int16_and_2d_shapes():
    import struct

    from gpu.speak_s1mini import normalize_waveform_to_pcm_int16

    fake_np = _make_fake_numpy()

    ceiling_i16 = int(round((10.0 ** (-1.0 / 20.0)) * 32767.0))

    # 1. int16 is scaled by 32768.0 and softly limited to -1 dBTP, never hard-clipped
    pcm_i16, count_i16 = normalize_waveform_to_pcm_int16(
        fake_np.array([0, 16384, -32768, 32767], dtype="int16"),
        np_mod=fake_np,
    )
    assert count_i16 == 4
    samples_i16 = list(struct.unpack("<4h", pcm_i16))
    assert samples_i16[0] == 0
    assert 16380 <= samples_i16[1] <= 16385
    assert -ceiling_i16 <= samples_i16[2] <= -28000
    assert 28000 <= samples_i16[3] <= ceiling_i16

    # 2. 2D (1, N) must return N samples (not len == 1!)
    row_2d = fake_np.array([[0.0, 0.5, -0.5, 1.0, -1.0]], dtype="float32")
    pcm_2d, count_2d = normalize_waveform_to_pcm_int16(row_2d, np_mod=fake_np)
    assert count_2d == 5
    samples_2d = list(struct.unpack("<5h", pcm_2d))
    assert samples_2d[0] == 0
    assert samples_2d[1] == 16383 and samples_2d[2] == -16383
    assert 28000 <= samples_2d[3] <= ceiling_i16
    assert -ceiling_i16 <= samples_2d[4] <= -28000
    assert samples_2d[3] == -samples_2d[4]

    # 3. 2D (2, 3) channel-first stereo and (3, 2) channel-last stereo average to mono safely
    stereo_2d = fake_np.array([[0, 16384, 32767], [16384, 0, 32767]], dtype="int16")
    pcm_stereo, count_stereo = normalize_waveform_to_pcm_int16(stereo_2d, np_mod=fake_np)
    assert count_stereo == 3
    samples_stereo = list(struct.unpack("<3h", pcm_stereo))
    assert all(8188 <= s <= 8195 for s in samples_stereo[:2])
    assert 28000 <= samples_stereo[2] <= ceiling_i16

    stereo_last = fake_np.array([[0, 16384], [16384, 0], [32767, 32767]], dtype="int16")
    pcm_last, count_last = normalize_waveform_to_pcm_int16(stereo_last, np_mod=fake_np)
    assert count_last == 3
    assert list(struct.unpack("<3h", pcm_last)) == samples_stereo

    # 4. int32 and uint8 normalize accurately
    pcm_i32, count_i32 = normalize_waveform_to_pcm_int16(
        fake_np.array([0, 1073741824, -2147483648], dtype="int32"),
        np_mod=fake_np,
    )
    assert count_i32 == 3
    s_i32 = list(struct.unpack("<3h", pcm_i32))
    assert s_i32[0] == 0 and 16380 <= s_i32[1] <= 16385
    assert -ceiling_i16 <= s_i32[2] <= -28000

    pcm_u8, count_u8 = normalize_waveform_to_pcm_int16(
        fake_np.array([0, 128, 255], dtype="uint8"),
        np_mod=fake_np,
    )
    assert count_u8 == 3
    s_u8 = list(struct.unpack("<3h", pcm_u8))
    assert s_u8[0] <= -28000 and s_u8[1] == 0
    assert 28000 <= s_u8[2] <= ceiling_i16

    # 5. Reject >2D shape and empty arrays
    with pytest.raises(ValueError, match="shape"):
        normalize_waveform_to_pcm_int16(fake_np.array([[[0.0, 0.1]]], dtype="float32"), np_mod=fake_np)
    with pytest.raises(ValueError, match="non-empty"):
        normalize_waveform_to_pcm_int16(fake_np.array([], dtype="float32"), np_mod=fake_np)



def test_soft_limit_pcm_float_ceils_peaks_without_hard_clipping():
    from gpu.common import SOFT_LIMIT_CEILING, SOFT_LIMIT_KNEE, soft_limit_pcm_float

    assert 0.1 < SOFT_LIMIT_KNEE < SOFT_LIMIT_CEILING <= 1.0
    assert abs(SOFT_LIMIT_CEILING - 10 ** (-1.0 / 20.0)) < 1e-9
    # Quiet material passes through untouched.
    assert soft_limit_pcm_float([0.0, 0.25, -0.5], knee=SOFT_LIMIT_KNEE, ceiling=SOFT_LIMIT_CEILING) == [0.0, 0.25, -0.5]
    # Peaks are monotonically compressed toward the ceiling and signed symmetrically.
    vals = soft_limit_pcm_float([0.95, 1.0, 1.5, 4.0, -4.0], knee=SOFT_LIMIT_KNEE, ceiling=SOFT_LIMIT_CEILING)
    assert all(abs(v) <= SOFT_LIMIT_CEILING + 1e-6 for v in vals)
    assert vals[0] < vals[1] < vals[2] < SOFT_LIMIT_CEILING
    assert vals[3] <= SOFT_LIMIT_CEILING and vals[3] > vals[2]
    assert vals[4] == -vals[3]


def test_encode_pcm_to_ogg_opus_uses_48khz_64k_audio_flags(monkeypatch):
    from gpu import common

    seen: dict[str, Any] = {}

    def _fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stdout=b"OggS-ok", stderr=b"")

    monkeypatch.setattr(common.subprocess, "run", _fake_run)
    out = common.encode_pcm_to_ogg_opus(b"\x00\x00" * 480, 24000)
    assert out == b"OggS-ok"
    cmd = seen["cmd"]
    assert cmd[cmd.index("-b:a") + 1] == "64k"
    assert cmd[cmd.index("-application") + 1] == "audio"
    assert cmd[-3:] == ["-f", "ogg", "pipe:1"]
    ar_values = [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "-ar"]
    assert "24000" in ar_values and ar_values[-1] == "48000"


def test_soft_limit_pcm_float_has_headroom_and_preserves_quiet_audio():
    from gpu.common import SOFT_LIMIT_CEILING, SOFT_LIMIT_KNEE, soft_limit_pcm_float

    assert 0.88 <= SOFT_LIMIT_CEILING <= 0.90  # -1 dBTP headroom
    assert SOFT_LIMIT_KNEE == 0.85

    assert soft_limit_pcm_float([0.0, 0.25, -0.5, 0.85]) == [0.0, 0.25, -0.5, 0.85]

    limited = soft_limit_pcm_float([1.0, -1.0, 2.5, -4.0])
    assert all(abs(v) <= SOFT_LIMIT_CEILING + 1e-6 for v in limited)
    assert limited[0] > 0.85 and limited[1] < -0.85
    assert limited[2] > limited[0] and limited[3] < limited[1]
    assert soft_limit_pcm_float(1.5) <= SOFT_LIMIT_CEILING + 1e-6
    assert soft_limit_pcm_float(float("nan")) == 0.0
    assert soft_limit_pcm_float(float("inf")) == 0.0


def test_encode_pcm_to_ogg_opus_uses_high_quality_48khz_opus(monkeypatch):
    from gpu import common

    seen: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: Any) -> SimpleNamespace:
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stdout=b"OggS-opus")

    monkeypatch.setattr(common.subprocess, "run", _fake_run)
    encoded = common.encode_pcm_to_ogg_opus(b"\x00\x00" * 480, 24000)
    assert encoded == b"OggS-opus"
    cmd = seen[0]
    assert cmd[cmd.index("-b:a") + 1] == "64k"
    assert cmd[cmd.index("-application") + 1] == "audio"
    ar_values = [cmd[i + 1] for i, token in enumerate(cmd) if token == "-ar"]
    assert "24000" in ar_values and ar_values[-1] == "48000"


def test_apply_residual_audioseal_24k_batch_and_stream_paths():
    from gpu.speak_qwen3tts import apply_residual_audioseal_24k

    samples_24k = [0.25 * ((i % 7) - 3) / 3.0 for i in range(960)]
    calls: list[int] = []

    def _batch_wm(xs: list[float]) -> list[float]:
        calls.append(len(xs))
        return [x + 0.01 for x in xs]

    _batch_wm.supports_batch = True  # type: ignore[attr-defined]
    out_batch = apply_residual_audioseal_24k(samples_24k, _batch_wm)
    assert calls == [640]
    assert len(out_batch) == 960
    assert abs(out_batch[100] - (samples_24k[100] + 0.01)) < 1e-6

    stream_calls: list[int] = []

    def _stream_wm(xs: list[float]) -> list[float]:
        stream_calls.append(len(xs))
        return [x + 0.01 for x in xs]

    out_stream = apply_residual_audioseal_24k(samples_24k, _stream_wm)
    assert stream_calls == [320, 320]
    assert len(out_stream) == 960
    assert abs(out_stream[100] - (samples_24k[100] + 0.01)) < 1e-6


def test_qwen3tts_voice_prompt_cache_reuses_prompt():
    from gpu.speak_qwen3tts import _get_or_create_voice_prompt, _prompt_cache
    from gpu.speak_s1mini import ReferenceClip

    _prompt_cache.clear()
    calls = 0

    class _FakeEngine:
        def create_voice_clone_prompt(self, **_kwargs: Any) -> dict[str, str]:
            nonlocal calls
            calls += 1
            return {"id": f"prompt-{calls}"}

    clip = ReferenceClip(index=1, wav_bytes=b"RIFFuniq", transcript="Hello world.")
    eng = _FakeEngine()
    p1 = _get_or_create_voice_prompt(eng, clip)
    p2 = _get_or_create_voice_prompt(eng, clip)
    assert p1 == p2 == {"id": "prompt-1"}
    assert calls == 1
