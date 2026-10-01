from typing import Any
from ..messages import AssistantMessage, BaseMessage, SystemMessage, ToolMessage

def convert_messages(messages: list[BaseMessage]) -> tuple[str | None, list[dict[str, Any]]]:
    instructions = []
    converted = []
    tool_results = []

    # Parallel tool results must arrive as blocks of a single user message
    def flush_tool_results() -> None:
        if tool_results:
            converted.append({"role": "user", "content": list(tool_results)})
            tool_results.clear()

    for message in messages:
        if isinstance(message, SystemMessage):
            instructions.append(message.content or "")
            continue

        if isinstance(message, ToolMessage):
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": message.tool_call_id,
                "content": message.content or "",
            })
            continue

        flush_tool_results()

        if isinstance(message, AssistantMessage):
            content = []

            if message.content:
                content.append({"type": "text", "text": message.content})

            for tool_call in message.tool_calls or []:
                content.append({
                    "type": "tool_use",
                    "id": tool_call.tool_call_id,
                    "name": tool_call.function_name,
                    "input": tool_call.args,
                })

            if content:
                converted.append({"role": "assistant", "content": content})
        else:
            converted.append({"role": "user", "content": message.content or ""})

    flush_tool_results()

    return "\n\n".join(instructions) or None, converted
