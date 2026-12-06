from pydantic import BaseModel
from typing import Any, Protocol
from .messages import AssistantMessage, BaseMessage, UserMessage
from .tooling import Tool

# Implementations are matched structurally, so a provider only has to expose
# these members. Their constructors share the signature the Agent calls with:
# model, temperature, tools, max_tokens, base_url and api_key.
class LLM(Protocol):
    model: str
    tools: dict[str, Tool]

    def register_tool(self, tool: Tool) -> None: ...

    async def invoke(
        self,
        input: str | BaseMessage | list[BaseMessage],
        response_format: type[BaseModel] | None = None,
    ) -> AssistantMessage: ...

def convert_input(input: Any) -> list[BaseMessage]:
    if isinstance(input, str):
        return [UserMessage(content=input)]
    elif isinstance(input, BaseMessage):
        return [input]
    elif isinstance(input, list) and all(isinstance(message, BaseMessage) for message in input):
        return input
    else:
        raise ValueError(f"Invalid input type {type(input)}.")
