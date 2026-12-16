import json
from pathlib import Path

from tests.conftest import counts, doc_state

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "events.jsonl"

EXPECTED = [
    (200, "applied"),
    (200, "applied"),
    (200, "applied"),
    (200, "stale"),
    (200, "retry"),
    (200, "duplicate_revision"),
    (200, "applied"),
    (200, "applied"),
    (200, "stale"),
    (200, "applied"),
    (200, "applied"),
    (409, "conflict"),
]


def test_provided_fixture_replays_as_expected(api, conn):
    lines = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]
    assert len(lines) == len(EXPECTED)

    for number, (line, (http_status, status)) in enumerate(zip(lines, EXPECTED), start=1):
        r = api.send(line["feed"], line["event"])
        body = r.json()
        assert (r.status_code, body.get("status") or body.get("error")) == (http_status, status), f"line {number}"

    assert doc_state(conn, "alder", "terms-01")[:2] == (3, False)
    assert doc_state(conn, "birch", "terms-01")[:2] == (1, False)
    assert doc_state(conn, "alder", "terms-03") == (4, True, None, None, None)
    assert counts(conn) == {"events": 10, "document_revisions": 9, "documents": 6}


def test_provided_fixture_answers(api):
    for line in FIXTURE.read_text().splitlines():
        if line.strip():
            data = json.loads(line)
            api.send(data["feed"], data["event"])

    def ask(reader, supplier):
        body = api.ask(reader, supplier).json()
        return body["status"], body.get("net_days"), [(c["document_id"], c["revision"]) for c in body["citations"]]

    assert ask("alder_ops", "Kite Bearings") == ("answered", 30, [("terms-02", 1)])
    assert ask("alder_fin", "Kite Bearings")[0] == "conflicting_evidence"
    assert sorted(ask("alder_fin", "Kite Bearings")[2]) == [("terms-01", 3), ("terms-02", 1)]
    assert ask("birch_ops", "Kite Bearings") == ("answered", 90, [("terms-01", 1)])
    assert ask("alder_ops", "Finch Metals") == ("insufficient_evidence", None, [])
    assert ask("alder_ops", "Cedar Components") == ("insufficient_evidence", None, [])
    assert ask("alder_ops", "Wren Plastics") == ("insufficient_evidence", None, [])
    assert ask("alder_fin", "Wren Plastics") == ("answered", 75, [("terms-05", 2)])
    assert ask("birch_fin", "Wren Plastics") == ("insufficient_evidence", None, [])
