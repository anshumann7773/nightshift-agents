"""Notifier: takes receipts from the queue and sends them to customers."""

import json
import time

import redis

from shop.common import QUEUE, REDIS, Log

SECONDS_PER_RECEIPT = 0.01


def send(message: bytes) -> str:
    receipt = json.loads(message)
    float(receipt["amount"])
    time.sleep(SECONDS_PER_RECEIPT)
    return receipt["id"]


def main() -> None:
    log = Log("notifier")
    queue = redis.from_url(REDIS)
    log("started")
    while True:
        try:
            item = queue.blpop(QUEUE, timeout=1)
        except redis.RedisError as error:
            log(f"{type(error).__name__}: {error}", "error", status=500, ms=0)
            time.sleep(0.5)
            continue
        if item is None:
            continue
        start = time.perf_counter()
        try:
            order = send(item[1])
            log("receipt sent", order=order, status=200, ms=round((time.perf_counter() - start) * 1000))
        except Exception as error:
            # Never lose a receipt: put it back in front and try again.
            queue.lpush(QUEUE, item[1])
            log(f"{type(error).__name__}: {error} in the first message of the queue, trying again", "error",
                status=500, ms=0)
            time.sleep(1)


if __name__ == "__main__":
    main()
