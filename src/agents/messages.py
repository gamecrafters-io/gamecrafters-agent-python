from pydantic import BaseModel
from typing import Any, Literal
from .usages import TokenUsage

class ToolCall(BaseModel):
    tool_call_id: str
    function_name: str
    args: dict[str, Any] = {}

class BaseMessage(BaseModel):
    content: str | None = ""

class SystemMessage(BaseMessage):
    role: Literal["system"] = "system"

class UserMessage(BaseMessage):
    role: Literal["user"] = "user"

class ToolMessage(BaseMessage):
    tool_call_id: str
    name: str
    role: Literal["tool"] = "tool"

class AssistantMessage(BaseMessage):
    reasoning_content: str | None = None
    steps: list[dict[str, Any]] | None = None
    tool_calls: list[ToolCall] | None = None
    usage: TokenUsage | None = None
    role: Literal["assistant"] = "assistant"

AnyMessage = SystemMessage | UserMessage | AssistantMessage | ToolMessage
