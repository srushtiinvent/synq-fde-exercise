import pytest

from app.answers import supporting_lines
from tests.conftest import upsert, withdraw

Q = "What are the payment terms?"


def test_answered_with_exact_citation(api):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Invoice terms below.\nPayment terms: net 30 days.\nThanks."))
    body = api.ask("alder_ops", "Kite Bearings").json()
    assert body == {
        "status": "answered",
        "net_days": 30,
        "citations": [{"document_id": "D1", "revision": 1, "line": "Payment terms: net 30 days."}],
    }


def test_question_and_supplier_ignore_case_and_surrounding_whitespace(api):
    api.send("alder_feed", upsert("e1", "D1", 1, supplier="Kite Bearings"))
    resp = api.ask("alder_ops", "  kite BEARINGS ", question="  what ARE the payment terms?  ")
    assert resp.status_code == 200 and resp.json()["net_days"] == 30


def test_supplier_must_match_exactly_not_partially(api):
    api.send("alder_feed", upsert("e1", "D1", 1, supplier="Kite Bearings Ltd"))
    assert api.ask("alder_ops", "Kite Bearings").json()["status"] == "insufficient_evidence"


def test_agreeing_documents_cite_all_of_them(api):
    api.send("alder_feed", upsert("e1", "D1", 1))
    api.send("alder_feed", upsert("e2", "D2", 4))
    body = api.ask("alder_ops", "Kite Bearings").json()
    assert body["status"] == "answered" and body["net_days"] == 30
    assert [(c["document_id"], c["revision"]) for c in body["citations"]] == [("D1", 1), ("D2", 4)]


def test_disagreeing_documents_are_conflicting_with_no_value(api):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 30 days."))
    api.send("alder_feed", upsert("e2", "D2", 1, excerpt="Payment terms: net 45 days."))
    body = api.ask("alder_ops", "Kite Bearings").json()
    assert body["status"] == "conflicting_evidence" and body["net_days"] is None
    assert {c["line"] for c in body["citations"]} == {"Payment terms: net 30 days.", "Payment terms: net 45 days."}


def test_newer_revision_replaces_only_its_own_document(api):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 45 days."))
    api.send("alder_feed", upsert("e2", "D2", 1, excerpt="Payment terms: net 30 days."))
    api.send("alder_feed", upsert("e3", "D1", 2, excerpt="Payment terms: net 30 days."))
    body = api.ask("alder_ops", "Kite Bearings").json()
    assert body["status"] == "answered" and body["net_days"] == 30
    api.send("alder_feed", upsert("e4", "D2", 9, excerpt="Payment terms: net 60 days."))
    assert api.ask("alder_ops", "Kite Bearings").json()["status"] == "conflicting_evidence"


def test_no_supporting_line_is_insufficient(api):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Delivery within 2 weeks."))
    body = api.ask("alder_ops", "Kite Bearings").json()
    assert body == {"status": "insufficient_evidence", "net_days": None, "citations": []}


def test_withdrawn_documents_never_contribute(api):
    api.send("alder_feed", upsert("e1", "D1", 1))
    api.send("alder_feed", withdraw("e2", "D1", 2))
    assert api.ask("alder_fin", "Kite Bearings").json()["status"] == "insufficient_evidence"


def test_operations_reader_cannot_see_finance_documents(api):
    api.send("alder_feed", upsert("e1", "D1", 1, visibility="finance"))
    hidden = api.ask("alder_ops", "Kite Bearings")
    absent = api.ask("alder_ops", "Nobody Ltd")
    assert hidden.status_code == absent.status_code == 200
    assert hidden.json() == absent.json() == {"status": "insufficient_evidence", "net_days": None, "citations": []}
    assert api.ask("alder_fin", "Kite Bearings").json()["net_days"] == 30


def test_hidden_latest_revision_does_not_fall_back_to_older_visible_one(api):
    api.send("alder_feed", upsert("e1", "D1", 1, visibility="operations", excerpt="Payment terms: net 30 days."))
    api.send("alder_feed", upsert("e2", "D1", 2, visibility="finance", excerpt="Payment terms: net 60 days."))
    assert api.ask("alder_ops", "Kite Bearings").json()["status"] == "insufficient_evidence"
    assert api.ask("alder_fin", "Kite Bearings").json()["net_days"] == 60


def test_finance_conflict_is_not_leaked_to_operations(api):
    api.send("alder_feed", upsert("e1", "D1", 1, visibility="operations", excerpt="Payment terms: net 30 days."))
    api.send("alder_feed", upsert("e2", "D2", 1, visibility="finance", excerpt="Payment terms: net 90 days."))
    ops = api.ask("alder_ops", "Kite Bearings").json()
    assert ops["status"] == "answered" and [c["document_id"] for c in ops["citations"]] == ["D1"]
    assert api.ask("alder_fin", "Kite Bearings").json()["status"] == "conflicting_evidence"


def test_other_companys_documents_are_never_returned(api):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 30 days."))
    api.send("birch_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 90 days."))
    assert api.ask("alder_fin", "Kite Bearings").json()["net_days"] == 30
    assert api.ask("birch_fin", "Kite Bearings").json()["net_days"] == 90
    api.send("birch_feed", withdraw("e2", "D1", 2))
    assert api.ask("birch_fin", "Kite Bearings").json()["status"] == "insufficient_evidence"
    assert api.ask("alder_fin", "Kite Bearings").json()["net_days"] == 30


def test_feed_credentials_cannot_ask(api):
    assert api.ask("alder_feed", "Kite Bearings").status_code == 403


def test_unsupported_question_is_400(api):
    assert api.ask("alder_ops", "Kite Bearings", question="Who is the CEO?").status_code == 400
    assert api.ask("alder_ops", "  ").status_code == 400


@pytest.mark.parametrize("excerpt, expected", [
    ("Payment terms: net 30 days.", [30]),
    ("  Payment terms: net 7 days.  ", [7]),            # surrounding whitespace on the line is trimmed
    ("Payment terms: net 0 days.", []),                 # N must be positive
    ("Payment terms: net 30 days", []),                 # missing full stop
    ("payment terms: net 30 days.", []),                # different form
    ("Payment terms: net thirty days.", []),
    ("Payment terms: net 30 days. Early payment 2%.", []),  # must be the whole line
    ("Note: Payment terms: net 30 days.", []),
    ("Payment terms: net 30 days.\nPayment terms: net 45 days.", [30, 45]),
])
def test_supporting_line_format(excerpt, expected):
    assert [days for _, days in supporting_lines(excerpt)] == expected
