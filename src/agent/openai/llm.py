import httpx2
from openai import AsyncOpenAI
from pydantic import BaseModel
from typing import Any
from ..llm import convert_input
from ..messages import AssistantMessage, BaseMessage
from ..tooling import Tool
from .messages import convert_messages
from .parsers import ToolOutputParser
from .tooling import convert_tool
from .usages import convert_usage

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
        self.client = AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=httpx2.Timeout(3600.0)
        )
        self.tools: dict[str, Tool] = {tool.name: tool for tool in (tools or [])}

    def register_tool(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def _build_payload(self, messages: list[BaseMessage]) -> dict[str, Any]:
        instructions, converted = convert_messages(messages)

        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "input": converted,
        }

        if instructions is not None:
            payload["instructions"] = instructions

        if self.max_tokens is not None:
            payload["max_output_tokens"] = self.max_tokens

        if self.tools:
            payload["tools"] = [convert_tool(tool) for tool in self.tools.values()]
            payload["tool_choice"] = "auto"

        return payload

    def _convert_response(self, response: Any) -> AssistantMessage:
        return AssistantMessage(
            content=response.output_text,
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
            payload["text_format"] = response_format
            response = await self.client.responses.parse(**payload)
        else:
            response = await self.client.responses.create(**payload)

        return self._convert_response(response)
