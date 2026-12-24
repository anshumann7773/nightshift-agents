"""The memory finds the same trouble again, and not trouble that only looks alike. The symptoms come from the real shop."""

import asyncio
import os

import pytest

from agents.memory import Memory
from agents.store import Store, create_database

SERVER = os.environ.get("SHOP_POSTGRES", "postgresql://postgres@localhost:5433")
URL = f"{SERVER}/nightshift_memory_{os.environ.get('PYTEST_XDIST_WORKER', 'gw0')}"

FAIL, SLOW = "#% of customer orders fail\n", "#% of orders take longer than # ms\n"
POOL = "payments: PoolTimeout: couldn't get a connection after # sec"
BLOCKED = "payments: RuntimeError: blocked by rule flag_block_large_payments"
RECEIPT = "notifier: ValueError: could not convert string to float: '#,#' in the first message of the queue, trying again"
SYMPTOMS = {
    "bad_parser": FAIL + "payments: ValueError: invalid literal for int() with base #: '#'",
    "double_charge": "# orders were charged twice",
    "connection_leak": FAIL + SLOW + POOL,
    "blocked_table": FAIL + SLOW + POOL + "\npayments: QueryCanceled: canceling statement due to statement timeout",
    "short_timeout": FAIL + "payments: ReadTimeout:",
    "blocking_rule": FAIL + BLOCKED,
    "bank_down": FAIL + "payments: RuntimeError: bank sbi answered #: service unavailable\nbanks: sbi answered #",
    "replaced_key": FAIL + "payments: RuntimeError: bank sbi answered #: this key was replaced, use the new one\n"
                           "banks: sbi answered #",
    "full_cache": FAIL + "payments: OutOfMemoryError: command not allowed when used memory > 'maxmemory'#",
    "broken_receipt": "# receipts are waiting to be sent\n" + RECEIPT,
    "busy_hour": "# orders per second, usual are #",
    "rule_and_receipt": FAIL + BLOCKED + "\n" + RECEIPT,
}


@pytest.fixture
def remember():
    def start(work):
        async def main():
            await create_database(URL)
            async with Store.open(URL) as store:
                await store.rows("truncate memories")
                memory = Memory(store)
                return await work(memory, {name: await memory.save("incident", symptoms, name)
                                           for name, symptoms in SYMPTOMS.items()})
        return asyncio.run(main())
    return start


def test_the_same_trouble_is_found(remember):
    async def work(memory, _):
        return {name: [found["text"] for found in await memory.recall(symptoms)] for name, symptoms in SYMPTOMS.items()}
    assert remember(work) == {name: [name] for name in SYMPTOMS}


def test_a_memory_that_misleads_twice_is_left_out(remember):
    async def work(memory, ids):
        found = []
        for number in range(3):
            found.append(len(await memory.recall(SYMPTOMS["bank_down"])))
            await memory.rate(ids["bank_down"], f"incident {number}", worked=False)
        return found
    assert remember(work) == [1, 1, 0]


def test_the_index_follows_postgres(remember):
    """Another worker saves or an old memory is deleted: only Postgres knows about it at first."""
    async def work(memory, ids):
        await memory.recall(SYMPTOMS["bank_down"])
        await memory.store.rows("update memories set id = 'from another worker' where id = %s", ids["bank_down"])
        return [found["id"] for found in await memory.recall(SYMPTOMS["bank_down"])]
    assert remember(work) == ["from another worker"]
