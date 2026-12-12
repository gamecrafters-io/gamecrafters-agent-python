"""Sessions: conversations that continue from one run to the next.

A run with a session reads the session's history first and sends it before
the run's input. When the run ends, it appends its input and the messages
that it produced, so the next run with the session continues the
conversation.

Every session has a revision, which each change raises by one. A run reads
the revision with the history and appends only if the session is still at
that revision, after aisuite's state stores: of two runs that continue a
session at once, one writes and the other raises `SessionConflictError`
without writing.

`Session` keeps a conversation in memory, `FileSession` in a JSON file, and
`postgres.PostgresSession`, in the optional `postgres` extra, in PostgreSQL.
Other stores implement `BaseSession`.

Typical usage:

    session = sdk.Session()
    runner.run(assistant, "My name is Ada.", session=session)
    result = runner.run(assistant, "What is my name?", session=session)

A file session continues in another process:

    session = sdk.FileSession("conversations/ada.json")
"""

import abc
import asyncio
from collections.abc import Iterable, Sequence
import contextlib
import os
import pathlib
import threading
from typing import Literal, override

import pydantic

from gamecrafters.sdk.errors import errors
from gamecrafters.sdk.framework import messages as messages_lib
from gamecrafters.sdk.utilities import files


class History(pydantic.BaseModel):
    """A session's messages at one revision.

    Attributes:
        messages: The conversation, oldest message first.
        revision: The session's revision, which each change raises by one.
            An empty new session is at revision 0.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    messages: list[messages_lib.Message]
    revision: int


class BaseSession(abc.ABC):
    """A conversation that runs read and append to, with revisions.

    A session does not keep the agents' instructions: each run sends those
    of the agent that it runs, so agents can take turns in one session.
    Subclasses implement `read`, `append`, `pop_turn` and `clear`, each as
    one atomic change. The async forms run the sync ones in a worker thread,
    unless a subclass overrides them.
    """

    @abc.abstractmethod
    def read(self) -> History:
        """Returns the conversation and its revision.

        Returns:
            A copy of the messages, oldest first, with the session's revision.
        """

    @abc.abstractmethod
    def append(
        self,
        messages: Iterable[messages_lib.MessageLike],
        *,
        revision: int | None = None,
    ) -> int:
        """Adds messages to the end of the conversation.

        Args:
            messages: The messages, oldest first, in any form that
                `messages.to_message` takes.
            revision: The revision that the caller read, to append only if
                the session is still at it, or None to append in any case.

        Returns:
            The session's revision after the change. Appending no messages
            changes nothing and returns the current revision.

        Raises:
            pydantic.ValidationError: A message is not a valid message of one
                of the roles. The session adds none of the messages then.
            errors.SessionConflictError: The session is not at `revision`.
        """

    @abc.abstractmethod
    def pop_turn(self) -> list[messages_lib.Message]:
        """Removes the last turn, so that it can be retried.

        A turn starts with a user message and runs to the end of the
        conversation, like `lib`'s `ShortTermMemory.pop` of the last run.

        Returns:
            The removed messages, oldest first, or an empty list when the
            conversation has no user message, in which case nothing changes.
        """

    @abc.abstractmethod
    def clear(self) -> None:
        """Removes every message from the conversation."""

    def get_messages(self) -> list[messages_lib.Message]:
        """Returns a copy of the conversation, oldest message first."""
        return self.read().messages

    def add_messages(
        self, messages: Iterable[messages_lib.MessageLike]
    ) -> None:
        """Adds messages to the end of the conversation, at any revision.

        Raises:
            pydantic.ValidationError: A message is not a valid message of one
                of the roles. The session adds none of the messages then.
        """
        self.append(messages)

    async def aread(self) -> History:
        """Returns the conversation and its revision, without blocking."""
        return await asyncio.to_thread(self.read)

    async def aappend(
        self,
        messages: Iterable[messages_lib.MessageLike],
        *,
        revision: int | None = None,
    ) -> int:
        """Adds messages to the end of the conversation, without blocking.

        Takes the same arguments, and raises the same errors, as `append`.

        Returns:
            The session's revision after the change.
        """
        return await asyncio.to_thread(
            self.append, list(messages), revision=revision
        )

    async def apop_turn(self) -> list[messages_lib.Message]:
        """Removes the last turn without blocking; see `pop_turn`."""
        return await asyncio.to_thread(self.pop_turn)

    async def aclear(self) -> None:
        """Removes every message without blocking."""
        await asyncio.to_thread(self.clear)


class Session(BaseSession):
    """The messages of a conversation, kept in memory.

    A session keeps its messages as message models, and shares no data with
    the messages that it gets or returns. Its changes are atomic, so threads
    and tasks may share it, and its async forms do not use threads.
    """

    def __init__(self, messages: Iterable[messages_lib.MessageLike] = ()):
        """Initializes the session at revision 0.

        Args:
            messages: The conversation so far, oldest first, in any form that
                `messages.to_message` takes, such as the `messages` of an
                earlier run's result.

        Raises:
            pydantic.ValidationError: A message is not a valid message of one
                of the roles.
        """
        self._messages = [
            messages_lib.to_message(message) for message in messages
        ]
        self._revision = 0
        self._lock = threading.Lock()

    @override
    def read(self) -> History:
        with self._lock:
            return History(
                messages=_copy(self._messages), revision=self._revision
            )

    @override
    def append(
        self,
        messages: Iterable[messages_lib.MessageLike],
        *,
        revision: int | None = None,
    ) -> int:
        added = [messages_lib.to_message(message) for message in messages]
        with self._lock:
            _check_revision(revision, self._revision)
            if added:
                self._messages.extend(added)
                self._revision += 1
            return self._revision

    @override
    def pop_turn(self) -> list[messages_lib.Message]:
        with self._lock:
            start = last_turn_start(self._messages)
            if start is None:
                return []
            removed = self._messages[start:]
            del self._messages[start:]
            self._revision += 1
            return removed

    @override
    def clear(self) -> None:
        with self._lock:
            if self._messages:
                self._messages.clear()
                self._revision += 1

    @override
    async def aread(self) -> History:
        return self.read()

    @override
    async def aappend(
        self,
        messages: Iterable[messages_lib.MessageLike],
        *,
        revision: int | None = None,
    ) -> int:
        return self.append(messages, revision=revision)

    @override
    async def apop_turn(self) -> list[messages_lib.Message]:
        return self.pop_turn()

    @override
    async def aclear(self) -> None:
        self.clear()


class _SessionFile(pydantic.BaseModel):
    """The content of a `FileSession`'s file."""

    model_config = pydantic.ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    revision: int = 0
    messages: list[messages_lib.Message] = pydantic.Field(default_factory=list)


class FileSession(BaseSession):
    """The messages of a conversation, kept in a JSON file.

    The file holds the revision and the messages. Every change replaces it
    atomically, after aisuite's `FileStateStore`: the session writes a
    temporary file beside it and renames that over it. A lock file beside it
    (the file's name plus ".lock") keeps processes and threads from using it
    at once; the operating system releases the lock if a process dies.

    Attributes:
        path: The JSON file. A session whose file does not exist yet is
            empty, at revision 0, and the first change creates the file,
            folders included.
    """

    def __init__(
        self, path: str | os.PathLike[str], *, lock_timeout: float = 30.0
    ):
        """Initializes the session.

        Args:
            path: The JSON file.
            lock_timeout: How many seconds an operation waits for another
                one, in this process or another, before it raises
                `TimeoutError`.
        """
        self.path = pathlib.Path(path)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._lock_timeout = lock_timeout

    @override
    def read(self) -> History:
        with self._locked():
            content = self._load()
        return History(messages=content.messages, revision=content.revision)

    @override
    def append(
        self,
        messages: Iterable[messages_lib.MessageLike],
        *,
        revision: int | None = None,
    ) -> int:
        added = [messages_lib.to_message(message) for message in messages]
        with self._locked():
            content = self._load()
            _check_revision(revision, content.revision)
            if not added:
                return content.revision
            content.messages.extend(added)
            content.revision += 1
            self._save(content)
            return content.revision

    @override
    def pop_turn(self) -> list[messages_lib.Message]:
        with self._locked():
            content = self._load()
            start = last_turn_start(content.messages)
            if start is None:
                return []
            removed = content.messages[start:]
            del content.messages[start:]
            content.revision += 1
            self._save(content)
            return removed

    @override
    def clear(self) -> None:
        with self._locked():
            content = self._load()
            if content.messages:
                content.messages.clear()
                content.revision += 1
                self._save(content)

    def _locked(self) -> contextlib.AbstractContextManager[None]:
        """Holds the session's lock file while a block runs.

        Raises:
            TimeoutError: Another holder kept the lock for `lock_timeout`
                seconds.
        """
        return files.locked(self._lock_path, self._lock_timeout)

    def _load(self) -> _SessionFile:
        """Returns the file's content; an empty session has no file yet."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _SessionFile()
        return _SessionFile.model_validate_json(text)

    def _save(self, content: _SessionFile) -> None:
        """Replaces the file atomically with new content."""
        files.replace(self.path, content.model_dump_json(exclude_none=True))


def _copy(
    messages: Sequence[messages_lib.Message],
) -> list[messages_lib.Message]:
    """Returns new copies of messages, which share no data with them."""
    return [messages_lib.to_message(message) for message in messages]


def _check_revision(expected: int | None, actual: int) -> None:
    """Raises SessionConflictError unless the session is at `expected`."""
    if expected is not None and expected != actual:
        raise errors.SessionConflictError(expected, actual)


def last_turn_start(messages: Sequence[messages_lib.Message]) -> int | None:
    """Returns where the last turn starts: the index of the last user message.

    `BaseSession.pop_turn` removes the messages from there on.

    Args:
        messages: A conversation, oldest message first.

    Returns:
        The index of the last user message, or None if there is none.
    """
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], messages_lib.UserMessage):
            return index
    return None
