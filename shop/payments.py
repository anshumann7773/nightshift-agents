"""Payments service: checks a payment, charges the bank and books the money."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from decimal import Decimal

import httpx
import redis.asyncio as redis
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from psycopg_pool import AsyncConnectionPool

from shop.common import BANKS, DATABASE, QUEUE, REDIS, LiveFile, Log

log = Log("payments")
config = LiveFile("config.json")
LIMITS = {"10 minutes": 5_000_000, "1 hour": 20_000_000, "1 day": 50_000_000}


@asynccontextmanager
async def lifespan(app: FastAPI):
    size = config.read()["database_pool"]
    options = "-c statement_timeout=2000 -c max_parallel_workers_per_gather=0 -c application_name=payments"
    app.state.pool = AsyncConnectionPool(DATABASE, min_size=size, max_size=size, timeout=2, open=False,
                                         kwargs={"options": options})
    await app.state.pool.open(wait=True)
    app.state.redis = redis.from_url(REDIS)
    app.state.http = httpx.AsyncClient(base_url=BANKS)
    log(f"started with {size} database connections")
    yield


app = FastAPI(lifespan=lifespan)


class Declined(Exception):
    pass


async def charge_bank(order_id: str, amount: Decimal) -> list[str]:
    """Ask the bank for the money. The order id makes a repeated request safe."""
    settings = config.read()
    request = {"request_id": order_id, "amount": str(amount), "key": settings["bank_key"]}
    url, timeout = f"/{settings['bank']}/charge", settings["bank_timeout_ms"] / 1000
    answer = await app.state.http.post(url, json=request, timeout=timeout)
    if answer.status_code == 402:
        raise Declined("insufficient funds")
    if answer.status_code != 200:
        raise RuntimeError(f"bank {settings['bank']} answered {answer.status_code}: {answer.json()['error']}")
    return [answer.json()["reference"]]


async def pay(order: dict) -> None:
    settings = config.read()
    amount = Decimal(order["amount"])
    if settings["flag_block_large_payments"] and amount > 500:
        raise RuntimeError("blocked by rule flag_block_large_payments")

    async with app.state.pool.connection() as db:
        for period, limit in LIMITS.items():
            cursor = await db.execute(
                "select coalesce(sum(amount), 0) from payments"
                " where merchant_id = %s and created_at > now() - %s::interval", (order["merchant_id"], period))
            if (await cursor.fetchone())[0] > limit:
                raise Declined(f"merchant limit for {period} reached")

    references = await charge_bank(order["order_id"], amount)

    async with app.state.pool.connection() as db:
        await db.execute(
            "insert into payments (order_id, merchant_id, customer, amount, note, status)"
            " values (%s, %s, %s, %s, %s, 'paid') on conflict do nothing",
            (order["order_id"], order["merchant_id"], order["customer"], amount, order["note"]))
        for reference in references:
            await db.execute(
                "insert into charges (order_id, bank, bank_reference, amount) values (%s, %s, %s, %s)"
                " on conflict do nothing", (order["order_id"], settings["bank"], reference, amount))
        await db.execute("update balances set amount = amount + %s where merchant_id = %s",
                         (amount, order["merchant_id"]))

    receipt = {"id": order["order_id"], "customer": order["customer"], "amount": str(amount)}
    await app.state.redis.rpush(QUEUE, json.dumps(receipt))


@app.post("/pay")
async def handle(order: dict):
    start = time.perf_counter()
    status, text, level = 200, "paid", "info"
    try:
        await pay(order)
    except Declined as reason:
        status, text = 402, f"declined: {reason}"
    except (Exception, asyncio.CancelledError) as error:
        status, level = 500, "error"
        text = f"{type(error).__name__}: {error}".strip().split("\n")[0]
    milliseconds = round((time.perf_counter() - start) * 1000)
    note = f" (customer note: {order['note']})" if order["note"] else ""
    log(f"{text}{note}", level, order=order["order_id"], status=status, ms=milliseconds)
    return JSONResponse({"result": text}, status)
