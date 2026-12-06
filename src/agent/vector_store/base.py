from typing import Any, Protocol
from ..documents import Corpus, Document

# Implementations are matched structurally, so a backend only has to expose
# these members. Their managers create stores the same way regardless of backend.
class VectorStore(Protocol):
    def push(self, item: Document | Corpus | list[Document]) -> None: ...

    def query(
        self,
        query_texts: str | list[str],
        n_results: int = 3,
        where: dict[str, Any] | None = None,
        where_document: dict[str, Any] | None = None,
    ) -> Any: ...

    def get(
        self,
        ids: list[str] | None = None,
        where: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> Any: ...

class VectorStoreManager(Protocol):
    def get_store(self, name: str) -> VectorStore | None: ...

    def create_store(self, store_name: str, force: bool = False) -> VectorStore: ...

    def delete_store(self, store_name: str) -> None: ...

def convert_documents(item: Any) -> Corpus:
    if isinstance(item, Document):
        return Corpus([item])
    elif isinstance(item, Corpus):
        return item
    elif isinstance(item, list):
        if not all(isinstance(document, Document) for document in item):
            raise TypeError("List must contain Document objects only.")
        return Corpus(item)
    else:
        raise TypeError(f"Invalid item type {type(item)}. Expected Document, Corpus, or list[Document].")
