"""GameCrafters Agent: LLM agents that call tools and hold conversations.

An `Agent` declares a model, the instructions that it follows, and the tools
that it can call. A `Runner` runs agents through a `genai.Client`: it sends an
agent's instructions and an input to the model, runs the tool calls that the
model makes, and sends their results back until the model answers:

    from gamecrafters import sdk
    import genai

    @genai.tool(description="Returns the current weather in a city.")
    def get_weather(city: str) -> str:
        return f"It is sunny and 21 degrees in {city}."

    assistant = sdk.Agent(
        name="assistant",
        model="openai/gpt-5-mini",
        instructions="You are a helpful assistant.",
        tools=[get_weather],
    )
    runner = sdk.Runner()
    result = runner.run(assistant, "Is it warm in Paris?")
    print(result.final_output)

A run's result holds the conversation as pydantic message models, one per role
of the OpenAI format, such as `UserMessage` and `AssistantMessage`, and a step
per model response and tool call. A `Session` keeps a conversation between
runs, so each run continues it:

    session = sdk.Session()
    runner.run(assistant, "My name is Ada.", session=session)
    result = runner.run(assistant, "What is my name?", session=session)

The rest of the package:

-   Structured output: an agent's `output_type` makes its final output an
    instance of a pydantic model.
-   Tool policies decide before each call whether it runs, is denied, or
    waits for the caller: `AllowAll`, `DenyAll`, `AllowList`,
    `RequireApproval`, and `Runner.resume`.
-   `Runner.stream` and `Runner.astream` yield a run's events as they happen.
-   `FileSession`, and `postgres.PostgresSession` in the `postgres` extra,
    keep conversations across processes, with revision checks.
-   `Memory`, `FileMemory`, and `postgres.PostgresMemory` in the `postgres`
    extra, keep what agents remember across conversations as
    `MemoryFragment`s, which `memory_tools` lets their models save and
    search.
-   Output parsers read values from a model's messages: `StrOutputParser`,
    `JsonOutputParser`, `PydanticOutputParser` and `ToolOutputParser`.
-   Trace sinks get the events of every run: `InMemoryTraceSink`,
    `JsonLinesTraceSink`, and `otel.OpenTelemetryTraceSink` in the
    `opentelemetry` extra.
-   `agent_tool` makes an agent a tool of another agent.
-   `SchemaTool`s are tools that a JSON Schema describes, such as the tools
    of MCP servers that `mcp.MCPClient` offers in the `mcp` extra.
-   Built-in tools run commands and find, search, read and change the files
    under a folder: `ShellTool`, `GlobTool`, `GrepTool`, `ReadFileTool`,
    `WriteFileTool` and `EditFileTool`.
-   `Evaluator` scores runs on `TestCase`s with a model judge and checks.
-   `Workflow` runs typed state machines of function and agent steps.
"""

from typing import TypeAlias

from gamecrafters.sdk.agents import agents as agents_lib
from gamecrafters.sdk.agents import policies
from gamecrafters.sdk.agents import results
from gamecrafters.sdk.agents import runner
from gamecrafters.sdk.agents import streaming
from gamecrafters.sdk.errors import errors as errors_lib
from gamecrafters.sdk.evaluation import evaluation as evaluation_lib
from gamecrafters.sdk.framework import messages
from gamecrafters.sdk.framework import parsers
from gamecrafters.sdk.memory import memories
from gamecrafters.sdk.observability import tracing
from gamecrafters.sdk.sessions import sessions as sessions_lib
from gamecrafters.sdk.tools import filesystem
from gamecrafters.sdk.tools import shell
from gamecrafters.sdk.utilities import tools as tools_lib
from gamecrafters.sdk.workflow import workflows

Agent = agents_lib.Agent
AgentTool = agents_lib.AgentTool
agent_tool = agents_lib.agent_tool
Runner = runner.Runner
RunResult = results.RunResult
RunStep: TypeAlias = results.RunStep
ModelResponseStep = results.ModelResponseStep
ToolCallStep = results.ToolCallStep
PendingToolCall = results.PendingToolCall
BaseSession = sessions_lib.BaseSession
History = sessions_lib.History
Session = sessions_lib.Session
FileSession = sessions_lib.FileSession
BaseMemory = memories.BaseMemory
Memory = memories.Memory
FileMemory = memories.FileMemory
MemoryFragment = memories.MemoryFragment
MemoryMatch = memories.MemoryMatch
memory_tools = memories.memory_tools
Message: TypeAlias = messages.Message
SystemMessage = messages.SystemMessage
DeveloperMessage = messages.DeveloperMessage
UserMessage = messages.UserMessage
AssistantMessage = messages.AssistantMessage
ToolMessage = messages.ToolMessage
OutputParser = parsers.OutputParser
StrOutputParser = parsers.StrOutputParser
JsonOutputParser = parsers.JsonOutputParser
PydanticOutputParser = parsers.PydanticOutputParser
ToolOutputParser = parsers.ToolOutputParser
ToolMetadata = tools_lib.ToolMetadata
tool_metadata = tools_lib.tool_metadata
SchemaTool = tools_lib.SchemaTool
ShellTool = shell.ShellTool
GlobTool = filesystem.GlobTool
GrepTool = filesystem.GrepTool
ReadFileTool = filesystem.ReadFileTool
WriteFileTool = filesystem.WriteFileTool
EditFileTool = filesystem.EditFileTool
ToolPolicy = policies.ToolPolicy
ToolDecision = policies.ToolDecision
ToolCallContext = policies.ToolCallContext
AllowAll = policies.AllowAll
DenyAll = policies.DenyAll
AllowList = policies.AllowList
RequireApproval = policies.RequireApproval
StreamEvent: TypeAlias = streaming.StreamEvent
TextDeltaEvent = streaming.TextDeltaEvent
ReasoningDeltaEvent = streaming.ReasoningDeltaEvent
ToolCallEvent = streaming.ToolCallEvent
ToolResultEvent = streaming.ToolResultEvent
RunResultEvent = streaming.RunResultEvent
TraceEvent = tracing.TraceEvent
TraceSink = tracing.TraceSink
InMemoryTraceSink = tracing.InMemoryTraceSink
JsonLinesTraceSink = tracing.JsonLinesTraceSink
Evaluator = evaluation_lib.Evaluator
TestCase = evaluation_lib.TestCase
EvaluationResult = evaluation_lib.EvaluationResult
Workflow = workflows.Workflow
WorkflowResult = workflows.WorkflowResult
WorkflowStep = workflows.WorkflowStep
START = workflows.START
END = workflows.END
AgentError = errors_lib.AgentError
SessionConflictError = errors_lib.SessionConflictError
MaxDepthExceededError = errors_lib.MaxDepthExceededError
WorkflowError = errors_lib.WorkflowError
StepLimitExceededError = errors_lib.StepLimitExceededError

__all__ = (
    "Agent",
    "AgentTool",
    "agent_tool",
    "Runner",
    "RunResult",
    "RunStep",
    "ModelResponseStep",
    "ToolCallStep",
    "PendingToolCall",
    "BaseSession",
    "History",
    "Session",
    "FileSession",
    "BaseMemory",
    "Memory",
    "FileMemory",
    "MemoryFragment",
    "MemoryMatch",
    "memory_tools",
    "Message",
    "SystemMessage",
    "DeveloperMessage",
    "UserMessage",
    "AssistantMessage",
    "ToolMessage",
    "OutputParser",
    "StrOutputParser",
    "JsonOutputParser",
    "PydanticOutputParser",
    "ToolOutputParser",
    "ToolMetadata",
    "tool_metadata",
    "SchemaTool",
    "ShellTool",
    "GlobTool",
    "GrepTool",
    "ReadFileTool",
    "WriteFileTool",
    "EditFileTool",
    "ToolPolicy",
    "ToolDecision",
    "ToolCallContext",
    "AllowAll",
    "DenyAll",
    "AllowList",
    "RequireApproval",
    "StreamEvent",
    "TextDeltaEvent",
    "ReasoningDeltaEvent",
    "ToolCallEvent",
    "ToolResultEvent",
    "RunResultEvent",
    "TraceEvent",
    "TraceSink",
    "InMemoryTraceSink",
    "JsonLinesTraceSink",
    "Evaluator",
    "TestCase",
    "EvaluationResult",
    "Workflow",
    "WorkflowResult",
    "WorkflowStep",
    "START",
    "END",
    "AgentError",
    "SessionConflictError",
    "MaxDepthExceededError",
    "WorkflowError",
    "StepLimitExceededError",
)
