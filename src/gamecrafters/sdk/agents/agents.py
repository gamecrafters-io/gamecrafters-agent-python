"""Agents: models with instructions and tools, declared once.

An `Agent` holds what a run needs to know about the agent and nothing about a
conversation, so one agent can take part in many conversations at once.

Typical usage:

    assistant = sdk.Agent(
        name="assistant",
        model="openai/gpt-5-mini",
        instructions="You are a helpful assistant.",
        tools=[get_weather],
    )

An agent with an `output_type` answers with an instance of that pydantic
model:

    class Capital(pydantic.BaseModel):
        country: str
        city: str

    geographer = sdk.Agent(
        name="geographer", model="openai/gpt-5-mini", output_type=Capital
    )

`agent_tool` presents an agent to another agent's model as a tool, which runs
the agent in a nested run:

    manager = sdk.Agent(
        name="manager",
        model="openai/gpt-5-mini",
        tools=[sdk.agent_tool(geographer, description="Finds capitals.")],
    )
"""

from collections.abc import Sequence
from typing import Annotated, Any

from genai.utilities import tooling
import pydantic

from gamecrafters.sdk.utilities import tools as tools_lib

# The parameter of an agent tool, which carries its input to the nested run.
AGENT_TOOL_PARAMETER = "input"


class Agent(pydantic.BaseModel):
    """A model with instructions and tools, which a `Runner` runs.

    An agent is a pydantic model, which checks its fields when it is made: a
    field of the wrong type, or one that the agent does not have, such as a
    misspelled one, raises a `pydantic.ValidationError`.

    Attributes:
        name: The name of the agent, such as "assistant".
        model: The model, as `"<provider>/<model>"`, such as
            `"openai/gpt-5-mini"`.
        instructions: The system message that starts every request of a run,
            or None to send none.
        tools: The tools that the model can call, given in any sequence and
            kept as a list: Python functions, sync or async, including those
            of the `genai.tool` decorator, which a run runs; other agents,
            made tools by `agent_tool`, which a run runs as nested runs;
            `SchemaTool`s, such as the tools of an MCP server or of a memory,
            which a run calls with the model's arguments; and tool
            definitions in the OpenAI format, which go to the model as is,
            such as a provider's built-in tools.
        output_type: A pydantic model class that the final answer must
            match, or None for a text answer. Runs send it as the request's
            `response_format`, and validate the answer into it as the
            result's `final_output`.
        model_settings: Other request parameters in the OpenAI format, such
            as `temperature`.
        tags: Labels that the agent's trace events carry, such as "support".
        metadata: Data that the agent's trace events carry, such as a team.
    """

    model_config = pydantic.ConfigDict(extra="forbid")

    name: str
    model: str
    instructions: str | None = None
    # Sequence takes the lists of narrower tools, such as `memory_tools`
    # returns, which list would refuse; the validator keeps a list.
    tools: Annotated[
        Sequence[tooling.Tool | AgentTool | tools_lib.SchemaTool],
        pydantic.AfterValidator(list),
    ] = pydantic.Field(default_factory=list)
    output_type: type[pydantic.BaseModel] | None = None
    model_settings: dict[str, Any] = pydantic.Field(default_factory=dict)
    tags: list[str] = pydantic.Field(default_factory=list)
    metadata: dict[str, Any] = pydantic.Field(default_factory=dict)


class AgentTool(pydantic.BaseModel):
    """An agent that another agent's model can call as a tool.

    The model calls the tool with an `input` string. The runner runs the
    agent on that input in a nested run, with the parent run's client,
    policy and trace sinks, and returns the agent's answer as the call's
    result. `agent_tool` makes one.

    Attributes:
        agent: The agent that the tool runs.
        name: The name that the model calls the tool by.
        description: What the agent does, for the model.
        metadata: What tool policies know about the tool.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    agent: Agent
    name: str
    description: str
    metadata: tools_lib.ToolMetadata = pydantic.Field(
        default_factory=tools_lib.ToolMetadata
    )

    def function_tool(self) -> tooling.FunctionTool[..., str]:
        """Returns the tool as genai describes and validates it.

        Returns:
            A `genai.FunctionTool` with the tool's name and description and a
            single string parameter, `input`. Runs call the agent in its
            place.
        """
        return tooling.FunctionTool(
            _ask_agent, name=self.name, description=self.description
        )


# Agent.tools names AgentTool, which is defined after Agent.
Agent.model_rebuild()


def agent_tool(
    agent: Agent,
    *,
    name: str | None = None,
    description: str | None = None,
    metadata: tools_lib.ToolMetadata | None = None,
) -> AgentTool:
    """Presents an agent to other agents' models as a tool.

    Args:
        agent: The agent that the tool runs.
        name: The name that the model calls the tool by, in place of the
            agent's name. Providers take letters, digits, underscores and
            hyphens.
        description: What the agent does, for the model. Without one, the
            description names the agent.
        metadata: What tool policies know about the tool. Without it, the
            tool has the defaults: low risk and no approval needed.

    Returns:
        The agent as a tool, for another agent's `tools`.
    """
    return AgentTool(
        agent=agent,
        name=agent.name if name is None else name,
        description=(
            f"Gives a task to the {agent.name} agent and returns its answer."
            if description is None
            else description
        ),
        metadata=tools_lib.ToolMetadata() if metadata is None else metadata,
    )


def _ask_agent(input: str) -> str:  # pylint: disable=redefined-builtin
    """Gives the agent a task and returns its answer.

    Args:
        input: The task or question for the agent, with everything that it
            needs to know: the agent sees none of this conversation.
    """
    raise NotImplementedError(
        f"Agent tools run as nested runs of a Runner; got input {input!r}."
    )
