from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel
from typing import Optional
from services.notion import get_notion_oauth_url, exchange_notion_code, search_notion_pages

router = APIRouter(prefix="/api/notion", tags=["Notion"])


class NotionSyncRequest(BaseModel):
    persona_handle: str
    code: Optional[str] = None


@router.get("/sync")
async def get_notion_sync(persona_handle: str = Query(...)):
    oauth_url = await get_notion_oauth_url(persona_handle)
    if not oauth_url:
        return {"status": "not_configured", "message": "Notion OAuth credentials not configured"}
    return {"status": "ready", "oauth_url": oauth_url}


@router.post("/sync")
async def post_notion_sync(req: NotionSyncRequest):
    if not req.code:
        raise HTTPException(status_code=400, detail="Authorization code required")
    token_data = await exchange_notion_code(req.code)
    if not token_data:
        raise HTTPException(status_code=400, detail="Failed to exchange OAuth code")
    pages = await search_notion_pages(token_data.get("access_token", ""))
    return {"status": "synced", "count": len(pages), "pages": pages[:5]}
