"""The rules hold, whatever a language model asks for."""

import asyncio

import pytest
from redis.exceptions import RedisError

from agents.policy import MAX_REFUND, judge
from shop import tools


def plan(text: str = "", money: float = 0.0, **facts) -> dict:
    return {"text": text, "money": money, "facts": facts}


@pytest.mark.parametrize("repair", ["restart_service", "move_to_dead_letters"])
def test_small_repairs_run_alone(repair):
    assert judge(repair, plan()).decision == "alone"


@pytest.mark.parametrize("repair", ["rollback_service", "set_config", "create_index", "end_database_session"])
def test_bigger_repairs_need_a_person(repair):
    assert judge(repair, plan()).decision == "ask"


def test_receipts_are_never_thrown_away():
    assert judge("delete_cache_keys", plan(loses_receipts=True)).decision == "never"
    assert judge("delete_cache_keys", plan(loses_receipts=False)).decision == "ask"


def test_refunds():
    assert judge("refund_charges", plan(money=500, not_duplicates=0)).decision == "ask"
    assert judge("refund_charges", plan(money=500, not_duplicates=2)).decision == "never"
    assert judge("refund_charges", plan(money=MAX_REFUND + 1, not_duplicates=0)).decision == "never"


def test_unknown_repairs_are_forbidden():
    assert judge("drop_database", plan()).decision == "never"


def test_a_tool_reports_that_the_shop_is_broken():
    """Redis is full or down, and the agent hears that. Its incident must not stop because of it."""
    async def redis_overview(shop):
        raise RedisError("connection refused")
    text = asyncio.run(tools.call({"redis_overview": redis_overview}, None, "redis_overview", {}))
    assert text == "ERROR: RedisError: connection refused"
