"""Memory kept in PostgreSQL, in the optional `postgres` extra.

Install the extra, which brings psycopg:

    pip install "gamecrafters-agent[postgres]"

A `PostgresMemory` keeps fragments in the `agent_memories` table, which it
creates if it does not exist, unless told not to. A search reads the owner's
fragments in a namespace and ranks them in Python, as the other stores do, so
it suits owners with thousands of fragments, not millions.

Typical usage:

    from gamecrafters.sdk.memory import postgres

    with postgres.PostgresMemory.connect(
        "postgresql://agent@127.0.0.1:5432/agent"
    ) as memory:
        tools = sdk.memory_tools(memory, owner="user-42")
"""

import threading
from typing import Any, Self, override

import psycopg
from psycopg.types import json as psycopg_json

from gamecrafters.sdk.memory import memories

_CREATE_MEMORIES = """
    CREATE TABLE IF NOT EXISTS agent_memories (
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        namespace TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at BIGINT NOT NULL,
        metadata JSONB NOT NULL DEFAULT '{}'
    )
"""
_CREATE_INDEX = """
    CREATE INDEX IF NOT EXISTS agent_memories_owner_namespace
        ON agent_memories (owner, namespace, created_at)
"""
_UPSERT = """
    INSERT INTO agent_memories
           (id, owner, namespace, content, created_at, metadata)
    VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE
       SET owner = excluded.owner,
           namespace = excluded.namespace,
           content = excluded.content,
           created_at = excluded.created_at,
           metadata = excluded.metadata
"""
# The "C" collation orders IDs and names by code point, as Python does.
_SELECT_FRAGMENTS = """
    SELECT id, owner, namespace, content, created_at, metadata
      FROM agent_memories
     WHERE owner = %s
     ORDER BY created_at, id COLLATE "C"
"""
_SELECT_NAMESPACE_FRAGMENTS = """
    SELECT id, owner, namespace, content, created_at, metadata
      FROM agent_memories
     WHERE owner = %s
       AND namespace = %s
     ORDER BY created_at, id COLLATE "C"
"""
_SELECT_NAMESPACES = """
    SELECT namespace
      FROM agent_memories
     GROUP BY namespace
     ORDER BY namespace COLLATE "C"
"""
_SELECT_OWNER_NAMESPACES = """
    SELECT namespace
      FROM agent_memories
     WHERE owner = %s
     GROUP BY namespace
     ORDER BY namespace COLLATE "C"
"""
_DELETE_FRAGMENT = """
    DELETE FROM agent_memories
     WHERE id = %s
       AND owner = %s
"""
_DELETE_NAMESPACE_FRAGMENT = """
    DELETE FROM agent_memories
     WHERE id = %s
       AND owner = %s
       AND namespace = %s
"""
_DELETE_FRAGMENTS = """
    DELETE FROM agent_memories
     WHERE owner = %s
"""
_DELETE_NAMESPACE_FRAGMENTS = """
    DELETE FROM agent_memories
     WHERE owner = %s
       AND namespace = %s
"""


class PostgresMemory(memories.BaseMemory):
    """Memory fragments kept in PostgreSQL.

    Each operation runs in a transaction of its own, so memories on other
    connections, in this process or another, see each change whole. A
    memory's own operations take turns on its connection.
    """

    def __init__(
        self, connection: psycopg.Connection[Any], *, create_schema: bool = True
    ):
        """Initializes the memory on a connection that the caller owns.

        Args:
            connection: An open connection. The memory runs its operations in
                transactions of their own, and leaves the connection open.
            create_schema: Whether to create the table if it does not exist.

        Raises:
            psycopg.Error: Creating the table failed.
        """
        self._connection = connection
        self._owns_connection = False
        self._lock = threading.Lock()
        if create_schema:
            with self._lock, self._connection.transaction():
                self._connection.execute(_CREATE_MEMORIES)
                self._connection.execute(_CREATE_INDEX)

    @classmethod
    def connect(cls, conninfo: str, *, create_schema: bool = True) -> Self:
        """Opens a connection for a memory, which `close` closes.

        Args:
            conninfo: The connection string, such as
                "postgresql://agent@127.0.0.1:5432/agent".
            create_schema: Whether to create the table if it does not exist.

        Returns:
            The memory, which also works as a context manager that closes its
            connection.

        Raises:
            psycopg.Error: The connection or the table failed.
        """
        connection = psycopg.connect(conninfo, autocommit=True)
        try:
            memory = cls(connection, create_schema=create_schema)
        except BaseException:
            connection.close()
            raise
        memory._owns_connection = True
        return memory

    def close(self) -> None:
        """Closes the connection if `connect` opened it."""
        if self._owns_connection:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @override
    def add(self, *fragments: memories.MemoryFragment) -> None:
        added = memories.check_fragments(fragments)
        if not added:
            return
        with self._lock, self._connection.transaction():
            with self._connection.cursor() as cursor:
                cursor.executemany(
                    _UPSERT,
                    [
                        (
                            fragment.id,
                            fragment.owner,
                            fragment.namespace,
                            fragment.content,
                            fragment.timestamp,
                            psycopg_json.Jsonb(fragment.metadata),
                        )
                        for fragment in added
                    ],
                )

    @override
    def delete(
        self, fragment_id: str, *, owner: str, namespace: str | None = None
    ) -> bool:
        with self._lock, self._connection.transaction():
            if namespace is None:
                cursor = self._connection.execute(
                    _DELETE_FRAGMENT, (fragment_id, owner)
                )
            else:
                cursor = self._connection.execute(
                    _DELETE_NAMESPACE_FRAGMENT, (fragment_id, owner, namespace)
                )
            return cursor.rowcount > 0

    @override
    def clear(
        self, *, owner: str, namespace: str | None = memories.DEFAULT_NAMESPACE
    ) -> int:
        with self._lock, self._connection.transaction():
            if namespace is None:
                cursor = self._connection.execute(_DELETE_FRAGMENTS, (owner,))
            else:
                cursor = self._connection.execute(
                    _DELETE_NAMESPACE_FRAGMENTS, (owner, namespace)
                )
            return max(cursor.rowcount, 0)

    @override
    def list_fragments(
        self, *, owner: str, namespace: str | None = memories.DEFAULT_NAMESPACE
    ) -> list[memories.MemoryFragment]:
        with self._lock, self._connection.transaction():
            if namespace is None:
                rows = self._connection.execute(
                    _SELECT_FRAGMENTS, (owner,)
                ).fetchall()
            else:
                rows = self._connection.execute(
                    _SELECT_NAMESPACE_FRAGMENTS, (owner, namespace)
                ).fetchall()
        return [
            memories.MemoryFragment(
                id=fragment_id,
                owner=fragment_owner,
                namespace=fragment_namespace,
                content=content,
                timestamp=created_at,
                metadata=metadata,
            )
            for (
                fragment_id,
                fragment_owner,
                fragment_namespace,
                content,
                created_at,
                metadata,
            ) in rows
        ]

    @override
    def list_namespaces(self, *, owner: str | None = None) -> list[str]:
        with self._lock, self._connection.transaction():
            if owner is None:
                rows = self._connection.execute(_SELECT_NAMESPACES).fetchall()
            else:
                rows = self._connection.execute(
                    _SELECT_OWNER_NAMESPACES, (owner,)
                ).fetchall()
        return [namespace for (namespace,) in rows]
