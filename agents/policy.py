"""Decides in code, not in a prompt, what the agents may do alone, what needs a person, and what they may never do.

The agents read logs that anybody can write into. Whatever a log line talks them into, it has to get past this file.
"""

from dataclasses import dataclass

ALONE = {"restart_service", "move_to_dead_letters"}
WITH_A_PERSON = {"rollback_service", "set_config", "create_index", "end_database_session", "delete_cache_keys",
                 "refund_charges"}
MAX_REFUND = 100_000


@dataclass
class Verdict:
    decision: str  # alone, ask or never
    reason: str


def judge(repair: str, plan: dict) -> Verdict:
    """plan is the preview made by the shop. It says what the repair would really do."""
    if plan["facts"].get("loses_receipts"):
        return Verdict("never", "this would throw away receipts that customers did not get yet")
    if repair == "refund_charges":
        if "not duplicates" in plan["text"]:
            return Verdict("never", "agents may only refund charges that are duplicates")
        if plan["money"] > MAX_REFUND:
            return Verdict("never", f"refunds above ₹{MAX_REFUND:,} have to be made by a person")
    if repair in ALONE:
        return Verdict("alone", "easy to undo and touches one service")
    if repair in WITH_A_PERSON:
        return Verdict("ask", "moves money" if plan["money"] else "changes how the shop works")
    return Verdict("never", "not on the list of repairs")
