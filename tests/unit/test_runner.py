import asyncio
import json
from typing import override

import genai
from genai import provider
from genai.framework import chat
from genai.framework import converter
import pydantic
import pytest

from gamecrafters import sdk

_MODEL = "openai/fake-model"
_INSTRUCTIONS = {"role": "system", "content": "Be brief."}
# The usage that every fake response reports.
_USAGE = chat.CompletionUsage(
    prompt_tokens=10,
    completion_tokens=5,
    total_tokens=15,
    prompt_tokens_details=chat.PromptTokensDetails(cached_tokens=4),
)


def _answer(content):
    return chat.Message(role="assistant", content=content)


def _tool_call(call_id, name, arguments):
    return chat.ChatCompletionMessageToolCall(
        id=call_id, function=chat.Function(name=name, arguments=arguments)
    )


def _calls_tool(call_id, name, arguments):
    return chat.Message(
        role="assistant", tool_calls=[_tool_call(call_id, name, arguments)]
    )


def _picture():
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": "What is in this picture?"},
            {
                "type": "image_url",
                "image_url": {"url": "https://example.com/cat.png"},
            },
        ],
    }


class _FakeProvider(provider.Provider):
    """A provider that answers requests with its replies, in order.

    Attributes:
        replies: The messages that answer the next requests, in order.
        requests: The requests so far, as dicts of their parameters.
    """

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    @override
    def chat_completions_create(self, model, messages, **kwargs):
        self.requests.append(
            {
                "model": model,
                "messages": [
                    converter.message_to_dict(message) for message in messages
                ],
                **kwargs,
            }
        )
        message = self.replies.pop(0)
        return chat.ChatCompletion(
            id=f"fake-{len(self.requests)}",
            created=0,
            model=model,
            choices=[
                chat.Choice(
                    index=0,
                    message=message,
                    finish_reason=(
                        "tool_calls" if message.tool_calls else "stop"
                    ),
                )
            ],
            usage=_USAGE,
        )


def _runner(*replies, **options):
    """Returns a runner whose client sends "openai/..." requests to a fake.

    Args:
        *replies: The fake's replies, one per request.
        **options: The runner's keyword arguments, such as `max_turns`.

    Returns:
        A tuple (runner, fake).
    """
    fake = _FakeProvider(replies)
    client = genai.Client()
    client.providers["openai"] = fake
    return sdk.Runner(client, **options), fake


def add(a: int, b: int) -> int:
    """Adds two numbers.

    Args:
        a: The first number.
        b: The second number.
    """
    return a + b


async def multiply(a: int, b: int) -> int:
    """Multiplies two numbers.

    Args:
        a: The first number.
        b: The second number.
    """
    return a * b


class _Capital(pydantic.BaseModel):
    """A country's capital city."""

    country: str
    city: str


def test_runner_makes_a_client_by_default():
    runner = sdk.Runner()

    assert isinstance(runner.client, genai.Client)
    assert runner.max_turns == 10


def test_runner_rejects_max_turns_below_one():
    with pytest.raises(
        ValueError, match="max_turns must be at least 1, got 0."
    ):
        sdk.Runner(genai.Client(), max_turns=0)


def test_run_sends_the_instructions_and_the_input():
    runner, fake = _runner(_answer("Hello!"))
    assistant = sdk.Agent(
        name="assistant", model=_MODEL, instructions="Be brief."
    )

    runner.run(assistant, "Hi")

    assert fake.requests == [
        {
            "model": "fake-model",
            "messages": [_INSTRUCTIONS, {"role": "user", "content": "Hi"}],
        }
    ]


def test_run_without_instructions_sends_no_system_message():
    runner, fake = _runner(_answer("Hello!"))
    assistant = sdk.Agent(name="assistant", model=_MODEL)

    runner.run(assistant, "Hi")

    assert fake.requests[0]["messages"] == [{"role": "user", "content": "Hi"}]


def test_run_returns_the_answer_and_the_conversation():
    runner, _ = _runner(_answer("Hello!"))
    assistant = sdk.Agent(
        name="assistant", model=_MODEL, instructions="Be brief."
    )

    result = runner.run(assistant, "Hi")

    assert result.agent is assistant
    assert result.status == "completed"
    assert result.final_output == "Hello!"
    assert result.messages == [
        sdk.UserMessage(content="Hi"),
        sdk.AssistantMessage(content="Hello!"),
    ]
    assert result.new_messages == [sdk.AssistantMessage(content="Hello!")]
    assert [response.id for response in result.responses] == ["fake-1"]
    assert result.usage == _USAGE


def test_run_runs_the_tool_calls_until_the_model_answers():
    runner, fake = _runner(
        _calls_tool("call-1", "add", '{"a": 2, "b": 3}'),
        _answer("2 + 3 = 5"),
    )
    calculator = sdk.Agent(name="calculator", model=_MODEL, tools=[add])

    result = runner.run(calculator, "What is 2 + 3?")

    assert result.status == "completed"
    assert result.final_output == "2 + 3 = 5"
    assert result.new_messages == [
        sdk.AssistantMessage(
            tool_calls=[_tool_call("call-1", "add", '{"a": 2, "b": 3}')]
        ),
        sdk.ToolMessage(tool_call_id="call-1", name="add", content="5"),
        sdk.AssistantMessage(content="2 + 3 = 5"),
    ]
    assert fake.requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "name": "add",
        "content": "5",
    }
    tools = fake.requests[0]["tools"]
    assert [tool["function"]["name"] for tool in tools] == ["add"]
    assert [response.id for response in result.responses] == [
        "fake-1",
        "fake-2",
    ]


def test_run_adds_up_the_usage_of_its_requests():
    runner, _ = _runner(
        _calls_tool("call-1", "add", '{"a": 2, "b": 3}'),
        _answer("2 + 3 = 5"),
    )
    calculator = sdk.Agent(name="calculator", model=_MODEL, tools=[add])

    result = runner.run(calculator, "What is 2 + 3?")

    assert result.usage == chat.CompletionUsage(
        prompt_tokens=20,
        completion_tokens=10,
        total_tokens=30,
        prompt_tokens_details=chat.PromptTokensDetails(cached_tokens=8),
    )


def test_run_stops_after_max_turns():
    runner, fake = _runner(
        _calls_tool("call-1", "add", '{"a": 1, "b": 1}'),
        _calls_tool("call-2", "add", '{"a": 2, "b": 2}'),
        max_turns=2,
    )
    calculator = sdk.Agent(name="calculator", model=_MODEL, tools=[add])

    result = runner.run(calculator, "Keep adding.")

    assert result.status == "max_turns_exceeded"
    assert result.final_output is None
    assert len(fake.requests) == 2
    assert [message.role for message in result.new_messages] == [
        "assistant",
        "tool",
        "assistant",
    ]
    assert result.new_messages[-1] == sdk.AssistantMessage(
        tool_calls=[_tool_call("call-2", "add", '{"a": 2, "b": 2}')]
    )


def test_run_sends_the_model_settings():
    runner, fake = _runner(_answer('{"country": "France", "city": "Paris"}'))
    assistant = sdk.Agent(
        name="assistant",
        model=_MODEL,
        model_settings={"temperature": 0.2, "response_format": _Capital},
    )

    result = runner.run(assistant, "What is the capital of France?")

    request = fake.requests[0]
    assert request["temperature"] == 0.2
    assert request["response_format"]["type"] == "json_schema"
    assert _Capital.model_validate_json(result.final_output) == _Capital(
        country="France", city="Paris"
    )


def test_run_rejects_model_settings_that_the_runner_sets():
    runner, fake = _runner(_answer("Hello!"))
    assistant = sdk.Agent(
        name="assistant", model=_MODEL, model_settings={"max_turns": 3}
    )

    with pytest.raises(TypeError, match="max_turns"):
        runner.run(assistant, "Hi")

    assert not fake.requests


def test_run_takes_messages_in_any_form_as_input():
    runner, fake = _runner(_answer("A cat."))
    assistant = sdk.Agent(
        name="assistant", model=_MODEL, instructions="Be brief."
    )
    picture = _picture()

    result = runner.run(
        assistant,
        [
            genai.Message(role="user", content="Look."),
            sdk.UserMessage(content="Please."),
            picture,
        ],
    )

    expected_input = [
        {"role": "user", "content": "Look."},
        {"role": "user", "content": "Please."},
        _picture(),
    ]
    assert fake.requests[0]["messages"] == [_INSTRUCTIONS, *expected_input]
    picture["content"][1]["image_url"]["url"] = "https://example.com/dog.png"
    assert [
        message.model_dump(exclude_none=True) for message in result.messages[:3]
    ] == expected_input


def test_run_rejects_input_that_is_not_a_message():
    runner, fake = _runner(_answer("Hello!"))
    assistant = sdk.Agent(name="assistant", model=_MODEL)

    with pytest.raises(pydantic.ValidationError, match="robot"):
        runner.run(assistant, [{"role": "robot", "content": "Beep."}])

    assert not fake.requests


def test_run_result_is_frozen():
    runner, _ = _runner(_answer("Hello!"))
    assistant = sdk.Agent(name="assistant", model=_MODEL)

    result = runner.run(assistant, "Hi")

    with pytest.raises(pydantic.ValidationError, match="frozen"):
        result.status = "max_turns_exceeded"


def test_run_result_serializes_without_its_agent():
    runner, _ = _runner(_answer("Hello!"))
    assistant = sdk.Agent(name="assistant", model=_MODEL, tools=[add])

    result = runner.run(assistant, "Hi")
    data = json.loads(result.model_dump_json())

    assert sorted(data) == [
        "final_output",
        "messages",
        "metadata",
        "new_messages",
        "parent_run_id",
        "pending_tool_calls",
        "responses",
        "run_id",
        "session_revision",
        "status",
        "steps",
        "tags",
        "trace_id",
        "usage",
    ]
    adapter = pydantic.TypeAdapter(list[sdk.Message])
    assert adapter.validate_python(data["messages"]) == result.messages


def test_run_continues_from_the_messages_of_a_result():
    runner, fake = _runner(_answer("Hello, Ada!"), _answer("You are Ada."))
    assistant = sdk.Agent(
        name="assistant", model=_MODEL, instructions="Be brief."
    )

    first = runner.run(assistant, "My name is Ada.")
    runner.run(
        assistant,
        [*first.messages, sdk.UserMessage(content="What is my name?")],
    )

    assert fake.requests[1]["messages"] == [
        _INSTRUCTIONS,
        {"role": "user", "content": "My name is Ada."},
        {"role": "assistant", "content": "Hello, Ada!"},
        {"role": "user", "content": "What is my name?"},
    ]


def test_run_continues_the_conversation_of_a_session():
    runner, fake = _runner(_answer("Hello, Ada!"), _answer("You are Ada."))
    assistant = sdk.Agent(
        name="assistant", model=_MODEL, instructions="Be brief."
    )
    session = sdk.Session()

    runner.run(assistant, "My name is Ada.", session=session)
    result = runner.run(assistant, "What is my name?", session=session)

    assert fake.requests[1]["messages"] == [
        _INSTRUCTIONS,
        {"role": "user", "content": "My name is Ada."},
        {"role": "assistant", "content": "Hello, Ada!"},
        {"role": "user", "content": "What is my name?"},
    ]
    assert result.messages == [
        sdk.UserMessage(content="My name is Ada."),
        sdk.AssistantMessage(content="Hello, Ada!"),
        sdk.UserMessage(content="What is my name?"),
        sdk.AssistantMessage(content="You are Ada."),
    ]
    assert session.get_messages() == result.messages


def test_run_keeps_tool_calls_that_did_not_run_out_of_the_session():
    runner, _ = _runner(
        _calls_tool("call-1", "add", '{"a": 1, "b": 1}'),
        _calls_tool("call-2", "add", '{"a": 2, "b": 2}'),
        max_turns=2,
    )
    calculator = sdk.Agent(name="calculator", model=_MODEL, tools=[add])
    session = sdk.Session()

    result = runner.run(calculator, "Keep adding.", session=session)

    assert result.status == "max_turns_exceeded"
    assert session.get_messages() == result.messages[:-1]


def test_run_that_fails_leaves_the_session_as_it_was():
    runner, _ = _runner(_calls_tool("call-1", "subtract", '{"a": 3, "b": 2}'))
    calculator = sdk.Agent(name="calculator", model=_MODEL, tools=[add])
    conversation = [
        sdk.UserMessage(content="Hi"),
        sdk.AssistantMessage(content="Hello!"),
    ]
    session = sdk.Session(conversation)

    with pytest.raises(ValueError, match="Cannot run tool 'subtract'"):
        runner.run(calculator, "What is 3 - 2?", session=session)

    assert session.get_messages() == conversation


def test_arun_runs_the_tool_calls_until_the_model_answers():
    runner, fake = _runner(
        _calls_tool("call-1", "multiply", '{"a": 2, "b": 3}'),
        _answer("2 x 3 = 6"),
    )
    calculator = sdk.Agent(name="calculator", model=_MODEL, tools=[multiply])
    session = sdk.Session()

    result = asyncio.run(
        runner.arun(calculator, "What is 2 x 3?", session=session)
    )

    assert result.status == "completed"
    assert result.final_output == "2 x 3 = 6"
    assert fake.requests[1]["messages"][-1]["content"] == "6"
    assert session.get_messages() == result.messages
