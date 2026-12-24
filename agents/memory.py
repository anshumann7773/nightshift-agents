"""What the team remembers: incidents that were really repaired, and advice people gave.

Postgres holds the memories. Chroma finds the ones that look like the current incident. Every worker process has its
own Chroma index and fills it from Postgres, because Chroma's files don't work with several processes.
"""

import asyncio
import hashlib

import chromadb
from psycopg.types.json import Jsonb

from agents.store import Store

ALIKE = 0.75  # from 0 to 1


def traits(symptoms: str) -> str:
    """What sets this trouble apart: its error lines. "Orders fail" is true for most incidents, so alarms count only
    where there are no errors."""
    lines = symptoms.splitlines()
    return "\n".join([line for line in lines if line.startswith(("payments:", "notifier:", "banks:"))] or lines)


def alike(one: str, other: str, distance: float) -> float:
    """Half the closeness of the vectors, half the share of equal lines. "This key was replaced" and "service
    unavailable" come from the same bank and have close vectors, but need different repairs."""
    a, b = set(traits(one).splitlines()), set(traits(other).splitlines())
    return (1 - distance + len(a & b) / max(1, len(a | b))) / 2


class Memory:
    def __init__(self, store: Store):
        self.store = store
        name = "memories-" + hashlib.sha256(store.pool.conninfo.encode()).hexdigest()[:16]
        self.index = chromadb.EphemeralClient().get_or_create_collection(
            name, configuration={"hnsw": {"space": "cosine"}})

    async def save(self, kind: str, symptoms: str, text: str, data: dict | None = None) -> str:
        """Saving the same memory twice keeps one, so a repeated step does no harm."""
        memory_id = hashlib.sha256(f"{kind}{symptoms}{text}".encode()).hexdigest()[:16]
        await self.store.rows(
            "insert into memories (id, kind, symptoms, text, data) values (%s, %s, %s, %s, %s) on conflict do nothing",
            memory_id, kind, symptoms, text, Jsonb(data or {}))
        return memory_id

    async def catch_up(self) -> None:
        """Bring the index to the state of Postgres, where other workers may have saved something."""
        wanted = {row["id"]: row["symptoms"] for row in await self.store.rows("select id, symptoms from memories")}
        known = set((await asyncio.to_thread(self.index.get, include=[]))["ids"])
        if gone := list(known - set(wanted)):
            await asyncio.to_thread(self.index.delete, ids=gone)
        if new := [memory_id for memory_id in wanted if memory_id not in known]:
            await asyncio.to_thread(self.index.upsert, ids=new, documents=[traits(wanted[name]) for name in new])

    async def recall(self, symptoms: str, count: int = 3) -> list[dict]:
        """Similar memories, best first. One that keeps misleading the team is left out."""
        await self.catch_up()
        found = await asyncio.to_thread(self.index.query, query_texts=[traits(symptoms)], n_results=count * 5)
        memories = []
        for memory_id, distance in zip(found["ids"][0], found["distances"][0]):
            row = await self.store.row("select * from memories where id = %s", memory_id)
            if row and row["failed"] <= row["worked"] + 1 and alike(symptoms, row["symptoms"], distance) > ALIKE:
                memories.append({**row, "alike": alike(symptoms, row["symptoms"], distance)})
        return sorted(memories, key=lambda memory: -memory["alike"])[:count]

    async def rate(self, memory_id: str, incident_id: str, worked: bool) -> None:
        """Count if the memory helped. Every incident counts once, also when the step is repeated after a crash."""
        column = "worked" if worked else "failed"
        await self.store.rows(f"update memories set {column} = {column} + 1, used_in = array_append(used_in, %s), used_at = now()"
                              " where id = %s and not used_in @> array[%s]", incident_id, memory_id, incident_id)
