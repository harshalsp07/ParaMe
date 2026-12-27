# Dataset, Teacher & Third-Party License Registry (`ml/`)

Strict license hygiene is enforced programmatically in `ml/data_factory/contracts.py`, `ml/data_factory/a2f_teacher.py`, and `ml/data_factory/emotion.py`.

## Permitted Teachers & Extractors

| Component | License | Allowed Usage | Notes |
| --- | --- | --- | --- |
| NVIDIA `Audio2Face-3D-v3.0` (`network.onnx` + `bs_skin_{Claire,James,Mark}.npz`) | NVIDIA Open Model License (commercial & non-commercial) | Pseudo-labeling clean speaking audio into 52 ARKit blendshapes + eyeball/blink targets via GPU normal-equation solver | Do **not** enable or call `Audio2Emotion`. |
| MediaPipe Face Landmarker (`face_landmarker.task`) | Apache-2.0 | Extracting 3D head pose deltas (YXZ rad), gaze offsets (deg), blink micro-timing, and real listener facial expressions from video | Same model family already used in `frontend/lib/twin/face-qa.ts`. |
| `superb/wav2vec2-base-superb-er` | Apache-2.0 (verified on HF Hub) | Optional fallback 6-D emotion classifier for unlabeled audio clips | Never replace with `Audio2Emotion`. |

## Explicitly Prohibited Components

| Component | Reason | Enforcement |
| --- | --- | --- |
| NVIDIA `Audio2Emotion` | License restricts use/distillation outside NVIDIA's Audio2Face pipeline | Blocked by name check in `ml/data_factory/contracts.py` (raises `LicenseViolationError`). |

## Verified Hugging Face Corpora Used in Phase 1

Re-verify each dataset's upstream license file before distributing trained weights commercially.

| HF Dataset ID | Modalities | License / Terms | Track |
| --- | --- | --- | --- |
| `ylacombe/expresso` (`read`) | Clean 48 kHz expressive studio speech + `style` labels | CC-BY-NC-4.0 (research/personal; swap before commercial distribution) | Speaking ($m=0$) |
| `mteb/crema-d` | Multi-speaker emotional speech + 6-class `label` | ODbL / research | Speaking ($m=0$) |
| `birgermoell/ravdess` | Emotional speech WAVs + filename emotion codes (`01`..`08`) | CC-BY-NC-SA-4.0 | Speaking ($m=0$) |
| `skbose/indian-english-nptel-v0` | Clean Indian-English speech + Apache-2.0 SER emotion | Academic/research (verify upstream NPTEL terms) | Speaking ($m=0$) Indian-English |
| `ai4bharat/Kathbath` | Indian-English/multilingual speech (gated=auto, accessible) | CC-BY-4.0 | Optional Speaking ($m=0$) |
| `saeed-5959/hdtf` | Individual HD talking-head `.mp4` clips | Research / YouTube-derived terms | Speaking head pose/gaze ($m=0$) |
| `facebook/seamless-interaction` | Dyadic two-speaker synchronized video + audio + `metadata:vad` | CC-BY-NC-4.0 (research/personal; swap before commercial distribution) | Active Listening ($m=1$) + EoT/Backchannel |
