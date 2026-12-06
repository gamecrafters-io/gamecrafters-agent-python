from pydantic import BaseModel
from typing import Any
from ..messages import ToolCall

class ToolOutputParser(BaseModel):
    def parse(self, response: Any) -> list[ToolCall]:
        return [
            self._parse_tool_call(step)
            for step in response.steps or []
            if step.type == "function_call"
        ]

    def _parse_tool_call(self, tool_call: Any) -> ToolCall:
        call = tool_call if isinstance(tool_call, dict) else tool_call.model_dump(exclude_none=True)

        return ToolCall(
            tool_call_id=call.get("id"),
            function_name=call.get("name"),
            args=call.get("arguments") or {},
        )
