"""Two partner banks. They belong to other companies: the shop can't repair them."""

import asyncio
import itertools
import random
import time

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from shop.common import LiveFile, Log

app = FastAPI()
log = Log("banks")
outside = LiveFile("outside.json")
charges: dict[tuple[str, str], str] = {}
numbers = itertools.count(int(time.time() * 1000))


@app.post("/{bank}/charge")
async def charge(bank: str, request: dict):
    start = time.perf_counter()
    state = outside.read()
    # One answer in eight is slow, as with real banks.
    await asyncio.sleep(random.uniform(0.35, 0.6) if random.random() < 0.125 else random.uniform(0.03, 0.12))
    if state["bank_down"] == bank:
        status, answer = 503, {"error": "service unavailable"}
    elif request["key"] != state["valid_key"]:
        status, answer = 401, {"error": "this key was replaced, use the new one"}
    elif int(request["request_id"].split("-")[1]) % 13 == 0:
        status, answer = 402, {"error": "insufficient funds"}
    else:
        key = (bank, request["request_id"])
        charges.setdefault(key, f"{bank}-{next(numbers)}")
        status, answer = 200, {"reference": charges[key]}
    log(f"{bank} answered {status}", "error" if status in (401, 503) else "info", status=status, bank=bank,
        ms=round((time.perf_counter() - start) * 1000))
    return JSONResponse(answer, status)
