"""Conversations have to arrive at each provider in the form it expects. No network needed."""

import asyncio
from types import SimpleNamespace as Thing

from agents.models import AnthropicModel, OpenAIModel, connect, read_arguments

TALK = [
    {"role": "user", "text": "An alarm rings."},
    {"role": "assistant", "text": "I look.", "calls": [{"id": "a", "name": "read_logs", "arguments": {"service": "payments"}},
                                                       {"id": "b", "name": "recent_changes", "arguments": {}}]},
    {"role": "tool", "id": "a", "text": "errors"},
    {"role": "tool", "id": "b", "text": "v42"},
]


def test_claude_gets_all_results_of_a_turn_in_one_message():
    talk = AnthropicModel.convert(TALK)
    assert [message["role"] for message in talk] == ["user", "assistant", "user"]
    assert [block["tool_use_id"] for block in talk[2]["content"]] == ["a", "b"]


def test_claude_gets_its_own_blocks_back_unchanged():
    raw = [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": "I look."}]
    assert AnthropicModel.convert([{**TALK[1], "raw": raw}])[0]["content"] == raw


def test_openai_gets_one_message_for_each_result():
    talk = OpenAIModel.convert("You lead.", TALK)
    assert [message["role"] for message in talk] == ["system", "user", "assistant", "tool", "tool"]
    assert talk[2]["tool_calls"][0]["function"] == {"name": "read_logs", "arguments": '{"service": "payments"}'}


def test_calls_of_an_answer_that_was_cut_off_do_not_run():
    call = Thing(type="tool_use", id="a", name="restart_service", input={}, model_dump=lambda **_: {})
    usage = Thing(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=None)

    def reply(reason: str):
        async def create(**_):
            return Thing(content=[call], stop_reason=reason, usage=usage)
        model = AnthropicModel.__new__(AnthropicModel)
        model.name, model.client = "claude", Thing(beta=Thing(messages=Thing(create=create)))
        return asyncio.run(model.reply("", [], []))
    assert len(reply("tool_use").calls) == 1
    assert reply("max_tokens").calls == [] and reply("refusal").calls == []


def test_broken_arguments_of_small_models():
    assert read_arguments('{"service": "pay') == {"unreadable": '{"service": "pay'}
    assert read_arguments("") == {} and read_arguments("[1]") == {"value": [1]}


def test_names_of_models():
    model = connect("local:qwen3.5:9b@http://localhost:8090/v1")
    assert model.name == "qwen3.5:9b" and str(model.client.base_url).startswith("http://localhost:8090")


def test_gpt_calls_of_an_answer_that_was_cut_off_do_not_run():
    call = Thing(id="a", function=Thing(name="restart_service", arguments='{"service": "payments"}'))

    def reply(reason: str, usage=Thing(prompt_tokens=1, completion_tokens=1)):
        async def create(**_):
            return Thing(choices=[Thing(message=Thing(content="", tool_calls=[call]), finish_reason=reason)], usage=usage)
        model = OpenAIModel.__new__(OpenAIModel)
        model.name, model.options, model.client = "gpt", {}, Thing(chat=Thing(completions=Thing(create=create)))
        return asyncio.run(model.reply("", [], []))
    assert len(reply("tool_calls").calls) == 1 and len(reply("stop").calls) == 1  # some servers say stop
    assert reply("length").calls == [] and "length" in reply("length").text
    assert reply("tool_calls", usage=None).tokens_in == 0  # some servers don't count
