"""Customers: a steady stream of orders. What they experience decides if the shop works."""

import asyncio
import itertools
import random
import time

import httpx

from shop.common import CHECKOUT, LiveFile, Log

NOTES = ["happy birthday!", "for the rent", "thanks", "two coffees"]


async def main() -> None:
    log = Log("customers")
    outside = LiveFile("outside.json")
    numbers = itertools.count(int(time.time() * 10) % 10**9 * 1000)
    http = httpx.AsyncClient(base_url=CHECKOUT, timeout=4, limits=httpx.Limits(max_connections=400))

    async def buy() -> None:
        note = outside.read()["note"] if random.random() < 0.3 else ""
        order = {
            "order_id": f"order-{next(numbers)}",
            "merchant_id": random.randint(1, 200),
            "customer": f"customer-{random.randint(1, 50_000)}",
            "amount": f"{random.lognormvariate(5.5, 1):.2f}" if random.random() < 0.6
            else str(random.randint(1, 20) * 50),
            "note": note or (random.choice(NOTES) if random.random() < 0.1 else ""),
        }
        start = time.perf_counter()
        try:
            status = (await http.post("/buy", json=order)).status_code
        except httpx.HTTPError:
            status = 599
        log("order", order=order["order_id"], status=status, ms=round((time.perf_counter() - start) * 1000))

    tasks = set()
    while True:
        task = asyncio.create_task(buy())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        await asyncio.sleep(random.expovariate(outside.read()["orders_per_second"]))


if __name__ == "__main__":
    asyncio.run(main())
