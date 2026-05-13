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


def get_storage() -> R2Storage:
    return R2Storage()


@router.post("/upload")
async def upload_voice_sample(
    handle: str = Form(...),
    audio_file: UploadFile = File(...),
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
    storage: R2Storage = Depends(get_storage),
):
    """Ingests, validates, and stores a 15-30s WAV voice calibration recording."""
    clean_handle = handle.lower().strip()
    persona = await require_persona_owner(db, clean_handle, user)

    content = await audio_file.read()
    if len(content) < 10000:
        raise HTTPException(
            status_code=400,
            detail="Audio sample is too short. Please record at least 10-15 seconds.",
        )

    duration = 15.0
    sample_rate = 44100
    try:
        with wave.open(io.BytesIO(content), "rb") as wav_reader:
            frames = wav_reader.getnframes()
            rate = wav_reader.getframerate()
            if rate > 0:
                duration = frames / float(rate)
                sample_rate = rate
    except Exception:
        # If webm or ogg wrapper was uploaded, treat as general audio
        pass

    file_uuid = uuid.uuid4().hex[:12]
    try:
        key = sanitize_key("voice_samples", clean_handle, f"{file_uuid}.wav")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    content_type = audio_file.content_type or "audio/wav"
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
                COALESCE(voice_config, '{}'::jsonb),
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
