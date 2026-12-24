"""Starts a private shop on this machine, with its own Redis and database, for tests and measurements."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

SERVER = os.environ.get("SHOP_POSTGRES", "postgresql://postgres@localhost:5433")


class LocalShop:
    def __init__(self, number: int):
        self.port = 7000 + 10 * number
        self.url = f"http://127.0.0.1:{self.port}"
        self.folder = Path(tempfile.mkdtemp(prefix=f"nightshift-{number}-"))
        self.http = httpx.Client(base_url=self.url, timeout=90)
        self.database = f"{SERVER}/shop_{number}"
        self.redis = subprocess.Popen(
            ["redis-server", "--port", str(self.port + 9), "--save", "", "--dir", str(self.folder)],
            stdout=subprocess.DEVNULL)
        settings = {"SHOP_PORT": str(self.port), "SHOP_FOLDER": str(self.folder),
                    "SHOP_DATABASE": self.database, "SHOP_REDIS": f"redis://127.0.0.1:{self.port + 9}/0"}
        self.controller = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "shop.controller:app", "--port", str(self.port), "--log-level", "warning"],
            env={**os.environ, **settings}, cwd=Path(__file__).parent.parent)

    def __enter__(self) -> "LocalShop":
        self.wait_until(lambda: self.http.get("/health").status_code == 200, 90)
        return self

    def __exit__(self, *_) -> None:
        self.controller.terminate()
        self.controller.wait()
        self.redis.terminate()
        self.http.close()
        shutil.rmtree(self.folder, ignore_errors=True)

    def wait_until(self, condition, seconds: float) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            try:
                if condition():
                    return True
            except httpx.TransportError:
                pass
            time.sleep(0.5)
        return False

    def get(self, path: str) -> dict:
        return self.http.get(path).raise_for_status().json()

    def post(self, path: str, body: dict | None = None) -> dict:
        return self.http.post(path, json=body or {}).raise_for_status().json()

    def break_it(self, fault: str, reset: bool = True) -> list[str]:
        """Inject a fault and wait until an alarm rings."""
        if reset:
            self.post("/reset")
        self.post(f"/break/{fault}")
        end, alarms = time.time() + 60, []
        while not alarms and time.time() < end:  # the restart alone can ring an alarm for a moment
            self.wait_until(lambda: self.get("/health")["alarms"], 45)
            time.sleep(12)
            alarms = self.get("/health")["alarms"]
        return alarms
