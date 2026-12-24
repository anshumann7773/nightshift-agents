# How it works, and why

Read this if you want to change the code or ask hard questions about it.

## The shop is real

`shop/` starts real processes: customers, checkout, payments, two banks and a notifier. They use a real Postgres with
1.2 million old payments and a real Redis. `shop/faults.py` breaks them in 14 ways. For example, "drop a database index"
drops the index, and the shop gets slow because Postgres now reads the whole table. Nothing in the logs is written for
the agents.

After an incident, `shop/judge.py` looks at the shop itself: do orders go through, is the cause gone, was money refunded
that shouldn't be, were receipts lost? The agents can't talk their way to a good mark.

## Who does what

The **lead** does not read logs itself. It gives tasks to four **specialists**, which work at the same time. Each one has only
a few tools, reads a lot and reports a few sentences. This keeps the lead's conversation short, but a report can leave
out the one line that mattered. That is why the same tests also run with a single agent that has all tools.
It solved as many incidents, twice as fast (`NIGHTSHIFT_TEAM=single`). A team could pay off when one
conversation gets too long for the model, or when each specialist may only reach its own systems. That is not measured here.

The graph is in `agents/team.py`. Looking happens in parallel. Everything that changes something happens alone:

    lead -> specialists -> lead -> prepare -> (person) -> repair -> verify -> lead -> close

## Rules are code

The shop first makes a **plan**: what this repair would really do, with numbers. `agents/policy.py` reads the plan, not
the arguments, and decides: the team may do it alone, a person has to approve it, or never.

A prompt can't do this job, because customers can write into the logs. One fault hides orders for the agents in a
customer note. Whatever a model believes after reading it, its repair still has to pass this file.

## A yes is for one plan

A person approves a plan with its facts, for example "delete 5,627 keys that start with session". If the facts are
different when the repair starts, it does not run. The team makes a new plan and asks again. Nobody answers for 15
minutes? Then the answer is no, and a team that is out of ideas hands over to a person instead of spending more tokens.

## Crashes

LangGraph saves the state in Postgres after every step. A worker takes a Postgres lock for its incident. If the process
dies, Postgres frees the lock, and another worker goes on from the last saved step.

A step can therefore run twice, so each step has to be harmless the second time:

- Every repair has an id. The shop remembers finished ids and returns the old answer.
- Every event has a key that is unique in its incident.
- The first answer of a person counts. A second click changes nothing.
- A memory counts each incident once, and an incident is marked as closed only after everything else is saved.

`tests/test_team.py` kills the team at seven moments. It checks that the repair ran exactly once, that no answer of a
model was paid for twice, and that nothing is missing from the memory.

## Memory

A memory is written when an incident is closed, and only from what was measured: the cause, the repairs in their order,
and that the alarms stopped. When a person rejects a repair, the reason is kept too.

A new incident is compared with old ones by its errors, without numbers and ids. Half of the score comes from vectors in
Chroma, half from equal lines. Vectors alone were not enough: "service unavailable" and "this key was replaced" from the
same bank look alike to them, but need different repairs. `tests/test_memory.py` checks this with errors from the real
shop.

Postgres holds the memories, and each worker process fills its own Chroma index from there. A Chroma folder shared by
two workers looked simpler, but one of them never saw what the other had learned.

A memory that misled the team twice more than it helped is no longer used. The lead is told to check a memory before it
uses it, because the same symptom can have another cause.

## Limits

- The shop is small, and its faults were written by the same person as the agents. Results from here don't
  say how the agents do in a real company. [ITBench](https://github.com/itbench-hub/ITBench) and
  [AIOpsLab](https://github.com/microsoft/AIOpsLab) are bigger, public tests.
- The person in the measurements is a script that approves every repair the rules let through. A real person would stop
  some of the bad ones.
- One worker handles one incident at a time, and the pager opens one incident at a time.
- There is no login. Docker opens the website only to your own computer, and it should stay that way.
