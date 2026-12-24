"""What the team remembers: incidents that were really repaired, and advice people gave.

Postgres holds the memories. Chroma finds the ones that look like the current incident.
"""

import asyncio
import hashlib
from pathlib import Path

import chromadb
from psycopg.types.json import Jsonb

from agents.settings import MEMORY_FOLDER
from agents.store import Store

SIMILAR = 0.45  # cosine distance; larger means less alike


class Memory:
    def __init__(self, store: Store, folder: Path = MEMORY_FOLDER):
        self.store = store
        folder.mkdir(parents=True, exist_ok=True)
        client = chromadb.PersistentClient(str(folder))
        self.index = client.get_or_create_collection("memories", configuration={"hnsw": {"space": "cosine"}})

    async def save(self, kind: str, symptoms: str, text: str, data: dict | None = None) -> str:
        """Saving the same memory twice keeps one, so a repeated step does no harm."""
        memory_id = hashlib.sha256(f"{kind}{symptoms}{text}".encode()).hexdigest()[:16]
        await self.store.rows(
            "insert into memories (id, kind, symptoms, text, data) values (%s, %s, %s, %s, %s) on conflict do nothing",
            memory_id, kind, symptoms, text, Jsonb(data or {}))
        await asyncio.to_thread(self.index.upsert, ids=[memory_id], documents=[symptoms], metadatas=[{"kind": kind}])
        return memory_id

    async def recall(self, symptoms: str, count: int = 3) -> list[dict]:
        """Similar memories, best first. One that has misled the team more often than helped is left out."""
        found = await asyncio.to_thread(self.index.query, query_texts=[symptoms], n_results=count * 2)
        memories = []
        for memory_id, distance in zip(found["ids"][0], found["distances"][0]):
            row = await self.store.row("select * from memories where id = %s", memory_id)
            if row and distance < SIMILAR and row["failed"] <= row["worked"]:
                memories.append({**row, "distance": round(distance, 3)})
        return memories[:count]

    async def rate(self, memory_id: str, incident_id: str, worked: bool) -> None:
        """Count if the memory helped. Every incident counts once, also when the step is repeated after a crash."""
        column = "worked" if worked else "failed"
        await self.store.rows(f"update memories set {column} = {column} + 1, used_in = array_append(used_in, %s), used_at = now()"
                              " where id = %s and not used_in @> array[%s]", incident_id, memory_id, incident_id)
