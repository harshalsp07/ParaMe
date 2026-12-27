"""Deterministic 10s speech-like synthetic clip generator for Zero-CU smoke tests & unit tests."""

from __future__ import annotations

import numpy as np

from ml.data_factory.emotion import EMOTION_LABELS, map_emotion_label
from ml.data_factory.schema import ARKIT_DIM, SAMPLE_RATE, TARGET_FPS, DyadicSample


def _synth_formant_speech(duration_s: float, seed: int, sample_rate: int = SAMPLE_RATE) -> tuple[np.ndarray, np.ndarray]:
    """Generate smooth syllabic speech-like audio and frame-aligned energy envelope."""
    rng = np.random.default_rng(seed)
    n_samples = int(round(duration_s * sample_rate))
    t = np.arange(n_samples, dtype=np.float64) / float(sample_rate)

    # Pitch contour (~125-210 Hz) with prosodic rises
    f0 = 155.0 + 30.0 * np.sin(2.0 * np.pi * 0.45 * t) + 12.0 * np.sin(2.0 * np.pi * 1.9 * t)
    phase = 2.0 * np.pi * np.cumsum(f0) / float(sample_rate)
    carrier = 0.55 * np.sin(phase) + 0.25 * np.sin(2.0 * phase) + 0.12 * np.sin(3.0 * phase)
    fricative = rng.normal(0.0, 0.08, size=n_samples)

    # Syllabic bursts with natural speech pauses (good for VAD / EoT / listening nods)
    env = np.zeros(n_samples, dtype=np.float64)
    cursor = 0.2
    while cursor < duration_s - 0.3:
        burst_len = float(rng.uniform(0.6, 1.4))
        end = min(duration_s - 0.05, cursor + burst_len)
        mask = (t >= cursor) & (t < end)
        local_t = t[mask] - cursor
        syllable = np.maximum(0.0, np.sin(2.0 * np.pi * 4.2 * local_t)) ** 1.4
        fade = np.minimum(1.0, np.minimum(local_t / 0.06, (end - cursor - local_t) / 0.08))
        env[mask] = np.clip(syllable * fade, 0.0, 1.0)
        cursor = end + float(rng.uniform(0.25, 0.65))

    audio = (carrier * env + fricative * env * 0.35 + rng.normal(0.0, 0.004, size=n_samples)).astype(np.float32)
    audio = np.clip(audio * 0.6, -0.95, 0.95)

    n_frames = int(round(duration_s * TARGET_FPS))
    frame_env = np.interp(np.linspace(0.0, duration_s, n_frames), t, env).astype(np.float32)
    return audio, frame_env


def generate_smoke_samples(
    *,
    num_speaking: int = 2,
    num_listening: int = 2,
    duration_s: float = 10.0,
    seed: int = 42,
) -> list[DyadicSample]:
    """Generate clean 60 FPS speaking (m=0) and listening (m=1) samples for pipeline smoke tests."""
    samples: list[DyadicSample] = []
    for i in range(num_speaking + num_listening):
        mode = 0 if i < num_speaking else 1
        emotion_name = EMOTION_LABELS[i % len(EMOTION_LABELS)]
        emotion_vec = map_emotion_label(emotion_name)
        audio, env = _synth_formant_speech(duration_s, seed=seed + i)
        t = env.shape[0]
        ft = np.arange(t, dtype=np.float32) / float(TARGET_FPS)

        bs = np.zeros((t, ARKIT_DIM), dtype=np.float32)
        neck = np.zeros((t, 3), dtype=np.float32)
        gaze = np.zeros((t, 2), dtype=np.float32)
        blink = np.zeros((t, 2), dtype=np.float32)

        # Periodic smooth blink pulse (~0.2s every ~3.2s)
        for center in np.arange(1.2, duration_s - 0.3, 3.2):
            dist = np.abs(ft - center)
            pulse = np.clip(1.0 - dist / 0.09, 0.0, 1.0) ** 2
            blink[:, 0] = np.maximum(blink[:, 0], pulse)
            blink[:, 1] = np.maximum(blink[:, 1], pulse)
        bs[:, 8] = blink[:, 0]
        bs[:, 9] = blink[:, 1]

        if mode == 0:
            # Speaking: articulated jaw/mouth following speech energy + gentle prosody nods/brows
            bs[:, 24] = np.clip(env * 0.72, 0.0, 1.0)  # jawOpen
            bs[:, 33] = np.clip(env * 0.34, 0.0, 1.0)  # mouthLowerDownLeft
            bs[:, 34] = np.clip(env * 0.34, 0.0, 1.0)  # mouthLowerDownRight
            bs[:, 26] = np.clip((1.0 - env) * 0.35, 0.0, 1.0)  # mouthClose
            bs[:, 31] = np.clip(env * (0.25 + 0.15 * np.sin(2.0 * np.pi * 1.4 * ft)), 0.0, 1.0)  # mouthFunnel
            bs[:, 37] = np.clip(env * (0.18 + 0.14 * np.cos(2.0 * np.pi * 1.1 * ft)), 0.0, 1.0)  # mouthPucker
            bs[:, 43] = np.clip(emotion_vec[1] * 0.45 + env * 0.12, 0.0, 1.0)  # mouthSmileLeft
            bs[:, 44] = bs[:, 43]
            bs[:, 2] = np.clip(env * 0.22 + emotion_vec[4] * 0.4, 0.0, 1.0)  # browInnerUp
            neck[:, 0] = 0.05 * np.sin(2.0 * np.pi * 0.25 * ft)
            neck[:, 1] = 0.06 * env * np.sin(2.0 * np.pi * 0.7 * ft)
            neck[:, 2] = 0.03 * np.sin(2.0 * np.pi * 0.18 * ft)
            gaze[:, 0] = 3.0 * np.sin(2.0 * np.pi * 0.15 * ft)
            gaze[:, 1] = 1.5 * np.cos(2.0 * np.pi * 0.22 * ft)
        else:
            # Listening: closed mouth, warm micro-smiles, curious brow lifts & affirmative nods on pauses
            pause = np.clip(1.0 - env * 2.0, 0.0, 1.0)
            bs[:, 26] = 0.55  # mouthClose
            bs[:, 43] = np.clip(0.20 + 0.18 * pause, 0.0, 1.0)  # micro-smile
            bs[:, 44] = bs[:, 43]
            bs[:, 2] = np.clip(0.15 * env + 0.20 * pause, 0.0, 1.0)  # attentive brow lift
            neck[:, 0] = 0.03 * np.sin(2.0 * np.pi * 0.19 * ft)
            neck[:, 1] = 0.11 * pause * np.maximum(0.0, np.sin(2.0 * np.pi * 1.1 * ft))  # affirmative nod
            neck[:, 2] = 0.04 * env  # gentle empathetic head tilt
            gaze[:, 0] = 1.5 * np.sin(2.0 * np.pi * 0.12 * ft)
            gaze[:, 1] = 0.8 * np.sin(2.0 * np.pi * 0.18 * ft)

        vad = (env > 0.08).astype(np.float32)
        # End-of-turn label spikes during trailing pauses after active speech
        eot = np.zeros(t, dtype=np.float32)
        for k in range(12, t):
            if vad[k] < 0.5 and float(np.mean(vad[max(0, k - 18) : k])) > 0.35:
                eot[k] = 1.0
        # Backchannel cue spikes on listener pause/nods
        backchannel = np.clip((1.0 - vad) * (np.abs(neck[:, 1]) > 0.04).astype(np.float32), 0.0, 1.0)

        samples.append(
            DyadicSample(
                sample_id=f"smoke_{'listen' if mode else 'speak'}_{i:02d}",
                corpus="synthetic_smoke",
                audio_16k=audio,
                blendshapes=bs,
                neck_pose=neck,
                gaze_offset=gaze,
                blink_micro=blink,
                emotion=emotion_vec,
                mode=mode,
                valid_mask=np.ones(t, dtype=np.float32),
                vad_label=vad,
                eot_label=eot,
                backchannel_label=backchannel,
                meta={"emotion": emotion_name, "synthetic": True},
            )
        )
    return samples
