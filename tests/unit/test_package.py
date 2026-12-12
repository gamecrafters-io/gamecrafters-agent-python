import importlib
import importlib.resources
import subprocess
import sys

from gamecrafters import sdk
from gamecrafters.sdk.agents import agents
from gamecrafters.sdk.agents import policies
from gamecrafters.sdk.agents import results
from gamecrafters.sdk.agents import runner
from gamecrafters.sdk.agents import streaming
from gamecrafters.sdk.errors import errors
from gamecrafters.sdk.evaluation import evaluation
from gamecrafters.sdk.framework import messages
from gamecrafters.sdk.framework import parsers
from gamecrafters.sdk.memory import memories
from gamecrafters.sdk.observability import tracing
from gamecrafters.sdk.sessions import sessions
from gamecrafters.sdk.tools import filesystem
from gamecrafters.sdk.tools import shell
from gamecrafters.sdk.utilities import tools
from gamecrafters.sdk.workflow import workflows

# The subpackages of gamecrafters.sdk, which its attributes of the same names
# must stand for, rather than modules that it imports.
_SUBPACKAGES = (
    "agents",
    "errors",
    "evaluation",
    "framework",
    "memory",
    "observability",
    "optimization",
    "sessions",
    "tools",
    "utilities",
    "workflow",
)

# Each public name and the object that it stands for, in `__all__` order.
_EXPORTS = {
    "Agent": agents.Agent,
    "AgentTool": agents.AgentTool,
    "agent_tool": agents.agent_tool,
    "Runner": runner.Runner,
    "RunResult": results.RunResult,
    "RunStep": results.RunStep,
    "ModelResponseStep": results.ModelResponseStep,
    "ToolCallStep": results.ToolCallStep,
    "PendingToolCall": results.PendingToolCall,
    "BaseSession": sessions.BaseSession,
    "History": sessions.History,
    "Session": sessions.Session,
    "FileSession": sessions.FileSession,
    "BaseMemory": memories.BaseMemory,
    "Memory": memories.Memory,
    "FileMemory": memories.FileMemory,
    "MemoryFragment": memories.MemoryFragment,
    "MemoryMatch": memories.MemoryMatch,
    "memory_tools": memories.memory_tools,
    "Message": messages.Message,
    "SystemMessage": messages.SystemMessage,
    "DeveloperMessage": messages.DeveloperMessage,
    "UserMessage": messages.UserMessage,
    "AssistantMessage": messages.AssistantMessage,
    "ToolMessage": messages.ToolMessage,
    "OutputParser": parsers.OutputParser,
    "StrOutputParser": parsers.StrOutputParser,
    "JsonOutputParser": parsers.JsonOutputParser,
    "PydanticOutputParser": parsers.PydanticOutputParser,
    "ToolOutputParser": parsers.ToolOutputParser,
    "ToolMetadata": tools.ToolMetadata,
    "tool_metadata": tools.tool_metadata,
    "SchemaTool": tools.SchemaTool,
    "ShellTool": shell.ShellTool,
    "GlobTool": filesystem.GlobTool,
    "GrepTool": filesystem.GrepTool,
    "ReadFileTool": filesystem.ReadFileTool,
    "WriteFileTool": filesystem.WriteFileTool,
    "EditFileTool": filesystem.EditFileTool,
    "ToolPolicy": policies.ToolPolicy,
    "ToolDecision": policies.ToolDecision,
    "ToolCallContext": policies.ToolCallContext,
    "AllowAll": policies.AllowAll,
    "DenyAll": policies.DenyAll,
    "AllowList": policies.AllowList,
    "RequireApproval": policies.RequireApproval,
    "StreamEvent": streaming.StreamEvent,
    "TextDeltaEvent": streaming.TextDeltaEvent,
    "ReasoningDeltaEvent": streaming.ReasoningDeltaEvent,
    "ToolCallEvent": streaming.ToolCallEvent,
    "ToolResultEvent": streaming.ToolResultEvent,
    "RunResultEvent": streaming.RunResultEvent,
    "TraceEvent": tracing.TraceEvent,
    "TraceSink": tracing.TraceSink,
    "InMemoryTraceSink": tracing.InMemoryTraceSink,
    "JsonLinesTraceSink": tracing.JsonLinesTraceSink,
    "Evaluator": evaluation.Evaluator,
    "TestCase": evaluation.TestCase,
    "EvaluationResult": evaluation.EvaluationResult,
    "Workflow": workflows.Workflow,
    "WorkflowResult": workflows.WorkflowResult,
    "WorkflowStep": workflows.WorkflowStep,
    "START": workflows.START,
    "END": workflows.END,
    "AgentError": errors.AgentError,
    "SessionConflictError": errors.SessionConflictError,
    "MaxDepthExceededError": errors.MaxDepthExceededError,
    "WorkflowError": errors.WorkflowError,
    "StepLimitExceededError": errors.StepLimitExceededError,
}


def test_package_ships_py_typed_marker():
    assert importlib.resources.files(sdk).joinpath("py.typed").is_file()


def test_package_exports_the_public_api():
    assert sdk.__all__ == tuple(_EXPORTS)
    for name, value in _EXPORTS.items():
        assert getattr(sdk, name) is value, name


def test_package_attributes_of_subpackage_names_are_the_subpackages():
    for name in _SUBPACKAGES:
        subpackage = importlib.import_module(f"gamecrafters.sdk.{name}")

        assert getattr(sdk, name) is subpackage, name


def test_package_leaves_out_the_optional_extras():
    # A fresh interpreter, since another test may have imported them.
    imported = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys, gamecrafters.sdk;"
            " print(sorted(set(sys.modules) & {"
            "'gamecrafters.sdk.memory.postgres',"
            " 'gamecrafters.sdk.observability.otel',"
            " 'gamecrafters.sdk.sessions.postgres',"
            " 'gamecrafters.sdk.tools.mcp',"
            " 'mcp', 'opentelemetry', 'psycopg'}))",
        ],
        capture_output=True,
        check=True,
        text=True,
    )

    assert imported.stdout.strip() == "[]"
