import asyncio
import pytest
from typing import Any
from agents import Agent, AssistantMessage, SessionNotFoundError, ShortTermMemory, SystemMessage, UserMessage
from agents.agents import PROVIDERS

def test_default_session_exists_on_creation():
    memory = ShortTermMemory()

    assert memory.get_all_sessions() == ["default"]
    assert memory.get_all_objects() == []
    assert memory.get_last_object() is None

def test_create_session_reports_whether_it_was_new():
    memory = ShortTermMemory()

    assert memory.create_session("chat") is True
    assert memory.create_session("chat") is False
    assert memory.get_all_sessions() == ["default", "chat"]

def test_delete_session_refuses_the_default():
    memory = ShortTermMemory()
    memory.create_session("chat")

    assert memory.delete_session("chat") is True
    assert memory.delete_session("chat") is False

    with pytest.raises(ValueError):
        memory.delete_session("default")

def test_sessions_keep_separate_histories():
    memory = ShortTermMemory()
    memory.create_session("chat")
    memory.push("a")
    memory.push("b", "chat")

    assert memory.get_all_objects() == ["a"]
    assert memory.get_all_objects("chat") == ["b"]

def test_unknown_session_raises():
    memory = ShortTermMemory()

    with pytest.raises(SessionNotFoundError):
        memory.push("a", "missing")

    with pytest.raises(SessionNotFoundError):
        memory.get_all_objects("missing")

def test_stored_objects_are_copied():
    memory = ShortTermMemory()
    stored = ["original"]
    memory.push(stored)

    stored.append("mutated after adding")

    assert memory.get_all_objects() == [["original"]]

def test_pop_returns_and_removes_the_last_object():
    memory = ShortTermMemory()
    memory.push("a")
    memory.push("b")

    assert memory.pop() == "b"
    assert memory.get_all_objects() == ["a"]
    assert memory.pop() == "a"
    assert memory.pop() is None

def test_reset_empties_one_session_or_all_of_them():
    memory = ShortTermMemory()
    memory.create_session("chat")
    memory.push("a")
    memory.push("b", "chat")

    memory.reset("chat")
    assert memory.get_all_objects() == ["a"]
    assert memory.get_all_objects("chat") == []

    memory.push("c", "chat")
    memory.reset()
    assert memory.get_all_objects() == []
    assert memory.get_all_objects("chat") == []

# Stands in for a provider, so the agent tests stay offline
class StubLLM:
    def __init__(self, model: str, **kwargs: Any):
        self.model = model
        self.seen: list[list[Any]] = []

    async def invoke(self, messages: list[Any], response_format: type[Any] | None = None) -> AssistantMessage:
        self.seen.append(messages)
        return AssistantMessage(content=f"reply {len(self.seen)}")

@pytest.fixture
def stub_provider(monkeypatch):
    created: list[StubLLM] = []

    def build(**kwargs: Any) -> StubLLM:
        llm = StubLLM(**kwargs)
        created.append(llm)
        return llm

    monkeypatch.setitem(PROVIDERS, "openai", build)
    return created

def build_agent() -> Agent:
    return Agent(name="test", model="openai/gpt-5", instructions="be terse")

def test_agent_stores_each_run_in_memory(stub_provider):
    agent = build_agent()

    asyncio.run(agent.invoke("first"))
    asyncio.run(agent.invoke("second"))

    assert len(agent.get_session_states()) == 2

def test_agent_continues_the_conversation_within_a_session(stub_provider):
    agent = build_agent()

    asyncio.run(agent.invoke("first"))
    state = asyncio.run(agent.invoke("second"))

    # The instructions open the conversation exactly once, and both turns survive
    assert sum(isinstance(message, SystemMessage) for message in state.messages) == 1
    assert [
        message.content for message in state.messages if isinstance(message, UserMessage)
    ] == ["first", "second"]

def test_agent_keeps_sessions_independent(stub_provider):
    agent = build_agent()

    asyncio.run(agent.invoke("first", "a"))
    state = asyncio.run(agent.invoke("second", "b"))

    assert [
        message.content for message in state.messages if isinstance(message, UserMessage)
    ] == ["second"]
    assert len(agent.get_session_states("a")) == 1
    assert len(agent.get_session_states("b")) == 1

def test_reset_session_drops_the_history(stub_provider):
    agent = build_agent()

    asyncio.run(agent.invoke("first"))
    agent.reset_session()
    state = asyncio.run(agent.invoke("second"))

    assert agent.get_session_states() == [state]
    assert [
        message.content for message in state.messages if isinstance(message, UserMessage)
    ] == ["second"]
