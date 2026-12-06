import httpx2
from anthropic import AsyncAnthropic
from pydantic import BaseModel
from typing import Any
from ..llm import convert_input
from ..messages import AssistantMessage, BaseMessage
from ..tooling import Tool
from .messages import convert_messages
from .parsers import ToolOutputParser
from .tooling import convert_tool
from .usages import convert_usage

DEFAULT_MAX_TOKENS = 16000

class LLM:
    def __init__(
        self,
        model: str,
        temperature: float = 0.0,
        tools: list[Tool] | None = None,
        max_tokens: int | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ):
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.client = AsyncAnthropic(
            base_url=base_url,
            api_key=api_key,
            timeout=httpx2.Timeout(3600.0)
        )
        self.tools: dict[str, Tool] = {tool.name: tool for tool in (tools or [])}

    def register_tool(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def _build_payload(self, messages: list[BaseMessage]) -> dict[str, Any]:
        instructions, converted = convert_messages(messages)

        # Sampling parameters are rejected by current Claude models, so
        # temperature is intentionally left out of the payload
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens or DEFAULT_MAX_TOKENS,
            "messages": converted,
        }

        if instructions is not None:
            payload["system"] = instructions

        if self.tools:
            payload["tools"] = [convert_tool(tool) for tool in self.tools.values()]
            payload["tool_choice"] = {"type": "auto"}

        return payload

    def _convert_response(self, response: Any) -> AssistantMessage:
        return AssistantMessage(
            content="".join(block.text for block in response.content if block.type == "text"),
            tool_calls=ToolOutputParser().parse(response) or None,
            usage=convert_usage(response),
        )

    async def invoke(
        self,
        input: str | BaseMessage | list[BaseMessage],
        response_format: type[BaseModel] | None = None,
    ) -> AssistantMessage:
        payload = self._build_payload(convert_input(input))

        if response_format is not None:
            payload["output_format"] = response_format
            response = await self.client.messages.parse(**payload)
        else:
            response = await self.client.messages.create(**payload)

        return self._convert_response(response)
