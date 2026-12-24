"""Celery worker: moves incidents forward in the background and picks up what a dead worker left behind."""

import asyncio
import json
import os
import urllib.request
import zlib

from celery import Celery

from agents import settings
from agents.memory import Memory
from agents.shop_client import ShopClient
from agents.store import Store
from agents.team import Team
from agents.work import advance

app = Celery("nightshift", broker=settings.QUEUE)
app.conf.update(
    task_acks_late=True,               # a task counts as done when it is finished, not when it is picked up
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
    beat_schedule={"look-after": {"task": "agents.worker.look_after", "schedule": 15}},
)


@app.task
def work_on(incident_id: str) -> None:
    async def run() -> None:
        async with Store.open() as store:
            try:
                team = Team(store, Memory(store), ShopClient(), settings.LEAD_MODEL, settings.SPECIALIST_MODEL)
                try:
                    status = await advance(store, team, incident_id)
                finally:
                    await team.disconnect()
            except Exception as error:  # a wrong key, no internet: say it on the website, look_after tries again
                text = f"{type(error).__name__}: {error}"[:400]
                await store.record(incident_id, f"trouble-{zlib.crc32(text.encode())}", "system", "trouble", text=text)
                raise
            if status == "waiting":
                await call_a_person(store, incident_id)
    asyncio.run(run())


@app.task
def look_after() -> None:
    """Every few seconds: continue incidents whose worker died, and close questions nobody answers."""
    async def run() -> list[str]:
        async with Store.open() as store:
            await answer_late_questions(store)
            rows = await store.rows(
                "select i.id from incidents i where status = 'running' or (status = 'waiting' and not exists"
                " (select 1 from questions q where q.incident_id = i.id and q.answer is null))")
            return [row["id"] for row in rows]
    for incident_id in asyncio.run(run()):
        work_on.delay(incident_id)  # does nothing if a living worker holds the lock


async def answer_late_questions(store: Store) -> None:
    """Silence is never a yes. A team that is stuck hands over instead of going on without a hint."""
    text = f"nobody answered within {settings.ANSWER_WITHIN_MINUTES} minutes"
    late = await store.rows(
        "select id, kind, data from questions where answer is null and asked_at < now() - make_interval(mins => %s)",
        settings.ANSWER_WITHIN_MINUTES)
    for question in late:
        if question["kind"] == "approval":
            answer = {"decision": "reject", "reason": text, "remember": False}
        else:
            answer = {"text": "", "nobody": True} if question["data"].get("stuck") else {"text": text}
        await store.answer(question["id"], answer, "nobody")


async def call_a_person(store: Store, incident_id: str) -> None:
    """Post open questions to a chat webhook (Slack, or Discord with /slack at the end), if there is one."""
    url = os.environ.get("NIGHTSHIFT_WEBHOOK")
    question = await store.row("select * from questions where incident_id = %s and answer is null", incident_id)
    if url and question:
        text = question["data"].get("plan") or question["data"].get("question")
        body = json.dumps({"text": f"Nightshift needs you for incident {incident_id}: {text}"}).encode()
        request = urllib.request.Request(url, body, {"Content-Type": "application/json"})
        await asyncio.to_thread(urllib.request.urlopen, request, timeout=10)
