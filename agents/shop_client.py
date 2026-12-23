"""The agents' only connection to the shop."""

import json

import httpx

from agents.settings import SHOP_URL


class ShopClient:
    def __init__(self, url: str = SHOP_URL):
        self.http = httpx.AsyncClient(base_url=url, timeout=60)
        self.known: dict | None = None

    async def post(self, path: str, body: dict) -> dict:
        return (await self.http.post(path, json=body)).raise_for_status().json()

    async def catalogue(self) -> dict:
        """Descriptions of all tools and repairs, by name."""
        if self.known is None:
            answer = (await self.http.get("/tools")).raise_for_status().json()
            self.known = {kind: {tool["name"]: tool for tool in answer[kind]} for kind in ("tools", "repairs")}
        return self.known

    async def health(self) -> dict:
        return (await self.http.get("/health")).raise_for_status().json()

    async def look(self, name: str, arguments: dict) -> str:
        return (await self.post(f"/tools/{name}", arguments))["text"]

    async def symptoms(self) -> str:
        """What the incident looks like from outside: alarms and the most frequent errors, without numbers."""
        return (await self.http.get("/symptoms")).raise_for_status().json()["text"]

    async def preview(self, name: str, arguments: dict) -> dict:
        return await self.post(f"/repairs/{name}/preview", arguments)

    async def repair(self, name: str, repair_id: str, arguments: dict, facts: dict) -> dict:
        """Safe to call again after a crash: the shop runs every repair id once."""
        body = json.loads(json.dumps({**arguments, "approved_facts": facts}))
        return await self.post(f"/repairs/{name}/{repair_id}", body)
