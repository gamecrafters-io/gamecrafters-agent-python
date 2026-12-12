"""Memory: what agents remember from one conversation to the next.

A session keeps a conversation. A memory keeps what is worth remembering
across conversations, such as a user's preferences, as `MemoryFragment`s,
after `lib`'s `LongTermMemory`. Each fragment has an owner, such as a user
ID, and a namespace, which groups an owner's fragments, such as
"preferences". A search returns the owner's fragments that best match a
query, optionally only those made within a time range.

`Memory` keeps fragments in memory, `FileMemory` in a JSON file, and
`postgres.PostgresMemory`, in the optional `postgres` extra, in PostgreSQL.
Other stores implement `BaseMemory`.

Searches rank fragments by the words of the query, with Okapi BM25: a
fragment matches when it has a word of the query, and rare words count for
more than common ones. Searches do not match meanings, as `lib`'s vector
store does: "food" does not find "Ada is vegetarian."

Typical usage:

    memory = sdk.Memory()
    memory.add(sdk.MemoryFragment(content="Ada is vegetarian.", owner="ada"))
    for match in memory.search("vegetarian recipes", owner="ada"):
        print(match.fragment.content)

`memory_tools` gives an agent's model tools to save, search and delete the
fragments of one owner:

    assistant = sdk.Agent(
        name="assistant",
        model="openai/gpt-5-mini",
        instructions="Save what you learn about the user.",
        tools=sdk.memory_tools(memory, owner="ada"),
    )
"""

import abc
import collections
from collections.abc import Iterable, Sequence
import contextlib
import datetime
import math
import os
import pathlib
import re
import threading
import time
from typing import Any, Literal, override
import uuid

import pydantic

from gamecrafters.sdk.utilities import files
from gamecrafters.sdk.utilities import tools as tools_lib

# The namespace of the fragments that name none.
DEFAULT_NAMESPACE = "default"

# The most fragments that a search returns, unless told otherwise.
DEFAULT_SEARCH_LIMIT = 3

# A word, for searches: a run of letters, digits and underscores.
_WORD = re.compile(r"\w+")

# Okapi BM25's parameters, at their usual values: how soon the repeats of a
# word stop counting, and how much a fragment's length weighs.
_K1 = 1.2
_B = 0.75


class MemoryFragment(pydantic.BaseModel):
    """Something that an agent remembers across conversations.

    Attributes:
        id: The fragment's ID, unique in its store: a random hex string by
            default. A fragment with the ID of a stored one replaces it.
        content: What to remember, such as "Ada is vegetarian."
        owner: Whose memory it is, such as a user ID. Searches return the
            fragments of one owner.
        namespace: The group of the owner's fragments that the fragment
            belongs to, such as "preferences".
        timestamp: When the fragment was made, in Unix seconds.
        metadata: Other data about the fragment, such as where it came from,
            as JSON values.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    id: str = pydantic.Field(
        default_factory=lambda: uuid.uuid4().hex, min_length=1
    )
    content: str = pydantic.Field(min_length=1)
    owner: str = pydantic.Field(min_length=1)
    namespace: str = pydantic.Field(default=DEFAULT_NAMESPACE, min_length=1)
    timestamp: int = pydantic.Field(default_factory=lambda: int(time.time()))
    metadata: dict[str, pydantic.JsonValue] = pydantic.Field(
        default_factory=dict
    )


class MemoryMatch(pydantic.BaseModel):
    """A fragment that a search found, with how well it matches.

    Attributes:
        fragment: The fragment.
        score: How well the fragment matches the query, above 0. Scores
            compare the matches of one search, not those of different ones.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    fragment: MemoryFragment
    score: float


class BaseMemory(abc.ABC):
    """A store of memory fragments, which searches them by keywords.

    Subclasses implement `add`, `delete`, `clear`, `list_fragments` and
    `list_namespaces`, each as one atomic change or read. `search` ranks the
    fragments that `list_fragments` returns; a store that searches by itself,
    such as a vector database, overrides it.

    In a namespace argument, None stands for all of an owner's namespaces.
    """

    @abc.abstractmethod
    def add(self, *fragments: MemoryFragment) -> None:
        """Stores fragments, which replace stored ones with the same IDs.

        Args:
            *fragments: The fragments.

        Raises:
            TypeError: An argument is not a `MemoryFragment`. The store adds
                none of the fragments then.
        """

    @abc.abstractmethod
    def delete(
        self, fragment_id: str, *, owner: str, namespace: str | None = None
    ) -> bool:
        """Deletes a fragment, if it is the owner's.

        Args:
            fragment_id: The fragment's ID.
            owner: The fragment's owner. The store keeps a fragment of
                another owner.
            namespace: The fragment's namespace, or None for any. The store
                keeps a fragment of another namespace.

        Returns:
            Whether the store had the fragment, and deleted it.
        """

    @abc.abstractmethod
    def clear(
        self, *, owner: str, namespace: str | None = DEFAULT_NAMESPACE
    ) -> int:
        """Deletes an owner's fragments in a namespace.

        Args:
            owner: Whose fragments to delete.
            namespace: The namespace, or None for all of the owner's.

        Returns:
            How many fragments the store deleted.
        """

    @abc.abstractmethod
    def list_fragments(
        self, *, owner: str, namespace: str | None = DEFAULT_NAMESPACE
    ) -> list[MemoryFragment]:
        """Returns an owner's fragments in a namespace.

        Args:
            owner: Whose fragments to return.
            namespace: The namespace, or None for all of the owner's.

        Returns:
            The fragments, oldest first, and those of the same second in the
            order of their IDs.
        """

    @abc.abstractmethod
    def list_namespaces(self, *, owner: str | None = None) -> list[str]:
        """Returns the namespaces that hold fragments.

        Args:
            owner: Whose namespaces to return, or None for every owner's.

        Returns:
            The namespaces, in the order of their names.
        """

    def search(
        self,
        query: str,
        *,
        owner: str,
        namespace: str | None = DEFAULT_NAMESPACE,
        limit: int = DEFAULT_SEARCH_LIMIT,
        after: int | None = None,
        before: int | None = None,
    ) -> list[MemoryMatch]:
        """Returns the owner's fragments that best match a query.

        Args:
            query: The words to look for, such as "food allergies". Case and
                punctuation do not matter.
            owner: Whose fragments to search.
            namespace: The namespace to search, or None for all of the
                owner's.
            limit: The most matches to return.
            after: A Unix time, to return only fragments made after it, or
                None.
            before: A Unix time, to return only fragments made before it, or
                None.

        Returns:
            The fragments that have a word of the query, most relevant first,
            and of equally relevant ones the newest first. A query without
            words matches nothing.

        Raises:
            ValueError: `limit` is less than 1.
        """
        if limit < 1:
            raise ValueError(f"limit must be at least 1, got {limit}.")
        fragments = [
            fragment
            for fragment in self.list_fragments(
                owner=owner, namespace=namespace
            )
            if (after is None or fragment.timestamp > after)
            and (before is None or fragment.timestamp < before)
        ]
        return rank(query, fragments)[:limit]


class Memory(BaseMemory):
    """Memory fragments kept in memory, for one process.

    The memory's changes are atomic, so threads may share it. It keeps copies
    of the fragments that it gets, and returns copies.
    """

    def __init__(self, fragments: Iterable[MemoryFragment] = ()):
        """Initializes the memory.

        Args:
            fragments: The fragments to start with.

        Raises:
            TypeError: A fragment is not a `MemoryFragment`.
        """
        self._fragments: dict[str, MemoryFragment] = {}
        self._lock = threading.Lock()
        self.add(*fragments)

    @override
    def add(self, *fragments: MemoryFragment) -> None:
        added = check_fragments(fragments)
        with self._lock:
            for fragment in added:
                self._fragments[fragment.id] = fragment

    @override
    def delete(
        self, fragment_id: str, *, owner: str, namespace: str | None = None
    ) -> bool:
        with self._lock:
            fragment = self._fragments.get(fragment_id)
            if fragment is None or not _belongs(fragment, owner, namespace):
                return False
            del self._fragments[fragment_id]
            return True

    @override
    def clear(
        self, *, owner: str, namespace: str | None = DEFAULT_NAMESPACE
    ) -> int:
        with self._lock:
            deleted = [
                fragment.id
                for fragment in self._fragments.values()
                if _belongs(fragment, owner, namespace)
            ]
            for fragment_id in deleted:
                del self._fragments[fragment_id]
            return len(deleted)

    @override
    def list_fragments(
        self, *, owner: str, namespace: str | None = DEFAULT_NAMESPACE
    ) -> list[MemoryFragment]:
        with self._lock:
            fragments = [
                fragment.model_copy(deep=True)
                for fragment in self._fragments.values()
                if _belongs(fragment, owner, namespace)
            ]
        return sorted(fragments, key=_age)

    @override
    def list_namespaces(self, *, owner: str | None = None) -> list[str]:
        with self._lock:
            return sorted(
                {
                    fragment.namespace
                    for fragment in self._fragments.values()
                    if owner is None or fragment.owner == owner
                }
            )


class _MemoryFile(pydantic.BaseModel):
    """The content of a `FileMemory`'s file."""

    model_config = pydantic.ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    fragments: list[MemoryFragment] = pydantic.Field(default_factory=list)


class FileMemory(BaseMemory):
    """Memory fragments kept in a JSON file.

    Every change replaces the file atomically, and a lock file beside it (the
    file's name plus ".lock") keeps processes and threads from using it at
    once, as for a `FileSession`.

    Attributes:
        path: The JSON file. A memory whose file does not exist yet is empty,
            and the first change creates the file, folders included.
    """

    def __init__(
        self, path: str | os.PathLike[str], *, lock_timeout: float = 30.0
    ):
        """Initializes the memory.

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
    def add(self, *fragments: MemoryFragment) -> None:
        added = check_fragments(fragments)
        if not added:
            return
        with self._locked():
            content = self._load()
            stored = {fragment.id: fragment for fragment in content.fragments}
            for fragment in added:
                stored[fragment.id] = fragment
            content.fragments = list(stored.values())
            self._save(content)

    @override
    def delete(
        self, fragment_id: str, *, owner: str, namespace: str | None = None
    ) -> bool:
        with self._locked():
            content = self._load()
            kept = [
                fragment
                for fragment in content.fragments
                if fragment.id != fragment_id
                or not _belongs(fragment, owner, namespace)
            ]
            if len(kept) == len(content.fragments):
                return False
            content.fragments = kept
            self._save(content)
            return True

    @override
    def clear(
        self, *, owner: str, namespace: str | None = DEFAULT_NAMESPACE
    ) -> int:
        with self._locked():
            content = self._load()
            kept = [
                fragment
                for fragment in content.fragments
                if not _belongs(fragment, owner, namespace)
            ]
            deleted = len(content.fragments) - len(kept)
            if deleted:
                content.fragments = kept
                self._save(content)
            return deleted

    @override
    def list_fragments(
        self, *, owner: str, namespace: str | None = DEFAULT_NAMESPACE
    ) -> list[MemoryFragment]:
        with self._locked():
            content = self._load()
        return sorted(
            (
                fragment
                for fragment in content.fragments
                if _belongs(fragment, owner, namespace)
            ),
            key=_age,
        )

    @override
    def list_namespaces(self, *, owner: str | None = None) -> list[str]:
        with self._locked():
            content = self._load()
        return sorted(
            {
                fragment.namespace
                for fragment in content.fragments
                if owner is None or fragment.owner == owner
            }
        )

    def _locked(self) -> contextlib.AbstractContextManager[None]:
        """Holds the memory's lock file while a block runs.

        Raises:
            TimeoutError: Another holder kept the lock for `lock_timeout`
                seconds.
        """
        return files.locked(self._lock_path, self._lock_timeout)

    def _load(self) -> _MemoryFile:
        """Returns the file's content; an empty memory has no file yet."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _MemoryFile()
        return _MemoryFile.model_validate_json(text)

    def _save(self, content: _MemoryFile) -> None:
        """Replaces the file atomically with new content."""
        files.replace(self.path, content.model_dump_json())


def rank(query: str, fragments: Sequence[MemoryFragment]) -> list[MemoryMatch]:
    """Ranks fragments by the words of a query, with Okapi BM25.

    `BaseMemory.search` ranks the fragments that a store lists with it.

    Args:
        query: The words to look for. Case and punctuation do not matter.
        fragments: The fragments to rank. How rare a word is, and how long a
            fragment is, count among these fragments.

    Returns:
        The fragments that have a word of the query, most relevant first, and
        of equally relevant ones the newest first.
    """
    terms = set(_words(query))
    if not terms or not fragments:
        return []
    counts = [
        collections.Counter(_words(fragment.content)) for fragment in fragments
    ]
    lengths = [words.total() for words in counts]
    average_length = sum(lengths) / len(lengths) or 1.0
    weights = {term: _inverse_frequency(term, counts) for term in terms}
    matches = []
    for fragment, words, length in zip(fragments, counts, lengths, strict=True):
        norm = _K1 * (1 - _B + _B * length / average_length)
        score = sum(
            weights[term] * words[term] * (_K1 + 1) / (words[term] + norm)
            for term in terms
            if words[term]
        )
        if score > 0:
            matches.append(MemoryMatch(fragment=fragment, score=score))
    matches.sort(key=lambda match: (-match.score, -match.fragment.timestamp))
    return matches


def memory_tools(
    memory: BaseMemory,
    *,
    owner: str,
    namespace: str = DEFAULT_NAMESPACE,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> list[tools_lib.SchemaTool]:
    """Returns tools that let an agent's model use the memory of one owner.

    The tools are `save_memory`, which saves a fragment; `search_memory`,
    which searches by keywords; and `delete_memory`, which deletes a fragment
    by its ID, such as one that is no longer true. They use the owner's
    fragments in one namespace, so each user's runs need tools of their own.
    Their metadata has the category "memory" and the risk levels "medium",
    "low" and "high", which tool policies can read.

    Args:
        memory: The store of the fragments.
        owner: Whose fragments the tools use, such as the ID of the user that
            the agent talks to.
        namespace: The namespace of the fragments that the tools use.
        limit: The most fragments that a search returns.

    Returns:
        The tools, for an agent's `tools`.

    Raises:
        ValueError: `owner` or `namespace` is empty, or `limit` is less than
            1.
    """
    if not owner:
        raise ValueError("owner must not be empty.")
    if not namespace:
        raise ValueError("namespace must not be empty.")
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}.")
    return [
        tool(memory, owner=owner, namespace=namespace, limit=limit)
        for tool in (_SaveMemory, _SearchMemory, _DeleteMemory)
    ]


class _MemoryTool(tools_lib.SchemaTool):  # pylint: disable=abstract-method
    """A tool of the fragments of one owner in one namespace.

    The base of the memory tools, which give the name, the parameters and the
    call.
    """

    def __init__(
        self, memory: BaseMemory, *, owner: str, namespace: str, limit: int
    ):
        self.memory = memory
        self.owner = owner
        self.namespace = namespace
        self.limit = limit

    def _text(self, arguments: dict[str, Any], key: str) -> str:
        """Returns a text argument of a call.

        Raises:
            ValueError: The argument is missing, empty, or not a string.
        """
        value = arguments.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"Invalid arguments for tool {self.name!r}: {key!r} must be a"
                f" non-empty string, got {value!r}."
            )
        return value


class _SaveMemory(_MemoryTool):
    """The `save_memory` tool, which saves a fragment."""

    name = "save_memory"
    description = (
        "Saves something to remember in later conversations, such as a"
        " preference, a plan, or a fact about the user. Save one thing per"
        " call, as a sentence that makes sense on its own."
    )
    parameters = {
        "type": "object",
        "properties": {
            "content": {
                "type": "string",
                "description": 'What to remember, such as "Ada is vegetarian."',
            }
        },
        "required": ["content"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(risk_level="medium", category="memory")

    @override
    def call(self, arguments: dict[str, Any]) -> dict[str, str]:
        fragment = MemoryFragment(
            content=self._text(arguments, "content"),
            owner=self.owner,
            namespace=self.namespace,
        )
        self.memory.add(fragment)
        return {"id": fragment.id}


class _SearchMemory(_MemoryTool):
    """The `search_memory` tool, which searches by keywords."""

    name = "search_memory"
    description = (
        "Searches what you saved in earlier conversations, by keywords: a"
        " memory matches when it has a word of the query, so try other words"
        " when nothing matches. Returns the best matches, most relevant"
        " first, with their IDs and when they were saved."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": 'The words to look for, such as "diet food".',
            }
        },
        "required": ["query"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(risk_level="low", category="memory")

    @override
    def call(self, arguments: dict[str, Any]) -> list[dict[str, str]]:
        matches = self.memory.search(
            self._text(arguments, "query"),
            owner=self.owner,
            namespace=self.namespace,
            limit=self.limit,
        )
        return [
            {
                "id": match.fragment.id,
                "content": match.fragment.content,
                "saved_at": _iso_time(match.fragment.timestamp),
            }
            for match in matches
        ]


class _DeleteMemory(_MemoryTool):
    """The `delete_memory` tool, which deletes a fragment by its ID."""

    name = "delete_memory"
    description = (
        "Deletes a saved memory by its ID, such as one that is no longer"
        " true."
    )
    parameters = {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "The ID, from save_memory or search_memory.",
            }
        },
        "required": ["id"],
        "additionalProperties": False,
    }
    metadata = tools_lib.ToolMetadata(risk_level="high", category="memory")

    @override
    def call(self, arguments: dict[str, Any]) -> dict[str, bool]:
        deleted = self.memory.delete(
            self._text(arguments, "id"),
            owner=self.owner,
            namespace=self.namespace,
        )
        return {"deleted": deleted}


def check_fragments(fragments: Iterable[object]) -> list[MemoryFragment]:
    """Returns copies of the fragments that a store's `add` got.

    Args:
        fragments: The arguments of `add`.

    Returns:
        Copies of the fragments, which share no data with them.

    Raises:
        TypeError: A value is not a `MemoryFragment`.
    """
    checked = []
    for fragment in fragments:
        if not isinstance(fragment, MemoryFragment):
            raise TypeError(
                "Memories store MemoryFragment instances, got"
                f" {type(fragment).__name__}."
            )
        checked.append(fragment.model_copy(deep=True))
    return checked


def _belongs(
    fragment: MemoryFragment, owner: str, namespace: str | None
) -> bool:
    """Returns whether a fragment is the owner's, in the namespace."""
    return fragment.owner == owner and (
        namespace is None or fragment.namespace == namespace
    )


def _age(fragment: MemoryFragment) -> tuple[int, str]:
    """Returns the key that orders fragments oldest first."""
    return fragment.timestamp, fragment.id


def _words(text: str) -> list[str]:
    """Returns the words of a text, in lowercase, for searches."""
    return [word.casefold() for word in _WORD.findall(text)]


def _inverse_frequency(
    term: str, counts: Sequence[collections.Counter[str]]
) -> float:
    """Returns how much a word counts: more, the fewer fragments have it."""
    having = sum(1 for words in counts if term in words)
    return math.log(1 + (len(counts) - having + 0.5) / (having + 0.5))


def _iso_time(timestamp: int) -> str:
    """Returns a Unix time as an ISO 8601 time in UTC, for models to read."""
    return datetime.datetime.fromtimestamp(timestamp, datetime.UTC).isoformat()
