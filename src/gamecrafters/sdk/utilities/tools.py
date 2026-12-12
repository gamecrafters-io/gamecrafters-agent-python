"""Tool metadata, which tool policies read, and schema tools.

A tool's metadata tells policies how risky the tool is and whether its calls
need approval, after aisuite's `ToolMetadata`. Attach it to a Python function,
including a `genai.FunctionTool`, with the `tool_metadata` decorator:

    @sdk.tool_metadata(risk_level="high", requires_approval=True)
    def delete_file(path: str) -> str:
        ...

A tool without metadata has the defaults: low risk, no approval needed, and no
category. `agent_tool` takes the metadata of an agent tool as an argument, and
a schema tool gives its own as `metadata`.

genai describes a Python function to the model from its signature and its
docstring. A `SchemaTool` gives its name, description and JSON Schema itself,
and a run hands it the arguments of each call as the model gave them. The
built-in tools, the memory tools and the tools of MCP servers are schema tools,
and a subclass makes another:

    class Search(sdk.SchemaTool):
        name = "search"
        description = "Searches the documentation."
        parameters = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        }

        def call(self, arguments: dict[str, Any]) -> str:
            return search_index(arguments["query"])

    assistant = sdk.Agent(
        name="assistant", model="openai/gpt-5-mini", tools=[Search()]
    )

Runs check only that the arguments are a JSON object; the tool validates them.
"""

import abc
import asyncio
from collections.abc import Callable
import copy
from typing import Any, Literal, TypeAlias, TypeVar

import pydantic
from pydantic_core import core_schema

# How much harm a tool can do: "low" for reads, "medium" for reversible
# changes, and "high" for changes that are hard to undo.
RiskLevel: TypeAlias = Literal["low", "medium", "high"]

_ToolT = TypeVar("_ToolT")

# The attribute that holds a function's metadata.
_ATTRIBUTE = "__agent_tool_metadata__"


class ToolMetadata(pydantic.BaseModel):
    """What policies know about a tool.

    Attributes:
        risk_level: How much harm the tool can do: "low", "medium", or "high".
        requires_approval: Whether a person has to approve each call, which
            `policies.RequireApproval` enforces.
        category: A free-form group of tools, such as "files", or None.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    risk_level: RiskLevel = "low"
    requires_approval: bool = False
    category: str | None = None


def tool_metadata(
    *,
    risk_level: RiskLevel = "low",
    requires_approval: bool = False,
    category: str | None = None,
) -> Callable[[_ToolT], _ToolT]:
    """Returns a decorator that attaches metadata to a tool function.

    The decorator works above and below `genai.tool`, and returns the tool
    itself, so the tool runs and is described as before.

    Args:
        risk_level: How much harm the tool can do: "low", "medium", or "high".
        requires_approval: Whether a person has to approve each call.
        category: A free-form group of tools, such as "files", or None.

    Returns:
        A decorator that attaches the metadata to a function and returns it.
        It raises `AttributeError` for an object that cannot take
        attributes, such as a bound method.
    """
    metadata = ToolMetadata(
        risk_level=risk_level,
        requires_approval=requires_approval,
        category=category,
    )

    def attach(tool: _ToolT) -> _ToolT:
        setattr(tool, _ATTRIBUTE, metadata)
        return tool

    return attach


def get_tool_metadata(tool: object) -> ToolMetadata:
    """Returns the metadata that `tool_metadata` attached to a tool.

    Args:
        tool: A tool function, a `genai.FunctionTool`, or any other object.

    Returns:
        The tool's metadata, or the defaults when it has none.
    """
    metadata = getattr(tool, _ATTRIBUTE, None)
    if isinstance(metadata, ToolMetadata):
        return metadata
    return ToolMetadata()


class SchemaTool(abc.ABC):
    """A tool that a JSON Schema describes, which runs call with arguments.

    A subclass gives the tool's `name` and the JSON Schema of its
    `parameters`, and runs its calls in `call`. It may give a `description`
    and `metadata`, and an `acall` for async runs, which otherwise run `call`
    in a worker thread. Class attributes can stand for the properties.
    """

    @property
    @abc.abstractmethod
    def name(self) -> str:
        """The name that the model calls the tool by."""

    @property
    def description(self) -> str | None:
        """What the tool does, for the model, or None for no description."""
        return None

    @property
    @abc.abstractmethod
    def parameters(self) -> dict[str, Any]:
        """The JSON Schema of the tool's arguments: a schema of an object."""

    @property
    def metadata(self) -> ToolMetadata:
        """What tool policies know about the tool: by default, the defaults."""
        return ToolMetadata()

    def definition(self) -> dict[str, Any]:
        """Returns the tool definition to send to the model.

        Returns:
            The definition in the OpenAI format, with the tool's name,
            description and a copy of its parameters' schema.
        """
        function: dict[str, Any] = {"name": self.name}
        description = self.description
        if description:
            function["description"] = description
        function["parameters"] = copy.deepcopy(self.parameters)
        return {"type": "function", "function": function}

    @abc.abstractmethod
    def call(self, arguments: dict[str, Any]) -> Any:
        """Runs a call of the tool.

        Args:
            arguments: The arguments that the model gave, a JSON object that
                the tool validates.

        Returns:
            The result of the call: a string goes back to the model as is,
            and any other value as JSON.
        """

    async def acall(self, arguments: dict[str, Any]) -> Any:
        """Runs a call of the tool without blocking the event loop.

        Runs `call` in a worker thread. A tool that does async I/O overrides
        it.

        Args:
            arguments: The arguments that the model gave.

        Returns:
            The result of the call, as `call` returns it.
        """
        return await asyncio.to_thread(self.call, arguments)

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source_type: Any, handler: pydantic.GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        """Lets pydantic models, such as `Agent`, hold schema tools as is."""
        del source_type, handler  # Unused.
        return core_schema.is_instance_schema(cls)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name!r}>"
