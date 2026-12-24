"""Vector store: FAQ loaded and searchable; client memory needs a client_id; clients are isolated."""
import pytest

from app import providers, reference_data
from app.vector_store import FAQ_COLLECTION, MissingClientIdError


@pytest.fixture
def store():
    s = providers.vector_store()
    s.add_faq(reference_data.load_faq())
    return s


def test_all_15_starter_faqs_are_in_the_vector_db(store):
    assert store.faq_count() == 15


def test_faq_search_finds_the_guarantee_answer(store):
    top = store.search_faq("Can you guarantee my visa will be approved?", k=1)[0]
    assert top["id"] == "FAQ-06" and top["answer"].startswith("No.")


def test_faq_search_finds_the_price_answer(store):
    assert store.search_faq("How much does it cost?", k=1)[0]["id"] == "FAQ-07"


@pytest.mark.parametrize("bad_id", [None, "", "   ", "../other", "a"])
def test_client_memory_without_valid_client_id_raises(store, bad_id):
    with pytest.raises(MissingClientIdError):
        store.search_client_memory(bad_id, "anything")
    with pytest.raises(MissingClientIdError):
        store.add_client_memory(bad_id, "doc-1", "text")


def test_client_id_is_set_by_code_not_by_caller(store):
    store.add_client_memory("MOCK-EMP-004", "m1", "hello", metadata={"client_id": "MOCK-EMP-005"})
    hit = store.search_client_memory("MOCK-EMP-004", "hello")[0]
    assert hit["metadata"]["client_id"] == "MOCK-EMP-004"


def test_GATE_similar_clients_vector_store_isolation(store):
    """Store-level part of the gate: two near-identical clients never see each other's memory.
    (The answer- and email-level parts of this gate are added in M3.)"""
    a, b = "MOCK-EMP-004", "MOCK-EMP-005"          # Gulf Star Engineering LLC / Co (fictional)
    store.add_client_memory(a, "a-1", "Gulf Star Engineering civil engineers project GSE-LLC-PRJ-4471, 12 workers")
    store.add_client_memory(b, "b-1", "Gulf Star Engineering civil engineers project GSE-CO-PRJ-8823, 10 workers")

    query = "Gulf Star Engineering civil engineers project workers"
    a_hits, b_hits = store.search_client_memory(a, query), store.search_client_memory(b, query)

    assert [h["id"] for h in a_hits] == ["a-1"]
    assert [h["id"] for h in b_hits] == ["b-1"]
    assert "GSE-CO-PRJ-8823" not in " ".join(h["text"] for h in a_hits)
    assert "GSE-LLC-PRJ-4471" not in " ".join(h["text"] for h in b_hits)
    assert store.search_client_memory("MOCK-EMP-001", query) == []


def test_faq_collection_holds_no_client_data(store):
    store.add_client_memory("MOCK-EMP-004", "a-1", "private note GSE-LLC-PRJ-4471")
    faq = store._collection(FAQ_COLLECTION).get()
    assert len(faq["ids"]) == 15
    assert all(m["origin"] == "bvs_starter" for m in faq["metadatas"])
    assert not any("GSE-" in d for d in faq["documents"])


# ---------------------------------------------------------------- Transient Chroma errors
def test_a_transient_query_error_is_retried_on_a_reopened_client(monkeypatch):
    import chromadb.errors
    from app import providers, vector_store
    monkeypatch.setattr(vector_store.time, "sleep", lambda s: None)
    store = providers.vector_store()
    calls, clients = [], []

    class Flaky:
        def query(self, **kw):
            calls.append(kw)
            if len(calls) < 3:
                raise chromadb.errors.InternalError("Nothing found on disk")
            return {"ok": True}

    def collection(name):
        clients.append(store._client)
        return Flaky()
    monkeypatch.setattr(store, "_collection", collection)
    assert store._query("faq", query_texts=["x"]) == {"ok": True} and len(calls) == 3
    assert len({id(c) for c in clients}) == 3                # a fresh client for every retry


def test_a_query_that_keeps_failing_raises_after_the_last_attempt(monkeypatch):
    import chromadb.errors
    from app import providers, vector_store
    monkeypatch.setattr(vector_store.time, "sleep", lambda s: None)
    store = providers.vector_store()

    class Broken:
        def query(self, **kw):
            raise chromadb.errors.InternalError("Nothing found on disk")
    monkeypatch.setattr(store, "_collection", lambda name: Broken())
    with pytest.raises(chromadb.errors.ChromaError):
        store._query("faq", query_texts=["x"])


def test_faq_search_failure_hands_the_question_over(seeded, monkeypatch):
    from app import knowledge, providers

    def broken(*a, **kw):
        raise RuntimeError("vector store down")
    monkeypatch.setattr(providers.vector_store(), "search_faq", broken)
    a = knowledge.answer_question("Which documents do you need for each worker?")
    assert (a["status"], a["how"]) == ("handover", "FAQ search unavailable")
