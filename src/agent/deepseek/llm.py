import httpx2
import json
import os
from openai import AsyncOpenAI
from pydantic import BaseModel
from typing import Any
from ..llm import convert_input
from ..messages import AssistantMessage, BaseMessage, SystemMessage
from ..tooling import Tool
from .messages import convert_messages
from .parsers import ToolOutputParser
from .tooling import convert_tool
from .usages import convert_usage

# DeepSeek serves the OpenAI Chat Completions format, so the OpenAI client reaches it here
DEFAULT_BASE_URL = "https://api.deepseek.com"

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

        # Left unset, the OpenAI client would reach for OPENAI_BASE_URL and OPENAI_API_KEY, so
        # DeepSeek's own settings are resolved here and an OpenAI key never reaches DeepSeek
        api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")

        if not api_key:
            raise ValueError("Missing DeepSeek API key. Pass api_key or set DEEPSEEK_API_KEY.")

        self.client = AsyncOpenAI(
            base_url=base_url or os.environ.get("DEEPSEEK_BASE_URL") or DEFAULT_BASE_URL,
            api_key=api_key,
            timeout=httpx2.Timeout(3600.0)
        )
        self.tools: dict[str, Tool] = {tool.name: tool for tool in (tools or [])}

    def register_tool(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def _build_payload(
        self,
        messages: list[BaseMessage],
        response_format: type[BaseModel] | None = None,
    ) -> dict[str, Any]:
        # JSON Output only promises valid JSON, so the shape is spelled out in the instructions,
        # which have to ask for JSON anyway or the model may emit whitespace until max_tokens
        if response_format is not None:
            schema = json.dumps(response_format.model_json_schema())
            instruction = f"Reply with a JSON object that matches this JSON schema, rather than the schema itself: {schema}"
            messages = messages + [SystemMessage(content=instruction)]

        instructions, converted = convert_messages(messages)

        # Chat Completions takes the instructions as the opening system message
        if instructions is not None:
            converted.insert(0, {"role": "system", "content": instructions})

        # Thinking mode is on by default and ignores temperature, but accepts it without error
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": converted,
        }

        if response_format is not None:
            payload["response_format"] = {"type": "json_object"}

        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens

        if self.tools:
            payload["tools"] = [convert_tool(tool) for tool in self.tools.values()]
            payload["tool_choice"] = "auto"

        return payload

    def _convert_response(self, response: Any) -> AssistantMessage:
        message = response.choices[0].message

        # The OpenAI types carry reasoning_content as an undeclared extra, set only in thinking mode
        return AssistantMessage(
            content=message.content or "",
            reasoning_content=getattr(message, "reasoning_content", None),
            tool_calls=ToolOutputParser().parse(response) or None,
            usage=convert_usage(response),
        )

    async def invoke(
        self,
        input: str | BaseMessage | list[BaseMessage],
        response_format: type[BaseModel] | None = None,
    ) -> AssistantMessage:
        payload = self._build_payload(convert_input(input), response_format)
        response = await self.client.chat.completions.create(**payload)

        return self._convert_response(response)
