from typing import Any
from ..tooling import Tool

def convert_tool(tool: Tool) -> dict[str, Any]:
    schema = {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.schema(),
        "strict": False,
    }

    return {key: value for key, value in schema.items() if value is not None}
