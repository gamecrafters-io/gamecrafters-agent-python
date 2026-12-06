import json
from pydantic import BaseModel
from typing import Any
from ..messages import ToolCall

class ToolOutputParser(BaseModel):
    def parse(self, response: Any) -> list[ToolCall]:
        return [
            self._parse_tool_call(tool_call)
            for tool_call in response.choices[0].message.tool_calls or []
            if tool_call.type == "function"
        ]

    def _parse_tool_call(self, tool_call: Any) -> ToolCall:
        call = tool_call if isinstance(tool_call, dict) else tool_call.model_dump(exclude_none=True)
        function = call.get("function") or {}
        arguments = function.get("arguments")

        return ToolCall(
            tool_call_id=call.get("id"),
            function_name=function.get("name"),
            args=json.loads(arguments) if arguments else {},
        )
