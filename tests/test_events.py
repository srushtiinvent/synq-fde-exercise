import pytest

from app.ingest import ingest_event
from tests.conftest import counts, doc_state, upsert, withdraw


def test_higher_revision_replaces_and_older_is_stale(api, conn):
    assert api.send("alder_feed", upsert("e1", "D1", 2, excerpt="v2")).json()["status"] == "applied"
    assert api.send("alder_feed", upsert("e2", "D1", 1, excerpt="v1")).json()["status"] == "stale"
    revision, _, _, _, excerpt = doc_state(conn, "alder", "D1")
    assert (revision, excerpt) == (2, "v2")
    assert api.send("alder_feed", upsert("e3", "D1", 3, excerpt="v3")).json()["status"] == "applied"
    assert doc_state(conn, "alder", "D1")[4] == "v3"


def test_withdrawal_at_higher_revision_then_stale_update_stays_withdrawn(api, conn):
    assert api.send("alder_feed", upsert("e1", "D1", 1)).json()["status"] == "applied"
    assert api.send("alder_feed", withdraw("e2", "D1", 3)).json()["status"] == "applied"

    late = api.send("alder_feed", upsert("e3", "D1", 2, excerpt="Payment terms: net 60 days."))
    assert late.status_code == 200 and late.json()["status"] == "stale"

    revision, withdrawn, supplier, *_ = doc_state(conn, "alder", "D1")
    assert (revision, withdrawn, supplier) == (3, True, None)
    assert api.ask("alder_fin", "Kite Bearings").json()["status"] == "insufficient_evidence"

    assert api.send("alder_feed", upsert("e4", "D1", 4)).json()["status"] == "applied"
    assert doc_state(conn, "alder", "D1")[:2] == (4, False)
    assert api.ask("alder_fin", "Kite Bearings").json()["net_days"] == 30


def test_withdraw_of_unknown_document_leaves_a_marker(api, conn):
    assert api.send("alder_feed", withdraw("e1", "D9", 5)).json()["status"] == "applied"
    assert api.send("alder_feed", upsert("e2", "D9", 4)).json()["status"] == "stale"
    assert doc_state(conn, "alder", "D9")[:2] == (5, True)


def test_retry_with_reordered_keys_is_not_reapplied(api, conn):
    event = upsert("e1", "D1", 1)
    assert api.send("alder_feed", event).json()["status"] == "applied"
    before = counts(conn)

    reordered = dict(reversed(list(event.items())))
    resp = api.send("alder_feed", reordered)
    assert resp.status_code == 200
    assert resp.json() == {"status": "retry", "event_id": "e1", "original_status": "applied"}
    assert counts(conn) == before


def test_retry_of_a_stale_event_reports_its_original_outcome(api):
    api.send("alder_feed", upsert("e1", "D1", 5))
    assert api.send("alder_feed", upsert("e2", "D1", 4)).json()["status"] == "stale"
    resp = api.send("alder_feed", upsert("e2", "D1", 4))
    assert resp.json() == {"status": "retry", "event_id": "e2", "original_status": "stale"}


def test_same_event_id_with_changed_contents_is_409(api, conn):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 30 days."))
    resp = api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 45 days."))
    assert resp.status_code == 409
    assert doc_state(conn, "alder", "D1")[4] == "Payment terms: net 30 days."


def test_new_event_id_same_revision_same_content_is_duplicate_revision(api, conn):
    api.send("alder_feed", upsert("e1", "D1", 1))
    resp = api.send("alder_feed", upsert("e2", "D1", 1))
    assert resp.status_code == 200 and resp.json()["status"] == "duplicate_revision"
    assert doc_state(conn, "alder", "D1")[0] == 1


def test_new_event_id_same_revision_different_content_is_409(api, conn):
    api.send("alder_feed", upsert("e1", "D1", 1))
    resp = api.send("alder_feed", upsert("e2", "D1", 1, visibility="finance"))
    assert resp.status_code == 409
    assert doc_state(conn, "alder", "D1")[3] == "operations"
    assert conn.execute("SELECT count(*) FROM events WHERE event_id = 'e2'").fetchone()[0] == 0


def test_conflicting_revision_is_409_even_when_already_stale(api):
    api.send("alder_feed", upsert("e1", "D1", 1, excerpt="old"))
    api.send("alder_feed", upsert("e2", "D1", 2))
    assert api.send("alder_feed", upsert("e3", "D1", 1, excerpt="different")).status_code == 409
    assert api.send("alder_feed", upsert("e4", "D1", 1, excerpt="old")).json()["status"] == "duplicate_revision"


def test_conflict_between_upsert_and_withdraw_at_same_revision(api):
    api.send("alder_feed", upsert("e1", "D1", 2))
    assert api.send("alder_feed", withdraw("e2", "D1", 2)).status_code == 409


def test_database_error_mid_transaction_leaves_nothing_and_retry_succeeds(conn, tokens):
    class FailOnDocumentWrite:
        def __init__(self, real):
            self.real = real
        def transaction(self):
            return self.real.transaction()
        def execute(self, sql, *args):
            if "INSERT INTO documents" in sql:
                raise RuntimeError("simulated database failure")
            return self.real.execute(sql, *args)

    event = upsert("e1", "D1", 1)
    with pytest.raises(RuntimeError):
        ingest_event(FailOnDocumentWrite(conn), "alder", event)
    assert counts(conn) == {"events": 0, "document_revisions": 0, "documents": 0}

    assert ingest_event(conn, "alder", event).status == "applied"
    assert counts(conn) == {"events": 1, "document_revisions": 1, "documents": 1}


@pytest.mark.parametrize("bad", [
    {"document_id": "D1", "revision": 1, "operation": "withdraw"},                       # no event_id
    {"event_id": "", "document_id": "D1", "revision": 1, "operation": "withdraw"},       # empty id
    {"event_id": "e1", "document_id": "  ", "revision": 1, "operation": "withdraw"},     # blank doc
    {"event_id": "e1", "document_id": "D1", "revision": 0, "operation": "withdraw"},     # not positive
    {"event_id": "e1", "document_id": "D1", "revision": "2", "operation": "withdraw"},   # string
    {"event_id": "e1", "document_id": "D1", "revision": 1.0, "operation": "withdraw"},   # float
    {"event_id": "e1", "document_id": "D1", "revision": True, "operation": "withdraw"},  # bool
    {"event_id": "e1", "document_id": "D1", "revision": 1, "operation": "delete"},       # bad op
    {"event_id": "e1", "document_id": "D1", "revision": 1, "operation": "upsert",
     "supplier": "K", "visibility": "public", "excerpt": "x"},                            # bad visibility
    {"event_id": "e1", "document_id": "D1", "revision": 1, "operation": "upsert",
     "supplier": "K", "visibility": "finance"},                                           # missing excerpt
    {"event_id": "e1", "document_id": "D1", "revision": 1, "operation": "withdraw",
     "supplier": "K"},                                                                    # content on withdraw
    {"event_id": "e1", "document_id": "D1", "revision": 1, "operation": "withdraw",
     "company": "birch"},                                                                 # unknown field
    ["not", "an", "object"],
])
def test_malformed_events_are_4xx_and_change_nothing(api, conn, bad):
    resp = api.send("alder_feed", bad)
    assert 400 <= resp.status_code < 500
    assert counts(conn) == {"events": 0, "document_revisions": 0, "documents": 0}


def test_invalid_json_is_400(client, tokens, conn):
    resp = client.post("/events", content=b"{not json", headers={"Authorization": f"Bearer {tokens['alder_feed']}"})
    assert resp.status_code == 400
    assert counts(conn)["events"] == 0


def test_missing_or_unknown_credential_is_401(client):
    assert client.post("/events", json=upsert("e1", "D1", 1)).status_code == 401
    assert client.post("/events", json=upsert("e1", "D1", 1), headers={"Authorization": "Bearer nope"}).status_code == 401


def test_reader_credentials_cannot_ingest(api, conn):
    for reader in ("alder_ops", "alder_fin"):
        assert api.send(reader, upsert("e1", "D1", 1)).status_code == 403
    assert counts(conn)["events"] == 0


def test_same_ids_in_two_companies_are_independent(api, conn):
    assert api.send("alder_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 30 days.")).json()["status"] == "applied"
    assert api.send("birch_feed", upsert("e1", "D1", 1, excerpt="Payment terms: net 90 days.")).json()["status"] == "applied"
    assert api.send("birch_feed", withdraw("e2", "D1", 2)).json()["status"] == "applied"
    assert doc_state(conn, "alder", "D1")[:2] == (1, False)
    assert doc_state(conn, "birch", "D1")[:2] == (2, True)
