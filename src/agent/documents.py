import uuid
from collections.abc import MutableSequence
from pydantic import BaseModel, Field
from typing import Any

class Document(BaseModel):
    """A single piece of content, with the id and metadata a vector store needs"""
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    content: str = ""
    metadata: dict[str, Any] | None = None

class Corpus(MutableSequence[Document]):
    """A sequence that only ever holds documents"""

    def __init__(self, documents: list[Document] | None = None):
        """
        Initialize a Corpus instance

        Args:
            documents: Optional documents to start with (starts empty if None)
        """
        self._documents = documents or []

    def __str__(self) -> str:
        return f"Corpus(documents={len(self._documents)})"

    def __repr__(self) -> str:
        return self.__str__()

    def _validate_document(self, value: Document) -> None:
        """Reject anything that is not a document"""
        if not isinstance(value, Document):
            raise TypeError("Corpus only supports Document items")

    def __getitem__(self, index: int | slice) -> Document | list[Document]:
        return self._documents[index]

    def __setitem__(self, index: int, value: Document) -> None:
        self._validate_document(value)
        self._documents[index] = value

    def __delitem__(self, index: int | slice) -> None:
        del self._documents[index]

    def __len__(self) -> int:
        return len(self._documents)

    def insert(self, index: int, value: Document) -> None:
        """
        Insert a document at a position

        Args:
            index: Position to insert at
            value: The document to insert

        Raises:
            TypeError: If the value is not a document
        """

        self._validate_document(value)
        self._documents.insert(index, value)

    def to_dict(self) -> dict[str, list[Any]]:
        """
        Convert the corpus to the batch format vector databases expect

        Returns:
            The contents, metadata and ids of every document, each as a list in corpus order
        """

        return {
            "contents": [document.content for document in self._documents],
            "metadatas": [document.metadata for document in self._documents],
            "ids": [document.id for document in self._documents],
        }
