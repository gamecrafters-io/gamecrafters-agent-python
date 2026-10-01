from typing import Any
from ..tooling import Tool

def convert_tool(tool: Tool) -> dict[str, Any]:
    schema = {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.schema(),
    }

    return {key: value for key, value in schema.items() if value is not None}
