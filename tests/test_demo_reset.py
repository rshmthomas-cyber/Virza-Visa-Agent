"""Admin-only "Reset demo data": clears and reseeds, archives the old audit log, keeps the admin signed in."""
import csv

import pytest

from app import audit, config, conversation, db, demo_reset, leads, outreach, providers
from conftest import login


def _run_a_flow():
    leads.import_leads()
    outreach.run_outreach()
    conversation.handle_inbound("LEAD-LI-001", "STOP")
    providers.vector_store().add_client_memory("MOCK-EMP-004", "m1", "private note GSE-LLC-PRJ-4471")


def test_reset_clears_demo_data_and_reseeds(seeded):
    _run_a_flow()
    result = demo_reset.reset_demo(actor="MOCK-ADM-001")

    for table in ("leads", "cases", "outbox", "mail_messages", "opt_outs"):
        assert db.q1(f"SELECT COUNT(*) AS n FROM {table}")["n"] == 0, table
    assert db.q1("SELECT COUNT(*) AS n FROM employers")["n"] == 13          # reseeded; CLIENT-* rows gone
    assert db.q1("SELECT COUNT(*) AS n FROM workers")["n"] == 8                 # 7 + MOCK-WK-008 (M5 name mismatch)
    assert db.q1("SELECT COUNT(*) AS n FROM users")["n"] == 3
    store = providers.vector_store()
    assert store.faq_count() == 15
    assert store.search_client_memory("MOCK-EMP-004", "private note") == []
    assert result["client_memory_collections_dropped"] == 19     # 19 contacted clients (emails are in memory)

    # the flow can be run again from scratch
    assert leads.import_leads()["imported"] == 21
    assert outreach.start_outreach("LEAD-LI-001")["sent"] == 1                # opt-out was cleared too


def test_reset_archives_the_old_audit_log_and_starts_a_valid_chain(seeded):
    _run_a_flow()
    old_entries = len(audit.entries(limit=10_000))
    result = demo_reset.reset_demo(actor="MOCK-ADM-001")

    archive = config.data_dir() / "audit_archive" / result["archived_audit_to"]
    archived = list(csv.DictReader(archive.open(encoding="utf-8")))
    assert len(archived) == old_entries and result["previous_chain"]["valid"] is True
    assert any(r["action"] == "opt_out_recorded" for r in archived)

    new = sorted(audit.entries(), key=lambda e: e["id"])
    assert new[0]["id"] == 1 and new[0]["action"] == "demo_reset" and new[0]["actor"] == "MOCK-ADM-001"
    assert result["archived_audit_to"] in new[0]["detail"]
    assert new[1]["action"] == "seed"
    assert audit.verify_chain()["valid"] is True


def test_reset_can_be_disabled(seeded, monkeypatch):
    monkeypatch.setenv("DEMO_RESET_ENABLED", "false")
    with pytest.raises(demo_reset.ResetDisabled):
        demo_reset.reset_demo(actor="MOCK-ADM-001")


def test_reset_api_needs_admin_and_the_confirmation_word(client):
    login(client, "reviewer")
    assert client.post("/api/admin/demo-reset", json={"confirm": "RESET"}).status_code == 403
    client.cookies.clear()

    login(client, "admin")
    client.post("/api/leads/import")
    assert client.post("/api/admin/demo-reset", json={"confirm": "reset please"}).status_code == 400
    assert db.q1("SELECT COUNT(*) AS n FROM leads")["n"] == 21                 # nothing happened

    assert client.post("/api/admin/demo-reset", json={"confirm": "RESET"}).status_code == 200
    assert db.q1("SELECT COUNT(*) AS n FROM leads")["n"] == 0
    assert client.get("/api/me").json()["role"] == "admin"                     # still signed in
