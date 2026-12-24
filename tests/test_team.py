"""The team with scripted models and a small imitation of the shop: orders of steps, people, crashes, memory."""

import asyncio
import os
import uuid

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from agents.memory import Memory
from agents.models import Reply
from agents.store import Store, create_database
from agents.team import Team
from agents.work import advance
from agents.worker import answer_late_questions

SERVER = os.environ.get("SHOP_POSTGRES", "postgresql://postgres@localhost:5433")
URL = f"{SERVER}/nightshift_test_{os.environ.get('PYTEST_XDIST_WORKER', 'gw0')}"  # each test process has its own

LOOK = ("delegate", {"specialist": "changes", "task": "What changed?"})
ROLLBACK = ("rollback_service", {"service": "payments", "version": 41})
CLOSE = ("close_incident", {"outcome": "repaired", "cause": "bad release", "summary": "rolled back"})
YES, NO = {"decision": "approve"}, {"decision": "reject", "reason": "never on a Friday"}


class Crash(BaseException):
    """Like kill -9: nothing in the program can catch it and tidy up."""


class ScriptedModel:
    """Answers with the next line of a script. Crashes do not use up a line."""

    def __init__(self, *lines):
        self.lines, self.seen = list(lines), []

    async def reply(self, system, messages, tools):
        self.seen.append(messages)
        line = self.lines.pop(0)
        if isinstance(line, str):
            return Reply(line)
        calls = line if isinstance(line, list) else [line]
        return Reply("I think", [{"id": uuid.uuid4().hex, "name": name, "arguments": arguments}
                                 for name, arguments in calls], 10, 5)


class SmallShop:
    """Remembers how often each repair really ran. One wrong release is out."""

    def __init__(self, crash_at: str = ""):
        self.version, self.ran, self.answers = 42, [], {}
        self.crash_at, self.crashes = crash_at, 0

    def maybe_crash(self, place: str) -> None:
        if self.crash_at == place and not self.crashes:
            self.crashes += 1
            raise Crash(place)

    async def catalogue(self):
        def named(*names):
            return {name: {"name": name, "description": "", "parameters": {"type": "object", "properties": {}}}
                    for name in names}
        return {"tools": named("recent_changes", "show_change", "read_settings", "read_logs", "service_overview",
                               "database_sessions", "run_sql", "redis_overview", "test_banks"),
                "repairs": named("rollback_service", "restart_service")}

    async def health(self):
        return {"alarms": ["30% of customer orders fail"] if self.version == 42 else []}

    async def symptoms(self):
        return "#% of customer orders fail\npayments: ValueError: invalid literal for int()"

    async def look(self, name, arguments):
        self.maybe_crash("look")
        return f"result of {name}"

    async def preview(self, name, arguments):
        self.maybe_crash("preview")
        return {"text": f"{name} from v{self.version}", "facts": {"from": self.version}, "money": 0.0}

    async def repair(self, name, repair_id, arguments, facts):
        self.maybe_crash("before repair")
        if repair_id not in self.answers:
            if facts != {"from": self.version}:
                self.answers[repair_id] = {"changed": True, "text": "another version is out"}
            else:
                self.ran.append(name)
                self.version = arguments.get("version", self.version)
                self.answers[repair_id] = {"text": "done"}
        self.maybe_crash("after repair")
        return self.answers[repair_id]


@pytest.fixture
def run():
    """Runs an incident to its end. The person gives the prepared answers one after the other."""
    def start(shop, lead, specialist=None, answers=(), team="team"):
        async def main():
            await create_database(URL)
            async with AsyncPostgresSaver.from_conn_string(URL) as saver:
                await saver.setup()
            async with Store.open(URL) as store:
                await store.rows("truncate incidents, memories cascade") if not start.used else None
                start.used = True
                memory = Memory(store)
                incident_id, waiting = uuid.uuid4().hex, list(answers)
                await store.open_incident(incident_id, ["30% of customer orders fail"], team, {})
                while True:
                    # A new Team every time: nothing may depend on what the last process had in memory.
                    crew = Team(store, memory, shop, lead, specialist or ScriptedModel(), patience=0)
                    try:
                        status = await advance(store, crew, incident_id, URL)
                    except Crash:
                        continue
                    if status == "closed":
                        break
                    if status != "waiting":  # Postgres needs a moment to free the lock of a dead worker
                        await asyncio.sleep(0.05)
                        continue
                    question = await store.row("select * from questions where answer is null and incident_id = %s",
                                               incident_id)
                    answer = waiting.pop(0)
                    await store.answer(question["id"], answer(shop) if callable(answer) else answer, "test")
                return (await store.incident(incident_id), await store.events(incident_id),
                        await store.rows("select * from memories"))
        return asyncio.run(main())
    start.used = False
    return start


def kinds(events):
    return [f"{event['actor']} {event['kind']}" for event in events]


def test_a_whole_incident(run):
    shop = SmallShop()
    incident, events, memories = run(
        shop, ScriptedModel([LOOK, LOOK], ROLLBACK, CLOSE),
        ScriptedModel(("recent_changes", {}), ("recent_changes", {}), "v42 is new", "v42 is new"), [YES])
    assert incident["outcome"] == "repaired" and shop.ran == ["rollback_service"]
    assert kinds(events).count("changes looked") == 2
    assert len(memories) == 1 and memories[0]["data"]["repairs"] == ["rollback_service"]


@pytest.mark.parametrize("place", ["look", "preview", "before repair", "after repair"])
def test_a_crash_changes_nothing(run, place):
    """The worker dies at the worst moments. The incident goes on, and the repair runs exactly once."""
    shop = SmallShop(crash_at=place)
    lead = ScriptedModel(LOOK, ROLLBACK, CLOSE)
    incident, events, _ = run(shop, lead, ScriptedModel(("recent_changes", {}), "v42 is new"), [YES])
    assert shop.crashes == 1
    assert incident["outcome"] == "repaired" and shop.ran == ["rollback_service"]
    assert not lead.lines, "an answer of the model was paid for twice"
    assert kinds(events).count("shop repaired") == 1


def test_a_person_says_no_and_the_team_remembers(run):
    shop = SmallShop()
    lead = ScriptedModel(ROLLBACK, ("ask_human", {"question": "What then?"}), ROLLBACK, CLOSE)
    incident, _, memories = run(shop, lead, answers=[NO, {"text": "now you may"}, YES])
    assert incident["outcome"] == "repaired" and shop.ran == ["rollback_service"]
    assert any("never on a Friday" in memory["text"] for memory in memories)

    second = ScriptedModel(ROLLBACK, CLOSE)
    run(SmallShop(), second, answers=[YES])
    assert "never on a Friday" in second.seen[0][0]["text"], "the advice was not recalled"


@pytest.mark.parametrize("owner, method", [(Memory, "save"), (Store, "close")])
def test_a_crash_while_closing_keeps_the_memory(run, monkeypatch, owner, method):
    """The worker dies around the last step. The memory is still saved, and its success is counted once."""
    run(SmallShop(), ScriptedModel(ROLLBACK, CLOSE), answers=[YES])
    original, crashes = getattr(owner, method), []

    async def crash_once(self, *arguments):
        if not crashes and method == "save":
            crashes.append(method)
            raise Crash(method)
        await original(self, *arguments)
        if not crashes:
            crashes.append(method)
            raise Crash(method)
    monkeypatch.setattr(owner, method, crash_once)
    again = ("close_incident", {"outcome": "repaired", "cause": "another bad release", "summary": "rolled back"})
    incident, _, memories = run(SmallShop(), ScriptedModel(ROLLBACK, again), answers=[YES])
    assert crashes and incident["outcome"] == "repaired" and len(memories) == 2
    assert sorted(memory["worked"] for memory in memories) == [0, 1]


def test_a_repeated_step_counts_a_success_once(run, monkeypatch):
    run(SmallShop(), ScriptedModel(ROLLBACK, CLOSE), answers=[YES])
    original, crashes = Memory.rate, []

    async def crash_after(self, *arguments):
        await original(self, *arguments)
        if not crashes:
            crashes.append("rate")
            raise Crash("rate")
    monkeypatch.setattr(Memory, "rate", crash_after)
    _, _, memories = run(SmallShop(), ScriptedModel(ROLLBACK, CLOSE), answers=[YES])
    assert crashes and sum(memory["worked"] for memory in memories) == 1


def test_an_old_approval_does_not_count(run):
    """While the person was thinking, somebody released v43. The approval was for a rollback from v42."""
    shop = SmallShop()

    def release_and_approve(shop):
        shop.version = 43
        return YES
    incident, events, _ = run(shop, ScriptedModel(ROLLBACK, CLOSE), answers=[release_and_approve, YES])
    assert "shop changed" in kinds(events) and kinds(events).count("person answered") == 2
    assert shop.ran == ["rollback_service"] and incident["outcome"] == "repaired"


def test_a_person_changes_the_repair(run):
    shop = SmallShop()
    change = {"decision": "change", "arguments": {"version": 40}}
    run(shop, ScriptedModel(ROLLBACK, CLOSE), answers=[change, YES])
    assert shop.version == 40


def test_closing_too_early_is_refused(run):
    shop = SmallShop()
    lead = ScriptedModel(CLOSE, ROLLBACK, CLOSE)
    incident, _, _ = run(shop, lead, answers=[YES])
    assert "alarms still ring" in lead.seen[1][-1]["text"] and incident["outcome"] == "repaired"


def test_a_single_agent_looks_itself(run):
    lead = ScriptedModel([("read_logs", {"service": "payments"}), ("recent_changes", {}), ROLLBACK], ROLLBACK, CLOSE)
    incident, events, _ = run(SmallShop(), lead, answers=[YES], team="single")
    assert kinds(events).count("lead looked") == 2 and incident["outcome"] == "repaired"
    assert "Not done" in lead.seen[1][-1]["text"], "a repair must not run in the same turn as looking"


def test_a_team_without_ideas_calls_a_person(run):
    lead = ScriptedModel(*["I have no idea"] * 14, ROLLBACK, CLOSE)
    incident, _, _ = run(SmallShop(), lead, answers=[{"text": "look at the release"}, YES])
    assert incident["outcome"] == "repaired"
    incident, _, _ = run(SmallShop(), ScriptedModel(*["I have no idea"] * 14), answers=[{"text": ""}])
    assert incident["outcome"] == "handed_over"


def test_silence_is_never_a_yes(run):
    """Nobody answers for a long time: no repair runs, and a team without ideas stops instead of asking forever."""
    async def ask_and_wait():
        async with Store.open(URL) as store:
            await store.open_incident(incident["id"] + "-late", [], "team", {})
            for name, kind, data in (("a", "approval", {}), ("b", "question", {}), ("c", "question", {"stuck": True})):
                await store.ask(incident["id"] + name, incident["id"] + "-late", kind, data)
            await answer_late_questions(store)
            early = await store.rows("select 1 from questions where id like %s and answer is not null",
                                     incident["id"] + "_")
            await store.rows("update questions set asked_at = now() - interval '1 day' where answer is null")
            await answer_late_questions(store)
            return early, [(await store.question(incident["id"] + name))["answer"] for name in "abc"]
    incident, _, _ = run(SmallShop(), ScriptedModel(ROLLBACK, CLOSE), answers=[YES])
    early, (approval, question, stuck) = asyncio.run(ask_and_wait())
    assert not early and approval["decision"] == "reject" and "nobody answered" in question["text"]
    assert stuck["text"] == "", "a text would count as a hint"
