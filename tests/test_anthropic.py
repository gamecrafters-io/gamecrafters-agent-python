import asyncio
from typing import Any
from agents import AssistantMessage, SystemMessage, ToolCall, ToolMessage, UserMessage, tool
from agents.anthropic import LLM, ToolOutputParser, convert_messages, convert_tool

@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

# Stand-ins for the Messages API objects, so the tests stay offline
class StubTextBlock:
    def __init__(self, text: str):
        self.type = "text"
        self.text = text

class StubToolUseBlock:
    def __init__(self, id: str, name: str, input: dict[str, Any]):
        self.type = "tool_use"
        self.id = id
        self.name = name
        self.input = input

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.id,
            "name": self.name,
            "input": self.input,
        }

class StubResponse:
    def __init__(self, content: list[Any]):
        self.content = content

class StubMessages:
    def __init__(self, response: StubResponse):
        self.response = response
        self.payload = None

    async def create(self, **payload: Any) -> StubResponse:
        self.payload = payload
        return self.response

class StubClient:
    def __init__(self, response: StubResponse):
        self.messages = StubMessages(response)

def build_llm(response: StubResponse) -> LLM:
    llm = LLM(model="claude-opus-5", tools=[add], api_key="test-key")
    llm.client = StubClient(response)

    return llm

def test_convert_tool_builds_input_schema():
    assert convert_tool(add) == {
        "name": "add",
        "description": "Add two numbers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "a": {"type": "integer"},
                "b": {"type": "integer"},
            },
            "required": ["a", "b"],
            "additionalProperties": False,
        },
    }

def test_convert_messages_collects_instructions():
    instructions, converted = convert_messages([
        SystemMessage(content="be terse"),
        SystemMessage(content="be precise"),
        UserMessage(content="add 1 and 2"),
    ])

    assert instructions == "be terse\n\nbe precise"
    assert converted == [{"role": "user", "content": "add 1 and 2"}]

def test_convert_messages_merges_parallel_tool_results():
    _, converted = convert_messages([
        UserMessage(content="add some numbers"),
        AssistantMessage(content="calling", tool_calls=[
            ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
            ToolCall(tool_call_id="call-2", function_name="add", args={"a": 3, "b": 4}),
        ]),
        ToolMessage(content="3", tool_call_id="call-1", name="add"),
        ToolMessage(content="7", tool_call_id="call-2", name="add"),
    ])

    assert converted == [
        {"role": "user", "content": "add some numbers"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "calling"},
                {"type": "tool_use", "id": "call-1", "name": "add", "input": {"a": 1, "b": 2}},
                {"type": "tool_use", "id": "call-2", "name": "add", "input": {"a": 3, "b": 4}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "call-1", "content": "3"},
                {"type": "tool_result", "tool_use_id": "call-2", "content": "7"},
            ],
        },
    ]

    # The Messages API requires the roles to alternate
    roles = [message["role"] for message in converted]
    assert all(role != following for role, following in zip(roles, roles[1:], strict=False))

def test_tool_output_parser_normalises_tool_use_blocks():
    response = StubResponse([
        StubTextBlock("calling"),
        StubToolUseBlock("call-1", "add", {"a": 1, "b": 2}),
    ])

    assert ToolOutputParser().parse(response) == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]

def test_invoke_builds_payload_and_returns_assistant_message():
    llm = build_llm(StubResponse([
        StubTextBlock("3"),
        StubToolUseBlock("call-1", "add", {"a": 1, "b": 2}),
    ]))

    message = asyncio.run(llm.invoke([
        SystemMessage(content="be terse"),
        UserMessage(content="add 1 and 2"),
    ]))

    payload = llm.client.messages.payload

    assert payload["model"] == "claude-opus-5"
    assert payload["max_tokens"] == 16000
    assert payload["system"] == "be terse"
    assert payload["messages"] == [{"role": "user", "content": "add 1 and 2"}]
    assert payload["tools"] == [convert_tool(add)]
    assert payload["tool_choice"] == {"type": "auto"}

    # Sampling parameters are rejected by current Claude models
    assert "temperature" not in payload

    assert isinstance(message, AssistantMessage)
    assert message.content == "3"
    assert message.tool_calls == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]
