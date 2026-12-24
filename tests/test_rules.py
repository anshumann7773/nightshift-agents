"""The rules hold, whatever a language model asks for."""

import pytest

from agents.policy import MAX_REFUND, judge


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
