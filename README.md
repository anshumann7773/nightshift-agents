# Nightshift

A team of AI agents on call for a small payments system. The system is real, it really breaks, and the agents repair it.
Risky repairs wait for your yes.

![One incident: the orders on top, and below them who worked when](docs/nightshift.png)

**[Play a recorded incident](https://anshumann7773.github.io/nightshift-agents/)**, no setup needed.

## What happens

1. You break the shop: a bad release, a lost database index, a full Redis, a bank that is down. There are 14 faults.
2. The alarm rings and the team starts. The lead gives tasks to specialists, which read logs, code changes, the database
   and the queue at the same time.
3. The lead plans a repair. Code, not a prompt, decides if the team may do it alone, has to ask you, or never may.
4. You approve, change or reject it. If you say no, the team looks for another way and remembers why.
5. The repair runs exactly once, even if the process is killed in the middle. Then the shop is measured again.
6. What helped is remembered for the next time.

## Does it work?

Every fault really breaks the shop, and afterwards the shop itself is measured: do orders go through, is the cause gone,
did anything get lost? A needless change that is left behind also counts as failed. The model is Qwen3.5 9B, an open
model that runs on one small GPU.

| | Solved | Typical time | Typical tokens |
| --- | --- | --- | --- |
| Team: a lead and four specialists | 35 of 42 | 2:58 min | 26k |
| One agent with all tools | 35 of 42 | 1:33 min | 22k |
| Team that has seen each fault before | 26 of 28 | 2:46 min | 21k |

![Every fault and every run, solved or failed](docs/results.png)

What the runs show:

- **More agents are not better here.** One agent solves as many incidents as the team, in half the time. But when it
  fails, it is less honest: in 6 of its 7 failed runs it said that everything was repaired. The team said so in 2 of 7
  and handed the other 5 to a person.
- **Memory helps if it finds the right memory.** The first version compared alarms with vectors only and often showed the
  team a wrong incident, which cost twice as many tokens. Now equal error lines count too.
- **The dropped database index is the hardest fault**, solved in 1 of 8 runs. The agents create an index, but not the one
  that was dropped. If the alarms stop anyway, the team even remembers the wrong repair.

The prompts and tools were improved with trial runs on the same faults, so new faults would be harder. 42 runs are also
few, so a difference of a few runs can be luck. [Watch every run](https://anshumann7773.github.io/nightshift-agents/#/results),
also the failed ones.

## Run it

You need Docker and a key from Anthropic or OpenAI:

```sh
export ANTHROPIC_API_KEY=...
docker compose up --build      # then open http://localhost:8000
```

Break the shop with the buttons on the right. `docker compose down` keeps the memories, `docker compose down -v` deletes
them.

With an open model on your own computer you need no key. This is the one from the table above, on
[llama.cpp](https://github.com/ggml-org/llama.cpp):

```sh
llama-server -hf unsloth/Qwen3.5-9B-GGUF:UD-Q4_K_XL --jinja -c 65536 -np 2 --reasoning-budget 0 --port 8090
NIGHTSHIFT_LEAD_MODEL=local:qwen3.5-9b@http://host.docker.internal:8090/v1 docker compose up --build
```

Other models: `anthropic:claude-haiku-5-5`, `openai:<name>`. The specialists can use a cheaper one with
`NIGHTSHIFT_SPECIALIST_MODEL`. With `NIGHTSHIFT_TEAM=single`, one agent does everything itself.

## How it is built

| Part | With |
| --- | --- |
| Agents, saved after every step | LangGraph, Postgres |
| Background work, retries, dead workers | Celery, Redis |
| Memory | Chroma, Postgres |
| Live website | React, TypeScript, FastAPI |
| Models | Claude, OpenAI, or any open model |

- `agents/`: the team ([team.py](agents/team.py)), the rules ([policy.py](agents/policy.py)), memory, worker and web server
- `shop/`: the payments system, its faults, and the tools the agents get
- `web/`: the website
- `evaluate.py`: the measurements

[How it works, and why](docs/design.md) explains the decisions.

## Tests

```sh
pip install -r requirements.txt
docker run -d -p 5433:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
pytest -n 3                    # also needs redis-server
```

They break the shop in every way and repair it, and they kill the team in the middle of an incident.

I built this project with the help of an AI coding assistant.
