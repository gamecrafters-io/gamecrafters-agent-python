import asyncio
import httpx
import json
import pytest
from google import genai
from google.genai.interactions import Interaction
from pydantic import BaseModel
from typing import Any
from agents import Agent, AssistantMessage, PydanticOutputParser, SystemMessage, TokenUsage, ToolCall, ToolMessage, UserMessage, tool
from agents.google import LLM, ToolOutputParser, convert_messages, convert_tool, convert_usage

@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

class Sum(BaseModel):
    total: int

THOUGHT = {"type": "thought", "signature": "c2lnbmF0dXJl"}

FUNCTION_CALL = {
    "type": "function_call",
    "id": "call-1",
    "name": "add",
    "arguments": {"a": 1, "b": 2},
}

USAGE = {
    "total_input_tokens": 16,
    "total_cached_tokens": 4,
    "total_output_tokens": 10,
    "total_thought_tokens": 20,
    "total_tokens": 46,
}

def model_output(text: str) -> dict[str, Any]:
    return {"type": "model_output", "content": [{"type": "text", "text": text}]}

def function_result(text: str) -> dict[str, Any]:
    return {"type": "function_result", "call_id": "call-1", "name": "add", "result": [{"type": "text", "text": text}]}

# An interaction shaped the way Gemini documents it, thought steps and their signatures included
def build_interaction(steps: list[dict[str, Any]], usage: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": "v1_interaction",
        "object": "interaction",
        "status": "requires_action" if FUNCTION_CALL in steps else "completed",
        "model": "gemini-3.8-flash",
        "steps": steps,
        "usage": usage,
    }

# Stands in for the Gemini API behind the genai client, so the tests stay offline while Gemini's
# own fields still go through the client's request and response handling
class StubServer:
    def __init__(self, *interactions: dict[str, Any]):
        self.interactions = list(interactions)
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json=self.interactions[len(self.requests) - 1])

    def payload(self, index: int = 0) -> dict[str, Any]:
        return json.loads(self.requests[index].content)

# The LLM builds its own client, so every client is handed the stub as its transport and keeps
# the key, base URL and timeout the LLM gave it
def connect(monkeypatch: pytest.MonkeyPatch, server: StubServer) -> None:
    build = genai.Client

    def client(**kwargs: Any) -> genai.Client:
        transport = httpx.MockTransport(server.handle)
        kwargs["http_options"] = kwargs["http_options"].model_copy(
            update={"httpx_async_client": httpx.AsyncClient(transport=transport)},
        )

        return build(**kwargs)

    monkeypatch.setattr(genai, "Client", client)

def build_llm(monkeypatch: pytest.MonkeyPatch, server: StubServer) -> LLM:
    connect(monkeypatch, server)

    return LLM(model="gemini-3.8-flash", tools=[add], api_key="test-key")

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
    }

def test_convert_messages_collects_instructions():
    instructions, converted = convert_messages([
        SystemMessage(content="be terse"),
        SystemMessage(content="be precise"),
        UserMessage(content="add 1 and 2"),
    ])

    assert instructions == "be terse\n\nbe precise"
    assert converted == [{"type": "user_input", "content": [{"type": "text", "text": "add 1 and 2"}]}]

def test_convert_messages_replays_the_steps_a_reply_came_as():
    _, converted = convert_messages([
        AssistantMessage(content="", steps=[THOUGHT, FUNCTION_CALL], tool_calls=[
            ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
        ]),
        ToolMessage(content="3", tool_call_id="call-1", name="add"),
    ])

    assert converted == [THOUGHT, FUNCTION_CALL, function_result("3")]

def test_convert_messages_rebuilds_replies_that_carry_no_steps():
    # A history kept elsewhere as text has no steps to replay, so its replies are rebuilt
    _, converted = convert_messages([
        AssistantMessage(content="calling", tool_calls=[
            ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
        ]),
        ToolMessage(content="3", tool_call_id="call-1", name="add"),
        AssistantMessage(content="3"),
    ])

    assert converted == [model_output("calling"), FUNCTION_CALL, function_result("3"), model_output("3")]

def test_tool_output_parser_normalises_function_calls():
    response = Interaction.model_validate(build_interaction([THOUGHT, FUNCTION_CALL]))

    assert ToolOutputParser().parse(response) == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]

def test_convert_usage_counts_the_thoughts_as_output():
    response = Interaction.model_validate(build_interaction([THOUGHT, model_output("3")], USAGE))

    assert convert_usage(response) == TokenUsage(
        input_tokens=16,
        cached_tokens=4,
        output_tokens=30,
        total_tokens=46,
    )

def test_invoke_builds_payload_and_returns_assistant_message(monkeypatch):
    server = StubServer(build_interaction([THOUGHT, model_output("3"), FUNCTION_CALL], USAGE))
    llm = build_llm(monkeypatch, server)

    message = asyncio.run(llm.invoke([
        SystemMessage(content="be terse"),
        UserMessage(content="add 1 and 2"),
    ]))

    payload = server.payload()

    assert payload["model"] == "gemini-3.8-flash"
    assert payload["store"] is False
    assert payload["system_instruction"] == "be terse"
    assert payload["input"] == [{"type": "user_input", "content": [{"type": "text", "text": "add 1 and 2"}]}]
    assert payload["tools"] == [convert_tool(add)]
    assert payload["generation_config"] == {"tool_choice": "auto"}
    assert "response_format" not in payload

    # Sampling parameters are deprecated for current Gemini models
    assert "temperature" not in payload
    assert "temperature" not in payload["generation_config"]

    assert isinstance(message, AssistantMessage)
    assert message.content == "3"
    assert message.steps == [THOUGHT, model_output("3"), FUNCTION_CALL]
    assert message.tool_calls == [
        ToolCall(tool_call_id="call-1", function_name="add", args={"a": 1, "b": 2}),
    ]
    assert message.usage == TokenUsage(input_tokens=16, cached_tokens=4, output_tokens=30, total_tokens=46)

def test_invoke_asks_for_json_that_matches_the_response_format(monkeypatch):
    server = StubServer(build_interaction([THOUGHT, model_output('{"total": 3}')]))
    llm = build_llm(monkeypatch, server)

    message = asyncio.run(llm.invoke("add 1 and 2", response_format=Sum))

    assert server.payload()["response_format"] == {
        "type": "text",
        "mime_type": "application/json",
        "schema": Sum.model_json_schema(),
    }

    assert PydanticOutputParser(model=Sum).parse(message) == Sum(total=3)

def test_llm_hands_its_settings_to_the_client(monkeypatch):
    for name in ("GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE"):
        monkeypatch.delenv(name, raising=False)

    server = StubServer(build_interaction([model_output("hi")]), build_interaction([model_output("hi")]))
    connect(monkeypatch, server)

    # Left unset, the key comes from the client's own environment
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    asyncio.run(LLM(model="gemini-3.8-flash").invoke("hello"))
    asyncio.run(LLM(model="gemini-3.8-flash", base_url="https://gemini.example/", api_key="test-key").invoke("hello"))

    assert [str(request.url) for request in server.requests] == [
        "https://generativelanguage.googleapis.com/v1beta/interactions",
        "https://gemini.example/v1beta/interactions",
    ]
    assert [request.headers["x-goog-api-key"] for request in server.requests] == ["gemini-key", "test-key"]

    # The hour the other providers allow, which the client takes in milliseconds
    assert all(request.extensions["timeout"]["read"] == 3600.0 for request in server.requests)

def test_agent_replays_the_steps_after_a_tool_call(monkeypatch):
    server = StubServer(
        build_interaction([THOUGHT, FUNCTION_CALL]),
        build_interaction([{"type": "thought", "signature": "YW5zd2Vy"}, model_output("3")]),
    )

    # The agent builds a fresh LLM for every call, and each one reaches the stub
    connect(monkeypatch, server)

    agent = Agent(name="test", model="google/gemini-3.8-flash", instructions="be terse", tools=[add], api_key="test-key")
    state = asyncio.run(agent.invoke("add 1 and 2"))

    # Nothing is stored on Google's side, so the earlier reply goes back step for step, signature included
    assert server.payload(1)["system_instruction"] == "be terse"
    assert server.payload(1)["input"] == [
        {"type": "user_input", "content": [{"type": "text", "text": "add 1 and 2"}]},
        THOUGHT,
        FUNCTION_CALL,
        function_result(json.dumps("3")),
    ]

    assert state.messages[-1].content == "3"
    assert state.messages[-1].steps == [{"type": "thought", "signature": "YW5zd2Vy"}, model_output("3")]
