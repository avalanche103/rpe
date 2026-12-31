import httpx

from app.config import get_settings


class BotApi:
    def __init__(self) -> None:
        settings = get_settings()
        self.base = settings.api_base_url.rstrip("/")
        self.headers = {"X-Bot-Token": settings.bot_internal_token}

    async def post(self, path: str, payload: dict | None = None) -> dict:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(self.base + path, json=payload or {}, headers=self.headers)
            response.raise_for_status()
            return response.json()

    async def get(self, path: str) -> dict | list:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(self.base + path, headers=self.headers)
            response.raise_for_status()
            return response.json()
