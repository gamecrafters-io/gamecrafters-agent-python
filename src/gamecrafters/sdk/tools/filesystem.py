"""Filesystem: built-in tools that find, search, read and change files.

The tools work on the files under a root folder, after aisuite's files
toolkit: `glob` finds files by a glob pattern, `grep` searches their lines
for a regular expression, `read_file` reads lines of a file, `write_file`
writes a file, and `edit_file` replaces text in a file:

    root = "path/to/project"
    coder = sdk.Agent(
        name="coder",
        model="openai/gpt-5-mini",
        tools=[
            sdk.GlobTool(root),
            sdk.GrepTool(root),
            sdk.ReadFileTool(root),
            sdk.EditFileTool(root),
        ],
    )

Paths are relative to the root, and a path that leads out of it, through
`..` or a link, is refused. `glob` and `grep` skip folders such as `.git`,
`node_modules` and `.venv` unless a call names one. The tools read and write
UTF-8 text. `write_file` and `edit_file` change files, so their metadata asks
for approval of each call, which `RequireApproval` enforces.

A call that a tool cannot carry out, such as one for a file that does not
exist, returns an `error` that the model can correct.
"""

import abc
from collections.abc import Generator, Iterable, Iterator
import contextlib
import os
import pathlib
import re
from typing import Any, override

from gamecrafters.sdk.utilities import tools as tools_lib

# The folders that glob and grep skip unless a call names one: version
# control, environments, caches, dependencies and build output, as aisuite's
# files toolkit skips them.
DEFAULT_IGNORED_FOLDERS = (
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    "dist",
    "build",
)

# How many bytes at the start of a file tell whether it is text: a NUL byte
# there makes it binary.
_SNIFF_BYTES = 8192
# The most characters of a line that grep returns.
_GREP_LINE_CHARS = 500
# The most characters of a line that read_file returns.
_READ_LINE_CHARS = 2000


class _CallError(Exception):
    """A call that a tool cannot carry out, which the model gets as an error."""


class _FileTool(tools_lib.SchemaTool):  # pylint: disable=abstract-method
    """A tool of the files under a root folder.

    The base of the file tools, which give the name, the parameters and
    `_call`. A `_CallError` that `_call` raises goes back to the model as the
    call's `error`.

    Attributes:
        root: The folder whose files the tool uses, as an absolute path.
    """

    def __init__(self, root: str | os.PathLike[str]):
        """Initializes the tool.

        Args:
            root: The folder whose files the tool uses.

        Raises:
            ValueError: `root` is not a folder.
        """
        path = pathlib.Path(root).expanduser()
        if not path.is_dir():
            raise ValueError(
                f"root must be a folder that exists, got {os.fspath(root)!r}."
            )
        self.root = path.resolve()

    @override
    def call(self, arguments: dict[str, Any]) -> Any:
        """Runs a call of the tool.

        Args:
            arguments: The arguments that the model gave.

        Returns:
            The result of the call, or an `error` for a call that the tool
            cannot carry out.

        Raises:
            ValueError: An argument is missing or has the wrong type.
        """
        try:
            return self._call(arguments)
        except _CallError as e:
            return {"error": str(e)}

    @abc.abstractmethod
    def _call(self, arguments: dict[str, Any]) -> Any:
        """Runs a call of the tool.

        Raises:
            _CallError: The tool cannot carry out the call.
            ValueError: An argument is missing or has the wrong type.
        """

    def _string(
        self, arguments: dict[str, Any], key: str, default: str | None = None
    ) -> str:
        """Returns a string argument, or its default when the call has none.

        Raises:
            ValueError: The argument is not a string, or is missing and has no
                default.
        """
        value = arguments.get(key)
        if value is None:
            value = default
        if not isinstance(value, str):
            raise ValueError(
                f"Invalid arguments for tool {self.name!r}: {key!r} must be a"
                f" string, got {value!r}."
            )
        return value

    def _integer(
        self, arguments: dict[str, Any], key: str, default: int
    ) -> int:
        """Returns an integer argument, or its default when the call has none.

        Raises:
            ValueError: The argument is not an integer.
        """
        value = arguments.get(key)
        if value is None:
            return default
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                f"Invalid arguments for tool {self.name!r}: {key!r} must be an"
                f" integer, got {value!r}."
            )
        return value

    def _boolean(self, arguments: dict[str, Any], key: str) -> bool:
        """Returns a boolean argument, or False when the call has none.

        Raises:
            ValueError: The argument is not a boolean.
        """
        value = arguments.get(key)
        if value is None:
            return False
        if not isinstance(value, bool):
            raise ValueError(
                f"Invalid arguments for tool {self.name!r}: {key!r} must be a"
                f" boolean, got {value!r}."
            )
        return value

    def _resolve(self, path: str) -> pathlib.Path:
        """Returns the absolute path of a path under the root, links resolved.

        Raises:
            _CallError: The path is not valid, or leads out of the root.
        """
        try:
            resolved = (self.root / path).resolve()
        except (OSError, ValueError) as e:
            raise _CallError(f"{path} is not a valid path: {e}.") from e
        if not resolved.is_relative_to(self.root):
            raise _CallError(f"{path} is outside the root folder, {self.root}.")
        return resolved

    def _file(self, path: str) -> pathlib.Path:
        """Returns the absolute path of a file under the root.

        Raises:
            _CallError: The path leads out of the root, or to no file.
        """
        resolved = self._resolve(path)
        if resolved.is_dir():
            raise _CallError(f"{path} is a folder, not a file.")
        if not resolved.is_file():
            raise _CallError(f"{path} does not exist.")
        return resolved

    def _folder(self, path: str) -> pathlib.Path:
        """Returns the absolute path of a folder under the root.

        Raises:
            _CallError: The path leads out of the root, or to no folder.
        """
        resolved = self._resolve(path)
        if resolved.is_file():
            raise _CallError(f"{path} is a file, not a folder.")
        if not resolved.is_dir():
            raise _CallError(f"{path} does not exist.")
        return resolved

    def _display(self, path: pathlib.Path) -> str:
        """Returns a path under the root as the model sees it: relative."""
        return path.relative_to(self.root).as_posix()


class _SearchTool(_FileTool):  # pylint: disable=abstract-method
    """A tool that searches the files under a folder.

    Attributes:
        ignore: The names of the folders that searches skip, unless a call
            names one.
        max_results: The most results that a call returns.
    """

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        ignore: Iterable[str] = DEFAULT_IGNORED_FOLDERS,
        max_results: int,
    ):
        """Initializes the tool.

        Args:
            root: The folder whose files the tool uses.
            ignore: The names of the folders that searches skip, unless a call
                names one.
            max_results: The most results that a call returns.

        Raises:
            TypeError: `ignore` is a string, not a list of names.
            ValueError: `root` is not a folder, or `max_results` is less than
                1.
        """
        super().__init__(root)
        if isinstance(ignore, str):
            raise TypeError("ignore must be a list of names, not a string.")
        if max_results < 1:
            raise ValueError(
                f"max_results must be at least 1, got {max_results}."
            )
        self.ignore = frozenset(ignore)
        self.max_results = max_results

    def _skipped(self) -> str:
        """Returns the sentence that tells the model which folders it skips."""
        if not self.ignore:
            return ""
        names = ", ".join(sorted(self.ignore))
        return f" Skips these folders unless path names one: {names}."


class GlobTool(_SearchTool):
    """The `glob` tool, which finds files by a glob pattern.

    A call returns the `files` whose paths match, relative to the root and
    sorted, and whether the list is `truncated` at `max_results`.

    Attributes:
        root: The folder whose files the tool uses, as an absolute path.
        ignore: The names of the folders that searches skip, unless a call
            names one.
        max_results: The most paths that a call returns.
    """

    name = "glob"
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": (
                    'The glob pattern, such as "**/*.py" for Python files at'
                    ' any depth, or "*.md" for Markdown files in the folder.'
                ),
            },
            "path": {
                "type": "string",
                "description": "The folder to search, the root by default.",
            },
        },
        "required": ["pattern"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(risk_level="low", category="filesystem")

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        ignore: Iterable[str] = DEFAULT_IGNORED_FOLDERS,
        max_results: int = 200,
    ):
        """Initializes the tool.

        Args:
            root: The folder whose files the tool uses.
            ignore: The names of the folders that searches skip, unless a call
                names one.
            max_results: The most paths that a call returns.

        Raises:
            TypeError: `ignore` is a string, not a list of names.
            ValueError: `root` is not a folder, or `max_results` is less than
                1.
        """
        super().__init__(root, ignore=ignore, max_results=max_results)

    @property
    def description(self) -> str:
        """What the tool does, for the model, with its folder and limits."""
        return (
            f"Finds the files under the folder {self.root} whose paths match a"
            " glob pattern, and returns their paths relative to that folder,"
            f" sorted, at most {self.max_results}. The pattern matches paths"
            " relative to the folder searched: * matches within a name, and **"
            f" matches any number of folders.{self._skipped()}"
        )

    @override
    def _call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        pattern = self._string(arguments, "pattern")
        folder = self._folder(self._string(arguments, "path", "."))
        if not pattern:
            raise _CallError("The pattern is empty.")
        files: list[str] = []
        for path in _walk(folder, self.root, self.ignore):
            if _glob_match(path.relative_to(folder), pattern):
                files.append(self._display(path))
                if len(files) > self.max_results:
                    break
        return {
            "files": sorted(files[: self.max_results]),
            "truncated": len(files) > self.max_results,
        }


class GrepTool(_SearchTool):
    """The `grep` tool, which searches lines for a regular expression.

    A call returns the `matches`, each with the file's `path` relative to the
    root, the `line` number and the line's `text`, and whether the list is
    `truncated` at `max_results`. Binary files are skipped.

    Attributes:
        root: The folder whose files the tool uses, as an absolute path.
        ignore: The names of the folders that searches skip, unless a call
            names one.
        max_results: The most matching lines that a call returns.
    """

    name = "grep"
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": (
                    "The regular expression, in Python's syntax, such as"
                    ' "TODO|FIXME".'
                ),
            },
            "path": {
                "type": "string",
                "description": (
                    "The file or folder to search, the root by default."
                ),
            },
            "glob": {
                "type": "string",
                "description": (
                    "Searches only the files that match a glob pattern, such"
                    ' as "*.py". A pattern without "/" matches file names at'
                    " any depth."
                ),
            },
            "ignore_case": {
                "type": "boolean",
                "description": "Whether to ignore case.",
            },
        },
        "required": ["pattern"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(risk_level="low", category="filesystem")

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        ignore: Iterable[str] = DEFAULT_IGNORED_FOLDERS,
        max_results: int = 100,
    ):
        """Initializes the tool.

        Args:
            root: The folder whose files the tool uses.
            ignore: The names of the folders that searches skip, unless a call
                names one.
            max_results: The most matching lines that a call returns.

        Raises:
            TypeError: `ignore` is a string, not a list of names.
            ValueError: `root` is not a folder, or `max_results` is less than
                1.
        """
        super().__init__(root, ignore=ignore, max_results=max_results)

    @property
    def description(self) -> str:
        """What the tool does, for the model, with its folder and limits."""
        return (
            "Searches the lines of the text files under the folder"
            f" {self.root} for a regular expression, and returns the lines"
            " that match, with their files' paths and their line numbers, at"
            f" most {self.max_results}. Lines longer than {_GREP_LINE_CHARS}"
            f" characters are cut short.{self._skipped()}"
        )

    @override
    def _call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        pattern = self._string(arguments, "pattern")
        path = self._string(arguments, "path", ".")
        file_glob = self._string(arguments, "glob", "")
        flags = re.IGNORECASE if self._boolean(arguments, "ignore_case") else 0
        try:
            regex = re.compile(pattern, flags)
        except re.error as e:
            raise _CallError(
                f"Invalid regular expression {pattern!r}: {e}."
            ) from e
        target = self._resolve(path)
        files: Iterable[pathlib.Path]
        if target.is_file():
            files, base = [target], target.parent
        elif target.is_dir():
            files, base = _walk(target, self.root, self.ignore), target
        else:
            raise _CallError(f"{path} does not exist.")
        matches: list[dict[str, Any]] = []
        for file in files:
            relative = file.relative_to(base)
            if file_glob and not _glob_match(
                relative if "/" in file_glob else pathlib.PurePath(file.name),
                file_glob,
            ):
                continue
            with contextlib.closing(_text_lines(file)) as lines:
                for number, line in lines:
                    if not regex.search(line):
                        continue
                    if len(matches) == self.max_results:
                        return {"matches": matches, "truncated": True}
                    matches.append(
                        {
                            "path": self._display(file),
                            "line": number,
                            "text": _clip(line, _GREP_LINE_CHARS),
                        }
                    )
        return {"matches": matches, "truncated": False}


class ReadFileTool(_FileTool):
    """The `read_file` tool, which reads lines of a text file.

    A call returns the file's `path`, the `start_line` and `end_line` of the
    lines that it read, the file's `total_lines`, and the lines as `content`,
    joined by line breaks.

    Attributes:
        root: The folder whose files the tool uses, as an absolute path.
        max_lines: The most lines that a call reads.
    """

    name = "read_file"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The file to read."},
            "offset": {
                "type": "integer",
                "description": "The number of the first line to read, from 1.",
            },
            "limit": {
                "type": "integer",
                "description": "How many lines to read.",
            },
        },
        "required": ["path"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(risk_level="low", category="filesystem")

    def __init__(self, root: str | os.PathLike[str], *, max_lines: int = 2000):
        """Initializes the tool.

        Args:
            root: The folder whose files the tool uses.
            max_lines: The most lines that a call reads.

        Raises:
            ValueError: `root` is not a folder, or `max_lines` is less than 1.
        """
        super().__init__(root)
        if max_lines < 1:
            raise ValueError(f"max_lines must be at least 1, got {max_lines}.")
        self.max_lines = max_lines

    @property
    def description(self) -> str:
        """What the tool does, for the model, with its folder and limits."""
        return (
            f"Reads lines of a text file under the folder {self.root}: up to"
            f" {self.max_lines} lines from line offset, 1 by default. Returns"
            " the lines, the numbers of the first and last of them, and the"
            " number of lines in the file. Lines longer than"
            f" {_READ_LINE_CHARS} characters are cut short."
        )

    @override
    def _call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        path = self._string(arguments, "path")
        offset = self._integer(arguments, "offset", 1)
        limit = self._integer(arguments, "limit", self.max_lines)
        if offset < 1:
            raise _CallError(f"offset must be at least 1, got {offset}.")
        if limit < 1:
            raise _CallError(f"limit must be at least 1, got {limit}.")
        end = offset + min(limit, self.max_lines)
        file = self._file(path)
        lines: list[str] = []
        total = 0
        try:
            if _is_binary(file):
                raise _CallError(f"{path} is not a text file.")
            with file.open(encoding="utf-8", errors="replace") as f:
                for total, line in enumerate(f, start=1):
                    if offset <= total < end:
                        lines.append(
                            _clip(line.rstrip("\r\n"), _READ_LINE_CHARS)
                        )
        except OSError as e:
            raise _CallError(f"Cannot read {path}: {e}.") from e
        if offset > max(total, 1):
            raise _CallError(
                f"{path} has {total} lines, fewer than offset {offset}."
            )
        return {
            "path": self._display(file),
            "start_line": offset,
            "end_line": offset + len(lines) - 1,
            "total_lines": total,
            "content": "\n".join(lines),
        }


class WriteFileTool(_FileTool):
    """The `write_file` tool, which writes a text file.

    A call creates the file, and the folders that it needs, or replaces it,
    and returns its `path` and whether it was `created`.

    Attributes:
        root: The folder whose files the tool uses, as an absolute path.
    """

    name = "write_file"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The file to write."},
            "content": {
                "type": "string",
                "description": "The file's whole new content.",
            },
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(
        risk_level="medium", requires_approval=True, category="filesystem"
    )

    @property
    def description(self) -> str:
        """What the tool does, for the model, with its folder."""
        return (
            f"Writes a text file under the folder {self.root}, creating the"
            " folders that it needs, and replaces the file if it exists."
            " Returns the file's path and whether the file is new."
        )

    @override
    def _call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        path = self._string(arguments, "path")
        content = self._string(arguments, "content")
        file = self._resolve(path)
        if file.is_dir():
            raise _CallError(f"{path} is a folder, not a file.")
        created = not file.exists()
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            _write_text(file, content)
        except OSError as e:
            raise _CallError(f"Cannot write {path}: {e}.") from e
        return {"path": self._display(file), "created": created}


class EditFileTool(_FileTool):
    """The `edit_file` tool, which replaces text in a text file.

    A call replaces `old_text` with `new_text`, after checking that the file
    holds `old_text` the `expected_replacements` times, once by default, and
    returns the file's `path` and the number of `replacements`. In a file with
    Windows line breaks, the line breaks of both texts become Windows ones.

    Attributes:
        root: The folder whose files the tool uses, as an absolute path.
    """

    name = "edit_file"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The file to edit."},
            "old_text": {
                "type": "string",
                "description": (
                    "The text to replace, exactly as the file has it."
                ),
            },
            "new_text": {
                "type": "string",
                "description": "The text to put in its place.",
            },
            "expected_replacements": {
                "type": "integer",
                "description": (
                    "How many times the file holds old_text, 1 by default."
                ),
            },
        },
        "required": ["path", "old_text", "new_text"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(
        risk_level="medium", requires_approval=True, category="filesystem"
    )

    @property
    def description(self) -> str:
        """What the tool does, for the model, with its folder."""
        return (
            f"Replaces text in a text file under the folder {self.root}:"
            " old_text, copied exactly from the file, becomes new_text."
            " old_text must occur expected_replacements times, once by"
            " default, so give enough of the text around it to pick one"
            " place. Returns the file's path and the number of replacements."
        )

    @override
    def _call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        path = self._string(arguments, "path")
        old = self._string(arguments, "old_text")
        new = self._string(arguments, "new_text")
        expected = self._integer(arguments, "expected_replacements", 1)
        if not old:
            raise _CallError("old_text is empty.")
        if old == new:
            raise _CallError("new_text is the same as old_text.")
        if expected < 1:
            raise _CallError(
                f"expected_replacements must be at least 1, got {expected}."
            )
        file = self._file(path)
        try:
            if _is_binary(file):
                raise _CallError(f"{path} is not a text file.")
            with file.open(encoding="utf-8", newline="") as f:
                content = f.read()
        except UnicodeDecodeError as e:
            raise _CallError(f"{path} is not UTF-8 text.") from e
        except OSError as e:
            raise _CallError(f"Cannot read {path}: {e}.") from e
        if "\r\n" in content and "\r" not in old:
            # Models write line breaks as \n, and the file has Windows ones.
            old = old.replace("\n", "\r\n")
            if "\r" not in new:
                new = new.replace("\n", "\r\n")
        count = content.count(old)
        if not count:
            raise _CallError(
                f"old_text is not in {path}: read the file and copy the text"
                " exactly, spaces and indentation included."
            )
        if count != expected:
            raise _CallError(
                f"old_text is in {path} {count} times, not {expected}: give"
                " more of the text around it to pick one place, or set"
                f" expected_replacements to {count} to replace them all."
            )
        try:
            _write_text(file, content.replace(old, new))
        except OSError as e:
            raise _CallError(f"Cannot write {path}: {e}.") from e
        return {"path": self._display(file), "replacements": count}


def _walk(
    start: pathlib.Path, root: pathlib.Path, ignore: frozenset[str]
) -> Iterator[pathlib.Path]:
    """Yields the files under a folder, in order.

    Skips the ignored folders; linked folders, which could lead in circles;
    and linked files that lead out of the root.
    """
    for folder, folders, names in os.walk(start):
        here = pathlib.Path(folder)
        # os.walk goes into Windows junctions, which are no symbolic links.
        folders[:] = [
            name
            for name in sorted(folders)
            if name not in ignore and not _is_link(here / name)
        ]
        for name in sorted(names):
            path = here / name
            if not _is_link(path) or _leads_into(path, root):
                yield path


def _is_link(path: pathlib.Path) -> bool:
    """Returns whether a path is a symbolic link or a junction."""
    return path.is_symlink() or path.is_junction()


def _leads_into(path: pathlib.Path, folder: pathlib.Path) -> bool:
    """Returns whether a path, links resolved, leads into a folder."""
    try:
        return path.resolve().is_relative_to(folder)
    except OSError, ValueError:
        return False


def _glob_match(path: pathlib.PurePath, pattern: str) -> bool:
    """Returns whether a relative path matches a glob pattern.

    Raises:
        _CallError: The pattern is not valid.
    """
    try:
        return path.full_match(pattern)
    except ValueError as e:
        raise _CallError(f"Invalid glob pattern {pattern!r}: {e}.") from e


def _is_binary(path: pathlib.Path) -> bool:
    """Returns whether a file is binary: a NUL byte near its start.

    Raises:
        OSError: The file cannot be read.
    """
    with path.open("rb") as f:
        return b"\0" in f.read(_SNIFF_BYTES)


def _text_lines(path: pathlib.Path) -> Generator[tuple[int, str]]:
    """Yields the lines of a text file, numbered from 1, without line breaks.

    Yields nothing for a binary file or one that cannot be read.
    """
    try:
        if _is_binary(path):
            return
        with path.open(encoding="utf-8", errors="replace") as f:
            for number, line in enumerate(f, start=1):
                yield number, line.rstrip("\r\n")
    except OSError:
        return


def _clip(line: str, limit: int) -> str:
    """Returns a line cut short to a number of characters, with a note."""
    if len(line) <= limit:
        return line
    return f"{line[:limit]} [... {len(line) - limit} characters left out]"


def _write_text(path: pathlib.Path, text: str) -> None:
    """Writes a file's text in UTF-8, with its line breaks as they are."""
    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(text)
