import chromadb
from chromadb.api.models.Collection import Collection as ChromaCollection
from chromadb.api.types import EmbeddingFunction, GetResult, QueryResult
from chromadb.utils import embedding_functions
from typing import Any
from ..documents import Corpus, Document
from .base import convert_documents

# Fields Chroma returns from a similarity search, which ranks by distance
QUERY_INCLUDE = ["documents", "distances", "metadatas"]

# Fields Chroma returns from a direct read, which computes no distances
GET_INCLUDE = ["documents", "metadatas"]

class VectorStore:
    """Store documents in a Chroma collection and search them by meaning"""

    def __init__(self, chroma_collection: ChromaCollection):
        """
        Initialize a VectorStore instance

        Args:
            chroma_collection: The Chroma collection backing this store
        """
        self._collection = chroma_collection

    def __str__(self) -> str:
        return f"VectorStore(name='{self._collection.name}', documents={self._collection.count()})"

    def __repr__(self) -> str:
        return self.__str__()

    def push(self, item: Document | Corpus | list[Document]) -> None:
        """
        Push documents onto the store, embedding them with the collection's embedding function

        Args:
            item: A single document, a corpus, or a list of documents

        Raises:
            TypeError: If the item is not a document, a corpus or a list of documents
        """

        batch = convert_documents(item).to_dict()

        self._collection.add(
            documents=batch["contents"],
            ids=batch["ids"],
            metadatas=batch["metadatas"],
        )

    def query(
        self,
        query_texts: str | list[str],
        n_results: int = 3,
        where: dict[str, Any] | None = None,
        where_document: dict[str, Any] | None = None,
    ) -> QueryResult:
        """
        Search the store for the documents closest in meaning to a query

        Args:
            query_texts: One query string, or several to search for at once
            n_results: Maximum number of results to return per query (default: 3)
            where: Optional metadata filter, in Chroma query syntax
            where_document: Optional document content filter, in Chroma query syntax

        Returns:
            The matching documents with their distances, metadata and ids
        """

        return self._collection.query(
            query_texts=query_texts,
            n_results=n_results,
            where=where,
            where_document=where_document,
            include=QUERY_INCLUDE,
        )

    def get(
        self,
        ids: list[str] | None = None,
        where: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> GetResult:
        """
        Read documents straight out of the store, without a similarity search

        Args:
            ids: Optional ids to read (reads every document if None)
            where: Optional metadata filter, in Chroma query syntax
            limit: Optional maximum number of documents to return

        Returns:
            The requested documents with their metadata and ids
        """

        return self._collection.get(
            ids=ids,
            where=where,
            limit=limit,
            include=GET_INCLUDE,
        )

class VectorStoreManager:
    """Create and manage the lifecycle of Chroma vector stores"""

    def __init__(self, openai_api_key: str):
        """
        Initialize a VectorStoreManager instance

        Args:
            openai_api_key: API key the collections embed their documents with
        """
        self.chroma_client = chromadb.Client()
        self.embedding_function = self._create_embedding_function(openai_api_key)

    def __str__(self) -> str:
        return f"VectorStoreManager():{self.chroma_client}"

    def __repr__(self) -> str:
        return self.__str__()

    def _create_embedding_function(self, api_key: str) -> EmbeddingFunction:
        """Build the embedding function every store created here will use"""
        return embedding_functions.OpenAIEmbeddingFunction(api_key=api_key)

    def get_store(self, name: str) -> VectorStore | None:
        """
        Get an existing store

        Args:
            name: Name of the store to read

        Returns:
            The store, or None if it does not exist
        """

        try:
            return VectorStore(self.chroma_client.get_collection(name))
        except Exception:
            return None

    def create_store(self, store_name: str, force: bool = False) -> VectorStore:
        """
        Create a new store

        Args:
            store_name: Name of the store to create
            force: Whether to replace a store of the same name (default: False)

        Returns:
            The newly created store

        Raises:
            ValueError: If a store of that name already exists and force is False
        """

        if force:
            self.delete_store(store_name)

        try:
            chroma_collection = self.chroma_client.create_collection(
                name=store_name,
                embedding_function=self.embedding_function,
            )
        except Exception as error:
            raise ValueError(f"Could not create store '{store_name}'. Pass force=True to replace it.") from error

        return VectorStore(chroma_collection)

    def delete_store(self, store_name: str) -> None:
        """
        Delete a store, doing nothing if it does not exist

        Args:
            store_name: Name of the store to delete
        """

        try:
            self.chroma_client.delete_collection(name=store_name)
        except Exception:
            pass  # Store doesn't exist yet
