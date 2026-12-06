from typing import Any
from ..tooling import Tool

def convert_tool(tool: Tool) -> dict[str, Any]:
    function = {
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.schema(),
    }

    return {
        "type": "function",
        "function": {key: value for key, value in function.items() if value is not None},
    }
