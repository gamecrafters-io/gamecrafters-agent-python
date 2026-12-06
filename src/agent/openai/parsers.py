import json
from pydantic import BaseModel
from typing import Any
from ..messages import ToolCall

class ToolOutputParser(BaseModel):
    def parse(self, response: Any) -> list[ToolCall]:
        return [
            self._parse_tool_call(item)
            for item in response.output
            if item.type == "function_call"
        ]

    def _parse_tool_call(self, tool_call: Any) -> ToolCall:
        call = tool_call if isinstance(tool_call, dict) else tool_call.model_dump(exclude_none=True)
        arguments = call.get("arguments")

        return ToolCall(
            tool_call_id=call.get("call_id"),
            function_name=call.get("name"),
            args=json.loads(arguments) if arguments else {},
        )
