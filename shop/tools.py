"""Tools that look at the shop and change nothing."""

import inspect
import json
import time
import typing
from typing import Callable

import httpx
import psycopg
from redis.exceptions import RedisError

from shop import releases
from shop.common import BANKS, DATABASE, DEAD_LETTERS, QUEUE

TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}
MAX_TEXT = 4000
BROKEN = (psycopg.Error, RedisError, httpx.HTTPError)  # the shop is broken, so looking can fail too


class BadCall(Exception):
    """The arguments of a tool make no sense. The agent gets the message and can correct itself."""


async def service_overview(shop) -> str:
    """Current numbers of all services compared with one minute before the alarm, and the alarms that are ringing."""
    now = await shop.health()
    before = shop.fault_time - 1 or None
    lines = ["service: orders or requests per second, failed, slowest 5% (before the alarm)"]
    for service, numbers in now["services"].items():
        old = shop.telemetry.numbers(service, until=before)
        version = f" v{numbers['version']}" if numbers["version"] else ""
        state = "" if numbers["running"] else " NOT RUNNING"
        lines.append(f"{service}{version}{state}: {numbers['per_second']}/s, {numbers['failed_percent']}% failed, "
                     f"{numbers['p95_ms']} ms (before: {old['per_second']}/s, {old['failed_percent']}% failed, "
                     f"{old['p95_ms']} ms)")
    lines.append(f"receipts waiting: {now['receipts_waiting']}, orders charged twice: {now['orders_charged_twice']}")
    lines.append("alarms: " + ("; ".join(now["alarms"]) or "none"))
    return "\n".join(lines)


async def read_logs(shop, service: str, contains: str = "", only_errors: bool = True) -> str:
    """Log lines of the last two minutes, grouped, with how often each came.
    service: customers, checkout, payments, banks or notifier.
    contains: only lines with this text.
    only_errors: leave out normal lines."""
    if service not in shop.telemetry.tails:
        raise BadCall(f"unknown service {service}, choose from {', '.join(shop.telemetry.tails)}")
    groups = shop.telemetry.patterns(service, 120, contains, only_errors)
    return "\n".join(f"{group['count']}x {group['level']}: {group['example']}" for group in groups) or "no such lines"


async def recent_changes(shop) -> str:
    """Releases, settings and database migrations of the last hours, newest first."""
    lines = []
    for change in reversed(shop.changes):
        minutes = (time.time() - change["time"]) / 60
        lines.append(f"change {change['id']}, {minutes:.0f} minutes ago, {change['kind']}: {change['text']}")
    return "\n".join(lines)


async def show_change(shop, change_id: int) -> str:
    """What exactly a change did: the code difference of a release, or the details of another change."""
    for change in shop.changes:
        if change["id"] == change_id:
            if change["kind"] == "release":
                title = releases.find(change["service"], change["new"]).title
                return f"{title}\n{releases.diff(change['service'], change['old'], change['new'])}"
            return f"{change['text']}\n{change['detail']}"
    raise BadCall(f"there is no change {change_id}, use recent_changes to see the numbers")


async def read_settings(shop) -> str:
    """The current settings of the shop. Secrets are hidden."""
    return json.dumps({**shop.config.read(), "bank_key": "(secret)"}, indent=1)


async def database_sessions(shop) -> str:
    """Open database sessions: who, for how long, what they run, and who blocks whom."""
    async with await psycopg.AsyncConnection.connect(DATABASE) as db:
        cursor = await db.execute(
            "select pid, application_name, state, round(extract(epoch from now() - xact_start)), wait_event_type,"
            " pg_blocking_pids(pid), left(query, 120) from pg_stat_activity"
            " where datname = current_database() and pid <> pg_backend_pid() and backend_type = 'client backend'"
            " and usename <> 'shop_reader'"  # the agents themselves
            " order by xact_start nulls last limit 25")
        rows = await cursor.fetchall()
    lines = []
    for pid, name, state, age, wait, blockers, query in rows:
        line = f"pid {pid} {name}: {state}"
        if age is not None:
            line += f", transaction open for {age:.0f} s"
        if blockers:
            line += f", BLOCKED BY pid {', '.join(map(str, blockers))}"
        lines.append(f"{line}, last query: {query}")
    return "\n".join(lines) or "no open sessions"


async def run_sql(shop, query: str) -> str:
    """Run one reading SQL query (or EXPLAIN ANALYZE) on the shop's database. Shows up to 30 rows.
    Tables: payments(order_id, merchant_id, customer, amount, note, status, created_at),
    charges(id, order_id, bank, bank_reference, amount, refund_of, created_at), balances(merchant_id, amount),
    merchants(id, name). Indexes are listed in pg_indexes."""
    async with await psycopg.AsyncConnection.connect(DATABASE, user="shop_reader", password="reader") as db:
        await db.set_read_only(True)
        await db.execute("set local statement_timeout = 4000")
        try:
            cursor = await db.execute(query.strip().rstrip(";").encode(), prepare=True)
            if cursor.description is None:
                raise BadCall("only reading queries are allowed")
            rows = await cursor.fetchmany(31)
        except psycopg.Error as error:
            raise BadCall(f"the database says: {error}") from None
    lines = [" | ".join(column.name for column in cursor.description)]
    lines += [" | ".join(str(value) for value in row) for row in rows[:30]]
    return "\n".join(lines) + ("\n(more rows were left out)" if len(rows) > 30 else "")


async def redis_overview(shop) -> str:
    """Memory of Redis, kinds of keys, and the receipts waiting to be sent."""
    memory, kinds, forever = await shop.redis.info("memory"), {}, {}
    async for key in shop.redis.scan_iter(count=2000):
        kind = key.decode().split(":")[0]
        kinds[kind] = kinds.get(kind, 0) + 1
        if kinds[kind] <= 20 and await shop.redis.ttl(key) == -1:
            forever[kind] = True
    limit = memory["maxmemory"]
    lines = [f"memory: {memory['used_memory'] / 1e6:.1f} MB of {f'{limit / 1e6:.1f} MB' if limit else 'no limit'}, "
             f"when full: {memory['maxmemory_policy']}"]
    lines += [f"keys with prefix {kind}: {count}{', without an expiry date' if kind in forever else ''}"
              for kind, count in sorted(kinds.items(), key=lambda item: -item[1])[:10]]
    lines.append(f"receipts waiting in {QUEUE}: {await shop.redis.llen(QUEUE)}, "
                 f"put aside in {DEAD_LETTERS}: {await shop.redis.llen(DEAD_LETTERS)}")
    first = await shop.redis.lindex(QUEUE, 0)
    lines.append(f"first receipt in the queue: {first.decode() if first else 'none'}")
    return "\n".join(lines)


async def test_banks(shop) -> str:
    """Ask both partner banks for a test charge with the current key. No money moves."""
    lines, key = [], shop.config.read()["bank_key"]
    async with httpx.AsyncClient(base_url=BANKS, timeout=3) as http:
        for bank in ("sbi", "hdfc"):
            answers = [(await http.post(f"/{bank}/charge", json={"request_id": f"test-{number}", "key": key}))
                       for number in range(1, 4)]
            failed = [answer.json()["error"] for answer in answers if answer.status_code != 200]
            lines.append(f"{bank}: {3 - len(failed)} of 3 test charges worked" + (f" ({failed[0]})" if failed else ""))
    lines.append(f"payments currently go through: {shop.config.read()['bank']}")
    return "\n".join(lines)


TOOLS = {tool.__name__: tool for tool in (
    service_overview, read_logs, recent_changes, show_change, read_settings,
    database_sessions, run_sql, redis_overview, test_banks)}


def parameters(function: Callable) -> dict:
    """JSON schema of a tool, read from its signature."""
    hints = typing.get_type_hints(function)
    given = {name: value for name, value in inspect.signature(function).parameters.items() if name != "shop"}
    return {
        "type": "object",
        "properties": {name: {"type": TYPES[hints[name]]} for name in given},
        "required": [name for name, value in given.items() if value.default is inspect.Parameter.empty],
        "additionalProperties": False,
    }


def describe(functions: dict[str, Callable]) -> list[dict]:
    return [{"name": name, "description": inspect.getdoc(function), "parameters": parameters(function)}
            for name, function in functions.items()]


def check(functions: dict[str, Callable], name: str, arguments: dict) -> dict:
    """Refuse unknown tools and wrong arguments with a message the agent can use."""
    if name not in functions:
        raise BadCall(f"there is no {name}, choose from {', '.join(functions)}")
    schema = parameters(functions[name])
    unknown = set(arguments) - set(schema["properties"])
    missing = [key for key in schema["required"] if key not in arguments]
    if unknown or missing:
        raise BadCall(f"{name} takes {', '.join(schema['properties']) or 'no arguments'}"
                      + (f"; missing: {', '.join(missing)}" if missing else ""))
    checked = {}
    for key, value in arguments.items():
        kind = schema["properties"][key]["type"]
        try:
            if kind == "integer":
                value = int(value)
            elif kind == "boolean" and not isinstance(value, bool):
                value = {"true": True, "false": False}[str(value).lower()]
            elif kind == "string":
                value = value if isinstance(value, str) else json.dumps(value)
        except (ValueError, TypeError, KeyError):
            raise BadCall(f"{key} has to be of type {kind}") from None
        checked[key] = value
    return checked


async def call(functions: dict[str, Callable], shop, name: str, arguments: dict) -> str:
    try:
        text = await functions[name](shop, **check(functions, name, arguments)) if name in functions \
            else check(functions, name, arguments)
    except (BadCall, *BROKEN) as error:
        return f"ERROR: {type(error).__name__}: {error}" if isinstance(error, BROKEN) else f"ERROR: {error}"
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n(cut)"
