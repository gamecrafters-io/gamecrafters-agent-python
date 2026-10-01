import asyncio
import json
from typing import Any
from agents import AssistantMessage, SystemMessage, ToolCall, ToolMessage, UserMessage, tool
from agents.openai import LLM, ToolOutputParser, convert_messages, convert_tool

@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

# Stand-ins for the Responses API objects, so the tests stay offline
class StubFunctionCall:
    def __init__(self, call_id: str, name: str, arguments: str):
        self.type = "function_call"
        self.call_id = call_id
        self.name = name
        self.arguments = arguments

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "type": self.type,
            "call_id": self.call_id,
            "name": self.name,
            "arguments": self.arguments,
        }

class StubResponse:
    def __init__(self, output_text: str, output: list[Any]):
        self.output_text = output_text
        self.output = output

class StubResponses:
    def __init__(self, response: StubResponse):
        self.response = response
        self.payload = None

    async def create(self, **payload: Any) -> StubResponse:
        self.payload = payload
        return self.response

class StubClient:
    def __init__(self, response: StubResponse):
        self.responses = StubResponses(response)

def build_llm(response: StubResponse) -> LLM:
    llm = LLM(model="gpt-5", tools=[add], api_key="test-key")
    llm.client = StubClient(response)

    return llm

def test_convert_tool_builds_function_schema():
    assert convert_tool(add) == {
        "type": "function",
        "name": "add",
        "description": "Add two numbers.",
        "parameters": {
            "type": "object",
            "properties": {
                "a": {"type": "integer"},
                "b": {"type": "integer"},
            },
            "required": ["a", "b"],
            "additionalProperties": False,
        },
        "strict": False,
    }

def test_convert_messages_collects_instructions():
    instructions, converted = convert_messages([
        SystemMessage(content="be terse"),
        SystemMessage(content="be precise"),
        UserMessage(content="add 1 and 2"),
    ])

    assert instructions == "be terse\n\nbe precise"
    assert converted == [{"role": "user", "content": "add 1 and 2"}]

def test_convert_messages_round_trips_tool_calls():
    _, converted = convert_messages([
        AssistantMessage(content="calling", tool_calls=[
            ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
        ]),
        ToolMessage(content="3", tool_call_id="call-1", name="add"),
    ])

    assert converted == [
        {"role": "assistant", "content": "calling"},
        {
            "type": "function_call",
            "call_id": "call-1",
            "name": "add",
            "arguments": json.dumps({"a": 1, "b": 2}),
        },
        {"type": "function_call_output", "call_id": "call-1", "output": "3"},
    ]

def test_tool_output_parser_normalises_function_calls():
    response = StubResponse("", [
        StubFunctionCall("call-1", "add", '{"a": 1, "b": 2}'),
    ])

    assert ToolOutputParser().parse(response) == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]

def test_invoke_builds_payload_and_returns_assistant_message():
    llm = build_llm(StubResponse("3", [StubFunctionCall("call-1", "add", '{"a": 1, "b": 2}')]))

    message = asyncio.run(llm.invoke([
        SystemMessage(content="be terse"),
        UserMessage(content="add 1 and 2"),
    ]))

    payload = llm.client.responses.payload

    assert payload["model"] == "gpt-5"
    assert payload["temperature"] == 0.0
    assert payload["instructions"] == "be terse"
    assert payload["input"] == [{"role": "user", "content": "add 1 and 2"}]
    assert payload["tools"] == [convert_tool(add)]
    assert payload["tool_choice"] == "auto"

    assert isinstance(message, AssistantMessage)
    assert message.content == "3"
    assert message.tool_calls == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]
