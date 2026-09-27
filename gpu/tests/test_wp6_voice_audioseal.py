"""Tests for WP-6 Qwen3-TTS residual AudioSeal watermarker, Kokoro CPU, auth, and Kaggle dispatcher."""

from __future__ import annotations

import base64
import math
import sys
from pathlib import Path

import httpx
import pytest
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gpu.common import R2Client
from gpu.speak_kokoro import (
    KOKORO_COMMIT_SHA,
    KOKORO_LICENSE,
    KOKORO_RESOURCE_CONFIG,
    KokoroService,
    create_kokoro_app,
)
from gpu.speak_qwen3tts import (
    AUDIOSEAL_COMMIT_SHA,
    AUDIOSEAL_FRAME_SAMPLES_16K,
    QWEN3_TTS_COMMIT_SHA,
    QWEN3_TTS_LICENSE,
    QWEN3_TTS_RESOURCE_CONFIG,
    Qwen3TTSService,
    ResidualAudioSealStream,
    create_qwen3tts_app,
)
from gpu.speak_s1mini import ReferenceCache
from tools.dispatch_kaggle_train import build_kernel_metadata


def _fake_wav() -> bytes:
    payload = b"\x00\x01" * 160
    return b"RIFF" + (36 + len(payload)).to_bytes(4, "little") + b"WAVEfmt " + payload


def _fake_r2(objects: dict[tuple[str, str], bytes]):
    class _Body:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def close(self) -> None:
            return None

    class _S3:
        def get_object(self, Bucket: str, Key: str):
            if (Bucket, Key) not in objects:
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "GetObject",
                )
            return {"Body": _Body(objects[(Bucket, Key)])}

    return R2Client(client=_S3())


def test_qwen3_and_kokoro_declare_apache2_licenses_and_pinned_shas():
    assert QWEN3_TTS_LICENSE == "Apache-2.0"
    assert KOKORO_LICENSE == "Apache-2.0"
    assert QWEN3_TTS_RESOURCE_CONFIG["gpu"] == "L4"
    assert KOKORO_RESOURCE_CONFIG["cpu"] >= 1.0

    third_party = (REPO_ROOT / "gpu" / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert QWEN3_TTS_COMMIT_SHA in third_party
    assert KOKORO_COMMIT_SHA in third_party
    assert AUDIOSEAL_COMMIT_SHA in third_party


def test_residual_audioseal_preserves_sample_length_and_pads_eos_remainder():
    assert AUDIOSEAL_FRAME_SAMPLES_16K == 320
    calls: list[int] = []

    def _fake_watermark_16k(frame_320: list[float]) -> list[float]:
        assert len(frame_320) == 320
        calls.append(len(frame_320))
        # Return tiny known residual added to input.
        return [s + 0.002 for s in frame_320]

    wm = ResidualAudioSealStream(watermark_frame_16k_fn=_fake_watermark_16k)
    # 500 samples @ 24 kHz is NOT a multiple of 480 (320 @ 16k * 1.5) — forces EOS zero-pad & trim!
    pcm_24k = [0.2 * math.sin(2.0 * math.pi * 440.0 * i / 24000.0) for i in range(500)]
    out_a = wm.push_24k(pcm_24k[:250])
    out_b = wm.push_24k(pcm_24k[250:])
    out_end = wm.flush_eos()
    combined = out_a + out_b + out_end
    assert len(combined) == 500
    assert len(calls) >= 2
    # Residual added without altering gross amplitude.
    diff = max(abs(a - b) for a, b in zip(combined, pcm_24k))
    assert 0.0005 < diff < 0.01


def test_kokoro_service_rejects_empty_text():
    svc = KokoroService(synth_fn=lambda text, voice: b"\x00" * 480)
    assert svc.synthesize("Hello there", voice="af_heart") == b"\x00" * 480
    with pytest.raises(ValueError, match="text"):
        svc.synthesize("   ", voice="af_heart")
    with pytest.raises(ValueError, match="voice"):
        svc.synthesize("Hello", voice="../bad")


@pytest.mark.asyncio
async def test_kokoro_app_enforces_auth_and_returns_503_when_unloaded(monkeypatch):
    app_unloaded = create_kokoro_app(KokoroService(audioseal_enabled=True))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unloaded),
        base_url="http://test",
    ) as client:
        monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
        assert (await client.get("/health")).status_code == 503
        assert (await client.post("/synth", json={"text": "hi"})).status_code == 503

        monkeypatch.setenv("INTERNAL_API_SECRET", "kokoro-secret")
        assert (await client.post("/synth", json={"text": "hi"})).status_code == 401
        assert (
            await client.post(
                "/synth",
                headers={"X-Internal-Secret": "wrong"},
                json={"text": "hi"},
            )
        ).status_code == 401

        good = {"X-Internal-Secret": "kokoro-secret"}
        assert (await client.get("/health", headers=good)).json()["ready"] is False
        assert (await client.post("/warm", headers=good)).json()["ready"] is False
        assert (await client.post("/synth", headers=good, json={"text": "hi"})).status_code == 503

    app_ready = create_kokoro_app(
        KokoroService(synth_fn=lambda _t, _v: b"\x00\x01" * 240, audioseal_enabled=True, cold_ms=9)
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_ready),
        base_url="http://test",
    ) as client:
        monkeypatch.setenv("INTERNAL_API_SECRET", "kokoro-secret")
        good = {"X-Internal-Secret": "kokoro-secret"}
        r = await client.post("/synth", headers=good, json={"text": "hello", "voice": "af_heart"})
        assert r.status_code == 200
        assert r.content == b"\x00\x01" * 240
        assert r.headers["content-type"].startswith("audio/pcm")
        assert (
            await client.post("/synth", headers=good, json={"text": "hello", "voice": "bad/voice"})
        ).status_code == 422


@pytest.mark.asyncio
async def test_qwen3tts_app_enforces_auth_validates_refs_and_never_stubs(monkeypatch):
    r2 = _fake_r2(
        {
            ("parame-private", "voice/harshal/refs/ref_1.wav"): _fake_wav(),
            ("parame-private", "voice/harshal/refs/ref_1.txt"): b"Hi, I am Harshal.",
        }
    )
    app_unloaded = create_qwen3tts_app(Qwen3TTSService(ref_cache=ReferenceCache(r2=r2)))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_unloaded),
        base_url="http://test",
    ) as client:
        monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
        assert (
            await client.post("/synth", json={"handle": "harshal", "version": 1, "text": "hi"})
        ).status_code == 503

        monkeypatch.setenv("INTERNAL_API_SECRET", "qwen-secret")
        assert (
            await client.post("/synth", json={"handle": "harshal", "version": 1, "text": "hi"})
        ).status_code == 401
        good = {"X-Internal-Secret": "qwen-secret"}
        r_health = await client.get("/health", headers=good)
        assert r_health.status_code == 200
        assert r_health.json()["ready"] is False
        assert (
            await client.post(
                "/synth",
                headers=good,
                json={"handle": "harshal", "version": 1, "text": "hi"},
            )
        ).status_code == 503

    app_ready = create_qwen3tts_app(
        Qwen3TTSService(
            ref_cache=ReferenceCache(r2=r2),
            synth_backend=lambda _refs, _t, _m, _l: (b"OggS-qwen", "audio/ogg; codecs=opus", 320),
            ready=True,
            cold_ms=55,
            audioseal_enabled=True,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_ready),
        base_url="http://test",
    ) as client:
        monkeypatch.setenv("INTERNAL_API_SECRET", "qwen-secret")
        good = {"X-Internal-Secret": "qwen-secret"}
        assert (
            await client.post(
                "/synth",
                headers=good,
                json={"handle": "../evil", "version": 1, "text": "hi"},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/synth",
                headers=good,
                json={"handle": "missing", "version": 1, "text": "hi"},
            )
        ).status_code == 404
        r = await client.post(
            "/synth",
            headers=good,
            json={"handle": "harshal", "version": 1, "text": "Hello twin"},
        )
        assert r.status_code == 200
        body = r.json()
        assert base64.b64decode(body["audio_b64"]) == b"OggS-qwen"
        assert body["media_type"] == "audio/ogg; codecs=opus"
        assert body["duration_ms"] == 320
        assert body["audioseal"] is True


def test_kaggle_dispatch_hard_asserts_is_private():
    meta = build_kernel_metadata(
        username="harshalsp07",
        slug="parame-voice-train-test",
        title="ParaMe Voice Train",
        is_private=True,
    )
    assert meta["is_private"] is True
    assert meta["enable_gpu"] is True

    with pytest.raises(ValueError, match="is_private"):
        build_kernel_metadata(
            username="harshalsp07",
            slug="parame-voice-train-test",
            title="ParaMe Voice Train",
            is_private=False,
        )
