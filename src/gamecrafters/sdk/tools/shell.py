"""Shell: the built-in `shell` tool, which runs commands in a folder.

`ShellTool` lets a model run command lines in a working folder and returns
their exit code and output, after aisuite's shell toolkit. It runs only the
commands that it allows, for a limited time, with no input:

    shell = sdk.ShellTool("path/to/project", allowed_commands=["git", "uv"])
    coder = sdk.Agent(name="coder", model="openai/gpt-5-mini", tools=[shell])

A command line runs as a program and its arguments, without a shell, so it
cannot hold the shell's operators, such as pipes and `&&`. With
`allow_shell=True`, it runs in the system's shell, `/bin/sh` or `cmd.exe`,
which can run anything, so `allow_shell` needs `allow_all` too. A command
that runs out of time is killed, with the processes that it started.

The tool is no sandbox: an allowed program does whatever its arguments say,
and commands get the environment of the process, API keys included, unless
`env` gives them another. Its metadata asks for approval of each call, which
`RequireApproval` enforces.
"""

from collections.abc import Iterable, Mapping
import contextlib
import os
import pathlib
import platform
import shlex
import signal
import subprocess
import sys
from typing import Any, override

from gamecrafters.sdk.utilities import tools as tools_lib

# The characters of the shell's operators, which a command line without a
# shell cannot hold: pipes, redirection, and commands that run one after
# another or in the background.
_OPERATORS = frozenset("|&;<>\n\r")
# The shell that runs command lines when the tool allows shell syntax.
_SHELL = "cmd.exe" if sys.platform == "win32" else "/bin/sh"
# How many seconds a killed command has to finish writing its output.
_DRAIN_SECONDS = 5.0


class ShellTool(tools_lib.SchemaTool):
    """The `shell` tool, which runs command lines in a working folder.

    A call returns the command's `exit_code`, None if it timed out; its
    `stdout` and `stderr`; and `timed_out`. A command line that may not or
    cannot run returns an `error` instead, which the model can correct.

    Attributes:
        cwd: The folder that commands run in, as an absolute path.
        allowed_commands: The commands that may run, unless `allow_all` is
            true: a command line runs if it is one of them, or starts with
            one and a space, as "git status" does for "git".
        allow_all: Whether any command line may run.
        allow_shell: Whether command lines run in the system's shell.
        timeout: How many seconds a command may run, unless its call asks
            for another time.
        max_timeout: The most seconds that a call may ask for.
        max_output_chars: How many characters of each output of a command
            the model gets: a longer output loses its middle.
        env: The environment variables of the commands, or None for those of
            the process.
    """

    name = "shell"
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": 'The command line, such as "git status".',
            },
            "timeout_seconds": {
                "type": "number",
                "description": "How many seconds the command may run.",
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(
        risk_level="high", requires_approval=True, category="shell"
    )

    def __init__(
        self,
        cwd: str | os.PathLike[str],
        *,
        allowed_commands: Iterable[str] = (),
        allow_all: bool = False,
        allow_shell: bool = False,
        timeout: float = 30.0,
        max_timeout: float = 600.0,
        max_output_chars: int = 20_000,
        env: Mapping[str, str] | None = None,
    ):
        """Initializes the tool.

        Args:
            cwd: The folder that commands run in.
            allowed_commands: The commands that may run, such as ["git",
                "uv run pytest"]: a command line runs if it is one of them,
                or starts with one and a space.
            allow_all: Whether any command line may run, in place of
                `allowed_commands`.
            allow_shell: Whether command lines run in the system's shell,
                which lets them use pipes, redirection and the like. Needs
                `allow_all`.
            timeout: How many seconds a command may run, unless its call asks
                for another time.
            max_timeout: The most seconds that a call may ask for.
            max_output_chars: How many characters of each output of a command
                the model gets.
            env: The environment variables of the commands, or None for those
                of the process.

        Raises:
            TypeError: `allowed_commands` is a string, not a list of them.
            ValueError: `cwd` is not a folder; `allowed_commands` and
                `allow_all` are both missing or both given; `allow_shell` is
                given without `allow_all`; an allowed command is empty; or a
                limit is not positive.
        """
        if isinstance(allowed_commands, str):
            raise TypeError(
                "allowed_commands must be a list of commands, not a string."
            )
        path = pathlib.Path(cwd).expanduser()
        if not path.is_dir():
            raise ValueError(
                f"cwd must be a folder that exists, got {os.fspath(cwd)!r}."
            )
        commands = tuple(command.strip() for command in allowed_commands)
        if not all(commands):
            raise ValueError("allowed_commands must not hold empty commands.")
        if allow_all == bool(commands):
            raise ValueError(
                "ShellTool takes either allowed_commands or allow_all=True."
            )
        if allow_shell and not allow_all:
            raise ValueError(
                "allow_shell needs allow_all=True: a shell runs whatever a"
                " command line holds, which allowed_commands cannot limit."
            )
        if timeout <= 0 or max_timeout < timeout:
            raise ValueError(
                "timeout must be positive and at most max_timeout, got"
                f" {timeout} and {max_timeout}."
            )
        if max_output_chars < 1:
            raise ValueError(
                f"max_output_chars must be at least 1, got {max_output_chars}."
            )
        self.cwd = path.resolve()
        self.allowed_commands = commands
        self.allow_all = allow_all
        self.allow_shell = allow_shell
        self.timeout = timeout
        self.max_timeout = max_timeout
        self.max_output_chars = max_output_chars
        self.env = None if env is None else dict(env)

    @property
    def description(self) -> str:
        """What the tool does, for the model, with its folder and limits."""
        sentences = [
            f"Runs a command line on {platform.system()} in the folder"
            f" {self.cwd}, with no input, and returns its exit code, its"
            " stdout and stderr, and whether it timed out."
        ]
        if self.allow_shell:
            sentences.append(f"The command line runs in {_SHELL}.")
        else:
            sentences.append(
                "The command line runs as a program and its arguments, not in"
                " a shell, so it cannot hold |, &, ;, <, > or line breaks: run"
                " one command at a time."
            )
        if not self.allow_all:
            allowed = ", ".join(f'"{c}"' for c in self.allowed_commands)
            sentences.append(
                "Only the command lines that start with one of these commands"
                f" may run: {allowed}."
            )
        sentences.append(
            f"A command times out after {self.timeout:g} seconds, unless"
            f" timeout_seconds asks for up to {self.max_timeout:g}."
        )
        return " ".join(sentences)

    @override
    def call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Runs a command line, or returns why it may not run.

        Args:
            arguments: The call's `command` and, if it gives one,
                `timeout_seconds`.

        Returns:
            The command's `exit_code`, `stdout`, `stderr` and `timed_out`;
            or an `error`, for a command line that may not or cannot run.

        Raises:
            ValueError: An argument is missing or has the wrong type.
        """
        command = arguments.get("command")
        if not isinstance(command, str):
            raise ValueError(
                "Invalid arguments for tool 'shell': 'command' must be a"
                f" string, got {command!r}."
            )
        timeout = arguments.get("timeout_seconds")
        if timeout is None:
            timeout = self.timeout
        elif isinstance(timeout, bool) or not isinstance(timeout, int | float):
            raise ValueError(
                "Invalid arguments for tool 'shell': 'timeout_seconds' must"
                f" be a number, got {timeout!r}."
            )
        command = command.strip()
        refusal = self._refusal(command, timeout)
        if refusal is not None:
            return {"error": refusal}
        return self._run(command, min(timeout, self.max_timeout))

    def _refusal(self, command: str, timeout: float) -> str | None:
        """Returns why a command line may not run, or None if it may."""
        if not command:
            return "The command line is empty."
        if timeout <= 0:
            return f"timeout_seconds must be positive, got {timeout}."
        if not self.allow_shell and not _OPERATORS.isdisjoint(command):
            return (
                "The command line holds a shell operator or a line break, but"
                " this tool runs a program without a shell: run one command"
                " at a time, without |, &, ;, < or >."
            )
        if not self.allow_all and not any(
            command == allowed or command.startswith(f"{allowed} ")
            for allowed in self.allowed_commands
        ):
            allowed = ", ".join(f'"{c}"' for c in self.allowed_commands)
            return f"The command is not allowed. Allowed commands: {allowed}."
        return None

    def _run(self, command: str, timeout: float) -> dict[str, Any]:
        """Runs an allowed command line and returns its outcome."""
        # Windows hands a program its command line as text, so only POSIX
        # splits it into arguments.
        args: str | list[str] = command
        if not self.allow_shell and sys.platform != "win32":
            try:
                args = shlex.split(command)
            except ValueError as e:
                return {"error": f"Cannot parse the command line: {e}."}
        try:
            process = subprocess.Popen(
                args,
                cwd=self.cwd,
                env=self.env,
                shell=self.allow_shell,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                # A process group of its own on POSIX, so that a timeout
                # kills the processes that the command started too.
                start_new_session=True,
            )
        except OSError as e:
            return {"error": f"Cannot run the command: {e}."}
        with process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                _kill(process)
                stdout, stderr = _drain(process)
                timed_out = True
        return {
            "exit_code": None if timed_out else process.returncode,
            "stdout": self._output(stdout),
            "stderr": self._output(stderr),
            "timed_out": timed_out,
        }

    def _output(self, data: bytes) -> str:
        """Returns an output of a command as text, shortened to the limit."""
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        if len(text) <= self.max_output_chars:
            return text
        head = self.max_output_chars // 2
        tail = self.max_output_chars - head
        return (
            f"{text[:head]}\n[... {len(text) - self.max_output_chars}"
            f" characters left out ...]\n{text[-tail:]}"
        )


def _kill(process: subprocess.Popen[bytes]) -> None:
    """Kills a process and the processes that it started."""
    if sys.platform == "win32":
        with contextlib.suppress(OSError):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    else:
        # POSIX names, which pylint doesn't know when it runs on Windows.
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)  # pylint: disable=no-member
    process.kill()


def _drain(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    """Returns what a killed process wrote, waiting a little for the rest."""
    try:
        return process.communicate(timeout=_DRAIN_SECONDS)
    except subprocess.TimeoutExpired as e:
        # A process that left the group still holds an output open.
        return e.stdout or b"", e.stderr or b""
