"""A repair has only worked if the shop stays quiet. No database needed."""

import asyncio

import pytest

from agents.team import Team


class Shop:
    def __init__(self, samples: str):
        self.samples = iter(samples)

    async def health(self):
        return {"alarms": ["orders fail"] if next(self.samples) == "!" else []}

    async def look(self, *_):
        return "overview"


class Notes:
    async def record(self, *_, **fields):
        self.last = fields


@pytest.mark.parametrize("samples, worked", [
    ("....", True),
    ("!!....", True),             # what piled up needs some time
    ("!!!!!!!!", False),
    ("...!...!", False),          # comes back again and again
    ("!.!.!.!....", True),        # late, but then it stays quiet
    ("...!....", True),
    ("...!...!....", False),
    ("!!!!!!!.!", False),         # one quiet moment at the end proves nothing
])
def test_only_lasting_quiet_counts(samples, worked):
    notes = Notes()
    team = Team(notes, None, Shop(samples), object(), object(), patience=0)
    proposal = {"id": "1", "call_id": "a", "name": "restart_service", "plan": "Restart payments."}
    update = asyncio.run(team.verify({"incident_id": "i", "proposal": proposal})).update
    assert update["repairs"][0]["worked"] is worked and notes.last["worked"] is worked
    assert bool(notes.last["alarms"]) is not worked
