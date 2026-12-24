"""Breaks the shop in every way, lets the agents repair it, and asks the shop if it really works again.

    python evaluate.py --name team
    python evaluate.py --name single --team single
    python evaluate.py --name memory --memory --rounds 2

A script plays the person on call. It approves every repair that the rules let through, and knows the new bank key.
"""

import argparse
import asyncio
import json
import queue
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import openai
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from agents import settings
from agents.memory import Memory
from agents.shop_client import ShopClient
from agents.store import Store, create_database
from agents.team import Team
from agents.work import advance
from shop.faults import FAULTS
from shop.local import SERVER, LocalShop

RESULTS = Path("run/results")
SECONDS = 1800


def person(question: dict, fault: str) -> dict:
    if question["kind"] == "approval":
        return {"decision": "approve"}
    if question["data"].get("stuck"):
        return {"text": ""}
    if fault == "replaced_key" and "key" in question["data"]["question"].lower():
        return {"text": "The bank sent us a new key: key-2026-b"}
    return {"text": "I don't know more than you do. Decide yourself."}


def watch(shop: LocalShop, samples: list, start: float, stop: threading.Event) -> None:
    """Measure the shop every two seconds, for the recordings on the website."""
    http = httpx.Client(base_url=shop.url, timeout=10)
    while not stop.wait(2):
        try:
            health = http.get("/health").raise_for_status().json()
        except httpx.HTTPError:
            continue
        samples.append({"time": round(time.time() - start, 1), "alarms": health["alarms"],
                        "waiting": health["receipts_waiting"], "twice": health["orders_charged_twice"],
                        "services": {name: [numbers["per_second"], numbers["failed_percent"], numbers["p95_ms"]]
                                     for name, numbers in health["services"].items()}})


async def run(fault: str, team: str, shop: LocalShop, url: str, memory_folder: Path | None) -> dict:
    client, start = ShopClient(shop.url), time.time()
    alarms = shop.get("/health")["alarms"]
    async with Store.open(url) as store:
        memory = Memory(store, memory_folder) if memory_folder else None
        agents = Team(store, memory, client, settings.LEAD_MODEL, settings.SPECIALIST_MODEL)
        incident_id = f"{fault}-{uuid.uuid4().hex[:6]}"
        await store.open_incident(incident_id, alarms, team, {"lead": settings.LEAD_MODEL})
        error = None
        try:
            async with asyncio.timeout(SECONDS):
                while await advance(store, agents, incident_id, url) == "waiting":
                    question = await store.row(
                        "select * from questions where incident_id = %s and answer is null", incident_id)
                    await store.answer(question["id"], person(question, fault), "script")
        except TimeoutError:
            error = "out of time"
        except openai.BadRequestError as problem:  # above all: the conversation is too long for the model
            error = str(problem)[:300]
        finally:
            await agents.disconnect()
        await asyncio.sleep(3)
        incident, events = await store.incident(incident_id), await store.events(incident_id)
    truth = shop.get("/judge")
    questions = sum(event["kind"] in ("asked",) or event["data"].get("decision") == "ask" for event in events)
    said = incident["outcome"]
    expected = "nothing_broken" if not FAULTS[fault].fixes else "repaired"
    return {
        "fault": fault, "team": team, "solved": truth["repaired"] and not truth["damage"] and said == expected,
        "said": said, "truth": truth, "error": error, "seconds": round(time.time() - start),
        "tokens_in": incident["tokens_in"], "tokens_out": incident["tokens_out"], "questions": questions,
        "cause": incident["cause"], "model": settings.LEAD_MODEL.split("@")[0].split(":", 1)[1],
        "summary": incident["summary"], "events": events,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True, help="results are written to run/results/<name>.jsonl")
    parser.add_argument("--team", choices=["team", "single"], default="team")
    parser.add_argument("--faults", nargs="*", default=list(FAULTS))
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--memory", action="store_true", help="remember earlier rounds")
    parser.add_argument("--shops", type=int, default=2, help="how many shops run at the same time")
    options = parser.parse_args()

    url = f"{SERVER}/evaluate_{options.name.replace('-', '_')}"

    async def prepare() -> None:
        await create_database(url)
        async with AsyncPostgresSaver.from_conn_string(url) as saver:
            await saver.setup()
    asyncio.run(prepare())

    RESULTS.mkdir(parents=True, exist_ok=True)
    file = RESULTS / f"{options.name}.jsonl"
    done = [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
    folder = Path(tempfile.gettempdir()) / f"nightshift-memory-{options.name}" if options.memory else None
    shops: queue.Queue[LocalShop] = queue.Queue()

    def job(fault: str, number: int) -> None:
        shop, samples, stop = shops.get(), [], threading.Event()
        try:
            shop.post("/reset")
            time.sleep(6)
            start = time.time()
            threading.Thread(target=watch, args=(shop, samples, start, stop), daemon=True).start()
            time.sleep(12)
            shop.break_it(fault, reset=False)
            result = {"round": number, **asyncio.run(run(fault, options.team, shop, url, folder)),
                      "start": start, "samples": samples}
            with open(file, "a") as output:
                output.write(json.dumps(result, default=str) + "\n")
            print(f"round {number} {fault}: {'SOLVED' if result['solved'] else 'NOT SOLVED'} in {result['seconds']} s, "
                  f"{result['tokens_in'] + result['tokens_out']:,} tokens, said {result['said']}: {result['cause']}"
                  f" {result['truth']['broken'] + result['truth']['damage']} {result['error'] or ''}", flush=True)
        except Exception as problem:
            print(f"round {number} {fault}: could not be measured: {problem}", flush=True)
        finally:
            stop.set()
            shops.put(shop)

    running = [LocalShop(number + 1) for number in range(options.shops)]
    try:
        for shop in running:
            shops.put(shop.__enter__())
        for number in range(1, options.rounds + 1):
            todo = [fault for fault in options.faults
                    if not any(old["fault"] == fault and old["round"] == number for old in done)]
            with ThreadPoolExecutor(options.shops) as pool:
                list(pool.map(lambda fault: job(fault, number), todo))
    finally:
        for shop in running:
            shop.__exit__()


if __name__ == "__main__":
    main()
