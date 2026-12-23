"""Every release of the two services the shop can roll back, as real code changes.

A release is the base file plus edits. Deploying writes the edited file and restarts the service,
so a bad release fails because of its code and not because a flag says so.
"""

import difflib
from dataclasses import dataclass
from pathlib import Path

from shop.common import FOLDER

HERE = Path(__file__).parent


@dataclass
class Release:
    service: str
    version: int
    title: str
    edits: list[tuple[str, str]]


RELEASES = [
    Release("payments", 40, "Tidy up the start message", [
        ('log(f"started with {size} database connections")', 'log(f"started, {size} database connections")')]),
    Release("payments", 41, "Say how many database connections are open", []),
    Release("payments", 42, "Parse amounts faster", [
        ('amount = Decimal(order["amount"])', 'amount = Decimal(int(order["amount"]))')]),
    Release("payments", 43, "Retry slow banks so that fewer payments fail", [
        ('    answer = await app.state.http.post(url, json=request, timeout=timeout)\n',
         '    first = asyncio.create_task(app.state.http.post(url, json=request, timeout=timeout))\n'
         '    try:\n'
         '        answer = await asyncio.wait_for(asyncio.shield(first), 0.3)\n'
         '    except TimeoutError:\n'
         '        again = {**request, "request_id": f"{order_id}-retry"}\n'
         '        answers = await asyncio.gather(first, app.state.http.post(url, json=again, timeout=timeout))\n'
         '        if all(answer.status_code == 200 for answer in answers):\n'
         '            return [answer.json()["reference"] for answer in answers]\n'
         '        answer = answers[0]\n')]),
    Release("payments", 44, "Keep one database connection for the whole payment", [
        ('    references = await charge_bank(order["order_id"], amount)\n\n'
         '    async with app.state.pool.connection() as db:\n',
         '    db = await app.state.pool.getconn()\n'
         '    references = await charge_bank(order["order_id"], amount)\n'
         '    async with db.transaction():\n'),
        ('    receipt = {"id"', '    await app.state.pool.putconn(db)\n    receipt = {"id"')]),
    Release("checkout", 17, "Shorter error text", [
        ('"payments service failed"', '"payments failed"')]),
    Release("checkout", 18, "Clearer error text", []),
]

FIRST = {"payments": 41, "checkout": 18}


def find(service: str, version: int) -> Release:
    for release in RELEASES:
        if (release.service, release.version) == (service, version):
            return release
    raise ValueError(f"{service} has no version {version}")


def source(release: Release) -> str:
    text = (HERE / f"{release.service}.py").read_text()
    for old, new in release.edits:
        assert text.count(old) == 1, f"{release.service} v{release.version}: edit does not fit"
        text = text.replace(old, new)
    return text


def write(service: str, version: int) -> str:
    """Write the code of a release and return the name of its module."""
    module = f"{service}_v{version}"
    (FOLDER / "releases" / f"{module}.py").write_text(source(find(service, version)))
    return module


def diff(service: str, old: int, new: int) -> str:
    before, after = source(find(service, old)).splitlines(), source(find(service, new)).splitlines()
    return "\n".join(difflib.unified_diff(before, after, f"{service} v{old}", f"{service} v{new}", lineterm="", n=2))
