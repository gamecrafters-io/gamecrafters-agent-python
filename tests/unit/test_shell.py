import asyncio
import json
import os
import pathlib
import shlex
import subprocess
import sys
import time

import pytest

from gamecrafters import sdk
from tests.unit import fakes


def _command(*args: str) -> str:
    """Returns the command line that runs this Python with arguments."""
    if sys.platform == "win32":
        return subprocess.list2cmdline([sys.executable, *args])
    return shlex.join([sys.executable, *args])


def _python(code: str) -> str:
    """Returns the command line that runs Python code.

    The code cannot hold the shell's operators, such as ;, which the tool
    refuses without a shell.
    """
    return _command("-c", code)


# The command that runs this Python, as allowed_commands names it.
_PYTHON = _command()


def test_shell_tool_runs_an_allowed_command(tmp_path):
    shell = sdk.ShellTool(tmp_path, allowed_commands=[_PYTHON])

    result = shell.call({"command": _python("print(42)")})

    assert result == {
        "exit_code": 0,
        "stdout": "42\n",
        "stderr": "",
        "timed_out": False,
    }


def test_shell_tool_runs_commands_in_its_folder(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    result = shell.call(
        {"command": _python("print(__import__('os').getcwd())")}
    )

    assert pathlib.Path(result["stdout"].strip()).samefile(tmp_path)


def test_shell_tool_returns_the_exit_code_and_stderr(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)
    code = "(__import__('sys').stderr.write('oops'), __import__('sys').exit(7))"

    result = shell.call({"command": _python(code)})

    assert result == {
        "exit_code": 7,
        "stdout": "",
        "stderr": "oops",
        "timed_out": False,
    }


def test_shell_tool_refuses_commands_that_it_does_not_allow(tmp_path):
    shell = sdk.ShellTool(tmp_path, allowed_commands=["git status", _PYTHON])

    for command in ("git log", "git statusx", "rm -rf build"):
        assert shell.call({"command": command}) == {
            "error": (
                "The command is not allowed. Allowed commands:"
                f' "git status", "{_PYTHON}".'
            )
        }


@pytest.mark.parametrize(
    "command",
    [
        "git status > out.txt",
        "git status | more",
        "git status && git log",
        "git status; git log",
        "git status & git log",
        "git status\ngit log",
    ],
)
def test_shell_tool_refuses_shell_operators_without_a_shell(tmp_path, command):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    result = shell.call({"command": command})

    assert "shell operator" in result["error"]
    assert not (tmp_path / "out.txt").exists()


def test_shell_tool_runs_shell_syntax_in_a_shell(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True, allow_shell=True)

    result = shell.call({"command": f"{_python('print(42)')} > out.txt"})

    assert result["exit_code"] == 0
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "42\n"


def test_shell_tool_stops_a_command_that_runs_out_of_time(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True, timeout=2)
    code = "(print('started', flush=True), __import__('time').sleep(30))"

    started = time.monotonic()
    result = shell.call({"command": _python(code)})

    assert time.monotonic() - started < 15
    assert result["timed_out"] is True
    assert result["exit_code"] is None
    assert "started" in result["stdout"]


def test_shell_tool_stops_the_processes_that_a_command_started(tmp_path):
    # The child would write late.txt three seconds after it starts, which is
    # after the timeout and before the test looks.
    (tmp_path / "parent.py").write_text(
        "import subprocess\n"
        "import sys\n"
        "import time\n"
        "\n"
        "subprocess.Popen([sys.executable, '-c', 'import time;"
        ' time.sleep(3); open("late.txt", "w").close()\'])\n'
        "print('started', flush=True)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    shell = sdk.ShellTool(tmp_path, allow_all=True, timeout=1.5)

    result = shell.call({"command": _command("parent.py")})
    time.sleep(3.5)

    assert result["timed_out"] is True
    assert "started" in result["stdout"]
    assert not (tmp_path / "late.txt").exists()


def test_shell_tool_caps_the_time_that_a_call_asks_for(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True, timeout=1, max_timeout=1.5)

    started = time.monotonic()
    result = shell.call(
        {
            "command": _python("__import__('time').sleep(30)"),
            "timeout_seconds": 100,
        }
    )

    assert time.monotonic() - started < 15
    assert result["timed_out"] is True


def test_shell_tool_shortens_long_outputs_in_the_middle(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True, max_output_chars=10)

    result = shell.call({"command": _python("print('x' * 100)")})

    assert result["stdout"] == (
        "xxxxx\n[... 91 characters left out ...]\nxxxx\n"
    )


def test_shell_tool_gives_commands_its_environment(tmp_path):
    shell = sdk.ShellTool(
        tmp_path,
        allow_all=True,
        env={**os.environ, "AGENT_SHELL_TEST": "hello"},
    )

    result = shell.call(
        {
            "command": _python(
                "print(__import__('os').environ['AGENT_SHELL_TEST'])"
            )
        }
    )

    assert result["stdout"] == "hello\n"


def test_shell_tool_reports_a_command_that_cannot_run(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    result = shell.call({"command": "no-such-program-of-the-shell-tool --help"})

    assert result["error"].startswith("Cannot run the command:")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows hands a program its command line as text.",
)
def test_shell_tool_reports_a_command_line_that_it_cannot_parse(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    assert shell.call({"command": "echo 'unclosed"}) == {
        "error": "Cannot parse the command line: No closing quotation."
    }


def test_shell_tool_refuses_empty_commands_and_timeouts(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    assert shell.call({"command": "  "}) == {
        "error": "The command line is empty."
    }
    assert shell.call(
        {"command": _python("print(1)"), "timeout_seconds": 0}
    ) == {"error": "timeout_seconds must be positive, got 0."}


def test_shell_tool_raises_for_arguments_of_the_wrong_type(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    with pytest.raises(ValueError, match="'command' must be a string"):
        shell.call({})
    with pytest.raises(ValueError, match="'timeout_seconds' must be a number"):
        shell.call({"command": "git status", "timeout_seconds": "10"})
    with pytest.raises(ValueError, match="'timeout_seconds' must be a number"):
        shell.call({"command": "git status", "timeout_seconds": True})


def test_shell_tool_refuses_settings_that_do_not_fit(tmp_path):
    with pytest.raises(
        ValueError, match="either allowed_commands or allow_all"
    ):
        sdk.ShellTool(tmp_path)
    with pytest.raises(
        ValueError, match="either allowed_commands or allow_all"
    ):
        sdk.ShellTool(tmp_path, allowed_commands=["git"], allow_all=True)
    with pytest.raises(ValueError, match="allow_shell needs allow_all"):
        sdk.ShellTool(tmp_path, allowed_commands=["git"], allow_shell=True)
    with pytest.raises(TypeError, match="not a string"):
        sdk.ShellTool(tmp_path, allowed_commands="git")
    with pytest.raises(ValueError, match="empty commands"):
        sdk.ShellTool(tmp_path, allowed_commands=["git", " "])
    with pytest.raises(ValueError, match="cwd must be a folder"):
        sdk.ShellTool(tmp_path / "missing", allow_all=True)
    with pytest.raises(ValueError, match="timeout must be positive"):
        sdk.ShellTool(tmp_path, allow_all=True, timeout=0)
    with pytest.raises(ValueError, match="timeout must be positive"):
        sdk.ShellTool(tmp_path, allow_all=True, timeout=10, max_timeout=5)
    with pytest.raises(ValueError, match="max_output_chars"):
        sdk.ShellTool(tmp_path, allow_all=True, max_output_chars=0)


def test_shell_tool_describes_its_folder_commands_and_limits(tmp_path):
    shell = sdk.ShellTool(
        tmp_path,
        allowed_commands=["git", "uv run pytest"],
        timeout=20,
        max_timeout=60,
    )

    definition = shell.definition()["function"]

    assert definition["name"] == "shell"
    assert definition["parameters"]["required"] == ["command"]
    assert str(tmp_path.resolve()) in definition["description"]
    assert '"git", "uv run pytest"' in definition["description"]
    assert "not in a shell" in definition["description"]
    assert "after 20 seconds" in definition["description"]
    assert "up to 60" in definition["description"]
    assert shell.metadata == sdk.ToolMetadata(
        risk_level="high", requires_approval=True, category="shell"
    )


def test_shell_tool_with_a_shell_names_the_shell(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True, allow_shell=True)

    assert ("cmd.exe" if sys.platform == "win32" else "/bin/sh") in (
        shell.description
    )
    assert "Only the command lines" not in shell.description


def test_shell_tool_runs_commands_in_async_runs(tmp_path):
    shell = sdk.ShellTool(tmp_path, allow_all=True)

    result = asyncio.run(shell.acall({"command": _python("print(42)")}))

    assert result["stdout"] == "42\n"


def test_runs_give_the_model_the_outcome_of_a_command(tmp_path):
    arguments = json.dumps({"command": _python("print(42)")})
    runner, fake = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "shell", arguments)),
        fakes.answer("It printed 42."),
    )
    coder = sdk.Agent(
        name="coder",
        model=fakes.MODEL,
        tools=[sdk.ShellTool(tmp_path, allowed_commands=[_PYTHON])],
    )

    result = runner.run(coder, "Run the script.")

    assert result.final_output == "It printed 42."
    assert json.loads(fake.requests[1]["messages"][-1]["content"]) == {
        "exit_code": 0,
        "stdout": "42\n",
        "stderr": "",
        "timed_out": False,
    }


def test_require_approval_pauses_commands_before_they_run(tmp_path):
    arguments = json.dumps({"command": _python("open('ran.txt', 'w').close()")})
    runner, _ = fakes.runner(
        fakes.calls_tools(fakes.tool_call("call-1", "shell", arguments)),
        policy=sdk.RequireApproval(),
    )
    coder = sdk.Agent(
        name="coder",
        model=fakes.MODEL,
        tools=[sdk.ShellTool(tmp_path, allow_all=True)],
    )

    result = runner.run(coder, "Make a file.")

    assert result.status == "requires_input"
    assert [call.name for call in result.pending_tool_calls] == ["shell"]
    assert not (tmp_path / "ran.txt").exists()
