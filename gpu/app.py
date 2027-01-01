"""Modal application entrypoint for ParaMe serverless voice & avatar services.

Deploy after authenticating Modal and creating the `parame-secrets` secret:
    modal deploy gpu/app.py

Modal requires `@app.function` and `@app.cls` decorators to live at module
global scope unless `serialized=True`. The `register_*` helpers in each
sibling module remain intact for unit/contract tests.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from gpu.build_face import (
    BUILD_FACE_RESOURCE_CONFIG,
    build_face_image,
    run_build_face_pipeline,
)
from gpu.build_face_relight import HRAVATAR_RESOURCE_CONFIG, execute_hravatar_relight_job
from gpu.build_full_body import LHM_RESOURCE_CONFIG, execute_full_body_lhm_job
from gpu.generate_3d_asset import TRELLIS_RESOURCE_CONFIG, execute_generate_3d_asset_job
from gpu.generate_3d_room import ROOM_GEN_RESOURCE_CONFIG, execute_generate_3d_room_job
from gpu.speak_chatterbox import CHATTERBOX_RESOURCE_CONFIG, run_chatterbox_clip
from gpu.common import SECRETS_NAME, WEIGHTS_MOUNT_PATH, WEIGHTS_VOLUME_NAME
from gpu.sing import SING_RESOURCE_CONFIG, run_sing_pipeline, sing_image
from gpu.speak_kokoro import (
    KOKORO_RESOURCE_CONFIG,
    build_kokoro_image,
    create_kokoro_app,
    start_kokoro_service,
)
from gpu.speak_piper import (
    DEFAULT_CACHE_DIR as PIPER_DEFAULT_CACHE_DIR,
    PIPER_RESOURCE_CONFIG,
    PiperModelCache,
    PiperService,
    build_piper_image,
    create_piper_app,
)
from gpu.speak_qwen3tts import (
    QWEN3_TTS_RESOURCE_CONFIG,
    build_qwen3tts_image,
    create_qwen3tts_app,
    start_qwen3tts_service,
)
from gpu.speak_s1mini import (
    S1MINI_RESOURCE_CONFIG,
    ReferenceCache,
    S1MiniService,
    _load_s1mini_model,
    _run_fish_speech_backend,
    build_s1mini_image,
    create_s1mini_app,
)
from gpu.train_voice import (
    TRAIN_VOICE_RESOURCE_CONFIG,
    build_train_voice_image,
    run_train_voice_pipeline,
)

APP_NAME = "parame-voice"
BUILD_FACE_CONFIG = dict(BUILD_FACE_RESOURCE_CONFIG)
PIPER_CONFIG = dict(PIPER_RESOURCE_CONFIG)
S1MINI_CONFIG = dict(S1MINI_RESOURCE_CONFIG)
SING_CONFIG = dict(SING_RESOURCE_CONFIG)
TRAIN_VOICE_CONFIG = dict(TRAIN_VOICE_RESOURCE_CONFIG)

try:
    import modal as _modal  # type: ignore[import-not-found]
except ImportError:
    _modal = None

if _modal is not None:
    app = _modal.App(APP_NAME)
    weights_volume = _modal.Volume.from_name(WEIGHTS_VOLUME_NAME, create_if_missing=True)
    parame_secrets = _modal.Secret.from_name(SECRETS_NAME)

    _fbx_wheel_url = os.environ.get("FBX_SDK_WHEEL_URL", "").strip()
    _build_face_image = (
        build_face_image(_modal, fbx_wheel_url=_fbx_wheel_url)
        if _fbx_wheel_url.startswith("https://")
        else build_face_image(_modal, oss_mode=True)
    )

    @app.function(
        image=_build_face_image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **BUILD_FACE_RESOURCE_CONFIG,
    )
    def build_face(
        job_id: str,
        handle: str,
        photo_key: str,
        version: int,
        mode: str = "single_lam",
        bundle_key: str | None = None,
        look_name: str | None = None,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        del look_name
        return run_build_face_pipeline(
            job_id=job_id,
            handle=handle,
            photo_key=photo_key,
            version=version,
            mode=mode,
            bundle_key=bundle_key,
            webhook_base_url=webhook_base_url,
            volume=weights_volume,
        )

    @app.cls(
        image=build_piper_image(_modal),
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **PIPER_RESOURCE_CONFIG,
    )
    class PiperCPU:
        @_modal.enter()
        def start(self) -> None:
            t0 = time.monotonic()
            cache_dir = Path(os.environ.get("PIPER_CACHE_DIR", str(PIPER_DEFAULT_CACHE_DIR)))
            self._service = PiperService(
                model_cache=PiperModelCache(cache_dir=cache_dir),
                cold_ms=0,
            )
            self._service.cold_ms = int(round((time.monotonic() - t0) * 1000.0))

        @_modal.asgi_app()
        def api(self):
            return create_piper_app(self._service)

    @app.cls(
        image=build_s1mini_image(_modal),
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **S1MINI_RESOURCE_CONFIG,
    )
    class S1MiniL4:
        @_modal.enter()
        def start(self) -> None:
            t0 = time.monotonic()
            model_dir = os.environ.get(
                "FISH_SPEECH_MODEL_DIR",
                f"{WEIGHTS_MOUNT_PATH}/openaudio-s1-mini",
            )
            engine = _load_s1mini_model(model_dir, volume=weights_volume)
            cold_ms = int(round((time.monotonic() - t0) * 1000.0))
            self._service = S1MiniService(
                ref_cache=ReferenceCache(),
                synth_backend=lambda refs, text: _run_fish_speech_backend(engine, refs, text),
                ready=True,
                cold_ms=cold_ms,
            )

        @_modal.asgi_app()
        def api(self):
            return create_s1mini_app(self._service)

    @app.cls(
        image=build_kokoro_image(_modal),
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **KOKORO_RESOURCE_CONFIG,
    )
    class KokoroCPU:
        @_modal.enter()
        def start(self) -> None:
            self._service = start_kokoro_service(weights_dir=Path(WEIGHTS_MOUNT_PATH))

        @_modal.asgi_app()
        def api(self):
            return create_kokoro_app(self._service)

    @app.cls(
        image=build_qwen3tts_image(_modal),
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **QWEN3_TTS_RESOURCE_CONFIG,
    )
    class Qwen3TTSL4:
        @_modal.enter()
        def start(self) -> None:
            self._service = start_qwen3tts_service(volume=weights_volume)

        @_modal.asgi_app()
        def api(self):
            return create_qwen3tts_app(self._service)

    @app.function(
        image=sing_image(_modal),
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **SING_RESOURCE_CONFIG,
    )
    def sing(
        job_id: str,
        song_id: str,
        handle: str,
        lyrics: str,
        style_tags: str,
        duration_s: int,
        rvc_key: str | None = None,
        seed_vc_ref_key: str | None = None,
        target_median_f0_hz: float | None = None,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return run_sing_pipeline(
            job_id=job_id,
            song_id=song_id,
            handle=handle,
            lyrics=lyrics,
            style_tags=style_tags,
            duration_s=duration_s,
            rvc_key=rvc_key,
            seed_vc_ref_key=seed_vc_ref_key,
            target_median_f0_hz=target_median_f0_hz,
            webhook_base_url=webhook_base_url,
            volume=weights_volume,
        )

    @app.function(
        image=build_train_voice_image(_modal),
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **TRAIN_VOICE_RESOURCE_CONFIG,
    )
    def train_voice(job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return run_train_voice_pipeline(
            job_id=job_id,
            payload=payload,
            volume=weights_volume,
        )

    _slim_gpu_image = (
        _modal.Image.debian_slim(python_version="3.11")
        .apt_install("ffmpeg")
        .pip_install("boto3", "httpx")
        .add_local_python_source("gpu")
    )

    @app.function(
        image=_slim_gpu_image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **HRAVATAR_RESOURCE_CONFIG,
    )
    def build_face_relight(
        job_id: str,
        handle: str,
        photo_key: str,
        version: int,
        bundle_key: str | None = None,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return execute_hravatar_relight_job(
            job_id=job_id,
            handle=handle,
            photo_key=photo_key,
            version=version,
            bundle_key=bundle_key,
            webhook_base_url=webhook_base_url,
        )

    @app.function(
        image=_slim_gpu_image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **LHM_RESOURCE_CONFIG,
    )
    def build_full_body(
        job_id: str,
        handle: str,
        photo_key: str,
        version: int,
        pose_bundle_key: str | None = None,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return execute_full_body_lhm_job(
            job_id=job_id,
            handle=handle,
            photo_key=photo_key,
            version=version,
            pose_bundle_key=pose_bundle_key,
            webhook_base_url=webhook_base_url,
        )

    @app.function(
        image=_slim_gpu_image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **CHATTERBOX_RESOURCE_CONFIG,
    )
    def speak_chatterbox(text: str, exaggeration: float = 0.65) -> bytes:
        return run_chatterbox_clip(text=text, exaggeration=exaggeration)

    @app.function(
        image=_slim_gpu_image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **TRELLIS_RESOURCE_CONFIG,
    )
    def generate_3d_asset(
        job_id: str,
        handle: str,
        asset_id: str,
        kind: str,
        prompt: str = "",
        source_photo_key: str | None = None,
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return execute_generate_3d_asset_job(
            job_id=job_id,
            handle=handle,
            asset_id=asset_id,
            kind=kind,  # type: ignore[arg-type]
            prompt=prompt,
            source_photo_key=source_photo_key,
            webhook_base_url=webhook_base_url,
        )

    @app.function(
        image=_slim_gpu_image,
        volumes={WEIGHTS_MOUNT_PATH: weights_volume},
        secrets=[parame_secrets],
        **ROOM_GEN_RESOURCE_CONFIG,
    )
    def generate_3d_room(
        job_id: str,
        handle: str,
        room_id: str,
        photo_key: str,
        mode: str = "sharp_diorama",
        webhook_base_url: str | None = None,
    ) -> dict[str, Any]:
        return execute_generate_3d_room_job(
            job_id=job_id,
            handle=handle,
            room_id=room_id,
            photo_key=photo_key,
            mode=mode,  # type: ignore[arg-type]
            webhook_base_url=webhook_base_url,
        )
else:
    app = None
    weights_volume = None
    parame_secrets = None
    build_face = None
    build_face_relight = None
    build_full_body = None
    generate_3d_asset = None
    generate_3d_room = None
    speak_chatterbox = None
    PiperCPU = None
    KokoroCPU = None
    Qwen3TTSL4 = None
    S1MiniL4 = None
    sing = None
    train_voice = None
