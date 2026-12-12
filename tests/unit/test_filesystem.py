import json
import subprocess
import sys

import pytest

from gamecrafters import sdk
from tests.unit import fakes


def _write(path, text):
    """Writes a file's text with its line breaks as they are, as bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


@pytest.fixture(name="root")
def _root(tmp_path):
    """A project folder of a few files, beside a file outside of it."""
    root = tmp_path / "project"
    _write(root / "README.md", "# Demo\n")
    _write(root / "src" / "app.py", "def main():\n    print('hello')\n")
    _write(root / "src" / "util.py", "def helper():\n    return 42\n")
    (root / "src" / "data.bin").write_bytes(b"\0\1hello")
    _write(root / "docs" / "guide.md", "Say hello.\n")
    _write(root / "node_modules" / "pkg" / "index.js", "print('hello')\n")
    _write(tmp_path / "secret.txt", "hello from outside\n")
    return root.resolve()


def test_glob_finds_files_by_pattern(root):
    glob = sdk.GlobTool(root)

    assert glob.call({"pattern": "**/*.py"}) == {
        "files": ["src/app.py", "src/util.py"],
        "truncated": False,
    }
    assert glob.call({"pattern": "*.md"})["files"] == ["README.md"]
    assert glob.call({"pattern": "**/*.md"})["files"] == [
        "README.md",
        "docs/guide.md",
    ]
    assert glob.call({"pattern": "*.py", "path": "src"})["files"] == [
        "src/app.py",
        "src/util.py",
    ]


def test_glob_skips_ignored_folders_unless_the_call_names_one(root):
    assert sdk.GlobTool(root).call({"pattern": "**/*.js"})["files"] == []
    assert sdk.GlobTool(root).call(
        {"pattern": "**/*.js", "path": "node_modules"}
    )["files"] == ["node_modules/pkg/index.js"]
    assert sdk.GlobTool(root, ignore=()).call({"pattern": "**/*.js"})[
        "files"
    ] == ["node_modules/pkg/index.js"]


def test_glob_returns_at_most_max_results(root):
    result = sdk.GlobTool(root, max_results=2).call({"pattern": "**/*"})

    assert len(result["files"]) == 2
    assert result["truncated"] is True


def test_glob_reports_bad_folders_and_patterns(root):
    glob = sdk.GlobTool(root)

    assert glob.call({"pattern": "*", "path": "missing"}) == {
        "error": "missing does not exist."
    }
    assert glob.call({"pattern": "*", "path": "README.md"}) == {
        "error": "README.md is a file, not a folder."
    }
    assert glob.call({"pattern": ""}) == {"error": "The pattern is empty."}


def test_grep_finds_matching_lines(root):
    result = sdk.GrepTool(root).call({"pattern": "hello"})

    assert result == {
        "matches": [
            {"path": "docs/guide.md", "line": 1, "text": "Say hello."},
            {"path": "src/app.py", "line": 2, "text": "    print('hello')"},
        ],
        "truncated": False,
    }


def test_grep_takes_expressions_case_globs_and_files(root):
    grep = sdk.GrepTool(root)

    def paths(arguments):
        return [match["path"] for match in grep.call(arguments)["matches"]]

    assert paths({"pattern": r"def \w+\(\)"}) == ["src/app.py", "src/util.py"]
    assert not paths({"pattern": "HELLO"})
    assert paths({"pattern": "HELLO", "ignore_case": True}) == [
        "docs/guide.md",
        "src/app.py",
    ]
    assert paths({"pattern": "hello", "glob": "*.py"}) == ["src/app.py"]
    assert paths({"pattern": "hello", "glob": "docs/*.md"}) == ["docs/guide.md"]
    assert grep.call({"pattern": "def", "path": "src/util.py"}) == {
        "matches": [
            {"path": "src/util.py", "line": 1, "text": "def helper():"}
        ],
        "truncated": False,
    }


def test_grep_returns_at_most_max_results(root):
    result = sdk.GrepTool(root, max_results=1).call({"pattern": "hello"})

    assert result == {
        "matches": [{"path": "docs/guide.md", "line": 1, "text": "Say hello."}],
        "truncated": True,
    }


def test_grep_cuts_long_lines_short(root):
    _write(root / "long.txt", "needle" + "x" * 600 + "\n")

    [match] = sdk.GrepTool(root).call({"pattern": "needle"})["matches"]

    assert (
        match["text"] == "needle" + "x" * 494 + " [... 106 characters left out]"
    )


def test_grep_reports_bad_expressions_and_paths(root):
    grep = sdk.GrepTool(root)

    assert grep.call({"pattern": "("})["error"].startswith(
        "Invalid regular expression '(':"
    )
    assert grep.call({"pattern": "x", "path": "missing"}) == {
        "error": "missing does not exist."
    }


def test_read_file_reads_the_lines_of_a_file(root):
    assert sdk.ReadFileTool(root).call({"path": "src/app.py"}) == {
        "path": "src/app.py",
        "start_line": 1,
        "end_line": 2,
        "total_lines": 2,
        "content": "def main():\n    print('hello')",
    }


def test_read_file_reads_a_range_of_lines(root):
    _write(root / "lines.txt", "".join(f"line {n}\n" for n in range(1, 11)))
    read = sdk.ReadFileTool(root, max_lines=3)

    assert read.call({"path": "lines.txt", "offset": 4, "limit": 2}) == {
        "path": "lines.txt",
        "start_line": 4,
        "end_line": 5,
        "total_lines": 10,
        "content": "line 4\nline 5",
    }
    assert read.call({"path": "lines.txt", "offset": 9.0})["content"] == (
        "line 9\nline 10"
    )
    assert read.call({"path": "lines.txt", "limit": 100})["end_line"] == 3
    assert read.call({"path": "lines.txt", "offset": 11}) == {
        "error": "lines.txt has 10 lines, fewer than offset 11."
    }


def test_read_file_reads_windows_line_breaks_and_empty_files(root):
    (root / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
    (root / "empty.txt").write_bytes(b"")
    read = sdk.ReadFileTool(root)

    assert read.call({"path": "crlf.txt"})["content"] == "one\ntwo"
    assert read.call({"path": "empty.txt"}) == {
        "path": "empty.txt",
        "start_line": 1,
        "end_line": 0,
        "total_lines": 0,
        "content": "",
    }


def test_read_file_cuts_long_lines_short(root):
    _write(root / "wide.txt", "y" * 2005 + "\n")

    content = sdk.ReadFileTool(root).call({"path": "wide.txt"})["content"]

    assert content == "y" * 2000 + " [... 5 characters left out]"


def test_read_file_reports_what_it_cannot_read(root):
    read = sdk.ReadFileTool(root)

    assert read.call({"path": "src/data.bin"}) == {
        "error": "src/data.bin is not a text file."
    }
    assert read.call({"path": "src"}) == {
        "error": "src is a folder, not a file."
    }
    assert read.call({"path": "missing.py"}) == {
        "error": "missing.py does not exist."
    }
    assert read.call({"path": "src/app.py", "offset": 0}) == {
        "error": "offset must be at least 1, got 0."
    }
    assert read.call({"path": "src/app.py", "limit": 0}) == {
        "error": "limit must be at least 1, got 0."
    }


def test_write_file_creates_and_replaces_files(root):
    write = sdk.WriteFileTool(root)

    assert write.call({"path": "notes/todo.txt", "content": "one\ntwo\n"}) == {
        "path": "notes/todo.txt",
        "created": True,
    }
    assert (root / "notes" / "todo.txt").read_bytes() == b"one\ntwo\n"
    assert write.call({"path": "notes/todo.txt", "content": "three\n"}) == {
        "path": "notes/todo.txt",
        "created": False,
    }
    assert (root / "notes" / "todo.txt").read_bytes() == b"three\n"


def test_write_file_reports_what_it_cannot_write(root):
    write = sdk.WriteFileTool(root)

    assert write.call({"path": "src", "content": "x"}) == {
        "error": "src is a folder, not a file."
    }
    assert write.call({"path": "README.md/notes.txt", "content": "x"})[
        "error"
    ].startswith("Cannot write README.md/notes.txt:")


def test_edit_file_replaces_text(root):
    result = sdk.EditFileTool(root).call(
        {
            "path": "src/util.py",
            "old_text": "return 42",
            "new_text": "return 43",
        }
    )

    assert result == {"path": "src/util.py", "replacements": 1}
    assert (root / "src" / "util.py").read_bytes() == (
        b"def helper():\n    return 43\n"
    )


def test_edit_file_needs_the_expected_number_of_copies(root):
    _write(root / "twice.txt", "same\nsame\n")
    edit = sdk.EditFileTool(root)

    assert edit.call(
        {"path": "twice.txt", "old_text": "same", "new_text": "new"}
    ) == {
        "error": (
            "old_text is in twice.txt 2 times, not 1: give more of the text"
            " around it to pick one place, or set expected_replacements to 2"
            " to replace them all."
        )
    }
    assert edit.call(
        {
            "path": "twice.txt",
            "old_text": "same",
            "new_text": "new",
            "expected_replacements": 2,
        }
    ) == {"path": "twice.txt", "replacements": 2}
    assert (root / "twice.txt").read_bytes() == b"new\nnew\n"


def test_edit_file_keeps_windows_line_breaks(root):
    (root / "crlf.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")

    result = sdk.EditFileTool(root).call(
        {"path": "crlf.txt", "old_text": "one\ntwo", "new_text": "1\n2"}
    )

    assert result == {"path": "crlf.txt", "replacements": 1}
    assert (root / "crlf.txt").read_bytes() == b"1\r\n2\r\nthree\r\n"


def test_edit_file_reports_what_it_cannot_edit(root):
    (root / "latin1.txt").write_bytes(b"caf\xe9\n")
    edit = sdk.EditFileTool(root)

    def error(path, old_text, new_text, **arguments):
        return edit.call(
            {"path": path, "old_text": old_text, "new_text": new_text}
            | arguments
        )["error"]

    assert error("src/util.py", "return 7", "x").startswith(
        "old_text is not in src/util.py:"
    )
    assert error("latin1.txt", "caf", "cof") == "latin1.txt is not UTF-8 text."
    assert error("src/data.bin", "hello", "bye") == (
        "src/data.bin is not a text file."
    )
    assert error("src/util.py", "", "x") == "old_text is empty."
    assert error("src/util.py", "42", "42") == (
        "new_text is the same as old_text."
    )
    assert error("missing.py", "a", "b") == "missing.py does not exist."
    assert error("src/util.py", "42", "43", expected_replacements=0) == (
        "expected_replacements must be at least 1, got 0."
    )
    assert (root / "src" / "util.py").read_bytes() == (
        b"def helper():\n    return 42\n"
    )


def test_file_tools_refuse_paths_outside_the_root(root, tmp_path):
    outside = str(tmp_path / "secret.txt")
    calls = [
        (sdk.GlobTool(root), {"pattern": "*", "path": ".."}),
        (sdk.GrepTool(root), {"pattern": "hello", "path": ".."}),
        (sdk.ReadFileTool(root), {"path": "../secret.txt"}),
        (sdk.ReadFileTool(root), {"path": outside}),
        (sdk.WriteFileTool(root), {"path": "../new.txt", "content": "x"}),
        (
            sdk.EditFileTool(root),
            {"path": outside, "old_text": "hello", "new_text": "bye"},
        ),
    ]

    for tool, arguments in calls:
        assert "is outside the root folder" in tool.call(arguments)["error"]
    assert not (tmp_path / "new.txt").exists()
    assert (tmp_path / "secret.txt").read_bytes() == b"hello from outside\n"


def test_file_tools_do_not_follow_links_out_of_the_root(root, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    _write(tmp_path / "elsewhere" / "notes.txt", "hello from elsewhere\n")
    try:
        (root / "secret-link.txt").symlink_to(tmp_path / "secret.txt")
        (root / "elsewhere-link").symlink_to(
            tmp_path / "elsewhere", target_is_directory=True
        )
        (root / "app-link.py").symlink_to(root / "src" / "app.py")
    except OSError:
        pytest.skip("This system does not let the tests make links.")

    assert (
        "is outside the root folder"
        in sdk.ReadFileTool(root).call({"path": "secret-link.txt"})["error"]
    )
    assert sdk.GrepTool(root).call({"pattern": "from"})["matches"] == []
    assert sdk.ReadFileTool(root).call({"path": "app-link.py"})["path"] == (
        "src/app.py"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Junctions are Windows'.")
def test_file_tools_do_not_follow_junctions(root, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    _write(tmp_path / "elsewhere" / "notes.txt", "hello from elsewhere\n")
    # Making a junction needs no privilege, unlike a symbolic link. The loop
    # junction leads back to the root, which a walk into it would never end.
    for name, target in [("elsewhere", tmp_path / "elsewhere"), ("loop", root)]:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(root / name), str(target)],
            check=True,
            capture_output=True,
        )

    assert sdk.GrepTool(root).call({"pattern": "from"})["matches"] == []
    assert sdk.GlobTool(root).call({"pattern": "**/*.py"})["files"] == [
        "src/app.py",
        "src/util.py",
    ]
    assert (
        "is outside the root folder"
        in sdk.ReadFileTool(root).call({"path": "elsewhere/notes.txt"})["error"]
    )


def test_file_tools_raise_for_arguments_of_the_wrong_type(root):
    with pytest.raises(ValueError, match="'path' must be a string"):
        sdk.ReadFileTool(root).call({})
    with pytest.raises(ValueError, match="'offset' must be an integer"):
        sdk.ReadFileTool(root).call({"path": "src/app.py", "offset": "2"})
    with pytest.raises(ValueError, match="'offset' must be an integer"):
        sdk.ReadFileTool(root).call({"path": "src/app.py", "offset": True})
    with pytest.raises(ValueError, match="'ignore_case' must be a boolean"):
        sdk.GrepTool(root).call({"pattern": "x", "ignore_case": "yes"})
    with pytest.raises(ValueError, match="'content' must be a string"):
        sdk.WriteFileTool(root).call({"path": "a.txt"})


def test_file_tools_refuse_settings_that_do_not_fit(tmp_path):
    with pytest.raises(ValueError, match="root must be a folder"):
        sdk.ReadFileTool(tmp_path / "missing")
    with pytest.raises(ValueError, match="max_results must be at least 1"):
        sdk.GrepTool(tmp_path, max_results=0)
    with pytest.raises(ValueError, match="max_lines must be at least 1"):
        sdk.ReadFileTool(tmp_path, max_lines=0)
    with pytest.raises(TypeError, match="not a string"):
        sdk.GlobTool(tmp_path, ignore=".git")


def test_file_tools_describe_themselves_and_their_risks(root):
    tools = [
        sdk.GlobTool(root),
        sdk.GrepTool(root),
        sdk.ReadFileTool(root),
        sdk.WriteFileTool(root),
        sdk.EditFileTool(root),
    ]

    assert [tool.name for tool in tools] == [
        "glob",
        "grep",
        "read_file",
        "write_file",
        "edit_file",
    ]
    for tool in tools:
        definition = tool.definition()["function"]
        assert str(root) in definition["description"]
        assert definition["parameters"]["additionalProperties"] is False
    reading = sdk.ToolMetadata(risk_level="low", category="filesystem")
    changing = sdk.ToolMetadata(
        risk_level="medium", requires_approval=True, category="filesystem"
    )
    assert [tool.metadata for tool in tools] == [
        reading,
        reading,
        reading,
        changing,
        changing,
    ]


def test_runs_let_the_model_search_and_read_files(root):
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "grep", '{"pattern": "def helper"}')
        ),
        fakes.calls_tools(
            fakes.tool_call("call-2", "read_file", '{"path": "src/util.py"}')
        ),
        fakes.answer("helper returns 42."),
    )
    reader = sdk.Agent(
        name="reader",
        model=fakes.MODEL,
        tools=[sdk.GrepTool(root), sdk.ReadFileTool(root)],
    )

    result = runner.run(reader, "What does helper return?")

    assert result.final_output == "helper returns 42."
    found = json.loads(fake.requests[1]["messages"][-1]["content"])
    assert found["matches"] == [
        {"path": "src/util.py", "line": 1, "text": "def helper():"}
    ]
    read = json.loads(fake.requests[2]["messages"][-1]["content"])
    assert read["content"] == "def helper():\n    return 42"


def test_runs_give_the_model_the_errors_of_file_tools(root):
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "read_file", '{"path": "missing.py"}')
        ),
        fakes.answer("There is no such file."),
    )
    reader = sdk.Agent(
        name="reader", model=fakes.MODEL, tools=[sdk.ReadFileTool(root)]
    )

    result = runner.run(reader, "Read missing.py.")

    assert result.status == "completed"
    assert json.loads(fake.requests[1]["messages"][-1]["content"]) == {
        "error": "missing.py does not exist."
    }


def test_require_approval_pauses_edits_but_not_reads(root):
    edit = json.dumps(
        {"path": "src/util.py", "old_text": "42", "new_text": "43"}
    )
    runner, _ = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call("call-1", "read_file", '{"path": "src/util.py"}'),
            fakes.tool_call("call-2", "edit_file", edit),
        ),
        policy=sdk.RequireApproval(),
    )
    coder = sdk.Agent(
        name="coder",
        model=fakes.MODEL,
        tools=[sdk.ReadFileTool(root), sdk.EditFileTool(root)],
    )

    result = runner.run(coder, "Make helper return 43.")

    assert result.status == "requires_input"
    assert [call.name for call in result.pending_tool_calls] == ["edit_file"]
    assert [message.role for message in result.new_messages] == [
        "assistant",
        "tool",
    ]
    assert (root / "src" / "util.py").read_bytes() == (
        b"def helper():\n    return 42\n"
    )
