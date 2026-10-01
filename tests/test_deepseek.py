import asyncio
import httpx2
import json
import pytest
from openai.types.chat import ChatCompletion
from pydantic import BaseModel
from typing import Any
from agents import Agent, AssistantMessage, PydanticOutputParser, SystemMessage, TokenUsage, ToolCall, ToolMessage, UserMessage, tool
from agents.agents import PROVIDERS
from agents.deepseek import LLM, ToolOutputParser, convert_messages, convert_tool, convert_usage

@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

class Sum(BaseModel):
    total: int

TOOL_CALL = {
    "id": "call-1",
    "type": "function",
    "function": {"name": "add", "arguments": '{"a": 1, "b": 2}'},
}

USAGE = {
    "completion_tokens": 10,
    "prompt_tokens": 16,
    "total_tokens": 26,
    "prompt_tokens_details": {"cached_tokens": 4},
    "prompt_cache_hit_tokens": 4,
    "prompt_cache_miss_tokens": 12,
}

# A chat completion shaped the way DeepSeek documents it, reasoning and cache counts included
def build_completion(message: dict[str, Any], usage: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "deepseek-flash",
        "choices": [{
            "index": 0,
            "finish_reason": "tool_calls" if "tool_calls" in message else "stop",
            "message": {"role": "assistant", **message},
        }],
        "usage": usage,
    }

# Stands in for the DeepSeek API behind the OpenAI client, so the tests stay offline while
# DeepSeek's own fields still go through the client's request and response handling
class StubServer:
    def __init__(self, *completions: dict[str, Any]):
        self.completions = list(completions)
        self.requests: list[httpx2.Request] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(200, json=self.completions[len(self.requests) - 1])

    def payload(self, index: int = 0) -> dict[str, Any]:
        return json.loads(self.requests[index].content)

def connect(llm: LLM, server: StubServer) -> LLM:
    llm.client = llm.client.copy(http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(server.handle)))

    return llm

def build_llm(server: StubServer) -> LLM:
    return connect(LLM(model="deepseek-flash", tools=[add], api_key="test-key"), server)

def test_convert_tool_builds_function_schema():
    assert convert_tool(add) == {
        "type": "function",
        "function": {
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

def test_convert_messages_hands_the_reasoning_back_with_tool_calls():
    _, converted = convert_messages([
        AssistantMessage(content="", reasoning_content="add them first", tool_calls=[
            ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
        ]),
        ToolMessage(content="3", tool_call_id="call-1", name="add"),
        AssistantMessage(content="3"),
    ])

    assert converted == [
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "add them first",
            "tool_calls": [{
                "id": "call-1",
                "type": "function",
                "function": {"name": "add", "arguments": json.dumps({"a": 1, "b": 2})},
            }],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "3"},
        {"role": "assistant", "content": "3"},
    ]

def test_tool_output_parser_normalises_tool_calls():
    response = ChatCompletion.model_validate(build_completion({"content": "", "tool_calls": [TOOL_CALL]}))

    assert ToolOutputParser().parse(response) == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]

def test_convert_usage_keeps_cache_hits_within_the_input():
    response = ChatCompletion.model_validate(build_completion({"content": "3"}, USAGE))

    assert convert_usage(response) == TokenUsage(
        input_tokens=16,
        cached_tokens=4,
        output_tokens=10,
        total_tokens=26,
    )

def test_invoke_builds_payload_and_returns_assistant_message():
    server = StubServer(build_completion({
        "content": "3",
        "reasoning_content": "1 plus 2 is 3",
        "tool_calls": [TOOL_CALL],
    }, USAGE))
    llm = build_llm(server)

    message = asyncio.run(llm.invoke([
        SystemMessage(content="be terse"),
        UserMessage(content="add 1 and 2"),
    ]))

    payload = server.payload()

    assert payload["model"] == "deepseek-flash"
    assert payload["temperature"] == 0.0
    assert payload["messages"] == [
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "add 1 and 2"},
    ]
    assert payload["tools"] == [convert_tool(add)]
    assert payload["tool_choice"] == "auto"
    assert "response_format" not in payload

    assert isinstance(message, AssistantMessage)
    assert message.content == "3"
    assert message.reasoning_content == "1 plus 2 is 3"
    assert message.tool_calls == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]
    assert message.usage == TokenUsage(input_tokens=16, cached_tokens=4, output_tokens=10, total_tokens=26)

def test_invoke_asks_for_json_that_matches_the_response_format():
    server = StubServer(build_completion({"content": '{"total": 3}'}))
    llm = build_llm(server)

    message = asyncio.run(llm.invoke("add 1 and 2", response_format=Sum))

    payload = server.payload()

    assert payload["response_format"] == {"type": "json_object"}

    # JSON Output needs the prompt itself to ask for JSON and to show the shape it wants
    instructions = payload["messages"][0]
    assert instructions["role"] == "system"
    assert "JSON" in instructions["content"]
    assert json.dumps(Sum.model_json_schema()) in instructions["content"]

    assert PydanticOutputParser(model=Sum).parse(message) == Sum(total=3)

def test_llm_reads_deepseek_settings_rather_than_openai_ones(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)

    # The OpenAI client would otherwise hand the OpenAI key to DeepSeek
    with pytest.raises(ValueError):
        LLM(model="deepseek-flash")

    server = StubServer(build_completion({"content": "hi"}), build_completion({"content": "hi"}))

    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-key")
    asyncio.run(connect(LLM(model="deepseek-flash"), server).invoke("hello"))

    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://deepseek.example/v1")
    asyncio.run(connect(LLM(model="deepseek-flash"), server).invoke("hello"))

    assert [str(request.url) for request in server.requests] == [
        "https://api.deepseek.com/chat/completions",
        "https://deepseek.example/v1/chat/completions",
    ]
    assert all(request.headers["authorization"] == "Bearer deepseek-key" for request in server.requests)

def test_agent_hands_the_reasoning_back_after_a_tool_call(monkeypatch):
    server = StubServer(
        build_completion({"content": "", "reasoning_content": "add them first", "tool_calls": [TOOL_CALL]}),
        build_completion({"content": "3", "reasoning_content": "the tool says 3"}),
    )

    # The agent builds a fresh LLM for every call, so each one is pointed at the stub
    def build(**kwargs: Any) -> LLM:
        return connect(LLM(**kwargs), server)

    monkeypatch.setitem(PROVIDERS, "deepseek", build)

    agent = Agent(name="test", model="deepseek/deepseek-flash", instructions="be terse", tools=[add], api_key="test-key")
    state = asyncio.run(agent.invoke("add 1 and 2"))

    # Thinking mode rejects a request carrying tools unless the earlier reasoning comes back
    assert server.payload(1)["messages"] == [
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "add 1 and 2"},
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "add them first",
            "tool_calls": [TOOL_CALL],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": json.dumps("3")},
    ]

    assert state.messages[-1].content == "3"
    assert state.messages[-1].reasoning_content == "the tool says 3"
