<a id="readme-top"></a>

<div align="center">
  <h1>gamecrafters-agent</h1>

  <p>
    AI agents on gamecrafters-genai that call Python functions, built-in
    tools such as shell and grep, and the tools of MCP servers, with tool
    policies, streaming, sessions, memory, tracing, evaluation and workflows.
  </p>

[![PyPI][pypi-shield]][pypi-url]
[![Python][python-shield]][pypi-url]
[![Issues][issues-shield]][issues-url]
[![License][license-shield]][pypi-url]

  <p>
    <a href="#usage">Usage</a>
    &middot;
    <a href="https://github.com/gamecrafters-io/gamecrafters-agent-python/issues/new">Report a bug</a>
    &middot;
    <a href="https://github.com/gamecrafters-io/gamecrafters-agent-python/issues/new">Suggest a feature</a>
  </p>
</div>

<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#built-with">Built With</a></li>
      </ul>
    </li>
    <li>
      <a href="#getting-started">Getting Started</a>
      <ul>
        <li><a href="#prerequisites">Prerequisites</a></li>
        <li><a href="#installation">Installation</a></li>
      </ul>
    </li>
    <li>
      <a href="#usage">Usage</a>
      <ul>
        <li><a href="#output-parsers">Output Parsers</a></li>
        <li><a href="#sessions">Sessions</a></li>
        <li><a href="#memory">Memory</a></li>
        <li><a href="#tool-policies-and-approvals">Tool Policies and Approvals</a></li>
        <li><a href="#streaming">Streaming</a></li>
        <li><a href="#tracing">Tracing</a></li>
        <li><a href="#built-in-tools">Built-in Tools</a></li>
        <li><a href="#agents-as-tools">Agents as Tools</a></li>
        <li><a href="#mcp-tools">MCP Tools</a></li>
        <li><a href="#evaluation">Evaluation</a></li>
        <li><a href="#workflows">Workflows</a></li>
      </ul>
    </li>
    <li><a href="#roadmap">Roadmap</a></li>
    <li><a href="#contributing">Contributing</a></li>
    <li><a href="#contact">Contact</a></li>
    <li><a href="#license">License</a></li>
  </ol>
</details>

## About The Project

`gamecrafters-agent` runs AI agents on [gamecrafters-genai][genai]. An agent
declares a model, instructions and tools; a runner sends the conversation to
the model, runs the tool calls that the model asks for, and returns a typed
result. An agent can use any provider that gamecrafters-genai supports:
OpenAI, DeepSeek, Anthropic and Google.

The package is in pre-release, and its API may change from one version to the
next.

Key features:

- A tool loop that runs the model's calls to Python functions, with a typed
  `RunResult` of the conversation, the steps and the token usage.
- Structured output: an agent's `output_type` makes its answer an instance of
  a pydantic model.
- Output parsers that read text, JSON, pydantic models or tool calls from a
  model's messages.
- Tool policies that allow, deny or pause each tool call, and approvals that
  resume a paused run, in the same process or another.
- Streaming of a run's text, reasoning, tool calls and results as they arrive.
- Sessions that keep conversations in memory, in JSON files or in PostgreSQL,
  with revision checks between concurrent runs.
- Memory that keeps what agents learn across conversations, in memory, in
  JSON files or in PostgreSQL, with tools for models to save and search it.
- Trace events for runs, model requests and tool calls, kept in memory,
  written to JSON Lines files or turned into OpenTelemetry spans.
- Built-in tools that run allowed commands and find, search, read, write and
  edit the files under a folder: `shell`, `glob`, `grep`, `read_file`,
  `write_file` and `edit_file`.
- Agents as tools of other agents, in nested runs.
- The tools of MCP servers, over stdio or Streamable HTTP, and other tools that
  a JSON Schema describes.
- Evaluation of runs against test cases, with a judge model and trajectory
  checks.
- Workflows: typed state machines of function and agent steps.

### Built With

- [Python](https://www.python.org/)
- [gamecrafters-genai][genai]
- [Pydantic](https://docs.pydantic.dev/)
- [psycopg](https://www.psycopg.org/), for PostgreSQL sessions and memory
- [OpenTelemetry](https://opentelemetry.io/), for tracing spans
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), for
  MCP tools
- [uv](https://docs.astral.sh/uv/)

[Back to top](#readme-top)

## Getting Started

### Prerequisites

- Python: 3.14 or later
- An API key for each provider you use

### Installation

1. Install the package. It brings gamecrafters-genai with the SDK of every
   provider.

   ```sh
   pip install gamecrafters-agent
   ```

   In a uv project, add it as a dependency instead:

   ```sh
   uv add gamecrafters-agent
   ```

2. To use an optional feature, install the package with its extra:

   ```sh
   pip install "gamecrafters-agent[postgres]"       # PostgresSession, PostgresMemory
   pip install "gamecrafters-agent[opentelemetry]"  # OpenTelemetryTraceSink
   pip install "gamecrafters-agent[mcp]"            # MCPClient
   ```

3. Set the API keys of your providers in the environment.

   ```dotenv
   OPENAI_API_KEY=your_openai_api_key
   DEEPSEEK_API_KEY=your_deepseek_api_key
   ANTHROPIC_API_KEY=your_anthropic_api_key
   GOOGLE_API_KEY=your_google_api_key
   ```

[Back to top](#readme-top)

## Usage

The package is imported as `gamecrafters.sdk`. Declare an agent with a model,
instructions and tools, then run it:

```python
from gamecrafters import sdk


def get_weather(city: str) -> dict[str, str | int]:
    """Returns the current weather in a city.

    Args:
        city: The city's name.
    """
    return {"city": city, "forecast": "sunny", "celsius": 21}


assistant = sdk.Agent(
    name="assistant",
    model="openai/gpt-5-mini",
    instructions="Answer in one sentence.",
    tools=[get_weather],
)

result = sdk.Runner().run(assistant, "What is the weather in Paris?")
print(result.final_output)
```

The model asks for `get_weather`, the runner calls the function and sends its
result back, and the model's answer is printed, such as "It is sunny and 21 °C
in Paris." Models are named `<provider>/<model>`, as in gamecrafters-genai, so
another model name, such as `anthropic/claude-sonnet-5-5`, sends the run to
another provider.

`Runner.arun` is the async form. The runner makes one request per turn and
runs the tool calls itself, for up to 10 turns by default (`max_turns`). A
`Runner` takes a `genai.Client`; without one, it makes a client that reads
the environment.

`RunResult` is a frozen pydantic model that round-trips through JSON. It holds
the status (`completed`, `max_turns_exceeded` or `requires_input`), the final
output, the whole conversation and the messages that the run added, the raw
responses, the summed token usage, the run and trace IDs, and `steps`: one per
model response and one per tool call, with start and end times.

### Output Parsers

Output parsers read values from a model's messages. When an agent has an
`output_type`, runs parse its answer with `PydanticOutputParser`, so the
answer is an instance of that pydantic model:

```python
import pydantic


class Capital(pydantic.BaseModel):
    country: str
    city: str


geographer = sdk.Agent(
    name="geographer", model="openai/gpt-5-mini", output_type=Capital
)
result = sdk.Runner().run(geographer, "What is the capital of France?")
print(result.final_output.city)  # Paris
```

An answer that doesn't validate raises `pydantic.ValidationError` and leaves
the session unchanged.

Code can use the parsers directly too, on any message, such as the last
message of a result:

```python
message = result.messages[-1]
text = sdk.StrOutputParser().parse(message)
data = sdk.JsonOutputParser().parse(message)
capital = sdk.PydanticOutputParser(Capital).parse(message)
calls = sdk.ToolOutputParser().parse(message)
```

`JsonOutputParser` and `PydanticOutputParser` also read JSON that a Markdown
code block holds, as models often write it when a prompt asks for JSON.
`ToolOutputParser` returns a dict per tool call, with its `tool_call_id`,
`function_name` and parsed `args`. A subclass of `OutputParser` can parse
anything else.

### Sessions

A session keeps a conversation between runs:

```python
runner = sdk.Runner()
session = sdk.Session()
runner.run(assistant, "My name is Ada.", session=session)
result = runner.run(assistant, "What is my name?", session=session)
```

`Session` keeps the conversation in memory. `FileSession("chats/ada.json")`
keeps it in a JSON file, written atomically under a lock file, and
`PostgresSession`, in the `postgres` extra, keeps it in PostgreSQL:

```python
from gamecrafters.sdk.sessions import postgres

with postgres.PostgresSession.connect(
    "postgresql://app@127.0.0.1:5432/app", "ada"
) as session:
    runner.run(assistant, "Hi!", session=session)
```

Each session has a revision. A run that finds its session changed since it
read it raises `SessionConflictError` and writes nothing, so of two runs that
continue a session at once, one fails. `pop_turn` removes the last turn, so
that it can be retried.

### Memory

A session keeps one conversation; a memory keeps what agents learn across
conversations, such as a user's preferences, as `MemoryFragment`s. Each
fragment has an owner, such as a user ID, and a namespace that groups the
owner's fragments. `memory_tools` gives an agent's model tools to save, search
and delete the fragments of one owner:

```python
memory = sdk.FileMemory("memories.json")
assistant = sdk.Agent(
    name="assistant",
    model="openai/gpt-5-mini",
    instructions="Save and search what you learn about the user.",
    tools=sdk.memory_tools(memory, owner="ada"),
)
runner = sdk.Runner()
runner.run(assistant, "I'm vegetarian.")
result = runner.run(assistant, "Is the vegetable lasagna right for me?")
```

Code can use a memory directly too:

```python
memory.add(sdk.MemoryFragment(content="Ada lives in Paris.", owner="ada"))
for match in memory.search("Paris", owner="ada", limit=5):
    print(match.fragment.content, match.score)
```

`Memory` keeps fragments in memory, `FileMemory` in a JSON file, written
atomically under a lock file, and `PostgresMemory`, in the `postgres` extra,
in PostgreSQL. A search ranks the owner's fragments in a namespace by the
words of the query, with BM25, and `after` and `before` keep only those made
within a time range. It matches words, not meanings, so the search tool tells
the model to try other words when nothing matches.

### Tool Policies and Approvals

A policy decides before each tool call whether the tool runs. `AllowAll` is
the default; `DenyAll`, `AllowList` and `RequireApproval` come with the
package, and subclasses of `ToolPolicy` can decide anything else. A denied
call never runs: the model gets the denial as the call's result and goes on.

`RequireApproval` asks a callback about the tools whose metadata requires
approval. Without a callback, it defers the call, and the run ends with status
`requires_input` and its pending calls:

```python
@sdk.tool_metadata(requires_approval=True, risk_level="high")
def delete_file(path: str) -> str:
    """Deletes a file.

    Args:
        path: The file's path.
    """
    ...


janitor = sdk.Agent(
    name="janitor", model="openai/gpt-5-mini", tools=[delete_file]
)
runner = sdk.Runner(policy=sdk.RequireApproval())
paused = runner.run(janitor, "Delete old.log.")

for call in paused.pending_tool_calls:
    print(call.name, call.arguments)
decisions = {call.tool_call_id: True for call in paused.pending_tool_calls}
result = runner.resume(janitor, paused, decisions)
```

A decision is `True`, `False` or a `ToolDecision` with a reason. A paused
result can be saved with `model_dump_json()` and resumed in another process
from `sdk.RunResult.model_validate_json(...)`; a run that had a session
resumes with the same session.

### Streaming

`Runner.stream` and `Runner.astream` yield a run's events as they arrive and
end with the result:

```python
for event in runner.stream(assistant, "What is the weather in Paris?"):
    match event:
        case sdk.TextDeltaEvent(delta=delta):
            print(delta, end="", flush=True)
        case sdk.ToolCallEvent(tool_call=tool_call):
            print(f"\n[{tool_call.function.name}]")
        case sdk.RunResultEvent(result=result):
            print()
```

The other events are `ReasoningDeltaEvent` and `ToolResultEvent`. A streamed
run ends with the same messages, status and usage as `run` would, and closing
the iterator stops the run before its next request or tool call.
OpenAI-compatible providers report a stream's token usage only when asked,
with `model_settings={"stream_options": {"include_usage": True}}`.

### Tracing

Trace sinks passed to a `Runner` receive structured events for runs
(`run.started`, `run.completed`, ...), model requests (`model.*`) and tool
calls (`tool.*`), each with a schema version, the run and trace IDs, the
agent's and run's tags and metadata, and previews of tool arguments and
results:

```python
runner = sdk.Runner(trace_sinks=[sdk.JsonLinesTraceSink("traces.jsonl")])
```

`InMemoryTraceSink` keeps the events in memory, and `OpenTelemetryTraceSink`
from `gamecrafters.sdk.observability.otel`, in the `opentelemetry` extra,
turns them into spans with the OpenTelemetry GenAI attributes. A run that gets
a `trace_id` and a `parent_run_id` joins a trace that a service started.

### Built-in Tools

The package comes with tools for agents that work on code, after aisuite's
toolkits. `ShellTool` runs command lines in a folder, and the file tools work
on the files under a root folder: `GlobTool` finds files by a glob pattern,
`GrepTool` searches their lines for a regular expression, `ReadFileTool` reads
lines of a file, `WriteFileTool` writes a file and `EditFileTool` replaces
text in one:

```python
root = "path/to/project"
coder = sdk.Agent(
    name="coder",
    model="openai/gpt-5-mini",
    tools=[
        sdk.ShellTool(root, allowed_commands=["uv run pytest", "git diff"]),
        sdk.GlobTool(root),
        sdk.GrepTool(root),
        sdk.ReadFileTool(root),
        sdk.EditFileTool(root),
    ],
)
runner = sdk.Runner(policy=sdk.RequireApproval())
result = runner.run(coder, "Make the failing test in tests/ pass.")
```

The metadata of `ShellTool`, `WriteFileTool` and `EditFileTool` requires
approval, so `RequireApproval` pauses the run before each command and each
change, as [Tool Policies and Approvals](#tool-policies-and-approvals)
describes; the other tools run without asking. A call that a tool cannot
carry out, such as a command that it does not allow or a file that does not
exist, returns an `error` for the model to correct. Arguments of the wrong
type raise `ValueError`, as they do for other tools.

`ShellTool` runs a command line if it is one of its `allowed_commands` or
starts with one and a space, or any command line with `allow_all=True`. The
command line runs as a program and its arguments, without a shell, so pipes,
redirection and `&&` are refused; `allow_shell=True`, which needs `allow_all`,
runs it in `/bin/sh` or `cmd.exe` instead. A command gets no input and runs
for `timeout` seconds, 30 by default, or as long as its call asks, up to
`max_timeout`; one that runs out of time is killed with the processes that it
started. A call returns the command's `exit_code`, `stdout`, `stderr` and
`timed_out`, and an output longer than `max_output_chars` loses its middle.
The tool is no sandbox: an allowed program, such as `git` or `python`, does
whatever its arguments say, and commands get the environment variables of the
process, API keys included, unless `env` gives them others.

The file tools take paths relative to their root and refuse paths that lead
out of it, through `..`, an absolute path or a link. `glob` and `grep` skip
folders such as `.git`, `.venv` and `node_modules` unless a call names one,
and take `ignore` and `max_results` options. `grep` takes Python regular
expressions and skips binary files, `read_file` reads up to `max_lines` lines
from a line `offset`, and `edit_file` replaces text only when the file holds
it the expected number of times, once by default.

### Agents as Tools

`agent_tool` presents an agent to other agents as a tool that takes text:

```python
researcher = sdk.Agent(
    name="researcher",
    model="openai/gpt-5-mini",
    instructions="Research the question and answer briefly.",
)
manager = sdk.Agent(
    name="manager",
    model="openai/gpt-5-mini",
    tools=[sdk.agent_tool(researcher)],
)
result = sdk.Runner().run(manager, "Ask the researcher about Paris.")
```

Each call runs the agent in a nested run with the parent's client, policy and
trace sinks, linked to the parent run by its ID, and the nested run's usage
adds to the parent's. Agents that call each other in a cycle stop at the
runner's `max_depth`, 5 by default, with `MaxDepthExceededError`.

### MCP Tools

`MCPClient`, in the `mcp` extra, connects to an MCP server and offers its
tools to agents. It starts a command and talks to it over stdio, or reaches a
running server at a URL over Streamable HTTP:

```python
from gamecrafters.sdk.tools import mcp

with mcp.MCPClient(command="uvx", args=["mcp-server-time"]) as client:
    assistant = sdk.Agent(
        name="assistant", model="openai/gpt-5-mini", tools=client.tools()
    )
    result = sdk.Runner().run(assistant, "What time is it in Tokyo?")
```

The tools run on the server while the client is connected. The model gets
each tool's JSON Schema as the server describes it, and the server validates
the arguments; an error that it reports goes back to the model as the call's
result. `tools()` takes the names of the tools to offer, `use_tool_prefix` to
name them after the client's `name`, and the `metadata` that tool policies
read. A client keeps its connection on a background thread, so sync and async
runs can share it, and `async with` connects without blocking the event loop.
A server over HTTP takes `server_url`, with `headers` and `timeout`.

The tools of MCP servers are `SchemaTool`s, which give their own name,
description and JSON Schema; subclass `sdk.SchemaTool` for other tools of that
kind.

### Evaluation

An `Evaluator` scores runs against test cases: a judge model grades the final
answer, and trajectory checks read the run's steps:

```python
case = sdk.TestCase(
    id="weather",
    input="What is the weather in Paris?",
    expected_tools=["get_weather"],
    reference_answer="Sunny and 21 °C.",
    max_steps=4,
)
result = sdk.Runner().run(assistant, case.input)

evaluator = sdk.Evaluator(judge_model="openai/gpt-5-mini")
print(evaluator.evaluate_trajectory(case, result).passed)
print(evaluator.evaluate_final_response(case, result).overall_score)
```

`evaluate_single_step` checks one assistant message against the expected
tools. A judge answer that doesn't parse is reported in the result's `errors`.

### Workflows

A workflow runs steps that update a typed state until it reaches `END`:

```python
from typing import Any


class Review(pydantic.BaseModel):
    draft: str = ""
    approved: bool = False


workflow = sdk.Workflow(Review, name="review", max_steps=20)


@workflow.step()
def write(state: Review) -> dict[str, Any]:
    return {"draft": state.draft + "More text. "}


@workflow.step()
def check(state: Review) -> dict[str, Any]:
    return {"approved": len(state.draft) > 20}


workflow.connect(sdk.START, "write")
workflow.connect("write", "check")
workflow.connect(
    "check",
    ["write", sdk.END],
    condition=lambda state: sdk.END if state.approved else "write",
)
result = workflow.run(Review())
```

Steps are sync or async functions that return the fields they change, or
agents added with `add_agent_step`. The result keeps a snapshot of the state
after every step, and a workflow that runs more than `max_steps` steps raises
`StepLimitExceededError`.

[Back to top](#readme-top)

## Roadmap

Track planned work and known problems in the [issue tracker][issues-url].

[Back to top](#readme-top)

## Contributing

Use issues to discuss bugs and proposals. To submit a code change:

1. Fork the repository.
2. Create a branch: `git checkout -b feature/feature-name`.
3. Make your changes, then run the checks from the repository root:

   ```sh
   uv sync
   uv run pytest
   uv run black --check src tests
   uv run mypy
   uv run pylint src
   uv run pylint --disable=missing-module-docstring,missing-function-docstring tests
   ```

4. Commit your changes: `git commit -m "feat: Describe the change"`.
5. Push your branch: `git push origin feature/feature-name`.
6. Open a pull request describing the change and how you verified it.

The live tests in `tests/integration` run only for the providers whose API
keys are set. `AGENT_TEST_<PROVIDER>_MODEL`, such as `AGENT_TEST_OPENAI_MODEL`,
overrides the model they use, and `uv run pytest -m "not integration"` leaves
them out. The PostgreSQL session and memory tests run when
`AGENT_TEST_POSTGRES_DSN` names a database that they may write to.

The code is in `src/gamecrafters/sdk`, with a subpackage for each area:
`agents`, `errors`, `evaluation`, `framework` (messages and output parsers),
`memory`, `observability` (tracing), `optimization` (empty for now),
`sessions`, `tools` (built-in tools and MCP), `utilities` (schema tools, tool
metadata and shared files) and `workflow`. The `gamecrafters.sdk` package
re-exports the public API.

[Back to top](#readme-top)

## Contact

GameCrafters: [support@gamecrafters.io](mailto:support@gamecrafters.io)

[Back to top](#readme-top)

## License

This project is licensed under the MIT License.

[Back to top](#readme-top)

[genai]: https://github.com/gamecrafters-io/gamecrafters-genai-python
[pypi-shield]: https://img.shields.io/pypi/v/gamecrafters-agent.svg?style=for-the-badge
[pypi-url]: https://pypi.org/project/gamecrafters-agent/
[python-shield]: https://img.shields.io/badge/python-3.14%2B-blue.svg?style=for-the-badge
[issues-shield]: https://img.shields.io/github/issues/gamecrafters-io/gamecrafters-agent-python.svg?style=for-the-badge
[issues-url]: https://github.com/gamecrafters-io/gamecrafters-agent-python/issues
[license-shield]: https://img.shields.io/pypi/l/gamecrafters-agent.svg?style=for-the-badge
