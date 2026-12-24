"""One small interface to every language model.

Conversations are stored in a neutral form, so an incident can be continued after a crash:
    {"role": "user", "text": ...}
    {"role": "assistant", "text": ..., "calls": [{"id", "name", "arguments"}], "raw": what the provider sent}
    {"role": "tool", "id": ..., "text": ...}
"""

import json
import os
import re
from dataclasses import dataclass, field

MAX_OUTPUT = 8000


@dataclass
class Reply:
    text: str
    calls: list[dict] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    raw: list | None = None

    def message(self) -> dict:
        message = {"role": "assistant", "text": self.text, "calls": self.calls}
        return {**message, "raw": self.raw} if self.raw else message


class Model:
    client: object

    async def close(self) -> None:
        await self.client.close()


class AnthropicModel(Model):
    """Claude. Its thinking blocks have to be sent back unchanged, that is what raw is for."""

    def __init__(self, name: str):
        import anthropic
        self.name, self.client = name, anthropic.AsyncAnthropic()

    @staticmethod
    def convert(messages: list[dict]) -> list[dict]:
        converted = []
        for message in messages:
            if message["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": message["id"], "content": message["text"]}
                # All results of one turn belong into one message.
                if converted[-1]["role"] == "user" and isinstance(converted[-1]["content"], list):
                    converted[-1]["content"].append(block)
                else:
                    converted.append({"role": "user", "content": [block]})
            elif message["role"] == "assistant":
                blocks = [{"type": "text", "text": message["text"]}] if message["text"] else []
                blocks += [{"type": "tool_use", "id": call["id"], "name": call["name"], "input": call["arguments"]}
                           for call in message["calls"]]
                converted.append({"role": "assistant", "content": message.get("raw") or blocks})
            else:
                converted.append({"role": "user", "content": message["text"]})
        return converted

    async def reply(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        answer = await self.client.beta.messages.create(
            model=self.name, max_tokens=MAX_OUTPUT, system=system, messages=self.convert(messages),
            tools=[{"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}
                   for tool in tools],
            output_config={"effort": "medium"}, cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        text = "".join(block.text for block in answer.content if block.type == "text")
        # Calls of an answer that was cut off or refused must not run.
        calls = [{"id": block.id, "name": block.name, "arguments": block.input} for block in answer.content
                 if block.type == "tool_use"] if answer.stop_reason == "tool_use" else []
        raw = [block.model_dump(mode="json", exclude_none=True) for block in answer.content]
        usage = answer.usage
        tokens_in = usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
        finished = answer.stop_reason in ("tool_use", "end_turn")
        return Reply(text or ("" if calls else f"(stopped: {answer.stop_reason})"), calls, tokens_in,
                     usage.output_tokens, raw if finished else None)


class OpenAIModel(Model):
    """GPT, and every server that speaks the same language: llama.cpp, Ollama, vLLM."""

    def __init__(self, name: str, address: str | None = None):
        import openai
        self.name = name
        key = os.environ.get("NIGHTSHIFT_LOCAL_KEY", "none") if address else None
        self.client = openai.AsyncOpenAI(base_url=address, api_key=key, timeout=1200)
        self.options = json.loads(os.environ.get("NIGHTSHIFT_MODEL_OPTIONS", "{}")) if address else {}

    @staticmethod
    def convert(system: str, messages: list[dict]) -> list[dict]:
        converted = [{"role": "system", "content": system}]
        for message in messages:
            if message["role"] == "tool":
                converted.append({"role": "tool", "tool_call_id": message["id"], "content": message["text"]})
            elif message["role"] == "assistant":
                answer = {"role": "assistant", "content": message["text"]}
                if message["calls"]:
                    answer["tool_calls"] = [
                        {"id": call["id"], "type": "function",
                         "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])}}
                        for call in message["calls"]]
                converted.append(answer)
            else:
                converted.append({"role": "user", "content": message["text"]})
        return converted

    async def reply(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        answer = await self.client.chat.completions.create(
            model=self.name, messages=self.convert(system, messages), max_completion_tokens=MAX_OUTPUT,
            tools=[{"type": "function", "function": tool} for tool in tools], extra_body=self.options)
        choice, reason = answer.choices[0].message, answer.choices[0].finish_reason
        # Calls of an answer that was cut off must not run.
        calls = [{"id": call.id, "name": call.function.name, "arguments": read_arguments(call.function.arguments)}
                 for call in choice.tool_calls or []] if reason not in ("length", "content_filter") else []
        text = re.sub(r"<think>.*?</think>", "", choice.content or "", flags=re.DOTALL).strip()
        if not text and not calls:
            text = f"(stopped: {reason})"
        usage = answer.usage  # some servers don't count
        return Reply(text, calls, usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0)


def read_arguments(text: str) -> dict:
    """Small models sometimes send broken JSON. The tool then says what is missing."""
    try:
        arguments = json.loads(text or "{}")
        return arguments if isinstance(arguments, dict) else {"value": arguments}
    except json.JSONDecodeError:
        return {"unreadable": text[:200]}


def connect(name: str):
    """Turn a name like anthropic:claude-opus-5-6 or local:qwen@http://localhost:8080/v1 into a model."""
    provider, _, rest = name.partition(":")
    model, _, address = rest.partition("@")
    if provider == "anthropic":
        return AnthropicModel(model)
    if provider in ("openai", "local"):
        return OpenAIModel(model, address or None)
    raise ValueError(f"unknown provider in {name}, use anthropic:, openai: or local:")
