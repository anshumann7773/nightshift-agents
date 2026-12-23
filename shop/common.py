"""Settings, logging and configuration shared by all services of the shop."""

import json
import os
import time
from pathlib import Path

FOLDER = Path(os.environ.get("SHOP_FOLDER", "/tmp/nightshift-shop"))
DATABASE = os.environ.get("SHOP_DATABASE", "postgresql://postgres@localhost/shop")
REDIS = os.environ.get("SHOP_REDIS", "redis://localhost:6390/0")
PORT = int(os.environ.get("SHOP_PORT", "7000"))

CONTROLLER = f"http://127.0.0.1:{PORT}"
CHECKOUT = f"http://127.0.0.1:{PORT + 1}"
PAYMENTS = f"http://127.0.0.1:{PORT + 2}"
BANKS = f"http://127.0.0.1:{PORT + 3}"

QUEUE = "receipts:waiting"
DEAD_LETTERS = "receipts:dead"

HEALTHY_CONFIG = {
    "bank": "sbi",
    "bank_key": "key-2026-a",
    "bank_timeout_ms": 1500,
    "database_pool": 8,
    "flag_block_large_payments": False,
    "flag_new_receipt_layout": True,
}


class Log:
    """Writes one JSON line per event. Metrics are computed from these lines."""

    def __init__(self, service: str):
        self.service = service
        self.file = open(FOLDER / "logs" / f"{service}.jsonl", "a", buffering=1)

    def __call__(self, text: str, level: str = "info", **fields) -> None:
        line = {"time": time.time(), "level": level, "text": text, **fields}
        self.file.write(json.dumps(line) + "\n")


class LiveFile:
    """A JSON file that is read again whenever it changes."""

    def __init__(self, name: str):
        self.path = FOLDER / name
        self.stamp = 0
        self.values: dict = {}

    def read(self) -> dict:
        stamp = self.path.stat().st_mtime_ns
        if stamp != self.stamp:
            self.values, self.stamp = json.loads(self.path.read_text()), stamp
        return self.values

    def write(self, values: dict) -> None:
        temporary = self.path.with_suffix(".new")
        temporary.write_text(json.dumps(values, indent=1))
        temporary.replace(self.path)
