"""Repairs: the only ways an agent can change the shop.

Every repair has two parts. The plan says what would happen, in words a person can judge, plus the
facts it relies on. The work does it. If the facts have changed since a person approved the plan,
the repair has to be approved again.
"""

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Awaitable, Callable

import psycopg

from shop.common import DATABASE, DEAD_LETTERS, HEALTHY_CONFIG, QUEUE
from shop.judge import orders_charged_twice
from shop.tools import BROKEN, BadCall, check


@dataclass
class Plan:
    text: str
    facts: dict
    work: Callable[[], Awaitable[str]]
    money: float = 0.0


async def connect() -> psycopg.AsyncConnection:
    return await psycopg.AsyncConnection.connect(DATABASE, autocommit=True, application_name="nightshift")


async def restart_service(shop, service: str) -> Plan:
    """Stop a service and start the same version again. service: checkout, payments or notifier."""
    if service not in ("checkout", "payments", "notifier"):
        raise BadCall("only checkout, payments and notifier can be restarted")

    async def work() -> str:
        await shop.restart(service)
        return f"{service} was restarted"
    return Plan(f"Restart {service}. Orders fail for about two seconds.", {"service": service}, work)


async def rollback_service(shop, service: str, version: int) -> Plan:
    """Go back to an older release of a service. service: checkout or payments."""
    if service not in shop.versions:
        raise BadCall("only checkout and payments have releases")
    now = shop.versions[service]
    if version >= now:
        raise BadCall(f"{service} runs v{now}, so a rollback needs a lower version")
    known = {number for change in shop.changes if change.get("service") == service
             for number in (change["old"], change["new"])}
    if version not in known:
        raise BadCall(f"v{version} of {service} never ran in this shop. It ran {', '.join(f'v{n}' for n in sorted(known))}")

    async def work() -> str:
        await shop.deploy(service, version)
        return f"{service} runs v{version} now"
    return Plan(f"Roll {service} back from v{now} to v{version}. Orders fail for about two seconds.",
                {"service": service, "from": now, "to": version}, work)


async def set_config(shop, name: str, value: str, reason: str) -> Plan:
    """Change one setting of the shop. Use read_settings to see the names. reason: why, for the change log."""
    settings = shop.config.read()
    if name not in settings:
        raise BadCall(f"there is no setting {name}, choose from {', '.join(settings)}")
    kind = type(HEALTHY_CONFIG[name])
    try:
        new = {"true": True, "false": False}[value.lower()] if kind is bool else kind(value.strip('"'))
    except (KeyError, ValueError):
        raise BadCall(f"{name} has to be of type {kind.__name__}") from None
    if name == "bank" and new not in ("sbi", "hdfc"):
        raise BadCall("the bank has to be sbi or hdfc")
    if name == "database_pool" and not 1 <= new <= 20:
        raise BadCall("database_pool has to be between 1 and 20")
    if name == "bank_timeout_ms" and not 10 <= new <= 10_000:
        raise BadCall("bank_timeout_ms has to be between 10 and 10000")
    if settings[name] == new:
        raise BadCall(f"{name} is already {value}")

    async def work() -> str:
        await shop.set_config(name, new, reason)
        return f"{name} was changed"
    change = "to the new one" if name == "bank_key" else f"from {json.dumps(settings[name])} to {json.dumps(new)}"
    return Plan(f"Change {name} {change}.",
                {"name": name, "from": settings[name], "to": new}, work)


async def create_index(shop, table: str, columns: str) -> Plan:
    """Create a database index without stopping payments. columns: names separated by commas."""
    names = [name.strip() for name in columns.strip("() ").split(",")]
    async with await connect() as db:
        cursor = await db.execute("select column_name from information_schema.columns where table_name = %s"
                                  " and table_schema = 'public'", (table,))
        known = {row[0] for row in await cursor.fetchall()}
        if not known or not set(names) <= known:
            raise BadCall(f"no such table or columns; {table} has: {', '.join(sorted(known)) or 'nothing'}")
        cursor = await db.execute("select indexname from pg_indexes where tablename = %s and indexdef like %s",
                                  (table, f"%({', '.join(names)})%"))
        if existing := await cursor.fetchone():
            raise BadCall(f"this index exists already: {existing[0]}")
        cursor = await db.execute("select reltuples::bigint from pg_class where relname = %s", (table,))
        rows = (await cursor.fetchone())[0]
    index = "payments_by_merchant" if (table, names) == ("payments", ["merchant_id", "created_at"]) \
        else f"{table}_by_{'_'.join(names)}"

    async def work() -> str:
        async with await connect() as db:
            await db.execute(f"drop index if exists {index}")
            await db.execute(f"create index concurrently {index} on {table} ({', '.join(names)})")
        shop.note_change("database", f"Index {index} created", f"on {table} ({', '.join(names)})")
        return f"index {index} was created"
    return Plan(f"Create an index on {table} ({', '.join(names)}), about {rows:,} rows, without blocking payments.",
                {"table": table, "columns": names}, work)


async def end_database_session(shop, pid: int) -> Plan:
    """End one database session. Its unfinished transaction is undone."""
    async with await connect() as db:
        cursor = await db.execute(
            "select application_name, coalesce(extract(epoch from now() - xact_start), 0)::int, left(query, 200),"
            " (select count(*) from pg_stat_activity b where a.pid = any(pg_blocking_pids(b.pid)))"
            " from pg_stat_activity a where pid = %s and datname = current_database()", (pid,))
        row = await cursor.fetchone()
    if row is None:
        raise BadCall(f"there is no session with pid {pid}")
    name, seconds, query, blocked = row

    async def work() -> str:
        async with await connect() as db:
            await db.execute("select pg_terminate_backend(%s)", (pid,))
        return f"session {pid} of {name} was ended"
    return Plan(f"End the database session {pid} of {name}. Its transaction is open for {seconds} s, blocks {blocked} "
                f"other sessions and will be undone. Last query: {query}", {"pid": pid, "name": name}, work)


async def delete_cache_keys(shop, prefix: str) -> Plan:
    """Delete all Redis keys that start with a prefix, for example session."""
    prefix = prefix.rstrip("*:")
    if len(prefix) < 3:
        raise BadCall("the prefix needs at least three letters")
    if not re.fullmatch(r"[\w:.-]+", prefix):  # * ? [ ] \ are wildcards for Redis and would match other keys too
        raise BadCall("the prefix may only have letters, digits and _ - . :")
    keys = {key async for key in shop.redis.scan_iter(f"{prefix}:*", count=2000)}  # Redis may name a key twice
    if not keys:
        raise BadCall(f"no key starts with {prefix}:")
    some = list(keys)[:50]
    size = sum([await shop.redis.memory_usage(key) or 0 for key in some]) / len(some) * len(keys)
    receipts = sum([await shop.redis.llen(name) for name in (QUEUE, DEAD_LETTERS) if name.encode() in keys])

    async def work() -> str:
        deleted, batch = 0, []
        async for key in shop.redis.scan_iter(f"{prefix}:*", count=2000):
            batch.append(key)
            if len(batch) == 1000:
                deleted += await shop.redis.unlink(*batch)
                batch = []
        if batch:
            deleted += await shop.redis.unlink(*batch)
        return f"{deleted} keys were deleted"
    warning = f" WARNING: this throws away {receipts} receipts that customers did not get yet." if receipts else ""
    return Plan(f"Delete {len(keys):,} keys that start with {prefix}:, about {size / 1e6:.0f} MB."
                f"{warning}", {"prefix": prefix, "keys": len(keys), "loses_receipts": receipts > 0}, work)


async def move_to_dead_letters(shop, receipt_id: str) -> Plan:
    """Take one broken receipt out of the queue and put it aside, so that the others get sent."""
    for item in await shop.redis.lrange(QUEUE, 0, -1):
        if json.loads(item)["id"] == receipt_id:
            break
    else:
        raise BadCall(f"no receipt {receipt_id} is waiting; the notifier may hold it right now, try again")

    async def work() -> str:
        async with shop.redis.pipeline(transaction=True) as pipe:
            pipe.lrem(QUEUE, 1, item)
            pipe.rpush(DEAD_LETTERS, item)
            await pipe.execute()
        return f"receipt {receipt_id} was put aside"
    return Plan(f"Put this receipt aside, a person has to look at it later: {item.decode()}", {"id": receipt_id}, work)


async def refund_charges(shop, which: str) -> Plan:
    """Pay money back to customers. which: "duplicates" for every extra charge of orders that were charged
    more than once, or charge ids separated by commas."""
    twice = await orders_charged_twice()
    extra = {charge for charges in twice.values() for charge in charges[1:]}
    if which.strip('" ') == "duplicates":
        wanted = extra
    else:
        try:
            wanted = {int(part) for part in which.strip("[] ").split(",")}
        except ValueError:
            raise BadCall('which has to be "duplicates" or charge ids separated by commas') from None
    async with await connect() as db:
        cursor = await db.execute(
            "select id, amount, order_id from charges c where id = any(%s) and refund_of is null"
            " and not exists (select 1 from charges r where r.refund_of = c.id)", (list(wanted),))
        rows = await cursor.fetchall()
    if not rows:
        raise BadCall("nothing to refund")
    total, single = sum((row[1] for row in rows), Decimal(0)), len({row[0] for row in rows} - extra)

    async def work() -> str:
        async with await connect() as db, db.transaction():
            for charge, _, _ in rows:
                # The unique column refund_of makes a second refund of the same charge impossible.
                await db.execute(
                    "insert into charges (order_id, bank, bank_reference, amount, refund_of)"
                    " select order_id, bank, 'refund-' || id, -amount, id from charges where id = %s"
                    " on conflict do nothing", (charge,))
        return f"{len(rows)} charges were refunded, ₹{total:,.2f} in total"
    warning = f" WARNING: {single} of them are not duplicates." if single else " All of them are duplicates."
    return Plan(f"Refund {len(rows)} charges, ₹{total:,.2f} in total.{warning}",
                {"charges": sorted(row[0] for row in rows), "not_duplicates": single}, work, float(total))


REPAIRS = {repair.__name__: repair for repair in (
    restart_service, rollback_service, set_config, create_index, end_database_session,
    delete_cache_keys, move_to_dead_letters, refund_charges)}


async def make_plan(shop, name: str, arguments: dict) -> Plan:
    return await REPAIRS[name](shop, **check(REPAIRS, name, arguments))


async def preview(shop, name: str, arguments: dict) -> dict:
    try:
        plan = asdict(await make_plan(shop, name, arguments))
    except (BadCall, *BROKEN) as error:
        return {"error": str(error)}
    del plan["work"]
    return plan


async def run(shop, name: str, arguments: dict) -> dict:
    """Do the repair if the world still looks like it did in the approved plan."""
    try:
        approved = arguments.pop("approved_facts", None)
        plan = await make_plan(shop, name, arguments)
        if approved is not None and approved != plan.facts:
            return {"changed": True, "text": f"The situation has changed since the approval. Now it would be: {plan.text}"}
        return {"text": await plan.work()}
    except (BadCall, *BROKEN) as error:
        return {"error": str(error)}
