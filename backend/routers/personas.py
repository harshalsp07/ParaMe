import json
import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from services.auth import ClerkUser, require_clerk_user, require_persona_owner
from services.ttl_cache import bind_cache_key, public_cache

router = APIRouter(prefix="/api/personas", tags=["Personas"])

DEFAULT_AVATAR_URL = "/models/default-avatar.glb"
PUBLIC_CACHE_CONTROL = "public, s-maxage=60, stale-while-revalidate=300"

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")
_JSONB_UPDATE_FIELDS = {
    "voice_config",
    "traits",
    "social_links",
}
_NON_NULLABLE_UPDATE_FIELDS = (
    "display_name",
    "avatar_glb_url",
    "voice_config",
    "traits",
    "social_links",
    "allow_duet_collab",
)
_PRIVATE_VOICE_CONFIG_KEYS = {"sample_url"}


def _validate_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    if value.startswith("/models/") and ".." not in value and "\\" not in value:
        return value
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("avatar_glb_url must be a valid http or https URL")
    return value


def _sanitize_public_voice_config(voice_config: Any) -> Any:
    if not isinstance(voice_config, dict):
        return voice_config
    return {k: v for k, v in voice_config.items() if k not in _PRIVATE_VOICE_CONFIG_KEYS}


def _serialize_public_persona(persona: Any) -> dict[str, Any]:
    return {
        "id": str(persona.id),
        "handle": persona.handle,
        "display_name": persona.display_name,
        "bio": persona.bio,
        "system_prompt": persona.system_prompt,
        "avatar_glb_url": persona.avatar_glb_url,
        "avatar_provider": persona.avatar_provider,
        "voice_provider": persona.voice_provider,
        "voice_config": _sanitize_public_voice_config(persona.voice_config),
        "traits": persona.traits,
        "social_links": persona.social_links,
        "is_public": persona.is_public,
        "allow_duet_collab": bool(getattr(persona, "allow_duet_collab", False)),
    }


class PersonaCreate(BaseModel):
    handle: str
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    bio: str = ""
    system_prompt: str | None = None
    avatar_glb_url: str | None = None
    is_public: bool = True
    voice_config: dict[str, Any] | None = None
    traits: dict[str, Any] | None = None
    social_links: dict[str, Any] | None = None

    @field_validator("avatar_glb_url")
    @classmethod
    def _validate_avatar_url(cls, value: str | None) -> str | None:
        return _validate_http_url(value)


class PersonaUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    bio: str | None = None
    system_prompt: str | None = None
    avatar_glb_url: str | None = None
    is_public: bool | None = None
    allow_duet_collab: bool | None = None
    voice_config: dict[str, Any] | None = None
    traits: dict[str, Any] | None = None
    social_links: dict[str, Any] | None = None

    @field_validator("avatar_glb_url")
    @classmethod
    def _validate_avatar_url(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> "PersonaUpdate":
        for field_name in _NON_NULLABLE_UPDATE_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


@router.get("/{handle}")
async def get_persona(
    handle: str,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    clean_handle = handle.lower().strip()
    bind_id = bind_cache_key(db)
    cache_key = ("persona_public", bind_id, clean_handle) if bind_id is not None else None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            response.headers["Cache-Control"] = PUBLIC_CACHE_CONTROL
            return cached

    query = text("""
        SELECT id, handle, display_name, bio, system_prompt, avatar_glb_url,
               avatar_provider, voice_provider, voice_config, traits, social_links,
               is_public, allow_duet_collab
        FROM personas
        WHERE handle = :handle AND is_public = true
        LIMIT 1
    """)
    result = await db.execute(query, {"handle": clean_handle})
    persona = result.fetchone()

    if not persona or not persona.is_public:
        raise HTTPException(status_code=404, detail="Persona not found")

    payload = _serialize_public_persona(persona)
    if cache_key is not None:
        public_cache.set(cache_key, payload, ttl_s=60.0)
    response.headers["Cache-Control"] = PUBLIC_CACHE_CONTROL
    return payload


@router.get("/{handle}/starters")
async def get_persona_starters(
    handle: str,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Return up to 4 persona-seeded starter prompts from public MemScenes and bio."""
    clean_handle = handle.lower().strip()
    bind_id = bind_cache_key(db)
    cache_key = ("persona_starters", bind_id, clean_handle) if bind_id is not None else None
    if cache_key is not None:
        hit, cached = public_cache.get(cache_key)
        if hit:
            response.headers["Cache-Control"] = PUBLIC_CACHE_CONTROL
            return cached

    res = await db.execute(
        text(
            """
            SELECT id, display_name, bio
            FROM personas
            WHERE handle = :handle AND is_public = true
            LIMIT 1
            """
        ),
        {"handle": clean_handle},
    )
    persona = res.fetchone()
    if not persona:
        raise HTTPException(status_code=404, detail="Persona not found")

    starters: list[str] = []
    try:
        scenes_res = await db.execute(
            text(
                """
                SELECT title
                FROM memory_scenes
                WHERE persona_id = :pid AND member_count > 0
                ORDER BY member_count DESC, updated_at DESC
                LIMIT 3
                """
            ),
            {"pid": persona.id},
        )
        for row in scenes_res.fetchall():
            title = str(getattr(row, "title", "") or "").strip()
            if title:
                starters.append(f"Tell me about {title}")
    except Exception:
        pass

    name = str(persona.display_name or clean_handle.capitalize())
    fallbacks = [
        f"What are you building right now, {name}?",
        "What's a strong opinion you hold that most people miss?",
        "Share a favorite recent story or lesson learned",
        "How do you usually decide what to focus on next?",
    ]
    for fb in fallbacks:
        if len(starters) >= 4:
            break
        if fb not in starters:
            starters.append(fb)

    payload = {"handle": clean_handle, "starters": starters[:4]}
    if cache_key is not None:
        public_cache.set(cache_key, payload, ttl_s=60.0)
    response.headers["Cache-Control"] = PUBLIC_CACHE_CONTROL
    return payload


@router.get("")
async def list_personas(
    handle: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    if handle:
        query = text(
            "SELECT id, handle, display_name, bio, avatar_glb_url, is_public "
            "FROM personas WHERE handle = :handle AND is_public = true LIMIT 1"
        )
        result = await db.execute(query, {"handle": handle.lower().strip()})
        persona = result.fetchone()
        if not persona or not persona.is_public:
            raise HTTPException(status_code=404, detail="Persona not found")
        return {
            "id": str(persona.id),
            "handle": persona.handle,
            "display_name": persona.display_name,
            "bio": persona.bio,
            "avatar_glb_url": persona.avatar_glb_url,
            "is_public": persona.is_public,
        }

    query = text(
        "SELECT id, handle, display_name, bio, avatar_glb_url, is_public "
        "FROM personas WHERE is_public = true"
    )
    result = await db.execute(query)
    rows = result.fetchall()
    return [
        {
            "id": str(r.id),
            "handle": r.handle,
            "display_name": r.display_name,
            "bio": r.bio,
            "avatar_glb_url": r.avatar_glb_url,
            "is_public": r.is_public,
        }
        for r in rows
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_persona(
    payload: PersonaCreate,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    clean_handle = payload.handle.lower().strip()
    if not _HANDLE_RE.match(clean_handle):
        raise HTTPException(
            status_code=400,
            detail="Invalid handle: use 1-50 lowercase letters, digits, hyphens, or underscores",
        )

    existing_handle = await db.execute(
        text("SELECT id FROM personas WHERE handle = :handle LIMIT 1"),
        {"handle": clean_handle},
    )
    if existing_handle.fetchone():
        raise HTTPException(status_code=409, detail="Handle already exists")

    existing_owner = await db.execute(
        text("SELECT id FROM personas WHERE clerk_user_id = :clerk_user_id LIMIT 1"),
        {"clerk_user_id": user.sub},
    )
    if existing_owner.fetchone():
        raise HTTPException(status_code=409, detail="User already owns a persona")

    display_name = payload.display_name or clean_handle.capitalize()
    system_prompt = (
        payload.system_prompt
        or f"You are the authentic AI Digital Twin of {display_name}."
    )
    avatar_glb_url = payload.avatar_glb_url or DEFAULT_AVATAR_URL

    columns = [
        "clerk_user_id",
        "handle",
        "display_name",
        "bio",
        "system_prompt",
        "avatar_glb_url",
        "is_public",
    ]
    values = [
        ":clerk_user_id",
        ":handle",
        ":display_name",
        ":bio",
        ":system_prompt",
        ":avatar_glb_url",
        ":is_public",
    ]
    params: dict[str, Any] = {
        "clerk_user_id": user.sub,
        "handle": clean_handle,
        "display_name": display_name,
        "bio": payload.bio,
        "system_prompt": system_prompt,
        "avatar_glb_url": avatar_glb_url,
        "is_public": payload.is_public,
    }

    for field in ("voice_config", "traits", "social_links"):
        value = getattr(payload, field)
        if value is not None:
            columns.append(field)
            values.append(f"CAST(:{field} AS jsonb)")
            params[field] = json.dumps(value)

    try:
        tenant_res = await db.execute(
            text(
                """
                INSERT INTO tenants (owner_user_id)
                VALUES (:owner_user_id)
                ON CONFLICT (owner_user_id) DO UPDATE
                SET owner_user_id = EXCLUDED.owner_user_id
                RETURNING id
                """
            ),
            {"owner_user_id": user.sub},
        )
        tenant_row = tenant_res.fetchone()
        tenant_id = getattr(tenant_row, "id", None) if tenant_row is not None else None
        if tenant_id is not None:
            columns.append("tenant_id")
            values.append(":tenant_id")
            params["tenant_id"] = tenant_id

        insert_sql = text(
            f"INSERT INTO personas ({', '.join(columns)}) "
            f"VALUES ({', '.join(values)}) RETURNING id"
        )
        insert_res = await db.execute(insert_sql, params)
        new_row = insert_res.fetchone()
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Persona handle or owner already exists",
        ) from exc

    return {"status": "created", "id": str(new_row.id), "handle": clean_handle}


@router.put("/{handle}")
async def update_persona(
    handle: str,
    payload: PersonaUpdate,
    user: ClerkUser = Depends(require_clerk_user),
    db: AsyncSession = Depends(get_db),
):
    clean_handle = handle.lower().strip()
    existing = await require_persona_owner(db, clean_handle, user)

    updates = payload.model_dump(exclude_unset=True)
    set_clauses: list[str] = []
    params: dict[str, Any] = {"handle": clean_handle}

    for key, value in updates.items():
        if key in _JSONB_UPDATE_FIELDS:
            set_clauses.append(f"{key} = CAST(:{key} AS jsonb)")
            params[key] = json.dumps(value)
        else:
            set_clauses.append(f"{key} = :{key}")
            params[key] = value

    if not set_clauses:
        return {"status": "no_changes", "id": str(existing.id)}

    set_clauses.append("updated_at = NOW()")
    sql = f"UPDATE personas SET {', '.join(set_clauses)} WHERE handle = :handle RETURNING id"
    result = await db.execute(text(sql), params)
    updated = result.fetchone()
    await db.commit()
    public_cache.invalidate_where(
        lambda k: isinstance(k, tuple)
        and len(k) >= 3
        and k[0]
        in (
            "persona_public",
            "persona_starters",
            "chat_persona",
            "avatar_public",
            "internal_persona",
            "tts_persona",
        )
        and k[2] == clean_handle
    )
    return {"status": "updated", "id": str(updated.id)}
