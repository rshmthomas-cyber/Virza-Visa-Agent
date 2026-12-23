"""ChromaStore: the VectorStore, with client isolation enforced in code.

Two kinds of collection, kept strictly apart:
  faq_shared         - the BVS FAQ only. Holds no client data. Anyone may search it.
  client_<client_id> - one collection PER CLIENT for that client's emails and conversations.

Isolation (gate test "two clients with similar details"):
  1. Every client method takes client_id as a required argument; None, "" or whitespace
     raises MissingClientIdError before Chroma is touched.
  2. The query goes only to that client's own collection.
  3. Belt and braces: the query also carries a where={"client_id": ...} filter, and each
     result's metadata is checked again before it is returned.
There is deliberately no method that searches across clients.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings

FAQ_COLLECTION = "faq_shared"
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,60}[A-Za-z0-9]$")


class MissingClientIdError(ValueError):
    """A client memory read or write was attempted without a valid client_id."""


class IsolationViolation(RuntimeError):
    """A result came back tagged with a different client_id. Should be impossible; fail loudly."""


def _check_client_id(client_id: Any) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise MissingClientIdError("client_id is required for every client memory read and write")
    if not _CLIENT_ID_RE.match(client_id):
        raise MissingClientIdError(f"client_id '{client_id}' has invalid characters")
    return client_id


def client_collection_name(client_id: str) -> str:
    return "client_" + _check_client_id(client_id)


class ChromaStore:
    name = "chroma"

    def __init__(self, path: Path, embedding_function, embedding_name: str):
        self.embedding_name = embedding_name
        self._ef = embedding_function
        self._client = chromadb.PersistentClient(path=str(path / embedding_name),
                                                 settings=Settings(anonymized_telemetry=False))

    def _collection(self, name: str):
        return self._client.get_or_create_collection(name=name, embedding_function=self._ef,
                                                     metadata={"hnsw:space": "cosine"})

    # ------------------------------------------------------------ Shared FAQ (no client data)
    def add_faq(self, items: list[dict[str, Any]]) -> int:
        """Upsert FAQ entries (safe to run on every start)."""
        col = self._collection(FAQ_COLLECTION)
        col.upsert(ids=[i["id"] for i in items],
                   documents=[f"Q: {i['question']}\nA: {i['answer']}" for i in items],
                   metadatas=[{"question": i["question"], "answer": i["answer"], "origin": i["origin"]}
                              for i in items])
        return col.count()

    def search_faq(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        col = self._collection(FAQ_COLLECTION)
        res = col.query(query_texts=[query], n_results=min(k, max(col.count(), 1)))
        return [{"id": i, "question": m["question"], "answer": m["answer"], "distance": d}
                for i, m, d in zip(res["ids"][0], res["metadatas"][0], res["distances"][0])]

    def faq_count(self) -> int:
        return self._collection(FAQ_COLLECTION).count()

    def drop_all_client_memory(self) -> int:
        """Delete every client_* collection (demo reset only; reads nothing). Returns how many."""
        names = [c if isinstance(c, str) else c.name for c in self._client.list_collections()]
        dropped = [n for n in names if n.startswith("client_")]
        for name in dropped:
            self._client.delete_collection(name)
        return len(dropped)

    # ------------------------------------------------------------ Per-client memory (F5)
    def add_client_memory(self, client_id: str, doc_id: str, text: str,
                          metadata: dict[str, Any] | None = None) -> None:
        client_id = _check_client_id(client_id)
        meta = {**(metadata or {}), "client_id": client_id}      # client_id always set by code, never by caller
        self._collection(client_collection_name(client_id)).upsert(ids=[doc_id], documents=[text], metadatas=[meta])

    def search_client_memory(self, client_id: str, query: str, k: int = 5) -> list[dict[str, Any]]:
        client_id = _check_client_id(client_id)
        col = self._collection(client_collection_name(client_id))
        if col.count() == 0:
            return []
        res = col.query(query_texts=[query], n_results=min(k, col.count()), where={"client_id": client_id})
        out = []
        for doc_id, text, meta, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]):
            if meta.get("client_id") != client_id:
                raise IsolationViolation(f"memory {doc_id} is not tagged with client {client_id}")
            out.append({"id": doc_id, "text": text, "metadata": meta, "distance": dist})
        return out
