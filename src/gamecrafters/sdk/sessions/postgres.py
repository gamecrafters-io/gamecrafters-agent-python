"""Sessions kept in PostgreSQL, in the optional `postgres` extra.

Install the extra, which brings psycopg:

    pip install "gamecrafters-agent[postgres]"

A `PostgresSession` keeps one conversation, by its session ID, in two tables:
`agent_sessions` holds each session's revision, and `agent_session_messages`
holds the messages as JSONB, in order. The session creates the tables if they
do not exist, unless told not to.

Typical usage:

    from gamecrafters.sdk.sessions import postgres

    with postgres.PostgresSession.connect(
        "postgresql://agent@127.0.0.1:5432/agent", "user-42"
    ) as session:
        result = runner.run(assistant, "Hello!", session=session)
"""

from collections.abc import Iterable
import threading
from typing import Any, Self, override

import psycopg
from psycopg.types import json as psycopg_json

from gamecrafters.sdk.errors import errors
from gamecrafters.sdk.framework import messages as messages_lib
from gamecrafters.sdk.sessions import sessions

_CREATE_SESSIONS = """
    CREATE TABLE IF NOT EXISTS agent_sessions (
        session_id TEXT PRIMARY KEY,
        revision BIGINT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
"""
_CREATE_MESSAGES = """
    CREATE TABLE IF NOT EXISTS agent_session_messages (
        session_id TEXT NOT NULL
            REFERENCES agent_sessions (session_id) ON DELETE CASCADE,
        position BIGINT NOT NULL,
        message JSONB NOT NULL,
        PRIMARY KEY (session_id, position)
    )
"""
_SELECT_REVISION = """
    SELECT revision
      FROM agent_sessions
     WHERE session_id = %s
"""
_LOCK_SESSION = """
    INSERT INTO agent_sessions (session_id)
    VALUES (%s)
        ON CONFLICT (session_id)
        DO UPDATE SET session_id = excluded.session_id
    RETURNING revision
"""
_SELECT_MESSAGES = """
    SELECT position, message
      FROM agent_session_messages
     WHERE session_id = %s
     ORDER BY position
"""
_SELECT_POSITIONS = """
    SELECT position
      FROM agent_session_messages
     WHERE session_id = %s
     ORDER BY position
"""
_INSERT_MESSAGE = """
    INSERT INTO agent_session_messages (session_id, position, message)
    VALUES (%s, %s, %s)
"""
_DELETE_MESSAGES = """
    DELETE FROM agent_session_messages
     WHERE session_id = %s
       AND position >= %s
"""
_RAISE_REVISION = """
    UPDATE agent_sessions
       SET revision = revision + 1,
           updated_at = now()
     WHERE session_id = %s
    RETURNING revision
"""


class PostgresSession(sessions.BaseSession):
    """The messages of a conversation, kept in PostgreSQL.

    Each change runs in a transaction that locks the session's row, so
    sessions on other connections, in this process or another, see each
    change whole. A session's own operations take turns on its connection.

    Attributes:
        session_id: The ID of the conversation.
    """

    def __init__(
        self,
        connection: psycopg.Connection[Any],
        session_id: str,
        *,
        create_schema: bool = True,
    ):
        """Initializes the session on a connection that the caller owns.

        Args:
            connection: An open connection. The session runs its operations
                in transactions of their own, and leaves the connection open.
            session_id: The ID of the conversation.
            create_schema: Whether to create the tables if they do not exist.

        Raises:
            psycopg.Error: Creating the tables failed.
        """
        self._connection = connection
        self.session_id = session_id
        self._owns_connection = False
        self._lock = threading.Lock()
        if create_schema:
            with self._lock, self._connection.transaction():
                self._connection.execute(_CREATE_SESSIONS)
                self._connection.execute(_CREATE_MESSAGES)

    @classmethod
    def connect(
        cls, conninfo: str, session_id: str, *, create_schema: bool = True
    ) -> Self:
        """Opens a connection for a session, which `close` closes.

        Args:
            conninfo: The connection string, such as
                "postgresql://agent@127.0.0.1:5432/agent".
            session_id: The ID of the conversation.
            create_schema: Whether to create the tables if they do not exist.

        Returns:
            The session, which also works as a context manager that closes
            its connection.

        Raises:
            psycopg.Error: The connection or the tables failed.
        """
        connection = psycopg.connect(conninfo, autocommit=True)
        try:
            session = cls(connection, session_id, create_schema=create_schema)
        except BaseException:
            connection.close()
            raise
        session._owns_connection = True
        return session

    def close(self) -> None:
        """Closes the connection if `connect` opened it."""
        if self._owns_connection:
            self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @override
    def read(self) -> sessions.History:
        with self._lock, self._connection.transaction():
            row = self._connection.execute(
                _SELECT_REVISION, (self.session_id,)
            ).fetchone()
            if row is None:
                return sessions.History(messages=[], revision=0)
            rows = self._connection.execute(
                _SELECT_MESSAGES, (self.session_id,)
            ).fetchall()
        return sessions.History(
            messages=[messages_lib.to_message(message) for _, message in rows],
            revision=row[0],
        )

    @override
    def append(
        self,
        messages: Iterable[messages_lib.MessageLike],
        *,
        revision: int | None = None,
    ) -> int:
        added = [messages_lib.to_message(message) for message in messages]
        with self._lock, self._connection.transaction():
            current = self._lock_row()
            if revision is not None and revision != current:
                raise errors.SessionConflictError(revision, current)
            if not added:
                return current
            positions = self._positions()
            start = positions[-1] + 1 if positions else 0
            with self._connection.cursor() as cursor:
                cursor.executemany(
                    _INSERT_MESSAGE,
                    [
                        (self.session_id, start + offset, _jsonb(message))
                        for offset, message in enumerate(added)
                    ],
                )
            return self._raise_revision()

    @override
    def pop_turn(self) -> list[messages_lib.Message]:
        with self._lock, self._connection.transaction():
            self._lock_row()
            rows = self._connection.execute(
                _SELECT_MESSAGES, (self.session_id,)
            ).fetchall()
            conversation = [
                messages_lib.to_message(message) for _, message in rows
            ]
            start = sessions.last_turn_start(conversation)
            if start is None:
                return []
            self._connection.execute(
                _DELETE_MESSAGES, (self.session_id, rows[start][0])
            )
            self._raise_revision()
            return conversation[start:]

    @override
    def clear(self) -> None:
        with self._lock, self._connection.transaction():
            self._lock_row()
            if self._positions():
                self._connection.execute(_DELETE_MESSAGES, (self.session_id, 0))
                self._raise_revision()

    def _lock_row(self) -> int:
        """Locks the session's row, creating it, and returns its revision."""
        row = self._connection.execute(
            _LOCK_SESSION, (self.session_id,)
        ).fetchone()
        if row is None:  # The statement always returns its row.
            raise psycopg.DataError("Locking the session returned no row.")
        revision: int = row[0]
        return revision

    def _positions(self) -> list[int]:
        """Returns the positions of the session's messages, in order."""
        rows = self._connection.execute(
            _SELECT_POSITIONS, (self.session_id,)
        ).fetchall()
        return [position for (position,) in rows]

    def _raise_revision(self) -> int:
        """Raises the session's revision by one and returns it."""
        row = self._connection.execute(
            _RAISE_REVISION, (self.session_id,)
        ).fetchone()
        if row is None:  # The row is locked, so it exists.
            raise psycopg.DataError("The session's row disappeared.")
        revision: int = row[0]
        return revision


def _jsonb(message: messages_lib.Message) -> psycopg_json.Jsonb:
    """Returns a message as a JSONB parameter."""
    return psycopg_json.Jsonb(
        message.model_dump(mode="json", exclude_none=True)
    )
