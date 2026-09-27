"""Contract tests for gpu/train_voice.py ECAPA consent verification -> /api/consent/verify."""

from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for path_entry in (str(REPO_ROOT), str(BACKEND_DIR)):
    if path_entry not in sys.path:
        sys.path.insert(0, path_entry)

from gpu.common import R2Client
from gpu.train_voice import post_consent_verification, run_train_voice_pipeline
from routers.consent import VerifyRequest


def _make_memory_r2(objects: dict[tuple[str, str], bytes]) -> tuple[R2Client, dict[tuple[str, str], bytes]]:
    store = dict(objects)

    class _Body:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def close(self) -> None:
            return None

    class _FakeS3:
        def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            if (Bucket, Key) not in store:
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "GetObject",
                )
            return {"Body": _Body(store[(Bucket, Key)])}

        def put_object(self, **kwargs: Any) -> dict[str, Any]:
            store[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"]
            return {"ETag": "fake"}

    return R2Client(client=_FakeS3()), store


def _fake_runner(cmd: Any, _cwd: Path | None = None) -> None:
    args = list(cmd)
    joined = " ".join(args)
    if args[0] == "ffmpeg":
        out = Path(args[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"RIFF22050")
    elif "piper.train" in joined and "fit" in args:
        ckpt = Path(args[args.index("--default_root_dir") + 1]) / "last.ckpt"
        ckpt.parent.mkdir(parents=True, exist_ok=True)
        ckpt.write_bytes(b"ckpt")
    elif "export_onnx" in joined:
        out = Path(args[args.index("--output-file") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"onnx")
        out.with_suffix(".onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}}))


def _fake_base_ckpt(dest: Path) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"base-ckpt")
    return True


def test_post_consent_verification_matches_backend_verify_request(monkeypatch):
    sha = hashlib.sha256(b"RIFFconsent").hexdigest()
    seen: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        # Validate directly against backend/routers/consent.py:VerifyRequest
        parsed = VerifyRequest.model_validate(body)
        assert parsed.persona_handle == "harshal"
        assert parsed.nonce == "AB12CD34"
        assert parsed.audio_sha256 == sha
        assert parsed.cosine_score == pytest.approx(0.91)
        seen.append((str(request.url), dict(request.headers), body))
        return httpx.Response(200, json={"status": "verified", "ledger_hash": "deadbeef"})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        post_consent_verification(
            "https://api.example.test/api/consent/verify",
            {
                "persona_handle": "harshal",
                "nonce": "AB12CD34",
                "audio_sha256": sha,
                "cosine_score": 0.91,
            },
            "owner-jwt-token",
            internal_secret="internal-secret",
            client=client,
        )

    assert len(seen) == 1
    url, headers, _body = seen[0]
    assert url == "https://api.example.test/api/consent/verify"
    assert headers["x-internal-secret"] == "internal-secret"
    assert headers["authorization"] == "Bearer owner-jwt-token"

    monkeypatch.delenv("INTERNAL_API_SECRET", raising=False)
    with pytest.raises(ValueError, match="INTERNAL_API_SECRET"):
        post_consent_verification(
            "https://api.example.test/api/consent/verify",
            {"persona_handle": "harshal", "nonce": "AB12CD34", "audio_sha256": sha, "cosine_score": 0.9},
            "owner-jwt-token",
        )
    with pytest.raises(ValueError, match="consent_auth_token"):
        post_consent_verification(
            "https://api.example.test/api/consent/verify",
            {"persona_handle": "harshal", "nonce": "AB12CD34", "audio_sha256": sha, "cosine_score": 0.9},
            None,
            internal_secret="internal-secret",
        )


def test_train_voice_emits_consent_sha_and_calls_verify_when_nonce_present(tmp_path):
    handle = "harshal"
    consent_bytes = b"RIFFconsent-verified"
    expected_sha = hashlib.sha256(consent_bytes).hexdigest()
    objects = {
        ("parame-private", f"voice/{handle}/takes/consent/c1.wav"): consent_bytes,
        ("parame-private", f"voice/{handle}/takes/speech/s1.wav"): b"RIFFspeech-1",
    }
    r2, store = _make_memory_r2(objects)
    verify_calls: list[tuple[str, dict[str, Any], str | None]] = []

    res = run_train_voice_pipeline(
        job_id="job-consent-1",
        payload={
            "handle": handle,
            "version": 1,
            "consent_take": {"prompt_id": "c1", "r2_key": f"voice/{handle}/takes/consent/c1.wav", "duration_s": 5.0},
            "speech_takes": [
                {
                    "prompt_id": "s1",
                    "r2_key": f"voice/{handle}/takes/speech/s1.wav",
                    "duration_s": 320.0,
                    "transcript": "hello world",
                }
            ],
            "singing_takes": [],
            "webhook_base_url": "https://api.example.test",
            "consent_nonce": "ab12cd34",
            "consent_auth_token": "jwt-tok",
        },
        r2=r2,
        embedder=lambda _p: [0.8, 0.6],
        runner=_fake_runner,
        webhook_fn=lambda _u, _b: None,
        consent_verify_fn=lambda u, b, t: verify_calls.append((u, b, t)),
        base_checkpoint_downloader=_fake_base_ckpt,
        workdir=tmp_path / "work1",
        weights_dir=tmp_path / "weights1",
        rng=random.Random(1),
    )

    assert res["consent_audio_sha256"] == expected_sha
    assert res["consent_verified"] is True
    assert res["consent_ledger_recorded"] is True
    assert len(verify_calls) == 1
    assert verify_calls[0][0] == "https://api.example.test/api/consent/verify"
    assert VerifyRequest.model_validate(verify_calls[0][1]).nonce == "AB12CD34"
    assert verify_calls[0][1]["audio_sha256"] == expected_sha
    assert verify_calls[0][2] == "jwt-tok"
    emb_json = json.loads(store[("parame-private", f"voice/{handle}/consent/v1/embedding.json")].decode("utf-8"))
    assert emb_json["audio_sha256"] == expected_sha

    # Best-effort: failure in /api/consent/verify does not abort training (completion webhook persists consent_verified_at)
    def _boom(_u: str, _b: dict[str, Any], _t: str | None) -> None:
        raise RuntimeError("transient network error")

    res_soft = run_train_voice_pipeline(
        job_id="job-consent-2",
        payload={
            "handle": handle,
            "version": 2,
            "consent_take": {"prompt_id": "c1", "r2_key": f"voice/{handle}/takes/consent/c1.wav", "duration_s": 5.0},
            "speech_takes": [
                {
                    "prompt_id": "s1",
                    "r2_key": f"voice/{handle}/takes/speech/s1.wav",
                    "duration_s": 320.0,
                    "transcript": "hello world",
                }
            ],
            "singing_takes": [],
            "webhook_base_url": "https://api.example.test",
            "consent_nonce": "xy98zw76",
            "consent_auth_token": "jwt-tok",
        },
        r2=r2,
        embedder=lambda _p: [0.8, 0.6],
        runner=_fake_runner,
        webhook_fn=lambda _u, _b: None,
        consent_verify_fn=_boom,
        base_checkpoint_downloader=_fake_base_ckpt,
        workdir=tmp_path / "work2",
        weights_dir=tmp_path / "weights2",
        rng=random.Random(1),
    )
    assert res_soft["consent_verified"] is True
    assert res_soft["consent_ledger_recorded"] is False
