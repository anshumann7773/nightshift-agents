"""Settings, all of them from the environment."""

import os
from pathlib import Path

DATABASE = os.environ.get("NIGHTSHIFT_DATABASE", "postgresql://postgres@localhost:5433/nightshift")
QUEUE = os.environ.get("NIGHTSHIFT_QUEUE", "redis://localhost:6379/0")
SHOP_URL = os.environ.get("SHOP_URL", "http://127.0.0.1:7000")
MEMORY_FOLDER = Path(os.environ.get("NIGHTSHIFT_MEMORY", "run/memory"))

# provider:model, and for a server of your own provider:model@address
LEAD_MODEL = os.environ.get("NIGHTSHIFT_LEAD_MODEL", "anthropic:claude-opus-5-6")
SPECIALIST_MODEL = os.environ.get("NIGHTSHIFT_SPECIALIST_MODEL", LEAD_MODEL)
TEAM = os.environ.get("NIGHTSHIFT_TEAM", "team")  # or "single": one agent that uses all tools itself

MAX_LEAD_TURNS = 14
MAX_SINGLE_TURNS = 40  # a single agent looks itself, which costs turns that a lead gives away
MAX_SPECIALIST_TURNS = 6
MAX_TOKENS = int(os.environ.get("NIGHTSHIFT_MAX_TOKENS", "400000"))
ANSWER_WITHIN_MINUTES = 15
