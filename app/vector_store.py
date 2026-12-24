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

import logging
import re
import time
from pathlib import Path
from typing import Any

import chromadb
import chromadb.errors
from chromadb.config import Settings

log = logging.getLogger("visa_agent.vector_store")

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


QUERY_ATTEMPTS = 3


def client_collection_name(client_id: str) -> str:
    return "client_" + _check_client_id(client_id)


class ChromaStore:
    name = "chroma"

    def __init__(self, path: Path, embedding_function, embedding_name: str):
        self.embedding_name = embedding_name
        self._ef = embedding_function
        self._path = str(path / embedding_name)
        self._client = self._open()

    def _open(self):
        return chromadb.PersistentClient(path=self._path, settings=Settings(anonymized_telemetry=False))

    def _query(self, name: str, **kwargs):
        """collection.query with a short retry. Chroma occasionally reports "Error creating hnsw segment
        reader: Nothing found on disk" for a collection that was just written. Each retry reopens the
        client (dropping any stale segment reader) and fetches the collection again. After the last
        attempt the error goes to the caller, which fails safe (handover / no memory)."""
        for attempt in range(1, QUERY_ATTEMPTS + 1):
            try:
                return self._collection(name).query(**kwargs)
            except chromadb.errors.ChromaError as e:
                if attempt == QUERY_ATTEMPTS:
                    raise
                log.warning("Chroma query failed (%s), reopening and retrying (%d/%d)",
                            type(e).__name__, attempt, QUERY_ATTEMPTS)
                time.sleep(0.25 * attempt)
                self.close()
                self._client = self._open()

    def close(self) -> None:
        """Release this client's Chroma system (file handles, segment readers). Safe to call twice.
        Without this, many short-lived stores in one process (the test suite) pile up open systems."""
        client, self._client = getattr(self, "_client", None), None
        if client is not None:
            try:
                client.close()
            except Exception:                      # closing must never break a reset
                log.warning("Chroma client close failed", exc_info=True)

    def _collection(self, name: str):
        return self._client.get_or_create_collection(name=name, embedding_function=self._ef,
                                                     metadata={"hnsw:space": "cosine"})

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts with this store's embedding model (used by the offline opt-out check). Stores nothing."""
        return [[float(x) for x in v] for v in self._ef(list(texts))]

    # ------------------------------------------------------------ Shared FAQ (no client data)
    def add_faq(self, items: list[dict[str, Any]], paraphrases: dict[str, list[str]] | None = None) -> int:
        """Upsert FAQ entries (safe to run on every start). Each question, and each extra wording of
        it, is its own vector entry (id FAQ-07, FAQ-07#p1, ...) pointing at the same answer.
        Only the question text is embedded: user questions are compared with questions."""
        ids, docs, metas = [], [], []
        for item in items:
            wordings = [item["question"]] + list((paraphrases or {}).get(item["id"], []))
            for n, wording in enumerate(wordings):
                ids.append(item["id"] if n == 0 else f"{item['id']}#p{n}")
                docs.append(wording)
                metas.append({"faq_id": item["id"], "question": item["question"], "answer": item["answer"],
                              "origin": item["origin"] if n == 0 else item["origin"] + "_paraphrase"})
        self._collection(FAQ_COLLECTION).upsert(ids=ids, documents=docs, metadatas=metas)
        return self.faq_count()

    def search_faq(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        """Best FAQ answers for the query, one per FAQ id, nearest first."""
        col = self._collection(FAQ_COLLECTION)
        res = self._query(FAQ_COLLECTION, query_texts=[query], n_results=min(k * 4, max(col.count(), 1)))
        out, seen = [], set()
        for m, d, matched in zip(res["metadatas"][0], res["distances"][0], res["documents"][0]):
            if m["faq_id"] in seen:
                continue
            seen.add(m["faq_id"])
            out.append({"id": m["faq_id"], "question": m["question"], "answer": m["answer"],
                        "matched_wording": matched, "distance": d})
        return out[:k]

    def faq_count(self) -> int:
        """Number of distinct FAQ entries (paraphrases are not counted)."""
        metas = self._collection(FAQ_COLLECTION).get(include=["metadatas"])["metadatas"]
        return len({m["faq_id"] for m in metas})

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
        try:
            res = self._query(client_collection_name(client_id), query_texts=[query], n_results=min(k, col.count()),
                              where={"client_id": client_id})
        except chromadb.errors.ChromaError:
            return []                                  # no context is safe; never another client's data
        out = []
        for doc_id, text, meta, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]):
            if meta.get("client_id") != client_id:
                raise IsolationViolation(f"memory {doc_id} is not tagged with client {client_id}")
            out.append({"id": doc_id, "text": text, "metadata": meta, "distance": dist})
        return out
