from dataclasses import dataclass, field
from ..vector_store.base import VectorStore

# Documents a retrieval returns whenever a caller does not ask for a count
DEFAULT_RESULTS = 3

@dataclass
class Retrieval:
    """The documents a retrieval matched, with how far each sat from the question"""
    documents: list[str] = field(default_factory=list)
    distances: list[float] = field(default_factory=list)

class Retriever:
    """Pull the documents most related to a question out of a vector store"""

    def __init__(self, vector_store: VectorStore):
        """
        Initialize a Retriever instance

        Args:
            vector_store: The store to search for related documents
        """
        self.vector_store = vector_store

    def retrieve(self, question: str, n_results: int = DEFAULT_RESULTS) -> Retrieval:
        """
        Find the documents closest in meaning to a question

        Args:
            question: The question to search with
            n_results: Maximum number of documents to return (default: 3)

        Returns:
            The matching documents, with the distances the store reported
        """

        result = self.vector_store.query(query_texts=[question], n_results=n_results)

        # A query answers one set of results per question, and only one was asked
        return Retrieval(
            documents=(result.get("documents") or [[]])[0],
            distances=(result.get("distances") or [[]])[0],
        )
