"""Putting the shop back in order must not be disturbed by what happened before. No database needed."""

import asyncio

import pytest

from shop.controller import Shop
from shop.faults import busy_hour


class SmallShop(Shop):
    def __init__(self):
        self.crowd, self.resetting, self.rates = None, False, []

    def set_outside(self, **values):
        self.rates.append(values["orders_per_second"])

    async def stop_all(self):
        raise ConnectionError("Postgres is down")


def test_a_failed_reset_does_not_block_the_shop_forever():
    shop = SmallShop()
    with pytest.raises(ConnectionError):
        asyncio.run(shop.reset())
    assert not shop.resetting


def test_the_crowd_of_an_earlier_incident_is_forgotten():
    async def main():
        shop = SmallShop()
        await busy_hour(shop)
        first = shop.crowd
        await busy_hour(shop)
        assert first.cancelled() and not shop.crowd.cancelled()
        with pytest.raises(ConnectionError):
            await shop.reset()
        assert shop.crowd.cancelled()
    asyncio.run(main())
