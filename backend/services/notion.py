import os
import httpx
from typing import Optional

NOTION_CLIENT_ID = os.environ.get("NOTION_CLIENT_ID")
NOTION_CLIENT_SECRET = os.environ.get("NOTION_CLIENT_SECRET")
NOTION_REDIRECT_URI = os.environ.get("NOTION_REDIRECT_URI", "http://localhost:3000/api/auth/callback/notion")


async def get_notion_oauth_url(state: str) -> str:
    if not NOTION_CLIENT_ID:
        return ""
    return (
        "https://api.notion.com/v1/oauth/authorize?"
        f"client_id={NOTION_CLIENT_ID}&"
        f"redirect_uri={NOTION_REDIRECT_URI}&"
        f"state={state}&"
        "response_type=code"
    )


async def exchange_notion_code(code: str) -> Optional[dict]:
    if not all([NOTION_CLIENT_ID, NOTION_CLIENT_SECRET, NOTION_REDIRECT_URI]):
        return None
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                "https://api.notion.com/v1/oauth/token",
                json={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": NOTION_REDIRECT_URI,
                },
                auth=(NOTION_CLIENT_ID, NOTION_CLIENT_SECRET),
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception as e:
        print(f"Notion OAuth error: {e}")
    return None


async def search_notion_pages(access_token: str, query: str = "") -> list:
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                "https://api.notion.com/v1/search",
                headers={"Authorization": f"Bearer {access_token}", "Notion-Version": "2022-06-28"},
                json={"query": query, "page_size": 20},
            )
            if resp.status_code == 200:
                return resp.json().get("results", [])
    except Exception as e:
        print(f"Notion search error: {e}")
    return []
