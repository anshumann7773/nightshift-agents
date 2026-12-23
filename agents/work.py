"""Moves an incident forward: from the start, after an answer, or after a crash. It is always the same function."""

from contextlib import asynccontextmanager

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from agents.settings import DATABASE
from agents.store import Store
from agents.team import Team


@asynccontextmanager
async def alone(url: str, incident_id: str):
    """Only one process may work on an incident. Postgres frees the lock when that process dies."""
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as db:
        cursor = await db.execute("select pg_try_advisory_lock(hashtextextended(%s, 0))", (incident_id,))
        yield (await cursor.fetchone())[0]


async def advance(store: Store, team: Team, incident_id: str, url: str = DATABASE) -> str:
    """Work until the incident is closed or a person has to answer. Returns its status."""
    async with alone(url, incident_id) as free:
        if not free:
            return "somebody else works on it"
        async with AsyncPostgresSaver.from_conn_string(url) as saver:
            graph = team.graph(saver)
            config = {"configurable": {"thread_id": incident_id}, "recursion_limit": 200}
            incident = await store.incident(incident_id)
            if incident["status"] == "closed":
                return "closed"
            await store.set_status(incident_id, "running")
            state = await graph.aget_state(config)
            given = None  # go on where the last process stopped
            if not state.values:
                given = {"incident_id": incident_id, "team": incident["team"]}
            while True:
                if state.interrupts:
                    waiting = state.interrupts[0]
                    question = await store.question(waiting.value["question"])
                    if question["answer"] is None:
                        await store.set_status(incident_id, "waiting")
                        return "waiting"
                    given = Command(resume={waiting.id: question["answer"]})
                elif state.values and not state.next:
                    return "closed"
                await graph.ainvoke(given, config, durability="sync")
                state = await graph.aget_state(config)
