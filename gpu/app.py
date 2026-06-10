"""Modal application entrypoint for ParaMe serverless voice services.

Deploy after authenticating Modal and creating the `parame-secrets` secret:
    modal deploy gpu/app.py
"""

from __future__ import annotations

from gpu.build_face import BUILD_FACE_RESOURCE_CONFIG, register_build_face_fn
from gpu.common import SECRETS_NAME, WEIGHTS_VOLUME_NAME
from gpu.sing import SING_RESOURCE_CONFIG, register_sing_fn
from gpu.speak_piper import PIPER_RESOURCE_CONFIG, register_piper_modal_cls
from gpu.speak_s1mini import S1MINI_RESOURCE_CONFIG, register_s1mini_modal_cls
from gpu.train_voice import TRAIN_VOICE_RESOURCE_CONFIG, register_train_voice_fn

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
    build_face = register_build_face_fn(app, _modal, weights_volume, parame_secrets)
    PiperCPU = register_piper_modal_cls(app, _modal, weights_volume, parame_secrets)
    S1MiniL4 = register_s1mini_modal_cls(app, _modal, weights_volume, parame_secrets)
    sing = register_sing_fn(app, _modal, weights_volume, parame_secrets)
    train_voice = register_train_voice_fn(app, _modal, weights_volume, parame_secrets)
else:
    app = None
    weights_volume = None
    parame_secrets = None
    build_face = None
    PiperCPU = None
    S1MiniL4 = None
    sing = None
    train_voice = None
