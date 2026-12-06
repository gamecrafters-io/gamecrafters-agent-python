import copy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from .documents import Document
from .vector_store.base import VectorStoreManager

# Session used whenever a caller does not name one
DEFAULT_SESSION = "default"

# Namespace a memory belongs to whenever a caller does not name one
DEFAULT_NAMESPACE = "default"

# Store the long term memories are kept in
LONG_TERM_MEMORY_STORE = "long_term_memory"

class SessionNotFoundError(Exception):
    """Raised when accessing a session that does not exist"""

@dataclass
class ShortTermMemory:
    """Manage the history of objects across multiple sessions"""
    sessions: dict[str, list[Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Initialize the default session"""
        self.create_session(DEFAULT_SESSION)

    def __str__(self) -> str:
        return f"Memory(sessions={self.get_all_sessions()})"

    def __repr__(self) -> str:
        return self.__str__()

    def _validate_session(self, session_id: str) -> None:
        """Reject a session that was never created"""
        if session_id not in self.sessions:
            raise SessionNotFoundError(f"Session '{session_id}' not found")

    def create_session(self, session_id: str) -> bool:
        """
        Create a new session

        Args:
            session_id: Unique identifier for the session

        Returns:
            True if the session was created, False if it already existed
        """

        if session_id in self.sessions:
            return False

        self.sessions[session_id] = []
        return True

    def delete_session(self, session_id: str) -> bool:
        """
        Delete a session

        Args:
            session_id: Session to delete

        Returns:
            True if the session was deleted, False if it did not exist

        Raises:
            ValueError: If deleting the default session
        """

        if session_id == DEFAULT_SESSION:
            raise ValueError("Cannot delete the default session")

        if session_id not in self.sessions:
            return False

        del self.sessions[session_id]
        return True

    def push(self, object: Any, session_id: str | None = None) -> None:
        """
        Push a new object onto the history

        Args:
            object: Object to append to the session history
            session_id: Optional session to push to (uses the default if None)

        Raises:
            SessionNotFoundError: If the session does not exist
        """

        session_id = session_id or DEFAULT_SESSION
        self._validate_session(session_id)
        self.sessions[session_id].append(copy.deepcopy(object))

    def get_all_objects(self, session_id: str | None = None) -> list[Any]:
        """
        Get every object held for a session

        Args:
            session_id: Optional session to read (uses the default if None)

        Returns:
            The objects in the session, oldest first

        Raises:
            SessionNotFoundError: If the session does not exist
        """

        session_id = session_id or DEFAULT_SESSION
        self._validate_session(session_id)
        return [copy.deepcopy(object) for object in self.sessions[session_id]]

    def get_last_object(self, session_id: str | None = None) -> Any | None:
        """
        Get the most recent object held for a session

        Args:
            session_id: Optional session to read (uses the default if None)

        Returns:
            The last object in the session, or None if the session is empty

        Raises:
            SessionNotFoundError: If the session does not exist
        """

        objects = self.get_all_objects(session_id)
        return objects[-1] if objects else None

    def get_all_sessions(self) -> list[str]:
        """Get the identifiers of every session"""
        return list(self.sessions.keys())

    def reset(self, session_id: str | None = None) -> None:
        """
        Empty a single session, or every session at once

        Args:
            session_id: Optional session to reset (resets all sessions if None)

        Raises:
            SessionNotFoundError: If the session does not exist
        """

        if session_id is None:
            for session in self.sessions:
                self.sessions[session] = []
            return

        self._validate_session(session_id)
        self.sessions[session_id] = []

    def pop(self, session_id: str | None = None) -> Any | None:
        """
        Remove and return the most recent object held for a session

        Args:
            session_id: Optional session to pop from (uses the default if None)

        Returns:
            The removed object, or None if the session is empty

        Raises:
            SessionNotFoundError: If the session does not exist
        """

        session_id = session_id or DEFAULT_SESSION
        self._validate_session(session_id)

        if not self.sessions[session_id]:
            return None

        return self.sessions[session_id].pop()

@dataclass
class MemoryFragment:
    """A single piece of information worth remembering across sessions"""
    content: str
    owner: str
    namespace: str = DEFAULT_NAMESPACE
    timestamp: int = field(default_factory=lambda: int(datetime.now().timestamp()))

@dataclass
class MemorySearchResult:
    """The fragments a search matched, with the metadata the store reported"""
    fragments: list[MemoryFragment]
    metadata: dict[str, Any]

@dataclass
class TimestampFilter:
    """Narrows a search to the memories created within a time range"""
    greater_than_value: int | None = None
    lower_than_value: int | None = None

class LongTermMemory:
    """Remember information across sessions, and search it back by meaning"""

    def __init__(self, db: VectorStoreManager):
        """
        Initialize a LongTermMemory instance

        Args:
            db: Manager the backing vector store is created with
        """
        self.vector_store = db.create_store(LONG_TERM_MEMORY_STORE, force=True)

    def get_namespaces(self) -> list[str]:
        """
        Get the namespaces the stored memories belong to

        Returns:
            The namespace identifiers, without repeats, in the order they were first seen
        """

        namespaces: list[str] = []

        for metadata in self.vector_store.get().get("metadatas") or []:
            namespace = (metadata or {}).get("namespace")

            if namespace and namespace not in namespaces:
                namespaces.append(namespace)

        return namespaces

    def register(self, memory_fragment: MemoryFragment, metadata: dict[str, str] | None = None) -> None:
        """
        Store a new memory

        Args:
            memory_fragment: The memory to store
            metadata: Optional extra metadata to store alongside it
        """

        complete_metadata = {
            "owner": memory_fragment.owner,
            "namespace": memory_fragment.namespace,
            "timestamp": memory_fragment.timestamp,
        }

        if metadata:
            complete_metadata.update(metadata)

        self.vector_store.push(Document(
            content=memory_fragment.content,
            metadata=complete_metadata,
        ))

    def search(
        self,
        query_text: str,
        owner: str,
        limit: int = 3,
        timestamp_filter: TimestampFilter | None = None,
        namespace: str | None = DEFAULT_NAMESPACE,
    ) -> MemorySearchResult:
        """
        Search for the memories closest in meaning to a query

        Args:
            query_text: The text to search for
            owner: Only return the memories belonging to this owner
            limit: Maximum number of memories to return (default: 3)
            timestamp_filter: Optional range the memories must have been created within
            namespace: Namespace to search within (uses the default namespace if None)

        Returns:
            The matching fragments, with the distances the store reported
        """

        where: dict[str, Any] = {
            "$and": [
                {"namespace": {"$eq": namespace}},
                {"owner": {"$eq": owner}},
            ]
        }

        if timestamp_filter:
            if timestamp_filter.greater_than_value:
                where["$and"].append({"timestamp": {"$gt": timestamp_filter.greater_than_value}})

            if timestamp_filter.lower_than_value:
                where["$and"].append({"timestamp": {"$lt": timestamp_filter.lower_than_value}})

        result = self.vector_store.query(
            query_texts=[query_text],
            n_results=limit,
            where=where,
        )

        # A query answers one set of results per query text, and only one was sent
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]

        fragments = [
            MemoryFragment(
                content=content,
                owner=metadata.get("owner"),
                namespace=metadata.get("namespace", DEFAULT_NAMESPACE),
                timestamp=metadata.get("timestamp"),
            )
            for content, metadata in zip(documents, metadatas, strict=True)
        ]

        return MemorySearchResult(
            fragments=fragments,
            metadata={"distances": (result.get("distances") or [[]])[0]},
        )
