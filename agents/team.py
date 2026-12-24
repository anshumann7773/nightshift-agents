"""The team as a graph: a lead, specialists, rules, people, repairs and a check if they helped.

LangGraph saves the state after every step, so an incident survives the death of the process that works on it.
Every step can therefore run twice. Whatever a step does outside of the graph has an id that makes the second
time harmless.
"""

import asyncio
import json
import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from agents import policy, prompts
from agents.memory import Memory
from agents.models import connect
from agents.settings import MAX_LEAD_TURNS, MAX_SINGLE_TURNS, MAX_SPECIALIST_TURNS, MAX_TOKENS
from agents.shop_client import ShopClient
from agents.store import Store

BUSY = "orders per second, usual are"


def collect_results(old: list, new: list) -> list:
    """Results of parallel tools are added up. An empty list starts a new round."""
    return old + new if new else []


class State(TypedDict, total=False):
    incident_id: str
    team: str
    symptoms: str
    memories: list[str]
    messages: Annotated[list, operator.add]
    results: Annotated[list, collect_results]
    turn: int
    turn_limit: int
    tokens: Annotated[int, operator.add]
    proposal: dict
    proposals: int
    repairs: Annotated[list, operator.add]


class Task(TypedDict, total=False):
    """State of one specialist at work."""
    incident_id: str
    name: str
    task: str
    call_id: str
    conversation: Annotated[list, operator.add]
    results: Annotated[list, collect_results]
    tokens: Annotated[int, operator.add]
    turn: int


class Report(TypedDict):
    results: Annotated[list, collect_results]
    tokens: Annotated[int, operator.add]


def tool(name: str, description: str, required: list[str] | None = None, **properties: str) -> dict:
    fields = {key: {"type": "string", "description": text} for key, text in properties.items()}
    return {"name": name, "description": description, "parameters": {
        "type": "object", "properties": fields, "required": required or list(fields), "additionalProperties": False}}


DELEGATE = tool(
    "delegate", "Give a task to a specialist: " + "; ".join(
        f"{name} {info['about']}" for name, info in prompts.SPECIALISTS.items()),
    specialist=f"one of {', '.join(prompts.SPECIALISTS)}", task="what to find out, and what is known so far")
DELEGATE["parameters"]["properties"]["specialist"]["enum"] = list(prompts.SPECIALISTS)
ASK = tool("ask_human", "Ask the person on call a question and wait for the answer.", question="one precise question")
CLOSE = tool("close_incident", "Close the incident. Only possible with the outcome repaired if no alarm rings any more.",
             outcome="the result", cause="what the cause was, in one or two sentences",
             summary="what was done, in a few sentences for the people who read it tomorrow")
CLOSE["parameters"]["properties"]["outcome"]["enum"] = ["repaired", "nothing_broken", "handed_over"]


def describe(name: str, arguments: dict) -> str:
    return f"{name}({', '.join(f'{key}={json.dumps(value)}' for key, value in arguments.items())})"


class Team:
    def __init__(self, store: Store, memory: Memory | None, shop: ShopClient, lead_model: str, specialist_model: str,
                 patience: float = 1.0):
        self.store, self.memory, self.shop = store, memory, shop
        self.lead_model = connect(lead_model) if isinstance(lead_model, str) else lead_model
        self.specialist_model = connect(specialist_model) if isinstance(specialist_model, str) else specialist_model
        self.patience = patience  # tests use a smaller number to wait less

    async def disconnect(self) -> None:
        """Close the connections to the models."""
        await self.lead_model.close()
        await self.specialist_model.close()

    # Opening an incident

    async def open_incident(self, state: State) -> dict:
        incident = await self.store.incident(state["incident_id"])
        symptoms = await self.shop.symptoms()
        memories = await self.memory.recall(symptoms) if self.memory else []
        text = f"Alarms: {'; '.join(incident['alarms'])}\n\n{await self.shop.look('service_overview', {})}"
        if memories:
            hints = "\n".join(f"- {memory['text']}" for memory in memories)
            text += f"\n\nThe team remembers this from similar incidents. Check if it applies before you use it:\n{hints}"
        known = [{"text": memory["text"], "kind": memory["kind"], "worked": memory["worked"]} for memory in memories]
        await self.store.record(incident["id"], "opened", "system", "opened", team=state["team"],
                                alarms=incident["alarms"], text=text, memories=known)
        return {"messages": [{"role": "user", "text": text}], "symptoms": symptoms, "turn": 0, "proposals": 0,
                "memories": [memory["id"] for memory in memories],
                "turn_limit": MAX_SINGLE_TURNS if state["team"] == "single" else MAX_LEAD_TURNS}

    # The lead

    async def lead(self, state: State) -> Command:
        turn = state["turn"] + 1
        if turn > state["turn_limit"] or state.get("tokens", 0) > MAX_TOKENS:
            return Command(goto="stuck")
        catalogue = await self.shop.catalogue()
        single = state["team"] == "single"
        looking = list(catalogue["tools"].values()) if single else [DELEGATE]
        system = prompts.LEAD.format(looking=prompts.SINGLE_LOOKING if single else prompts.TEAM_LOOKING)
        reply = await self.lead_model.reply(system, state["messages"],
                                            [*looking, *catalogue["repairs"].values(), ASK, CLOSE])
        await self.store.count_tokens(state["incident_id"], reply.tokens_in, reply.tokens_out)
        await self.store.record(state["incident_id"], f"lead-{turn}", "lead", "thought", text=reply.text,
                                calls=[{"name": call["name"], "arguments": call["arguments"]} for call in reply.calls])
        update = {"messages": [reply.message()], "turn": turn, "tokens": reply.tokens_in + reply.tokens_out}
        if not reply.calls:
            update["messages"].append({"role": "user", "text": "Go on by using one of your tools. If the incident is "
                                                               "over, use close_incident."})
            return Command(update=update, goto="lead")
        return Command(update=update, goto=self.next_steps(state["incident_id"], reply.calls, single, catalogue))

    @staticmethod
    def next_steps(incident_id: str, calls: list[dict], single: bool, catalogue: dict) -> list[Send] | str:
        """Looking happens in parallel. Everything that changes something happens alone."""
        looks = []
        for call in calls:
            if single and call["name"] in catalogue["tools"]:
                looks.append(Send("look", {"incident_id": incident_id, "call": call}))
            elif not single and call["name"] == "delegate" and call["arguments"].get("specialist") in prompts.SPECIALISTS:
                looks.append(Send("specialist", {
                    "incident_id": incident_id, "name": call["arguments"]["specialist"], "call_id": call["id"],
                    "task": str(call["arguments"].get("task", "")), "turn": 0}))
        if looks:
            return looks
        name = calls[0]["name"]
        return {"ask_human": "ask", "close_incident": "close"}.get(
            name, "prepare" if name in catalogue["repairs"] else "collect")

    async def collect(self, state: State) -> dict:
        """Give every tool call of the lead its answer, in the order of the calls."""
        answers = {result["id"]: result["text"] for result in state.get("results", [])}
        messages = []
        for call in state["messages"][-1]["calls"]:
            text = answers.get(call["id"])
            if text is None:
                text = ("Not done, because looking and repairing happen one after the other. Call it again if you still "
                        "want it.") if answers else f"ERROR: there is no tool {call['name']}, or its arguments are wrong."
            messages.append({"role": "tool", "id": call["id"], "text": text})
        return {"messages": messages, "results": []}

    async def look(self, given: dict) -> dict:
        """A single agent uses the tools itself."""
        call = given["call"]
        text = await self.shop.look(call["name"], call["arguments"])
        await self.store.record(given["incident_id"], call["id"], "lead", "looked", tool=call["name"],
                                arguments=call["arguments"], text=text)
        return {"results": [{"id": call["id"], "text": text}]}

    # The specialists

    async def think(self, task: Task) -> Command:
        info, turn = prompts.SPECIALISTS[task["name"]], task["turn"] + 1
        fresh = []
        if turn == 1:
            fresh = [{"role": "user", "text": task["task"]}]
            await self.store.record(task["incident_id"], f"{task['call_id']}-start", task["name"], "started",
                                    task=task["task"])
        catalogue = (await self.shop.catalogue())["tools"]
        tools = [catalogue[name] for name in info["tools"]]
        if turn > MAX_SPECIALIST_TURNS:
            fresh.append({"role": "user", "text": "Time is up. Report now what you found, without tools."})
        system = prompts.SPECIALIST.format(name=task["name"], advice=info["advice"])
        reply = await self.specialist_model.reply(system, task.get("conversation", []) + fresh, tools)
        await self.store.count_tokens(task["incident_id"], reply.tokens_in, reply.tokens_out)
        used = {"turn": turn, "tokens": reply.tokens_in + reply.tokens_out}
        if reply.calls and turn <= MAX_SPECIALIST_TURNS:
            return Command(update={"conversation": [*fresh, reply.message()], **used}, goto="act")
        report = reply.text or "I have nothing to report."
        await self.store.record(task["incident_id"], f"{task['call_id']}-report", task["name"], "reported", text=report)
        return Command(update={"results": [{"id": task["call_id"], "text": report}], **used}, goto=END)

    async def act(self, task: Task) -> dict:
        allowed = prompts.SPECIALISTS[task["name"]]["tools"]

        async def run(number: int, call: dict) -> dict:
            text = await self.shop.look(call["name"], call["arguments"]) if call["name"] in allowed \
                else f"ERROR: you only have {', '.join(allowed)}"
            await self.store.record(task["incident_id"], f"{task['call_id']}-{task['turn']}-{number}", task["name"],
                                    "looked", tool=call["name"], arguments=call["arguments"], text=text)
            return {"role": "tool", "id": call["id"], "text": text}
        calls = task["conversation"][-1]["calls"]
        return {"conversation": await asyncio.gather(*(run(number, call) for number, call in enumerate(calls)))}

    # Repairs: prepare, approve, repair, verify

    async def prepare(self, state: State) -> Command:
        """Let the shop say what the repair would do, and the rules if it may."""
        proposal = state.get("proposal") or {}
        call = state["messages"][-1]["calls"][0]
        name, arguments = call["name"], proposal.get("arguments") if proposal.get("open") else call["arguments"]
        number = state["proposals"] + 1
        plan = await self.shop.preview(name, arguments)
        done = {"proposals": number, "proposal": {"open": False}}
        if "error" in plan:
            await self.store.record(state["incident_id"], f"plan-{number}", "rules", "impossible",
                                    repair=name, arguments=arguments, text=plan["error"])
            return Command(update={**done, "results": [{"id": call["id"], "text": f"ERROR: {plan['error']}"}]},
                           goto="collect")
        verdict = policy.judge(name, plan)
        question_id = f"{state['incident_id']}-{number}"
        await self.store.record(state["incident_id"], f"plan-{number}", "rules", "judged", repair=name,
                                arguments=arguments, plan=plan["text"], money=plan["money"],
                                decision=verdict.decision, reason=verdict.reason, question=question_id)
        if verdict.decision == "never":
            text = (f"The rules forbid this: {verdict.reason}. The plan was: {plan['text']} Nobody can approve it here. If "
                    "nothing else is left to do, close the incident with handed_over and say what a person has to do.")
            return Command(update={**done, "results": [{"id": call["id"], "text": text}]}, goto="collect")
        proposal = {"open": True, "id": question_id, "call_id": call["id"], "name": name, "arguments": arguments,
                    "plan": plan["text"], "facts": plan["facts"]}
        update = {"proposals": number, "proposal": proposal}
        if verdict.decision == "alone":
            return Command(update=update, goto="repair")
        why = state["messages"][-1]["text"]
        await self.store.ask(question_id, state["incident_id"], "approval", {
            "repair": name, "arguments": arguments, "plan": plan["text"], "why": why, "money": plan["money"]})
        return Command(update=update, goto="approve")

    async def approve(self, state: State) -> Command:
        proposal = state["proposal"]
        answer = interrupt({"question": proposal["id"]})
        await self.store.record(state["incident_id"], f"answer-{proposal['id']}", "person", "answered",
                                question=proposal["id"], **answer)
        if answer["decision"] == "approve":
            return Command(goto="repair")
        if answer["decision"] == "change":
            changed = {**proposal, "arguments": {**proposal["arguments"], **answer["arguments"]}}
            return Command(update={"proposal": changed}, goto="prepare")
        reason = answer.get("reason") or "no reason given"
        if self.memory and answer.get("remember", True) and answer.get("reason"):
            advice = f"A person rejected {describe(proposal['name'], proposal['arguments'])}: {reason}"
            await self.memory.save("advice", state["symptoms"], advice)
            await self.store.record(state["incident_id"], f"advice-{proposal['id']}", "memory", "saved", text=advice)
        text = f"A person rejected this repair. Reason: {reason}"
        return Command(update={"proposal": {"open": False}, "results": [{"id": proposal["call_id"], "text": text}]},
                       goto="collect")

    async def repair(self, state: State) -> Command:
        proposal = state["proposal"]
        answer = await self.shop.repair(proposal["name"], proposal["id"], proposal["arguments"], proposal["facts"])
        if answer.get("changed"):
            # The world moved on while a person was thinking. The new plan needs a new approval.
            await self.store.record(state["incident_id"], f"changed-{proposal['id']}", "shop", "changed",
                                    text=answer["text"])
            return Command(goto="prepare")
        worked = "error" not in answer
        text = answer.get("text") or f"ERROR: {answer['error']}"
        await self.store.record(state["incident_id"], f"repair-{proposal['id']}", "shop", "repaired" if worked
                                else "failed", repair=proposal["name"], arguments=proposal["arguments"], text=text)
        if worked:
            return Command(goto="verify")
        return Command(update={"proposal": {"open": False}, "results": [{"id": proposal["call_id"], "text": text}]},
                       goto="collect")

    async def verify(self, state: State) -> Command:
        """Measure if the repair helped. It has to stay good for a while, because some faults come back."""
        proposal, quiet, samples = state["proposal"], 0, 0
        await asyncio.sleep(11 * self.patience)  # the numbers cover the last ten seconds
        while True:
            alarms = (await self.shop.health())["alarms"]
            quiet, samples = 0 if alarms else quiet + 1, samples + 1
            if quiet == 4 or (alarms and samples >= 8):
                break
            await asyncio.sleep(4 * self.patience)
        await self.store.record(state["incident_id"], f"verify-{proposal['id']}", "system", "verified",
                                worked=not alarms, alarms=alarms)
        overview = await self.shop.look("service_overview", {})
        text = f"Done: {proposal['plan']}\n" + (
            f"But alarms still ring: {'; '.join(alarms)}" if alarms else "All alarms have stopped.") + f"\n\n{overview}"
        done = {"repair": proposal["name"], "text": proposal["plan"], "worked": not alarms}
        return Command(update={"proposal": {"open": False}, "repairs": [done],
                               "results": [{"id": proposal["call_id"], "text": text}]}, goto="collect")

    # People

    async def ask(self, state: State) -> Command:
        call = state["messages"][-1]["calls"][0]
        question_id = f"{state['incident_id']}-ask-{state['turn']}"
        question = str(call["arguments"].get("question", ""))
        await self.store.ask(question_id, state["incident_id"], "question", {"question": question})
        await self.store.record(state["incident_id"], question_id, "lead", "asked", question=question, id=question_id)
        answer = interrupt({"question": question_id})
        await self.store.record(state["incident_id"], f"answer-{question_id}", "person", "answered",
                                question=question_id, **answer)
        return Command(update={"results": [{"id": call["id"], "text": f"The person answers: {answer['text']}"}]},
                       goto="collect")

    async def stuck(self, state: State) -> Command:
        """The agents used up their turns or tokens. A person gives a hint or takes over."""
        question_id = f"{state['incident_id']}-stuck-{state['turn']}"
        question = "The team has used up its budget without solving this. Give a hint, or leave it empty to take over."
        await self.store.ask(question_id, state["incident_id"], "question", {"question": question, "stuck": True})
        await self.store.record(state["incident_id"], question_id, "system", "asked", question=question, id=question_id)
        answer = interrupt({"question": question_id})
        await self.store.record(state["incident_id"], f"answer-{question_id}", "person", "answered",
                                question=question_id, **answer)
        if not answer.get("text"):
            await self.finish(state, "handed_over", "not found", "The team used up its budget. A person has to take over.")
            return Command(goto=END)
        hint = {"role": "user", "text": f"The person on call gives you a hint: {answer['text']}"}
        return Command(update={"messages": [hint], "turn_limit": state["turn"] + 6, "tokens": -state["tokens"]},
                       goto="lead")

    # Closing

    async def close(self, state: State) -> Command:
        call = state["messages"][-1]["calls"][0]
        outcome = call["arguments"].get("outcome", "repaired")
        cause, summary = str(call["arguments"].get("cause", "")), str(call["arguments"].get("summary", ""))
        alarms = (await self.shop.health())["alarms"]
        serious = [alarm for alarm in alarms if BUSY not in alarm]
        if outcome not in ("repaired", "nothing_broken", "handed_over") or (serious and outcome != "handed_over"):
            text = f"The incident can't be closed with the outcome {outcome}, alarms still ring: {'; '.join(serious)}"
            await self.store.record(state["incident_id"], f"refused-{state['turn']}", "rules", "refused", text=text)
            return Command(update={"results": [{"id": call["id"], "text": text}]}, goto="collect")
        if self.memory and outcome != "handed_over":
            await self.remember(state, outcome, cause)
        await self.finish(state, outcome, cause, summary)
        return Command(goto=END)

    async def finish(self, state: State, outcome: str, cause: str, summary: str) -> None:
        """The status comes last: nobody goes on with an incident that is closed, not even after a crash."""
        await self.store.record(state["incident_id"], "closed", "system", "closed", outcome=outcome, cause=cause,
                                summary=summary)
        await self.store.close(state["incident_id"], outcome, cause, summary)

    async def remember(self, state: State, outcome: str, cause: str) -> None:
        """Keep what was measured to work. Nothing is remembered from incidents that stayed open."""
        repairs = state.get("repairs", [])
        if outcome == "repaired" and not repairs:
            return  # it went away by itself, so nobody knows what helps
        helped = [repair for index, repair in enumerate(repairs) if repair["worked"] or index < len(repairs) - 1]
        names = sorted({repair["repair"] for repair in helped})
        for memory_id in state["memories"]:
            memory = await self.store.row("select kind, data from memories where id = %s", memory_id)
            if memory["kind"] == "incident":
                await self.memory.rate(memory_id, state["incident_id"], memory["data"].get("repairs") == names)
        steps = " ".join(f"{number}. {repair['repair']}: {repair['text']}" for number, repair in enumerate(repairs, 1))
        text = f"Cause: {cause} " + (f"Repairs in this order: {steps}" if repairs else "No repair was needed.")
        await self.memory.save("incident", state["symptoms"], text, {"repairs": names, "outcome": outcome})
        await self.store.record(state["incident_id"], "remembered", "memory", "saved", text=text)

    # The graph

    def graph(self, checkpointer):
        specialist = StateGraph(Task, output_schema=Report)
        specialist.add_node("think", self.think, destinations=("act", END))
        specialist.add_node("act", self.act)
        specialist.add_edge(START, "think")
        specialist.add_edge("act", "think")

        graph = StateGraph(State)
        graph.add_node("open_incident", self.open_incident)
        graph.add_node("lead", self.lead, destinations=("lead", "specialist", "look", "prepare", "ask", "close",
                                                        "stuck", "collect"))
        graph.add_node("specialist", specialist.compile())
        graph.add_node("look", self.look)
        graph.add_node("collect", self.collect)
        graph.add_node("prepare", self.prepare, destinations=("approve", "repair", "collect"))
        graph.add_node("approve", self.approve, destinations=("repair", "prepare", "collect"))
        graph.add_node("repair", self.repair, destinations=("verify", "prepare", "collect"))
        graph.add_node("verify", self.verify, destinations=("collect",))
        graph.add_node("ask", self.ask, destinations=("collect",))
        graph.add_node("stuck", self.stuck, destinations=("lead", END))
        graph.add_node("close", self.close, destinations=("collect", END))
        graph.add_edge(START, "open_incident")
        graph.add_edge("open_incident", "lead")
        graph.add_edge("specialist", "collect")
        graph.add_edge("look", "collect")
        graph.add_edge("collect", "lead")
        return graph.compile(checkpointer=checkpointer)
