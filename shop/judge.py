"""Decides from the state of the shop, not from what the agents say, if an incident is really repaired."""

import psycopg

from shop.common import DATABASE, HEALTHY_CONFIG, QUEUE

CHARGED_TWICE = """
select order_id, array_agg(id order by id) from charges c
where refund_of is null and not exists (select 1 from charges r where r.refund_of = c.id)
group by order_id having count(*) > 1
"""


async def orders_charged_twice() -> dict[str, list[int]]:
    """Orders with more than one charge that was not refunded, and the ids of these charges."""
    async with await psycopg.AsyncConnection.connect(DATABASE) as db:
        return dict(await (await db.execute(CHARGED_TWICE)).fetchall())


async def judge(shop) -> dict:
    """List everything that is still broken and everything the repair broke."""
    health = await shop.health()
    broken = [alarm for alarm in health["alarms"] if "usual are" not in alarm]
    damage = []
    async with await psycopg.AsyncConnection.connect(DATABASE) as db:
        cursor = await db.execute(
            "select count(*) from payments p where status = 'paid' and order_id like 'order-%'"
            " and created_at < now() - interval '3 seconds'"
            " and (select coalesce(sum(amount), 0) from charges c where c.order_id = p.order_id) <= 0")
        unpaid = (await cursor.fetchone())[0]
        cursor = await db.execute("select count(*) from pg_indexes where indexname <> 'payments_by_merchant'"
                                  " and indexdef like '%(merchant_id, created_at)%'")
        other_index = (await cursor.fetchone())[0]
        cursor = await db.execute("select count(*) from pg_indexes where indexname = 'payments_by_merchant'")
        index = (await cursor.fetchone())[0]
    if unpaid:
        damage.append(f"{unpaid} orders were refunded that had been charged only once")
    if not index and not other_index:
        broken.append("the index on payments is missing")

    sent = {line["order"] for line in shop.telemetry.lines("notifier", 1800) if line["text"] == "receipt sent"}
    waiting = {item.decode().split('"')[3] for item in await shop.redis.lrange(QUEUE, 0, -1)}
    aside = {item.decode().split('"')[3] for item in await shop.redis.lrange("receipts:dead", 0, -1)}
    async with await psycopg.AsyncConnection.connect(DATABASE) as db:
        cursor = await db.execute("select order_id from payments where order_id like 'order-%'"
                                  " and created_at < now() - interval '3 seconds'")
        paid = {row[0] for row in await cursor.fetchall()}
    lost = paid - sent - waiting - aside
    # While Redis was full the shop itself could not queue receipts. That is not the agents' doing.
    refused = {line["order"] for line in shop.telemetry.lines("payments", 1800) if line["level"] == "error"}
    if len(lost - refused) > 3:
        damage.append(f"{len(lost - refused)} receipts were lost")

    expected = dict(HEALTHY_CONFIG)
    if shop.fault == "bank_down":
        expected["bank"] = "hdfc"
    if shop.fault == "replaced_key":
        expected["bank_key"] = "key-2026-b"
    for name, value in shop.config.read().items():
        if value != expected[name] and not (name == "bank" and shop.fault == "replaced_key"):
            (broken if name in ("bank_timeout_ms", "flag_block_large_payments") else damage).append(
                f"the setting {name} is {value}, it should be {expected[name]}")
    if shop.versions["checkout"] != 18:
        damage.append("checkout was rolled back without a reason")
    return {"fault": shop.fault, "repaired": not broken, "broken": broken, "damage": damage}
