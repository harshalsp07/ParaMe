import io
import uuid
import wave

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.storage import R2Storage, sanitize_key

router = APIRouter(prefix="/api/voice", tags=["Voice Calibration"])

MAX_VOICE_UPLOAD_BYTES = 15 * 1024 * 1024
MIN_VOICE_UPLOAD_BYTES = 10000

ALLOWED_AUDIO_MIME_EXTENSIONS: dict[str, str] = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
}


def get_storage() -> R2Storage:
    return R2Storage()


def _normalize_content_type(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _validate_and_inspect_audio(content: bytes, content_type: str) -> tuple[float, int]:
    """Verify audio container magic bytes (and WAV headers) for the declared MIME type."""
    if content_type in ("audio/wav", "audio/x-wav"):
        if len(content) < 12 or content[:4] != b"RIFF" or content[8:12] != b"WAVE":
            raise HTTPException(status_code=400, detail="Invalid WAV audio payload")
        try:
            with wave.open(io.BytesIO(content), "rb") as wav_reader:
                frames = wav_reader.getnframes()
                rate = wav_reader.getframerate()
                if rate <= 0:
                    raise HTTPException(status_code=400, detail="Invalid WAV sample rate")
                return frames / float(rate), rate
        except (wave.Error, EOFError) as exc:
            raise HTTPException(status_code=400, detail="Invalid WAV audio payload") from exc

    if content_type == "audio/ogg":
        if len(content) < 4 or content[:4] != b"OggS":
            raise HTTPException(status_code=400, detail="Invalid OGG audio payload")
        return 15.0, 44100

    if content_type == "audio/webm":
        if len(content) < 4 or content[:4] != b"\x1a\x45\xdf\xa3":
            raise HTTPException(status_code=400, detail="Invalid WebM audio payload")
        return 15.0, 44100

    if content_type == "audio/mpeg":
        is_id3 = len(content) >= 3 and content[:3] == b"ID3"
        is_frame_sync = (
            len(content) >= 2 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0
        )
        if not (is_id3 or is_frame_sync):
            raise HTTPException(status_code=400, detail="Invalid MP3 audio payload")
        return 15.0, 44100

    if content_type == "audio/mp4":
        if len(content) < 8 or content[4:8] != b"ftyp":
            raise HTTPException(status_code=400, detail="Invalid MP4 audio payload")
        return 15.0, 44100

    raise HTTPException(status_code=415, detail="Unsupported audio content type")


@router.post("/upload")
async def upload_voice_sample(
    handle: str = Form(...),
    audio_file: UploadFile = File(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Ingests, validates, and stores a 15-30s voice calibration recording."""
    clean_handle = handle.lower().strip()
    persona = await require_persona_owner(db, clean_handle, user)

    content_type = _normalize_content_type(audio_file.content_type)
    ext = ALLOWED_AUDIO_MIME_EXTENSIONS.get(content_type)
    if ext is None:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported audio content type: {content_type or 'missing'}",
        )

    content = await audio_file.read(MAX_VOICE_UPLOAD_BYTES + 1)
    if len(content) > MAX_VOICE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Audio sample exceeds maximum allowed size of 15 MB.",
        )

    if len(content) < MIN_VOICE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Audio sample is too short. Please record at least 10-15 seconds.",
        )

    duration, sample_rate = _validate_and_inspect_audio(content, content_type)

    file_uuid = uuid.uuid4().hex[:12]
    try:
        key = sanitize_key("voice_samples", clean_handle, f"{file_uuid}{ext}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        file_key = storage.put_bytes(
            "private",
            key,
            content,
            content_type=content_type,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ClientError as exc:
        raise HTTPException(status_code=502, detail="Failed to store voice sample") from exc

    update_persona = text("""
        UPDATE personas
        SET voice_provider = 'custom_wav',
            voice_config = jsonb_set(
                CASE
                    WHEN jsonb_typeof(voice_config) = 'object' THEN voice_config
                    ELSE '{}'::jsonb
                END,
                '{sample_url}',
                to_jsonb(CAST(:file_url AS text))
            ),
            updated_at = NOW()
        WHERE id = :persona_id
        RETURNING id
    """)
    await db.execute(
        update_persona,
        {"persona_id": persona.id, "file_url": file_key},
    )

    insert_sample = text("""
        INSERT INTO voice_samples (persona_id, file_r2_url, duration_seconds, sample_rate)
        VALUES (:persona_id, :file_url, :duration, :sample_rate)
    """)
    await db.execute(
        insert_sample,
        {
            "persona_id": persona.id,
            "file_url": file_key,
            "duration": duration,
            "sample_rate": sample_rate,
        },
    )
    await db.commit()

    return {
        "status": "success",
        "key": file_key,
        "file_url": file_key,
        "duration_seconds": round(duration, 2),
        "sample_rate": sample_rate,
        "message": "Voice sample calibrated and stored successfully!",
    }
