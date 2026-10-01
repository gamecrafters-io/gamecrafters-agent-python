from google import genai
from google.genai import types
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

        # Left unset, the key comes from GEMINI_API_KEY (or GOOGLE_API_KEY) and the base URL from
        # GOOGLE_GEMINI_BASE_URL, and the client counts its timeout in milliseconds
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(base_url=base_url, timeout=3600 * 1000),
        )
        self.tools: dict[str, Tool] = {tool.name: tool for tool in (tools or [])}

    def register_tool(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def _build_payload(
        self,
        messages: list[BaseMessage],
        response_format: type[BaseModel] | None = None,
    ) -> dict[str, Any]:
        instructions, converted = convert_messages(messages)

        # The whole history goes out on every call, so the interaction is not stored on Google's
        # side. Sampling parameters are deprecated for current Gemini models and gone from the
        # Interactions API, so temperature is intentionally left out of the payload
        payload = {
            "model": self.model,
            "input": converted,
            "store": False,
        }
        config: dict[str, Any] = {}

        if instructions is not None:
            payload["system_instruction"] = instructions

        if response_format is not None:
            payload["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": response_format.model_json_schema(),
            }

        if self.max_tokens is not None:
            config["max_output_tokens"] = self.max_tokens

        if self.tools:
            payload["tools"] = [convert_tool(tool) for tool in self.tools.values()]
            config["tool_choice"] = "auto"

        if config:
            payload["generation_config"] = config

        return payload

    def _convert_response(self, response: Any) -> AssistantMessage:
        steps = response.steps or []

        # The steps are kept as they arrived, thoughts and their signatures included, for the
        # next call to hand back
        return AssistantMessage(
            content="".join(
                block.text
                for step in steps
                if step.type == "model_output"
                for block in step.content or []
                if block.type == "text"
            ),
            steps=[step.model_dump(mode="json") for step in steps] or None,
            tool_calls=ToolOutputParser().parse(response) or None,
            usage=convert_usage(response),
        )

    async def invoke(
        self,
        input: str | BaseMessage | list[BaseMessage],
        response_format: type[BaseModel] | None = None,
    ) -> AssistantMessage:
        payload = self._build_payload(convert_input(input), response_format)
        response = await self.client.aio.interactions.create(**payload)

        return self._convert_response(response)
