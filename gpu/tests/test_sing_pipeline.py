"""Hermetic contract & pipeline tests for Task 14 (`gpu/sing.py`).

Runs purely in Python inside `backend/.venv` without Modal, GPU, ffmpeg, or network access.
"""

from __future__ import annotations

import ast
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
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
EXPECTED_STAGES = [
    "composing",
    "separating",
    "converting",
    "mixing",
    "animating",
    "aligning",
    "uploading",
    "done",
]


def _load_twin_core_arkit_names() -> list[str]:
    """Parse canonical ARKIT_NAMES straight from twin-core/src/timeline.rs."""
    timeline_rs = (REPO_ROOT / "twin-core" / "src" / "timeline.rs").read_text(encoding="utf-8")
    match = re.search(
        r"pub const ARKIT_NAMES: \[&str; ARKIT_COUNT\] = \[(.*?)\];",
        timeline_rs,
        flags=re.DOTALL,
    )
    assert match is not None, "Could not locate ARKIT_NAMES in twin-core/src/timeline.rs"
    names = re.findall(r'"([^"]+)"', match.group(1))
    assert len(names) == 52
    return names


def _make_fake_r2(objects: dict[tuple[str, str], bytes] | None = None):
    store = dict(objects or {})
    put_calls: list[dict[str, Any]] = []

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
            put_calls.append(dict(kwargs))
            return {"ETag": "fake"}

    return _FakeS3(), store, put_calls


def _make_fake_runner(
    recorded_cmds: list[list[str]],
    recorded_cwds: list[Path | None] | None = None,
):
    """Simulate demucs, Applio, seed-vc, and ffmpeg subprocesses writing valid non-empty outputs."""

    def _run(cmd: Any, cwd: Path | None = None) -> None:
        args = [str(part) for part in cmd]
        recorded_cmds.append(args)
        if recorded_cwds is not None:
            recorded_cwds.append(cwd)
        exe = args[0]

        if exe == "demucs":
            out_idx = args.index("-o") + 1
            sep_root = Path(args[out_idx])
            song_stem = Path(args[-1]).stem
            stem_dir = sep_root / "htdemucs" / song_stem
            stem_dir.mkdir(parents=True, exist_ok=True)
            (stem_dir / "vocals.wav").write_bytes(b"RIFF-vocals")
            (stem_dir / "no_vocals.wav").write_bytes(b"RIFF-inst")
            return

        if len(args) >= 3 and args[1].endswith("/core.py") and args[2] == "infer":
            out_path = Path(args[args.index("--output-path") + 1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"RIFF-converted-rvc")
            return

        if len(args) >= 2 and args[1].endswith("inference.py") and "--output" in args:
            out_dir = Path(args[args.index("--output") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "vc_vocals_seed_vc_ref_1.0_30_0.7.wav").write_bytes(b"RIFF-converted-seedvc")
            return

        if exe == "ffmpeg":
            out_path = Path(args[-1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"OggS-fake-opus")
            return

        raise AssertionError(f"Unexpected subprocess command in test: {args}")

    return _run


def _make_fake_composer():
    calls: list[dict[str, Any]] = []

    def _compose(lyrics: str, style_tags: str, duration_s: int, out_wav: Path) -> None:
        calls.append({"lyrics": lyrics, "style_tags": style_tags, "duration_s": duration_s})
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        out_wav.write_bytes(b"RIFF-raw-song-48k")

    return _compose, calls


def _make_fake_expressions(names: list[str] | None = None, *, upstream_format: bool = False):
    canonical = _load_twin_core_arkit_names()
    ordered = names if names is not None else canonical

    def _animate(_vocals_wav: Path, out_json: Path, _weights_dir: Path) -> None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        row0 = [round((idx % 11) * 0.1, 4) for idx in range(52)]
        row1 = [round(((idx + 3) % 11) * 0.1, 4) for idx in range(52)]
        if upstream_format:
            payload: dict[str, Any] = {
                "names": ordered,
                "metadata": {"fps": 30, "frame_count": 2, "blendshape_names": ordered},
                "frames": [
                    {"weights": row0, "time": 0.0, "rotation": []},
                    {"weights": row1, "time": 1 / 30, "rotation": []},
                ],
            }
        else:
            payload = {"fps": 30, "names": ordered, "frames": [row0, row1]}
        out_json.write_text(json.dumps(payload), encoding="utf-8")

    return _animate


def _default_words() -> list[dict[str, Any]]:
    return [
        {"word": "We", "start": 0.5, "end": 0.8},
        {"word": "rise", "start": 0.85, "end": 1.4},
        {"word": "tonight", "start": 1.5, "end": 2.3},
        {"word": "into", "start": 3.0, "end": 3.4},
        {"word": "the", "start": 3.45, "end": 3.6},
        {"word": "light", "start": 3.7, "end": 4.6},
    ]


def test_duration_clamped_20_to_90(tmp_path):
    from gpu.common import R2Client
    from gpu.sing import clamp_duration_s, run_sing_pipeline

    assert clamp_duration_s(5) == 20
    assert clamp_duration_s(19) == 20
    assert clamp_duration_s(20) == 20
    assert clamp_duration_s(60) == 60
    assert clamp_duration_s(90) == 90
    assert clamp_duration_s(91) == 90
    assert clamp_duration_s(180) == 90
    assert clamp_duration_s(45.4) == 45

    for bad in (True, False, "60", None, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            clamp_duration_s(bad)  # type: ignore[arg-type]

    rvc_key = "voice/harshal/rvc/v1/model.pth"
    for raw_dur, expected in ((5, 20), (150, 90)):
        s3, _, _ = _make_fake_r2({("parame-private", rvc_key): b"fake-pth"})
        composer, calls = _make_fake_composer()
        cmds: list[list[str]] = []
        res = run_sing_pipeline(
            job_id=f"job-dur-{raw_dur}",
            song_id=f"song-{raw_dur}",
            handle="harshal",
            lyrics="We rise tonight\nInto the light",
            style_tags="indie pop, warm",
            duration_s=raw_dur,
            rvc_key=rvc_key,
            seed_vc_ref_key=None,
            r2=R2Client(client=s3),
            composer=composer,
            runner=_make_fake_runner(cmds),
            expression_runner=_make_fake_expressions(),
            word_transcriber=lambda _wav: _default_words(),
            webhook_fn=lambda _url, _body: None,
            workdir=tmp_path / f"work-{raw_dur}",
        )
        assert calls[0]["duration_s"] == expected
        assert res["duration_s"] == expected


def test_prefers_applio_rvc_falls_back_to_seed_vc(tmp_path):
    from gpu.common import R2Client
    from gpu.sing import compute_octave_pitch_shift, run_sing_pipeline

    assert compute_octave_pitch_shift(220.0, 110.0) == -12
    assert compute_octave_pitch_shift(110.0, 220.0) == 12
    assert compute_octave_pitch_shift(180.0, 195.0) == 0
    assert compute_octave_pitch_shift(50.0, 400.0) == 24
    assert compute_octave_pitch_shift(400.0, 50.0) == -24
    assert compute_octave_pitch_shift(None, 220.0) == 0
    assert compute_octave_pitch_shift(220.0, 0.0) == 0

    rvc_key = "voice/harshal/rvc/v1/model.pth"
    rvc_index_key = "voice/harshal/rvc/v1/added.index"
    seed_key = "voice/harshal/refs/sing_ref.wav"

    # 1. Both rvc_key and seed_vc_ref_key exist -> MUST prefer Applio RVC with rmvpe + pitch shift
    s3_rvc, _, _ = _make_fake_r2(
        {
            ("parame-private", rvc_key): b"fake-pth",
            ("parame-private", rvc_index_key): b"fake-index",
            ("parame-private", seed_key): b"fake-seed-ref",
        }
    )
    cmds_rvc: list[list[str]] = []
    cwds_rvc: list[Path | None] = []
    composer, _ = _make_fake_composer()
    res_rvc = run_sing_pipeline(
        job_id="job-rvc",
        song_id="song-rvc",
        handle="harshal",
        lyrics="We rise tonight",
        style_tags="rock",
        duration_s=45,
        rvc_key=rvc_key,
        seed_vc_ref_key=seed_key,
        r2=R2Client(client=s3_rvc),
        composer=composer,
        runner=_make_fake_runner(cmds_rvc, cwds_rvc),
        expression_runner=_make_fake_expressions(),
        word_transcriber=lambda _wav: _default_words(),
        f0_estimator=lambda path: 260.0 if "vocals" in path.name else 130.0,
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-rvc",
    )
    assert res_rvc["converter_used"] == "applio_rvc"
    assert res_rvc["pitch_shift_semitones"] == -12
    applio_pairs = [
        (c, cwd)
        for c, cwd in zip(cmds_rvc, cwds_rvc)
        if len(c) >= 3 and c[1].endswith("/core.py") and c[2] == "infer"
    ]
    assert len(applio_pairs) == 1
    applio_cmd, applio_cwd = applio_pairs[0]
    assert applio_cwd == Path("/opt/applio")
    assert "--f0-method" in applio_cmd and applio_cmd[applio_cmd.index("--f0-method") + 1] == "rmvpe"
    assert "--pitch" in applio_cmd and applio_cmd[applio_cmd.index("--pitch") + 1] == "-12"
    assert "--index-path" in applio_cmd and applio_cmd[applio_cmd.index("--index-path") + 1].endswith("added.index")
    assert not any("seed-vc" in part for c in cmds_rvc for part in c)

    # 1b. RVC-only (seed_vc_ref_key=None, no added.index) with explicit target_median_f0_hz
    s3_rvc_only, _, _ = _make_fake_r2({("parame-private", rvc_key): b"fake-pth"})
    cmds_rvc_only: list[list[str]] = []
    cwds_rvc_only: list[Path | None] = []
    res_rvc_only = run_sing_pipeline(
        job_id="job-rvc-only",
        song_id="song-rvc-only",
        handle="harshal",
        lyrics="We rise tonight",
        style_tags="rock",
        duration_s=45,
        rvc_key=rvc_key,
        seed_vc_ref_key=None,
        target_median_f0_hz=130.0,
        r2=R2Client(client=s3_rvc_only),
        composer=composer,
        runner=_make_fake_runner(cmds_rvc_only, cwds_rvc_only),
        expression_runner=_make_fake_expressions(),
        word_transcriber=lambda _wav: _default_words(),
        f0_estimator=lambda path: 260.0 if "vocals" in path.name else pytest.fail("unexpected ref probe"),
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-rvc-only",
    )
    assert res_rvc_only["converter_used"] == "applio_rvc"
    assert res_rvc_only["pitch_shift_semitones"] == -12
    only_pairs = [
        (c, cwd)
        for c, cwd in zip(cmds_rvc_only, cwds_rvc_only)
        if len(c) >= 3 and c[1].endswith("/core.py") and c[2] == "infer"
    ]
    assert only_pairs[0][1] == Path("/opt/applio")
    assert only_pairs[0][0][only_pairs[0][0].index("--index-path") + 1] == ""

    # 1c. RVC-only without target_median_f0_hz probes voice/{handle}/refs/ref_1.wav fallback
    ref1_key = "voice/harshal/refs/ref_1.wav"
    s3_probe, _, _ = _make_fake_r2(
        {
            ("parame-private", rvc_key): b"fake-pth",
            ("parame-private", ref1_key): b"fake-ref-1",
        }
    )
    cmds_probe: list[list[str]] = []
    res_probe = run_sing_pipeline(
        job_id="job-rvc-probe",
        song_id="song-rvc-probe",
        handle="harshal",
        lyrics="We rise tonight",
        style_tags="rock",
        duration_s=45,
        rvc_key=rvc_key,
        seed_vc_ref_key=None,
        r2=R2Client(client=s3_probe),
        composer=composer,
        runner=_make_fake_runner(cmds_probe),
        expression_runner=_make_fake_expressions(),
        word_transcriber=lambda _wav: _default_words(),
        f0_estimator=lambda path: 110.0 if "vocals" in path.name else 220.0,
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-rvc-probe",
    )
    assert res_probe["converter_used"] == "applio_rvc"
    assert res_probe["pitch_shift_semitones"] == 12

    for bad_f0 in (True, False, 0, -110.0, float("nan"), float("inf"), "130"):
        with pytest.raises(ValueError, match="target_median_f0_hz"):
            run_sing_pipeline(
                job_id="job-bad-f0",
                song_id="song-bad-f0",
                handle="harshal",
                lyrics="We rise tonight",
                style_tags="rock",
                duration_s=30,
                rvc_key=rvc_key,
                seed_vc_ref_key=None,
                target_median_f0_hz=bad_f0,  # type: ignore[arg-type]
                r2=R2Client(client=s3_rvc_only),
            )

    # 2. rvc_key is None -> isolated seed-vc subprocess with f0-condition
    s3_seed, _, _ = _make_fake_r2({("parame-private", seed_key): b"fake-seed-ref"})
    cmds_seed: list[list[str]] = []
    res_seed = run_sing_pipeline(
        job_id="job-seed",
        song_id="song-seed",
        handle="harshal",
        lyrics="We rise tonight",
        style_tags="ballad",
        duration_s=45,
        rvc_key=None,
        seed_vc_ref_key=seed_key,
        r2=R2Client(client=s3_seed),
        composer=composer,
        runner=_make_fake_runner(cmds_seed),
        expression_runner=_make_fake_expressions(),
        word_transcriber=lambda _wav: _default_words(),
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-seed",
    )
    assert res_seed["converter_used"] == "seed_vc"
    seed_cmds = [c for c in cmds_seed if len(c) >= 2 and c[1].endswith("inference.py")]
    assert len(seed_cmds) == 1
    assert "seed-vc-venv" in seed_cmds[0][0]
    assert seed_cmds[0][seed_cmds[0].index("--f0-condition") + 1] == "true"
    assert seed_cmds[0][seed_cmds[0].index("--auto-f0-adjust") + 1] == "true"

    # 3. rvc_key points to missing R2 object while seed_vc_ref_key exists -> falls back to seed_vc
    s3_fb, _, _ = _make_fake_r2({("parame-private", seed_key): b"fake-seed-ref"})
    cmds_fb: list[list[str]] = []
    res_fb = run_sing_pipeline(
        job_id="job-fb",
        song_id="song-fb",
        handle="harshal",
        lyrics="We rise tonight",
        style_tags="ballad",
        duration_s=45,
        rvc_key=rvc_key,
        seed_vc_ref_key=seed_key,
        r2=R2Client(client=s3_fb),
        composer=composer,
        runner=_make_fake_runner(cmds_fb),
        expression_runner=_make_fake_expressions(),
        word_transcriber=lambda _wav: _default_words(),
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-fb",
    )
    assert res_fb["converter_used"] == "seed_vc"

    # 4. Neither model object exists in R2 -> FileNotFoundError + failure webhook
    s3_empty, _, puts_empty = _make_fake_r2()
    hooks_empty: list[dict[str, Any]] = []
    with pytest.raises(FileNotFoundError):
        run_sing_pipeline(
            job_id="job-missing-conv",
            song_id="song-missing-conv",
            handle="harshal",
            lyrics="We rise tonight",
            style_tags="ballad",
            duration_s=30,
            rvc_key=rvc_key,
            seed_vc_ref_key=seed_key,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3_empty),
            composer=composer,
            runner=_make_fake_runner([]),
            webhook_fn=lambda _url, body: hooks_empty.append(body),
            workdir=tmp_path / "work-empty",
        )
    assert puts_empty == []
    assert hooks_empty[-1]["status"] == "failed"
    assert hooks_empty[-1]["error"] == "converter_model_missing"

    # 5. GPL isolation: gpu/sing.py must NEVER import seed_vc directly
    sing_src = (REPO_ROOT / "gpu" / "sing.py").read_text(encoding="utf-8")
    tree = ast.parse(sing_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all("seed_vc" not in alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert "seed_vc" not in node.module


def test_expressions_json_has_52_canonical_arkit_channels(tmp_path):
    from gpu.common import R2Client
    from gpu.sing import ARKIT_52_NAMES, normalize_expressions_payload, run_sing_pipeline

    canonical = _load_twin_core_arkit_names()
    assert list(ARKIT_52_NAMES) == canonical
    assert len(ARKIT_52_NAMES) == 52

    # Non-canonical reversed order + upstream LAM_Audio2Expression object format + out-of-range clamping
    reversed_names = list(reversed(canonical))
    raw_weights = [0.0] * 52
    raw_weights[reversed_names.index("jawOpen")] = 1.4567
    raw_weights[reversed_names.index("eyeBlinkLeft")] = -0.25
    raw_weights[reversed_names.index("mouthSmileLeft")] = 0.12349
    raw_weights[reversed_names.index("browInnerUp")] = -0.0001

    normalized = normalize_expressions_payload(
        {
            "names": reversed_names,
            "metadata": {"fps": 30, "frame_count": 1, "blendshape_names": reversed_names},
            "frames": [{"weights": raw_weights, "time": 0.0, "rotation": []}],
        }
    )
    assert normalized["fps"] == 30
    assert normalized["names"] == canonical
    assert len(normalized["frames"]) == 1
    assert len(normalized["frames"][0]) == 52
    assert normalized["frames"][0][canonical.index("jawOpen")] == 1.0
    assert normalized["frames"][0][canonical.index("eyeBlinkLeft")] == 0.0
    assert normalized["frames"][0][canonical.index("mouthSmileLeft")] == 0.123
    assert normalized["frames"][0][canonical.index("browInnerUp")] == 0.0
    assert str(normalized["frames"][0][canonical.index("browInnerUp")]) == "0.0"

    # Reject invalid payloads (missing channel, unknown name, duplicate, bad row len, NaN, empty frames, bad fps)
    for bad_payload in (
        {"fps": 30, "names": canonical[:-1], "frames": [[0.0] * 51]},
        {"fps": 30, "names": canonical[:-1] + ["fakeShape"], "frames": [[0.0] * 52]},
        {"fps": 30, "names": canonical[:-1] + [canonical[0]], "frames": [[0.0] * 52]},
        {"fps": 30, "names": canonical, "frames": [[0.0] * 51]},
        {"fps": 30, "names": canonical, "frames": [[float("nan")] * 52]},
        {"fps": 30, "names": canonical, "frames": [[float("inf")] * 52]},
        {"fps": 30, "names": canonical, "frames": []},
        {"fps": 0, "names": canonical, "frames": [[0.0] * 52]},
    ):
        with pytest.raises(ValueError):
            normalize_expressions_payload(bad_payload)

    # Full pipeline emits compact twin-core-compatible expressions.json under songs/{handle}/{song_id}/
    rvc_key = "voice/harshal/rvc/v1/model.pth"
    s3, store, _ = _make_fake_r2({("parame-private", rvc_key): b"fake-pth"})
    composer, _ = _make_fake_composer()
    run_sing_pipeline(
        job_id="job-exp",
        song_id="song-exp",
        handle="harshal",
        lyrics="We rise tonight",
        style_tags="synthwave",
        duration_s=30,
        rvc_key=rvc_key,
        seed_vc_ref_key=None,
        r2=R2Client(client=s3),
        composer=composer,
        runner=_make_fake_runner([]),
        expression_runner=_make_fake_expressions(reversed_names, upstream_format=True),
        word_transcriber=lambda _wav: _default_words(),
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-exp",
    )
    raw_bytes = store[("parame-public", "songs/harshal/song-exp/expressions.json")]
    assert b"\n" not in raw_bytes
    assert b" " not in raw_bytes
    parsed = json.loads(raw_bytes.decode("utf-8"))
    assert list(parsed.keys()) == ["fps", "names", "frames"]
    assert parsed["fps"] == 30
    assert parsed["names"] == canonical
    assert len(parsed["frames"]) == 2
    assert all(len(frame) == 52 for frame in parsed["frames"])
    # Check canonical remapping actually moved values to canonical indices
    assert parsed["frames"][0][canonical.index("tongueOut")] == 0.0
    assert parsed["frames"][0][canonical.index("browDownLeft")] == 0.7  # index 51 in reversed -> 51 % 11 == 7 -> 0.7


def test_lyric_alignment_merges_word_timestamps_with_original_lines():
    from gpu.sing import align_lyrics_with_words

    # 1. Standard lines + section header skipped + original punctuation/casing preserved
    lyrics = "[Verse 1]\nWe rise, tonight!\n\n[Chorus]\nInto the light.\n"
    timings = align_lyrics_with_words(lyrics, _default_words(), duration_s=10.0)
    assert [t["line"] for t in timings] == ["We rise, tonight!", "Into the light."]
    assert timings[0]["start_s"] == pytest.approx(0.5)
    assert timings[0]["end_s"] == pytest.approx(2.3)
    assert timings[1]["start_s"] == pytest.approx(3.0)
    assert timings[1]["end_s"] == pytest.approx(4.6)

    # 2. Missed middle line interpolated monotonically between surrounding matched lines
    lyrics_gap = "We rise tonight\nGolden echoes fade away\nInto the light"
    timings_gap = align_lyrics_with_words(lyrics_gap, _default_words(), duration_s=10.0)
    assert len(timings_gap) == 3
    assert timings_gap[0]["end_s"] == pytest.approx(2.3)
    assert timings_gap[1]["start_s"] >= timings_gap[0]["end_s"]
    assert timings_gap[1]["end_s"] <= timings_gap[2]["start_s"]
    assert timings_gap[1]["start_s"] <= timings_gap[1]["end_s"]
    assert timings_gap[2]["start_s"] == pytest.approx(3.0)
    assert timings_gap[2]["end_s"] == pytest.approx(4.6)

    # 3. Partial noisy words stay strictly monotonic and bounded by duration_s
    noisy_words = [
        {"word": "rise", "start": 2.0, "end": 2.8},
        {"word": "light", "start": 1.5, "end": 6.0},  # intentionally out of order
    ]
    timings_noisy = align_lyrics_with_words("We rise tonight\nInto the light", noisy_words, duration_s=5.0)
    assert len(timings_noisy) == 2
    assert 0.0 <= timings_noisy[0]["start_s"] <= timings_noisy[0]["end_s"] <= 5.0
    assert timings_noisy[0]["end_s"] <= timings_noisy[1]["start_s"] <= timings_noisy[1]["end_s"] <= 5.0

    # 4. Empty word list distributes evenly across duration_s; empty lyrics -> []
    even = align_lyrics_with_words("Line one\nLine two", [], duration_s=20.0)
    assert [t["start_s"] for t in even] == [0.0, 10.0]
    assert [t["end_s"] for t in even] == [10.0, 20.0]
    assert align_lyrics_with_words("", _default_words(), duration_s=20.0) == []


def test_webhook_reports_all_stages(tmp_path):
    from gpu.common import R2Client, post_webhook
    from gpu.sing import run_sing_pipeline
    from routers.jobs import JobCompleteRequest, JobProgressRequest
    from services.jobs import verify_signature

    secret = "sing-webhook-secret"
    rvc_key = "voice/harshal/rvc/v1/model.pth"
    s3, _store, _ = _make_fake_r2({("parame-private", rvc_key): b"fake-pth"})
    recorded: list[tuple[str, dict[str, Any]]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        sig = request.headers.get("X-ParaMe-Signature")
        assert verify_signature(secret, request.content, sig) is True
        body = json.loads(request.content.decode("utf-8"))
        recorded.append((str(request.url), body))
        return httpx.Response(200, json={"ok": True})

    composer, _ = _make_fake_composer()
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as http_client:
        result = run_sing_pipeline(
            job_id="job-stages",
            song_id="song-stages",
            handle="harshal",
            lyrics="We rise tonight\nInto the light",
            style_tags="dream pop",
            duration_s=60,
            rvc_key=rvc_key,
            seed_vc_ref_key=None,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3),
            composer=composer,
            runner=_make_fake_runner([]),
            expression_runner=_make_fake_expressions(),
            word_transcriber=lambda _wav: _default_words(),
            webhook_fn=lambda url, body: post_webhook(url, body, secret=secret, client=http_client),
            workdir=tmp_path / "work-stages",
        )

    progress_events = [item for item in recorded if item[0].endswith("/progress")]
    complete_events = [item for item in recorded if item[0].endswith("/complete")]

    parsed_progress = [JobProgressRequest.model_validate(body) for _, body in progress_events]
    assert [ev.stage for ev in parsed_progress] == EXPECTED_STAGES
    progresses = [ev.progress for ev in parsed_progress]
    assert progresses == sorted(progresses)
    assert progresses[-1] == 1.0

    assert len(complete_events) == 1
    complete_url, complete_body = complete_events[0]
    assert complete_url == "https://api.example.test/internal/jobs/job-stages/complete"
    validated = JobCompleteRequest.model_validate(complete_body)
    assert validated.status == "completed"
    assert validated.provider == "modal"
    assert validated.units is not None and validated.units >= 0.0
    assert validated.est_cost_cents is not None and validated.est_cost_cents >= 0.0
    assert validated.result == result
    for key in (
        "mix_key",
        "vocals_key",
        "expressions_key",
        "lyric_timings",
        "duration_s",
        "est_cost_cents",
        "build_s",
        "elapsed_s",
        "converter_used",
    ):
        assert key in result
    assert result["mix_key"] == "songs/harshal/song-stages/mix.opus"
    assert result["vocals_key"] == "songs/harshal/song-stages/vocals.opus"
    assert result["expressions_key"] == "songs/harshal/song-stages/expressions.json"
    assert result["converter_used"] == "applio_rvc"
    assert len(result["lyric_timings"]) == 2


def test_upload_headers_and_opus_encoding_commands(tmp_path):
    from gpu.common import OPUS_MEDIA_TYPE, R2Client
    from gpu.sing import run_sing_pipeline

    rvc_key = "voice/harshal/rvc/v1/model.pth"
    s3, _store, put_calls = _make_fake_r2({("parame-private", rvc_key): b"fake-pth"})
    cmds: list[list[str]] = []
    composer, _ = _make_fake_composer()

    run_sing_pipeline(
        job_id="job-opus",
        song_id="song_01",
        handle="Harshal",
        lyrics="We rise tonight",
        style_tags="acoustic",
        duration_s=30,
        rvc_key=rvc_key,
        seed_vc_ref_key=None,
        r2=R2Client(client=s3),
        composer=composer,
        runner=_make_fake_runner(cmds),
        expression_runner=_make_fake_expressions(),
        word_transcriber=lambda _wav: _default_words(),
        webhook_fn=lambda _url, _body: None,
        workdir=tmp_path / "work-opus",
    )

    by_key = {call["Key"]: call for call in put_calls}
    assert set(by_key.keys()) == {
        "songs/harshal/song_01/mix.opus",
        "songs/harshal/song_01/vocals.opus",
        "songs/harshal/song_01/expressions.json",
    }
    for call in put_calls:
        assert call["Bucket"] == "parame-public"
        assert call["CacheControl"] == IMMUTABLE_CACHE_CONTROL
    assert by_key["songs/harshal/song_01/mix.opus"]["ContentType"] == OPUS_MEDIA_TYPE
    assert by_key["songs/harshal/song_01/vocals.opus"]["ContentType"] == OPUS_MEDIA_TYPE
    assert by_key["songs/harshal/song_01/expressions.json"]["ContentType"] == "application/json"

    ffmpeg_cmds = [c for c in cmds if c[0] == "ffmpeg"]
    mix_cmd = next(c for c in ffmpeg_cmds if c[-1].endswith("mix.opus"))
    vocals_cmd = next(c for c in ffmpeg_cmds if c[-1].endswith("vocals.opus"))
    assert "128k" in mix_cmd and mix_cmd[mix_cmd.index("-ac") + 1] == "2"
    mix_filter = mix_cmd[mix_cmd.index("-filter_complex") + 1]
    vox_branch, inst_branch = mix_filter.split("[vox];", 1)
    assert "aresample=48000,aformat=channel_layouts=stereo" in vox_branch
    assert "asetpts=PTS-STARTPTS" in vox_branch
    assert "acompressor=" in vox_branch
    inst_part = inst_branch.split("[inst];", 1)[0]
    assert "aresample=48000,aformat=channel_layouts=stereo" in inst_part
    assert "asetpts=PTS-STARTPTS" in inst_part
    assert "amix=inputs=2:duration=first:normalize=0" in mix_filter
    assert "loudnorm=I=-14" in mix_filter
    assert "64k" in vocals_cmd and vocals_cmd[vocals_cmd.index("-ac") + 1] == "1"
    assert "loudnorm=I=-14" in vocals_cmd[vocals_cmd.index("-af") + 1]


def test_invalid_inputs_and_path_traversal_rejected():
    from gpu.common import R2Client
    from gpu.sing import ARKIT_52_NAMES, run_sing_pipeline, song_asset_keys, validate_song_id, validate_voice_asset_key

    s3, _, _ = _make_fake_r2()
    r2 = R2Client(client=s3)

    for bad_song_id in ("", "../evil", "a/b", "a\\b", "has space", ".hidden", "x" * 65):
        with pytest.raises(ValueError):
            validate_song_id(bad_song_id)
        with pytest.raises(ValueError):
            song_asset_keys("harshal", bad_song_id)

    for bad_key in (
        "",
        "/voice/harshal/rvc/v1/model.pth",
        "voice/other/rvc/v1/model.pth",
        "voice/harshal/../other/rvc/v1/model.pth",
        "avatars/harshal/v1/head.zip",
        "voice/harshal/rvc/v1\\model.pth",
    ):
        with pytest.raises(ValueError):
            validate_voice_asset_key("harshal", bad_key, "rvc_key")

    # When neither rvc_key nor seed_vc_ref_key is provided, run_sing_pipeline keeps ACE-Step's sung vocals.
    hooks_no_conv: list[dict[str, Any]] = []
    res_no_conv = run_sing_pipeline(
        job_id="j1",
        song_id="song-1",
        handle="harshal",
        lyrics="hi",
        style_tags="pop",
        duration_s=30,
        rvc_key=None,
        seed_vc_ref_key=None,
        r2=r2,
        composer=lambda _l, _s, _d, out: out.write_bytes(b"RIFFwav"),
        runner=_make_fake_runner([]),
        expression_runner=lambda _v, out_j, _w: out_j.write_text(
            json.dumps({"fps": 30, "names": list(ARKIT_52_NAMES), "frames": [[0.0] * 52]}),
            encoding="utf-8",
        ),
        word_transcriber=lambda _v: [{"word": "hi", "start": 0.0, "end": 0.3}],
        webhook_fn=lambda _url, body: hooks_no_conv.append(body),
    )
    assert res_no_conv["converter_used"] == "ace_step_original"

    with pytest.raises(ValueError):
        run_sing_pipeline(
            job_id="j2",
            song_id="song-2",
            handle="harshal",
            lyrics="hi",
            style_tags="pop",
            duration_s=30,
            rvc_key="voice/other/rvc/v1/model.pth",
            seed_vc_ref_key=None,
            r2=r2,
        )


def test_failure_webhook_sanitizes_internal_errors(tmp_path):
    from gpu.common import R2Client
    from gpu.sing import run_sing_pipeline

    rvc_key = "voice/harshal/rvc/v1/model.pth"
    s3, _, put_calls = _make_fake_r2({("parame-private", rvc_key): b"fake-pth"})
    hooks: list[dict[str, Any]] = []

    def _boom_composer(_lyrics: str, _style: str, _dur: int, _out: Path) -> None:
        raise RuntimeError("secret-token-leaked /tmp/private/key.pem")

    with pytest.raises(RuntimeError):
        run_sing_pipeline(
            job_id="job-fail",
            song_id="song-fail",
            handle="harshal",
            lyrics="We rise tonight",
            style_tags="pop",
            duration_s=30,
            rvc_key=rvc_key,
            seed_vc_ref_key=None,
            webhook_base_url="https://api.example.test",
            r2=R2Client(client=s3),
            composer=_boom_composer,
            runner=_make_fake_runner([]),
            webhook_fn=lambda _url, body: hooks.append(body),
            workdir=tmp_path / "work-fail",
        )

    assert put_calls == []
    assert hooks[-1]["status"] == "failed"
    assert hooks[-1]["error"] == "sing_compose_failed"
    assert "secret-token-leaked" not in json.dumps(hooks[-1])


def test_app_registration_import_safety_and_pinned_shas():
    from gpu import app as gpu_app
    from gpu.sing import (
        ACE_STEP_COMMIT_SHA,
        ACE_STEP_LICENSE,
        ACE_STEP_REPO_URL,
        APPLIO_COMMIT_SHA,
        APPLIO_LICENSE,
        DEMUCS_COMMIT_SHA,
        DEMUCS_LICENSE,
        FASTER_WHISPER_COMMIT_SHA,
        FASTER_WHISPER_LICENSE,
        LAM_A2E_COMMIT_SHA,
        LAM_A2E_LICENSE,
        SEED_VC_COMMIT_SHA,
        SEED_VC_LICENSE,
        SING_RESOURCE_CONFIG,
        register_sing_fn,
        sing_image,
    )
    from gpu.train_voice import APPLIO_COMMIT_SHA as TRAIN_APPLIO_SHA

    assert gpu_app.SING_CONFIG == {"gpu": ["A10G", "L4"], "timeout": 600}
    assert SING_RESOURCE_CONFIG == {"gpu": ["A10G", "L4"], "timeout": 600}

    assert ACE_STEP_REPO_URL == "https://github.com/ACE-Music/ACE-Step-1.5.git"
    for sha in (
        ACE_STEP_COMMIT_SHA,
        DEMUCS_COMMIT_SHA,
        APPLIO_COMMIT_SHA,
        SEED_VC_COMMIT_SHA,
        LAM_A2E_COMMIT_SHA,
        FASTER_WHISPER_COMMIT_SHA,
    ):
        assert HEX40_RE.match(sha)

    assert APPLIO_COMMIT_SHA == TRAIN_APPLIO_SHA
    assert ACE_STEP_LICENSE == "MIT"
    assert DEMUCS_LICENSE == "MIT"
    assert APPLIO_LICENSE == "MIT"
    assert SEED_VC_LICENSE == "GPL-3.0"
    assert LAM_A2E_LICENSE == "Apache-2.0"
    assert FASTER_WHISPER_LICENSE == "MIT"

    commands_seen: list[str] = []
    registered_kwargs: list[dict[str, Any]] = []

    class _FakeImage:
        @classmethod
        def debian_slim(cls, **_kwargs: Any) -> "_FakeImage":
            return cls()

        def apt_install(self, *_args: Any) -> "_FakeImage":
            return self

        def run_commands(self, *cmds: Any) -> "_FakeImage":
            commands_seen.extend(str(c) for c in cmds)
            return self

        def add_local_python_source(self, *_args: Any) -> "_FakeImage":
            return self

    class _FakeApp:
        def function(self, **kwargs: Any):
            registered_kwargs.append(kwargs)
            return lambda fn: fn

    fake_modal = SimpleNamespace(Image=_FakeImage)
    fn = register_sing_fn(_FakeApp(), fake_modal, object(), object())
    assert callable(fn)
    assert registered_kwargs[0]["gpu"] == ["A10G", "L4"]
    assert registered_kwargs[0]["timeout"] == 600

    img = sing_image(fake_modal)
    assert img is not None
    joined = "\n".join(commands_seen)
    assert ACE_STEP_COMMIT_SHA in joined
    assert DEMUCS_COMMIT_SHA in joined
    assert APPLIO_COMMIT_SHA in joined
    assert SEED_VC_COMMIT_SHA in joined
    assert LAM_A2E_COMMIT_SHA in joined
    assert FASTER_WHISPER_COMMIT_SHA in joined
    assert "/opt/seed-vc-venv" in joined


def test_ensure_lam_a2e_assets_extracts_with_data_filter_and_commits_volume(monkeypatch, tmp_path):
    import io
    import tarfile
    import types

    from gpu.sing import _ensure_lam_a2e_assets

    extract_filters: list[str | None] = []
    commits: list[str] = []
    fake_volume = SimpleNamespace(commit=lambda: commits.append("committed"))

    tar_paths: dict[str, Path] = {}
    for tar_name in ("LAM_audio2exp_assets.tar", "LAM_audio2exp_streaming.tar"):
        p = tmp_path / tar_name
        with tarfile.open(p, "w") as tf:
            member_name = (
                "assets/readme.txt"
                if tar_name == "LAM_audio2exp_assets.tar"
                else "pretrained_models/lam_audio2exp_streaming.tar"
            )
            payload = b"ok"
            info = tarfile.TarInfo(name=member_name)
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
        tar_paths[tar_name] = p

    fake_hf = types.SimpleNamespace(
        hf_hub_download=lambda repo_id, filename: str(tar_paths[filename])
    )
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hf)

    orig_extractall = tarfile.TarFile.extractall

    def _spy_extractall(self, path=".", members=None, *, numeric_owner=False, filter=None):
        extract_filters.append(filter)
        return orig_extractall(self, path=path, members=members, numeric_owner=numeric_owner, filter=filter)

    monkeypatch.setattr(tarfile.TarFile, "extractall", _spy_extractall)

    lam_dir = tmp_path / "lam_dir"
    lam_dir.mkdir()
    weights_dir = tmp_path / "weights"

    weight_path = _ensure_lam_a2e_assets(lam_dir, weights_dir, volume=fake_volume)
    assert weight_path.is_file()
    assert extract_filters == ["data", "data"]
    assert commits == ["committed"]

    # Second call sees sentinel and must not re-commit
    _ensure_lam_a2e_assets(lam_dir, weights_dir, volume=fake_volume)
    assert commits == ["committed"]
