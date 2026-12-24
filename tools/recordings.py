"""Turns the results of evaluate.py into the recordings that the website plays.

    python tools/recordings.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from shop.faults import FAULTS  # noqa: E402

SETS = {
    "team": ("Team", "a lead and four specialists"),
    "single": ("Single agent", "one agent with all tools"),
    "memory": ("Team with memory", "has seen each fault before"),
}
TARGET = ROOT / "web" / "public" / "recordings"


def why(result: dict) -> str:
    """Why a run does not count as solved."""
    truth = result["truth"]
    problems = [*truth["broken"], *truth["damage"]]
    if result["error"]:
        problems.append(result["error"])
    if not problems and not result["solved"]:
        problems.append(f"the team said {str(result['said']).replace('_', ' ')}, and that is wrong")
    return "; ".join(problems)


def repairs(result: dict) -> list[str]:
    """The repairs that helped, like the team counts them."""
    events = result["events"]
    names = [event["data"]["repair"] for event in events if event["kind"] == "repaired"]
    worked = [event["data"]["worked"] for event in events if event["kind"] == "verified"]
    return sorted({name for index, name in enumerate(names) if worked[index] or index < len(names) - 1})


def count(memories: list[dict], result: dict) -> None:
    """Did the memories that the team got to see lead to the repair that helped?"""
    shown = {memory["text"] for memory in result["events"][0]["data"]["memories"]}
    if result["said"] != "handed_over":
        for memory in memories:
            if memory["text"] in shown:
                memory["worked" if memory["repairs"] == repairs(result) else "failed"] += 1


def main() -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    for old in TARGET.glob("*.json"):
        old.unlink()
    runs, memories = [], []
    for name in SETS:
        file = ROOT / "run" / "results" / f"{name}.jsonl"
        for line in file.read_text().splitlines() if file.exists() else []:
            result = json.loads(line)
            run_id = f"{name}-{result['round']}-{result['fault']}"
            if name == "memory":
                count(memories, result)
                memories += [{"id": f"{run_id}-{event['number']}", "kind": "incident", "text": event["data"]["text"],
                              "repairs": repairs(result), "worked": 0, "failed": 0}
                             for event in result["events"] if event["kind"] == "saved"]
                if result["round"] == 1:
                    continue  # there was nothing to remember yet
            runs.append({"id": run_id, "set": name, "fault": result["fault"], "round": result["round"],
                         "model": result["model"], "solved": result["solved"], "said": result["said"],
                         "why": why(result), "seconds": result["seconds"],
                         "tokens": result["tokens_in"] + result["tokens_out"], "questions": result["questions"],
                         "cause": result["cause"]})
            (TARGET / f"{run_id}.json").write_text(json.dumps(
                {"start": result["start"], "events": result["events"], "samples": result["samples"]},
                separators=(",", ":"), ensure_ascii=False))
    index = {"faults": {name: fault.title for name, fault in FAULTS.items()}, "runs": runs,
             "sets": [{"name": name, "title": title, "about": about} for name, (title, about) in SETS.items()
                      if any(run["set"] == name for run in runs)]}
    (TARGET / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1))
    (TARGET / "memories.json").write_text(json.dumps(memories, ensure_ascii=False, indent=1))
    print(f"{len(runs)} recordings, {len(memories)} memories")


if __name__ == "__main__":
    main()
