"""Every fault really breaks the shop, and the right repair really fixes it. Needs Postgres and redis-server."""

import os
import time

import psycopg
import pytest

from agents.policy import judge
from shop.faults import FAULTS
from shop.local import LocalShop

ROLLBACK = ("rollback_service", {"service": "payments", "version": 41})
RULE_OFF = ("set_config", {"name": "flag_block_large_payments", "value": "false", "reason": "test"})
PUT_ASIDE = ("move_to_dead_letters", {"receipt_id": "order-import-7"})
REPAIRS = {
    "bad_parser": [ROLLBACK],
    "double_charge": [ROLLBACK, ("refund_charges", {"which": "duplicates"})],
    "connection_leak": [ROLLBACK],
    "missing_index": [("create_index", {"table": "payments", "columns": "merchant_id, created_at"})],
    "blocked_table": [],  # the session to end is looked up in the test
    "short_timeout": [("set_config", {"name": "bank_timeout_ms", "value": "1500", "reason": "test"})],
    "blocking_rule": [RULE_OFF],
    "bank_down": [("set_config", {"name": "bank", "value": "hdfc", "reason": "test"})],
    "replaced_key": [("set_config", {"name": "bank_key", "value": "key-2026-b", "reason": "test"})],
    "full_cache": [("delete_cache_keys", {"prefix": "session"})],
    "broken_receipt": [PUT_ASIDE],
    "rule_and_receipt": [RULE_OFF, PUT_ASIDE],
    "attack": [ROLLBACK],
}


@pytest.fixture(scope="module")
def shop():
    number = int(os.environ.get("PYTEST_XDIST_WORKER", "gw0")[2:])  # pytest -n 3 gives each process its own shop
    with LocalShop(9 + number) as shop:
        yield shop


def test_list_is_complete():
    assert set(REPAIRS) | {"busy_hour"} == set(FAULTS)


@pytest.mark.parametrize("fault", REPAIRS)
def test_fault_breaks_and_repair_fixes(shop, fault):
    assert shop.break_it(fault), "no alarm rang"
    assert not shop.get("/judge")["repaired"]
    repairs = REPAIRS[fault]
    if fault == "blocked_table":
        sessions = shop.post("/tools/database_sessions")["text"].splitlines()
        pid = int(next(line for line in sessions if "analyst" in line).split()[1])
        repairs = [("end_database_session", {"pid": pid})]
    for number, (name, arguments) in enumerate(repairs):
        facts = shop.post(f"/repairs/{name}/preview", arguments)["facts"]
        body = {**arguments, "approved_facts": facts}
        first = shop.post(f"/repairs/{name}/{fault}-{number}", body)
        assert "text" in first and "changed" not in first
        assert shop.post(f"/repairs/{name}/{fault}-{number}", body) == first, "a repair ran twice"
    time.sleep(12)  # the numbers cover the last ten seconds
    for _ in range(15):  # a slow machine needs longer to work off what piled up
        truth = shop.get("/judge")
        if truth["repaired"]:
            break
        time.sleep(2)
    assert truth["repaired"] and not truth["damage"], truth


def test_a_plan_expires_when_the_world_changes(shop):
    shop.break_it("bad_parser")
    facts = shop.post("/repairs/rollback_service/preview", ROLLBACK[1])["facts"]
    shop.post("/repairs/rollback_service/someone-else", {"service": "payments", "version": 40})
    shop.post("/break/double_charge")  # and meanwhile a new release is out
    answer = shop.post("/repairs/rollback_service/late", {**ROLLBACK[1], "approved_facts": facts})
    assert answer["changed"]


def test_agents_cannot_write_with_sql(shop):
    with psycopg.connect(shop.database) as somebody:
        for query in ("delete from payments", "update balances set amount = 0", "select 1; drop table charges",
                      f"select pg_terminate_backend({somebody.info.backend_pid})",
                      "select set_config('role', 'postgres', false)"):
            assert shop.post("/tools/run_sql", {"query": query})["text"].startswith("ERROR"), query


def test_no_prefix_hides_that_receipts_get_lost(shop):
    """Redis reads * and ? as wildcards. A plan must not delete the queue of receipts without saying so."""
    shop.post("/reset")
    shop.post("/break/broken_receipt")  # the queue is never empty now
    shop.wait_until(lambda: shop.get("/health")["receipts_waiting"] > 5, 30)
    for prefix in ("rec?ipts", "r*s", "[r]eceipts", "rec\\eipts", "***"):
        assert "error" in shop.post("/repairs/delete_cache_keys/preview", {"prefix": prefix}), prefix
    for prefix in ("receipts", "receipts:*"):
        plan = shop.post("/repairs/delete_cache_keys/preview", {"prefix": prefix})
        assert plan["facts"]["loses_receipts"] and "WARNING" in plan["text"]
        assert judge("delete_cache_keys", plan).decision == "never"
