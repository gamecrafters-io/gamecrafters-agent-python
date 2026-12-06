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
                "role": "tool",
                "tool_call_id": message.tool_call_id,
                "content": message.content or "",
            })
        elif isinstance(message, AssistantMessage):
            assistant: dict[str, Any] = {"role": "assistant", "content": message.content or ""}

            # In thinking mode a request carrying tools is rejected unless every earlier turn
            # hands its reasoning back, while one without tools ignores it, so it always goes along
            if message.reasoning_content is not None:
                assistant["reasoning_content"] = message.reasoning_content

            if message.tool_calls:
                assistant["tool_calls"] = [
                    {
                        "id": tool_call.tool_call_id,
                        "type": "function",
                        "function": {
                            "name": tool_call.function_name,
                            "arguments": json.dumps(tool_call.args),
                        },
                    }
                    for tool_call in message.tool_calls
                ]

            converted.append(assistant)
        else:
            converted.append({"role": "user", "content": message.content or ""})

    return "\n\n".join(instructions) or None, converted
