import inspect
from collections.abc import Callable
from typing import Any, Union, get_type_hints, get_origin, get_args

class Tool:
    def __init__(self, func: Callable, name: str | None = None, description: str | None = None):
        self.func = func
        self.name = name or func.__name__
        self.description = description or inspect.getdoc(func)
        self.signature = inspect.signature(func, eval_str=True)
        self.type_hints = get_type_hints(func)
        self.parameters = [
            self._build_param_schema(key, param)
            for key, param in self.signature.parameters.items()
        ]

    def _build_param_schema(self, name: str, param: inspect.Parameter) -> dict[str, Any]:
        param_type = self.type_hints.get(name, str)
        return {
            "name": name,
            "schema": self._infer_json_schema_type(param_type),
            "required": param.default == inspect.Parameter.empty,
        }

    def _infer_json_schema_type(self, typ: Any) -> dict[str, Any]:
        origin = get_origin(typ)

        # T | None, written either way: Union and | are the same type from 3.14 on
        if origin is Union:
            args = [arg for arg in get_args(typ) if arg is not type(None)]
            if len(args) == 1:
                return self._infer_json_schema_type(args[0])
            return {"type": "string"}

        # Collections
        if origin is list:
            args = get_args(typ)
            return {"type": "array", "items": self._infer_json_schema_type(args[0] if args else str)}

        # Primitives
        mapping = {
            str: "string",
            int: "integer",
            float: "number",
            bool: "boolean",
        }

        return {"type": mapping.get(typ, "string")}

    def _build_parameters_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                param["name"]: param["schema"]
                for param in self.parameters
            },
            "required": [
                param["name"] for param in self.parameters if param["required"]
            ],
            "additionalProperties": False,
        }

    def schema(self) -> dict[str, Any]:
        return self._build_parameters_schema()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<Tool name={self.name} params={[param['name'] for param in self.parameters]}>"

def tool(func: Callable | None = None, *, name: str | None = None, description: str | None = None):
    def wrapper(f: Callable) -> Tool:
        return Tool(f, name=name, description=description)

    # @tool or @tool(name="...")
    return wrapper(func) if func else wrapper
