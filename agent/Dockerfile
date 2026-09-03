FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE=0 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    ORT_NUM_THREADS=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --shell /usr/sbin/nologin agent

COPY twin_llm.py twin_tts.py twin_tools.py acoustic_shield.py tts_chunker.py main.py /app/agent/
COPY fillers /app/agent/fillers

USER agent

# Keep healthcheck tiny (<15 MB) so it never spikes past the 280m container limit.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/', timeout=3)"]

CMD ["python", "-m", "agent.main", "start"]
