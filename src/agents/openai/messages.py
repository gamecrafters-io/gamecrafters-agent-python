import json
from typing import Any
from ..messages import AssistantMessage, BaseMessage, SystemMessage, ToolMessage

def convert_messages(messages: list[BaseMessage]) -> tuple[str | None, list[dict[str, Any]]]:
    instructions = []
    converted = []

    for message in messages:
        if isinstance(message, SystemMessage):
            instructions.append(message.content or "")
        elif isinstance(message, ToolMessage):
            converted.append({
                "type": "function_call_output",
                "call_id": message.tool_call_id,
                "output": message.content or "",
            })
        elif isinstance(message, AssistantMessage):
            if message.content:
                converted.append({"role": "assistant", "content": message.content})
            for tool_call in message.tool_calls or []:
                converted.append({
                    "type": "function_call",
                    "call_id": tool_call.tool_call_id,
                    "name": tool_call.function_name,
                    "arguments": json.dumps(tool_call.args),
                })
        else:
            converted.append({"role": "user", "content": message.content or ""})

    return "\n\n".join(instructions) or None, converted
