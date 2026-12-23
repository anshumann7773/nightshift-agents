"""Turns the log files of the services into numbers, alarms and searchable text."""

import json
import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field

from shop.common import FOLDER

SERVICES = ["customers", "checkout", "payments", "banks", "notifier"]
KEEP_SECONDS = 1800


@dataclass
class Tail:
    """The recent lines of one log file."""

    service: str
    lines: deque = field(default_factory=deque)
    position: int = 0

    def read(self) -> deque:
        path = FOLDER / "logs" / f"{self.service}.jsonl"
        if path.exists():
            with open(path) as file:
                file.seek(self.position)
                while (line := file.readline()).endswith("\n"):
                    self.lines.append(json.loads(line))
                    self.position = file.tell()
        while self.lines and self.lines[0]["time"] < time.time() - KEEP_SECONDS:
            self.lines.popleft()
        return self.lines


class Telemetry:
    def __init__(self):
        self.tails = {service: Tail(service) for service in SERVICES}

    def lines(self, service: str, seconds: float, until: float | None = None) -> list[dict]:
        until = until or time.time()
        return [line for line in self.tails[service].read() if until - seconds <= line["time"] <= until]

    def numbers(self, service: str, seconds: float = 10, until: float | None = None) -> dict:
        """Requests per second, share of failures and time that 95 of 100 requests stay under."""
        requests = [line for line in self.lines(service, seconds, until) if "status" in line]
        failed = sum(line["status"] >= 500 or line["status"] == 401 for line in requests)
        times = sorted(line["ms"] for line in requests)
        return {
            "per_second": round(len(requests) / seconds, 1),
            "failed_percent": round(100 * failed / len(requests), 1) if requests else 0.0,
            "p95_ms": times[int(0.95 * len(times))] if times else 0,
        }

    def patterns(self, service: str, seconds: float, contains: str = "", only_errors: bool = False) -> list[dict]:
        """Group log lines that differ only in numbers, most frequent first."""
        groups, latest = Counter(), {}
        for line in self.lines(service, seconds):
            if contains.lower() in line["text"].lower() and (line["level"] == "error" or not only_errors):
                key = re.sub(r"\d+", "#", line["text"])
                groups[key] += 1
                latest[key] = line
        return [{"count": count, "level": latest[key]["level"], "example": latest[key]["text"][:300],
                 "order": latest[key].get("order")} for key, count in groups.most_common(12)]
