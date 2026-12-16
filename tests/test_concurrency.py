import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg

from app.ingest import EventConflict, ingest_event

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "concurrency_events.jsonl"


def load_group(name):
    return [rec["event"] for rec in map(json.loads, FIXTURE.read_text().splitlines()) if rec["group"] == name]


def fire_at_once(db_url, events, company="alder"):
    conns = [psycopg.connect(db_url, autocommit=True) for _ in events]
    barrier = threading.Barrier(len(events))

    def send(i):
        barrier.wait()
        try:
            return ingest_event(conns[i], company, events[i]).status
        except EventConflict:
            return "409"

    try:
        with ThreadPoolExecutor(max_workers=len(events)) as pool:
            statuses = list(pool.map(send, range(len(events))))
    finally:
        for c in conns:
            c.close()
    return Counter(statuses)


def state(conn, doc):
    return conn.execute(
        "SELECT revision, withdrawn, excerpt FROM documents WHERE company_id = 'alder' AND document_id = %s", (doc,)
    ).fetchone()


def test_shuffled_revisions_at_once_highest_wins(db_url, conn):
    events = load_group("ordering")
    statuses = fire_at_once(db_url, events)
    print("\nordering:", dict(statuses), "final:", state(conn, "C-ORDER"))
    assert statuses["applied"] >= 1 and statuses["applied"] + statuses["stale"] == len(events)
    assert state(conn, "C-ORDER") == (30, False, "Payment terms: net 30 days.")
    assert conn.execute("SELECT count(*) FROM events WHERE document_id = 'C-ORDER'").fetchone()[0] == 30


def test_same_event_at_once_is_applied_exactly_once(db_url, conn):
    statuses = fire_at_once(db_url, load_group("same_event"))
    print("\nsame_event:", dict(statuses), "final:", state(conn, "C-SAME"))
    assert statuses == Counter({"applied": 1, "retry": 9})
    assert conn.execute("SELECT count(*) FROM events WHERE event_id = 'same-1'").fetchone()[0] == 1


def test_duplicate_revisions_at_once(db_url, conn):
    statuses = fire_at_once(db_url, load_group("duplicate_revision"))
    print("\nduplicate_revision:", dict(statuses), "final:", state(conn, "C-DUP"))
    assert statuses == Counter({"applied": 1, "duplicate_revision": 9})
    assert state(conn, "C-DUP")[0] == 1


def test_conflicting_contents_for_one_revision_at_once(db_url, conn):
    statuses = fire_at_once(db_url, load_group("conflicting_revision"))
    revision, withdrawn, excerpt = state(conn, "C-CONFLICT")
    print("\nconflicting_revision:", dict(statuses), "final:", (revision, withdrawn, excerpt))
    assert statuses == Counter({"applied": 1, "409": 9})
    winner = conn.execute(
        "SELECT first_event_id FROM document_revisions WHERE company_id = 'alder' AND document_id = 'C-CONFLICT'"
    ).fetchone()[0]
    expected = next(e["excerpt"] for e in load_group("conflicting_revision") if e["event_id"] == winner)
    assert excerpt == expected
    assert conn.execute("SELECT count(*) FROM events WHERE document_id = 'C-CONFLICT'").fetchone()[0] == 1


def test_withdrawal_racing_lower_upserts_stays_withdrawn(db_url, conn):
    statuses = fire_at_once(db_url, load_group("withdraw_race"))
    print("\nwithdraw_race:", dict(statuses), "final:", state(conn, "C-WD"))
    assert state(conn, "C-WD") == (50, True, None)
    assert statuses["applied"] + statuses["stale"] == 21


def test_concurrent_http_requests_through_the_api(api, conn):
    events = load_group("ordering")
    barrier = threading.Barrier(len(events))

    def send(event):
        barrier.wait()
        return api.send("alder_feed", event).json()["status"]

    with ThreadPoolExecutor(max_workers=len(events)) as pool:
        statuses = Counter(pool.map(send, events))
    print("\nhttp ordering:", dict(statuses), "final:", state(conn, "C-ORDER"))
    assert statuses["applied"] + statuses["stale"] == 30
    assert state(conn, "C-ORDER")[0] == 30
