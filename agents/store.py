"""Incidents, their events and the questions to people, in Postgres."""

import json
from contextlib import asynccontextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from agents.settings import DATABASE

SCHEMA = """
create table if not exists incidents (
    id text primary key,
    status text not null default 'running',      -- running, waiting for a person, closed
    team text not null default 'team',           -- team or single agent
    models jsonb not null default '{}',
    alarms jsonb not null default '[]',
    outcome text, cause text, summary text,
    tokens_in int not null default 0,
    tokens_out int not null default 0,
    started_at timestamptz not null default now(),
    closed_at timestamptz
);
create table if not exists events (
    number bigint generated always as identity primary key,
    incident_id text not null references incidents on delete cascade,
    key text not null,
    time timestamptz not null default now(),
    actor text not null,
    kind text not null,
    data jsonb not null,
    unique (incident_id, key)                    -- a step repeated after a crash is recorded once
);
create table if not exists questions (
    id text primary key,
    incident_id text not null references incidents on delete cascade,
    kind text not null,                          -- approval or question
    data jsonb not null,
    asked_at timestamptz not null default now(),
    answer jsonb,
    answered_by text,
    answered_at timestamptz
);
create table if not exists memories (
    id text primary key,
    kind text not null,                          -- incident or advice
    symptoms text not null,
    text text not null,
    data jsonb not null default '{}',
    worked int not null default 0,
    failed int not null default 0,
    used_in text[] not null default '{}',        -- the incidents that are counted in worked and failed
    created_at timestamptz not null default now(),
    used_at timestamptz
);
"""


async def create_database(url: str = DATABASE) -> None:
    server, name = url.rsplit("/", 1)
    async with await psycopg.AsyncConnection.connect(f"{server}/postgres", autocommit=True) as db:
        cursor = await db.execute("select 1 from pg_database where datname = %s", (name,))
        if not await cursor.fetchone():
            await db.execute(f'create database "{name}"')
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as db:
        await db.execute("select pg_advisory_lock(1)")  # several processes may start at once
        await db.execute(SCHEMA)


class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    @classmethod
    @asynccontextmanager
    async def open(cls, url: str = DATABASE):
        async with AsyncConnectionPool(url, min_size=1, max_size=10, open=False,
                                       kwargs={"autocommit": True, "row_factory": dict_row}) as pool:
            yield cls(pool)

    async def rows(self, query: str, *values) -> list[dict]:
        async with self.pool.connection() as db:
            cursor = await db.execute(query, values)
            return await cursor.fetchall() if cursor.description else []

    async def row(self, query: str, *values) -> dict | None:
        rows = await self.rows(query, *values)
        return rows[0] if rows else None

    # Incidents

    async def open_incident(self, incident_id: str, alarms: list[str], team: str, models: dict) -> None:
        await self.rows("insert into incidents (id, alarms, team, models) values (%s, %s, %s, %s)"
                        " on conflict do nothing", incident_id, Jsonb(alarms), team, Jsonb(models))

    async def incident(self, incident_id: str) -> dict | None:
        return await self.row("select * from incidents where id = %s", incident_id)

    async def set_status(self, incident_id: str, status: str) -> None:
        await self.rows("update incidents set status = %s where id = %s and status <> 'closed'", status, incident_id)

    async def count_tokens(self, incident_id: str, tokens_in: int, tokens_out: int) -> None:
        await self.rows("update incidents set tokens_in = tokens_in + %s, tokens_out = tokens_out + %s where id = %s",
                        tokens_in, tokens_out, incident_id)

    async def close(self, incident_id: str, outcome: str, cause: str, summary: str) -> None:
        await self.rows("update incidents set status = 'closed', outcome = %s, cause = %s, summary = %s,"
                        " closed_at = coalesce(closed_at, now()) where id = %s", outcome, cause, summary, incident_id)

    # Events

    async def record(self, incident_id: str, key: str, actor: str, kind: str, **data) -> None:
        text = json.dumps(data).replace("\\u0000", "")
        row = await self.row("insert into events (incident_id, key, actor, kind, data) values (%s, %s, %s, %s, %s)"
                             " on conflict do nothing returning number", incident_id, key, actor, kind, text)
        if row:
            await self.rows("select pg_notify('events', %s)", incident_id)

    async def events(self, incident_id: str, after: int = 0) -> list[dict]:
        return await self.rows("select number, extract(epoch from time)::float as time, actor, kind, data from events"
                               " where incident_id = %s and number > %s order by number", incident_id, after)

    # Questions to people

    async def ask(self, question_id: str, incident_id: str, kind: str, data: dict) -> None:
        await self.rows("insert into questions (id, incident_id, kind, data) values (%s, %s, %s, %s)"
                        " on conflict do nothing", question_id, incident_id, kind, Jsonb(data))

    async def question(self, question_id: str) -> dict | None:
        return await self.row("select * from questions where id = %s", question_id)

    async def answer(self, question_id: str, answer: dict, person: str) -> bool:
        """The first answer counts. A second click, or a second person, changes nothing."""
        row = await self.row("update questions set answer = %s, answered_by = %s, answered_at = now()"
                             " where id = %s and answer is null returning id", Jsonb(answer), person, question_id)
        return row is not None
