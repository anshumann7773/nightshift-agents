"""Runs the shop: starts its processes, measures it, breaks it, and offers tools to look at it and repair it."""

import asyncio
import json
import os
import re
import shutil
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import redis.asyncio as redis
from fastapi import FastAPI, HTTPException
from psycopg import sql

from shop import judge, releases, repairs, tools
from shop.common import DATABASE, FOLDER, HEALTHY_CONFIG, PORT, QUEUE, REDIS, LiveFile
from shop.faults import FAULTS
from shop.telemetry import Telemetry

NAME = urlsplit(DATABASE).path.strip("/")
SERVER = DATABASE.rsplit("/", 1)[0] + "/postgres"
TEMPLATE = "nightshift_template"
HEALTHY_OUTSIDE = {"bank_down": "", "valid_key": "key-2026-a", "note": "", "orders_per_second": 12}


class Shop:
    def __init__(self):
        for folder in ("logs", "releases"):
            (FOLDER / folder).mkdir(parents=True, exist_ok=True)
        self.processes: dict[str, asyncio.subprocess.Process] = {}
        self.versions = dict(releases.FIRST)
        self.config, self.outside = LiveFile("config.json"), LiveFile("outside.json")
        self.redis = redis.from_url(REDIS)
        self.telemetry = Telemetry()
        self.changes: list[dict] = []
        self.usual: dict = {}
        self.fault: str | None = None
        self.fault_time = 0.0
        self.analyst: psycopg.AsyncConnection | None = None
        self.finished_repairs: dict[str, dict] = {}
        self.lock = asyncio.Lock()
        self.resetting = False
        self.crowd: asyncio.TimerHandle | None = None  # sends the crowd of busy_hour home

    # Starting and stopping

    def command(self, service: str) -> list[str]:
        port = {"checkout": PORT + 1, "payments": PORT + 2, "banks": PORT + 3}.get(service)
        if port is None:
            return [sys.executable, "-m", f"shop.{service}"]
        module = releases.write(service, self.versions[service]) if service in self.versions else f"shop.{service}"
        return [sys.executable, "-m", "uvicorn", f"{module}:app", "--port", str(port), "--log-level", "critical"]

    async def start(self, service: str) -> None:
        root = Path(__file__).parent.parent
        path = os.pathsep.join([str(root), str(FOLDER / "releases")])
        errors = open(FOLDER / "logs" / f"{service}.err", "a")
        self.processes[service] = await asyncio.create_subprocess_exec(
            *self.command(service), env={**os.environ, "PYTHONPATH": path}, stdout=errors, stderr=errors)

    async def stop(self, service: str) -> None:
        process = self.processes.pop(service, None)
        if process and process.returncode is None:
            process.kill()
            await process.wait()

    async def restart(self, service: str) -> None:
        await self.stop(service)
        await self.start(service)

    async def stop_all(self) -> None:
        for service in list(self.processes):
            await self.stop(service)
        if self.analyst:
            await self.analyst.close()
            self.analyst = None

    async def reset(self) -> None:
        """Bring everything back to a healthy shop and wait until customers are buying."""
        self.resetting = True
        try:
            await self.make_healthy()
        finally:
            self.resetting = False

    async def make_healthy(self) -> None:
        if self.crowd:
            self.crowd.cancel()  # it would change the new shop
        await self.stop_all()
        await create_database()
        await self.redis.config_set("maxmemory", 0)
        await self.redis.flushdb()
        shutil.rmtree(FOLDER / "logs", ignore_errors=True)
        (FOLDER / "logs").mkdir()
        self.config.write(HEALTHY_CONFIG)
        self.outside.write(HEALTHY_OUTSIDE)
        self.versions, self.telemetry = dict(releases.FIRST), Telemetry()
        self.fault, self.finished_repairs = None, {}
        now = time.time()
        self.changes = [
            {"id": 1, "time": now - 9000, "kind": "release", "service": "payments", "text": "payments v40 to v41",
             "old": 40, "new": 41},
            {"id": 2, "time": now - 7000, "kind": "config", "text": "flag_new_receipt_layout: false to true",
             "detail": "Reason given: nicer receipts for everybody"},
            {"id": 3, "time": now - 1500, "kind": "release", "service": "checkout", "text": "checkout v17 to v18",
             "old": 17, "new": 18},
        ]
        for service in ("banks", "payments", "checkout", "notifier"):
            await self.start(service)
        await asyncio.sleep(2.5)
        await self.start("customers")
        await asyncio.sleep(9)
        self.usual = self.telemetry.numbers("customers", 6)

    # Changes, all of them recorded

    def note_change(self, kind: str, text: str, detail: str = "", **fields) -> None:
        self.changes.append({"id": len(self.changes) + 1, "time": time.time(), "kind": kind, "text": text,
                             "detail": detail, **fields})

    async def deploy(self, service: str, version: int) -> None:
        old = self.versions[service]
        releases.find(service, version)
        self.versions[service] = version
        self.note_change("release", f"{service} v{old} to v{version}", service=service, old=old, new=version)
        await self.restart(service)

    async def set_config(self, name: str, value, reason: str) -> None:
        settings = dict(self.config.read())
        old, settings[name] = settings[name], value
        self.config.write(settings)
        change = "changed" if name == "bank_key" else f"{json.dumps(old)} to {json.dumps(value)}"
        self.note_change("config", f"{name}: {change}", f"Reason given: {reason}")
        if name == "database_pool":
            await self.restart("payments")

    def set_outside(self, **values) -> None:
        self.outside.write({**self.outside.read(), **values})

    # State

    async def health(self) -> dict:
        customers = self.telemetry.numbers("customers")
        waiting = await self.redis.llen(QUEUE)
        twice = await judge.orders_charged_twice()
        alarms = []
        if customers["failed_percent"] > 5:
            alarms.append(f"{customers['failed_percent']}% of customer orders fail")
        if customers["p95_ms"] > 1000:
            alarms.append(f"5% of orders take longer than {customers['p95_ms']} ms")
        if waiting > 100:
            alarms.append(f"{waiting} receipts are waiting to be sent")
        if len(twice) > 2:
            alarms.append(f"{len(twice)} orders were charged twice")
        if customers["per_second"] > 1.8 * self.usual.get("per_second", 1e9):
            alarms.append(f"{customers['per_second']} orders per second, usual are {self.usual['per_second']}")
        return {
            "alarms": alarms,
            "services": {
                service: {**self.telemetry.numbers(service),
                          "running": service not in self.processes or self.processes[service].returncode is None,
                          "version": self.versions.get(service)}
                for service in self.telemetry.tails},
            "receipts_waiting": waiting,
            "orders_charged_twice": len(twice),
        }


async def create_database() -> None:
    """Copy the shop's database from a template, because filling it takes some seconds."""
    async with await psycopg.AsyncConnection.connect(SERVER, autocommit=True) as db:
        async with db.cursor() as cursor:
            await cursor.execute("select pg_advisory_lock(4711)")
            await cursor.execute("select 1 from pg_database where datname = %s", (TEMPLATE,))
            if not await cursor.fetchone():
                building = sql.Identifier(TEMPLATE + "_new")
                await cursor.execute(sql.SQL("drop database if exists {}").format(building))
                await cursor.execute(sql.SQL("create database {}").format(building))
                url = DATABASE.rsplit("/", 1)[0] + f"/{TEMPLATE}_new"
                async with await psycopg.AsyncConnection.connect(url, autocommit=True) as new:
                    await new.execute((Path(__file__).parent / "schema.sql").read_text())
                    await new.execute("vacuum analyze")
                await cursor.execute(sql.SQL("alter database {} rename to {}").format(
                    building, sql.Identifier(TEMPLATE)))
            await cursor.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(NAME)))
            await cursor.execute(sql.SQL("create database {} template {}").format(
                sql.Identifier(NAME), sql.Identifier(TEMPLATE)))


shop: Shop


@asynccontextmanager
async def lifespan(app: FastAPI):
    global shop
    shop = Shop()
    await shop.reset()
    yield
    await shop.stop_all()


app = FastAPI(title="The shop", lifespan=lifespan)


@app.get("/health")
async def health():
    if shop.resetting:
        raise HTTPException(503, "the shop is starting")
    return await shop.health()


@app.post("/reset")
async def reset():
    async with shop.lock:
        await shop.reset()
    return await shop.health()


@app.get("/faults")
async def faults():
    return {name: fault.title for name, fault in FAULTS.items()}


@app.post("/break/{name}")
async def break_it(name: str):
    if name not in FAULTS:
        raise HTTPException(404, f"no fault called {name}")
    async with shop.lock:
        shop.fault, shop.fault_time = name, time.time()
        await FAULTS[name].start(shop)
    return {"broken": name}


@app.get("/judge")
async def judgement():
    """The truth about the shop. The agents never see this."""
    return await judge.judge(shop)


@app.get("/tools")
async def list_tools():
    return {"tools": tools.describe(tools.TOOLS), "repairs": tools.describe(repairs.REPAIRS)}


@app.post("/tools/{name}")
async def use_tool(name: str, arguments: dict):
    return {"text": await tools.call(tools.TOOLS, shop, name, arguments)}


@app.post("/repairs/{name}/preview")
async def preview(name: str, arguments: dict):
    return await repairs.preview(shop, name, arguments)


@app.post("/repairs/{name}/{repair_id}")
async def repair(name: str, repair_id: str, arguments: dict):
    """Run a repair once. Sending the same id again returns the first answer and changes nothing."""
    async with shop.lock:
        if repair_id not in shop.finished_repairs:
            shop.finished_repairs[repair_id] = await repairs.run(shop, name, arguments)
        return shop.finished_repairs[repair_id]


@app.get("/symptoms")
async def symptoms():
    """What the incident looks like, without numbers that change every time. Similar incidents get similar texts."""
    health = await shop.health()
    lines = [re.sub(r"[\d.]+", "#", alarm) for alarm in health["alarms"]]
    for service in ("payments", "notifier", "banks"):
        for group in shop.telemetry.patterns(service, 60, only_errors=True)[:3]:
            text = re.sub(r"\(customer note.*", "", group["example"])
            lines.append(f"{service}: {re.sub(r'[0-9.]+', '#', text).strip()}")
    return {"text": "\n".join(dict.fromkeys(lines))}
