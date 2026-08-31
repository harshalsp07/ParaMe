import os
import httpx
from typing import Optional

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "http://localhost:3000/api/auth/callback/google")


async def get_google_photos_oauth_url(state: str) -> str:
    if not GOOGLE_CLIENT_ID:
        return ""
    return (
        "https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={GOOGLE_CLIENT_ID}&"
        f"redirect_uri={GOOGLE_REDIRECT_URI}&"
        "response_type=code&"
        "scope=https://www.googleapis.com/auth/photoslibrary.readonly&"
        f"state={state}&"
        "access_type=offline&"
        "prompt=consent"
    )


async def exchange_google_code(code: str) -> Optional[dict]:
    if not all([GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI]):
        return None
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "redirect_uri": GOOGLE_REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )
            if resp.status_code == 200:
                return resp.json()
    except Exception as e:
        print(f"Google OAuth error: {e}")
    return None


async def list_google_photos(access_token: str) -> list:
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                "https://photoslibrary.googleapis.com/v1/mediaItems",
                headers={"Authorization": f"Bearer {access_token}"},
                params={"pageSize": 50},
            )
            if resp.status_code == 200:
                data = resp.json()
                return data.get("mediaItems", [])
    except Exception as e:
        print(f"Google Photos list error: {e}")
    return []
