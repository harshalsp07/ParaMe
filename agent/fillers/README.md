# Voice Agent Filler Clips

Pre-rendered short conversational filler clips played by `agent/twin_tts.py` when a
tool call takes longer than **350 ms**.

Expected filenames (mono Ogg/Opus, 24 kHz or 48 kHz, ~0.4–0.9 s each):

- `hmm.ogg` — Played during memory recall lookups (`recall_memory`).
- `let_me_check.ogg` — Played during external lookups (`now_playing`, `request_human`).

Clips are optional at runtime: if a file is missing, `load_filler_frames()` returns
an empty list cleanly without interrupting the call. Replace these placeholders with
short clips synthesized in each twin's voice before production launch.
