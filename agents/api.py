"""Web server: shows the shop and the incidents live, takes answers from people, and opens incidents when alarms ring."""

import asyncio
import json
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel

from agents import settings
from agents.shop_client import ShopClient
from agents.store import Store, create_database
from agents.worker import work_on

WEBSITE = Path(__file__).parent.parent / "web" / "dist"
ALARM_SAMPLES = 4        # an alarm has to ring this often in a row, so that a short hiccup wakes nobody
SECONDS_BETWEEN = 2
PAUSE_AFTER_INCIDENT = 30


class Hub:
    """Hands messages to every open browser."""

    def __init__(self):
        self.listeners: set[asyncio.Queue] = set()

    def send(self, kind: str, data) -> None:
        for listener in self.listeners:
            listener.put_nowait(f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n")


def compact(health: dict) -> dict:
    return {"time": time.time(), "alarms": health["alarms"], "waiting": health["receipts_waiting"],
            "twice": health["orders_charged_twice"],
            "services": {name: [numbers["per_second"], numbers["failed_percent"], numbers["p95_ms"]]
                         for name, numbers in health["services"].items()}}


async def pager(app: FastAPI) -> None:
    """Measure the shop, show the numbers, and call the team when an alarm keeps ringing."""
    ringing = 0
    while True:
        try:
            sample = compact(await app.state.shop.health())
            app.state.samples.append(sample)
            app.state.hub.send("sample", sample)
            ringing = ringing + 1 if sample["alarms"] else 0
            if ringing >= ALARM_SAMPLES:
                await open_incident(app, sample["alarms"])
                ringing = 0
        except Exception as error:  # the shop may be restarting; the pager itself must never stop
            app.state.hub.send("offline", {"reason": type(error).__name__})
        await asyncio.sleep(SECONDS_BETWEEN)


async def open_incident(app: FastAPI, alarms: list[str]) -> None:
    store: Store = app.state.store
    busy = await store.row("select 1 from incidents where status <> 'closed'"
                           " or closed_at > now() - make_interval(secs => %s)", PAUSE_AFTER_INCIDENT)
    if busy:
        return
    incident_id = uuid.uuid4().hex[:8]
    models = {"lead": settings.LEAD_MODEL.split("@")[0], "specialists": settings.SPECIALIST_MODEL.split("@")[0]}
    await store.open_incident(incident_id, alarms, settings.TEAM, models)
    work_on.delay(incident_id)


async def forward_events(app: FastAPI) -> None:
    """Postgres tells this process about every new event, whichever worker wrote it."""
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(settings.DATABASE, autocommit=True) as db:
                await db.execute("listen events")
                async for note in db.notifies():
                    app.state.hub.send("incident", {"id": note.payload})
        except psycopg.OperationalError as error:
            print(f"lost the connection to Postgres, trying again: {error}", flush=True)
        await asyncio.sleep(SECONDS_BETWEEN)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await create_database()
    async with AsyncPostgresSaver.from_conn_string(settings.DATABASE) as saver:
        await saver.setup()
    async with Store.open() as store:
        app.state.store, app.state.shop, app.state.hub = store, ShopClient(), Hub()
        app.state.samples = deque(maxlen=900)
        tasks = [asyncio.create_task(pager(app)), asyncio.create_task(forward_events(app))]
        yield
        for task in tasks:
            task.cancel()


app = FastAPI(title="Nightshift", lifespan=lifespan)


@app.exception_handler(httpx.HTTPError)
async def shop_is_down(*_):
    return JSONResponse({"detail": "the shop does not answer"}, 503)


class Answer(BaseModel):
    decision: str | None = None       # approve, reject or change
    reason: str | None = None
    remember: bool = True
    arguments: dict | None = None
    text: str | None = None
    person: str = "you"


@app.get("/api/samples")
async def samples():
    return list(app.state.samples)


@app.get("/api/faults")
async def faults():
    return (await app.state.shop.http.get("/faults")).raise_for_status().json()


@app.post("/api/break/{fault}")
async def break_shop(fault: str):
    answer = await app.state.shop.http.post(f"/break/{fault}")
    if answer.status_code != 200:
        raise HTTPException(answer.status_code, answer.json()["detail"])
    return answer.json()


@app.post("/api/reset")
async def reset():
    health = (await app.state.shop.http.post("/reset", timeout=120)).raise_for_status().json()
    question = await app.state.store.row("select * from questions where answer is null limit 1")
    if question:  # what the team wanted to repair is gone
        text = "I have put the whole shop back in order myself."
        answer = {"decision": "reject", "reason": text, "remember": False} if question["kind"] == "approval" \
            else {"text": "" if question["data"].get("stuck") else text}
        await app.state.store.answer(question["id"], answer, "you")
        work_on.delay(question["incident_id"])
    return health


@app.get("/api/incidents")
async def incidents():
    return await app.state.store.rows("select * from incidents order by started_at desc limit 50")


@app.get("/api/incidents/{incident_id}")
async def incident(incident_id: str, after: int = 0):
    store: Store = app.state.store
    row = await store.incident(incident_id)
    if row is None:
        raise HTTPException(404, "no such incident")
    question = await store.row("select * from questions where incident_id = %s and answer is null"
                               " order by asked_at desc limit 1", incident_id)
    return {"incident": row, "events": await store.events(incident_id, after), "question": question}


@app.post("/api/questions/{question_id}/answer")
async def answer(question_id: str, given: Answer):
    store: Store = app.state.store
    question = await store.question(question_id)
    if question is None:
        raise HTTPException(404, "no such question")
    if question["kind"] == "approval" and given.decision not in ("approve", "reject", "change"):
        raise HTTPException(422, "the decision has to be approve, reject or change")
    if question["kind"] == "question" and given.text is None:
        raise HTTPException(422, "the answer needs a text")
    data = given.model_dump(exclude_none=True, exclude={"person"})
    if not await store.answer(question_id, data, given.person):
        raise HTTPException(409, "somebody else has already answered")
    work_on.delay(question["incident_id"])
    return {"ok": True}


@app.get("/api/memories")
async def memories():
    return await app.state.store.rows("select * from memories order by created_at desc")


@app.get("/api/stream")
async def stream():
    async def messages():
        queue: asyncio.Queue = asyncio.Queue()
        app.state.hub.listeners.add(queue)
        try:
            yield "retry: 2000\n\n"
            while True:
                yield await queue.get()
        finally:
            app.state.hub.listeners.discard(queue)
    return StreamingResponse(messages(), media_type="text/event-stream")


if WEBSITE.exists():
    app.mount("/", StaticFiles(directory=WEBSITE, html=True))
