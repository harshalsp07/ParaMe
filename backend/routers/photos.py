from fastapi import APIRouter, HTTPException, Query, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from pydantic import BaseModel
from typing import Optional
from db.session import get_db
from services.photos import get_google_photos_oauth_url, exchange_google_code, list_google_photos

router = APIRouter(prefix="/api/photos", tags=["Photos"])


class IngestRequest(BaseModel):
    persona_handle: str
    code: Optional[str] = None


@router.get("/ingest")
async def get_photos_ingest(persona_handle: str = Query(...)):
    oauth_url = await get_google_photos_oauth_url(persona_handle)
    if not oauth_url:
        return {"status": "not_configured", "message": "Google OAuth credentials not configured"}
    return {"status": "ready", "oauth_url": oauth_url}


@router.post("/ingest")
async def post_photos_ingest(req: IngestRequest, db: AsyncSession = Depends(get_db)):
    if not req.code:
        raise HTTPException(status_code=400, detail="Authorization code required")
    token_data = await exchange_google_code(req.code)
    if not token_data:
        raise HTTPException(status_code=400, detail="Failed to exchange OAuth code")
    photos = await list_google_photos(token_data.get("access_token", ""))
    return {"status": "ingested", "count": len(photos), "photos": photos[:5]}
