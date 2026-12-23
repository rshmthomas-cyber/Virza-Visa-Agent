"""Audit chain: entries verify, and any edit or deletion is detected (tamper detection)."""
import csv
import io

from app import audit, db


def _three_entries():
    audit.record("system", "seed")
    audit.record("MOCK-REV-001", "review_approved", case_id="CASE-1", detail={"note": "ok"})
    audit.record("agent", "email_sent", case_id="CASE-1", detail="outreach #1")


def test_fresh_chain_is_valid():
    _three_entries()
    result = audit.verify_chain()
    assert result == {"valid": True, "entries": 3, "head": result["head"]}


def test_empty_chain_is_valid():
    assert audit.verify_chain()["valid"] is True


def test_edited_entry_is_detected():
    _three_entries()
    with db.tx() as c:
        c.execute("UPDATE audit_log SET detail='{\"note\": \"forged\"}' WHERE id=2")
    result = audit.verify_chain()
    assert result["valid"] is False and result["broken_at_id"] == 2


def test_deleted_entry_is_detected():
    _three_entries()
    with db.tx() as c:
        c.execute("DELETE FROM audit_log WHERE id=2")
    result = audit.verify_chain()
    assert result["valid"] is False and result["broken_at_id"] == 3


def test_recomputed_hash_without_relinking_is_detected():
    """An attacker who edits a row AND fixes its own hash still breaks the next row's prev_hash."""
    _three_entries()
    row = db.q1("SELECT * FROM audit_log WHERE id=2")
    forged = audit._hash(row["prev_hash"], row["ts"], row["actor"], "review_rejected", row["case_id"], row["detail"])
    with db.tx() as c:
        c.execute("UPDATE audit_log SET action='review_rejected', hash=? WHERE id=2", (forged,))
    assert audit.verify_chain() == {"valid": False, "broken_at_id": 3, "entries": 3}


def test_entries_filter_by_case():
    _three_entries()
    assert {e["action"] for e in audit.entries(case_id="CASE-1")} == {"review_approved", "email_sent"}


def test_csv_export_has_every_row_and_hashes():
    _three_entries()
    rows = list(csv.DictReader(io.StringIO(audit.export_csv())))
    assert [r["action"] for r in rows] == ["seed", "review_approved", "email_sent"]
    assert all(len(r["hash"]) == 64 for r in rows)
