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
                "type": "function_result",
                "call_id": message.tool_call_id,
                "name": message.name,
                "result": [{"type": "text", "text": message.content or ""}],
            })
        elif isinstance(message, AssistantMessage) and message.steps:
            # Without a stored interaction every step of an earlier reply has to come back exactly
            # as it was received, thought signatures included, so a reply Gemini wrote is replayed
            converted.extend(message.steps)
        elif isinstance(message, AssistantMessage):
            if message.content:
                converted.append({
                    "type": "model_output",
                    "content": [{"type": "text", "text": message.content}],
                })
            for tool_call in message.tool_calls or []:
                converted.append({
                    "type": "function_call",
                    "id": tool_call.tool_call_id,
                    "name": tool_call.function_name,
                    "arguments": tool_call.args,
                })
        else:
            converted.append({
                "type": "user_input",
                "content": [{"type": "text", "text": message.content or ""}],
            })

    return "\n\n".join(instructions) or None, converted
