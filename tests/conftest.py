import os
import secrets

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth import hash_token
from app.main import app, make_pool
from scripts.migrate import migrate

TEST_URL = os.environ.get("TEST_DATABASE_URL")
if not TEST_URL:
    pytest.exit("Set TEST_DATABASE_URL to a disposable Postgres database (see README)", returncode=2)

IDENTITIES = {
    "alder_feed": ("alder", "feed", None),
    "birch_feed": ("birch", "feed", None),
    "alder_ops": ("alder", "reader", ["operations"]),
    "alder_fin": ("alder", "reader", ["operations", "finance"]),
    "birch_ops": ("birch", "reader", ["operations"]),
    "birch_fin": ("birch", "reader", ["operations", "finance"]),
}


@pytest.fixture
def db_url():
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    migrate(TEST_URL)
    return TEST_URL


@pytest.fixture
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True) as c:
        yield c


@pytest.fixture
def tokens(conn):
    out = {}
    for identity, (company, role, can_see) in IDENTITIES.items():
        token = secrets.token_urlsafe(24)
        conn.execute(
            "INSERT INTO credentials (token_hash, identity, company_id, role, can_see) VALUES (%s, %s, %s, %s, %s)",
            (hash_token(token), identity, company, role, can_see),
        )
        out[identity] = token
    return out


@pytest.fixture
def client(db_url, tokens):
    app.state.pool = make_pool(db_url)
    with TestClient(app) as c:
        yield c
    app.state.pool = None


class Api:

    def __init__(self, client, tokens):
        self.client, self.tokens = client, tokens

    def send(self, identity, event):
        return self.client.post("/events", json=event, headers={"Authorization": f"Bearer {self.tokens[identity]}"})

    def ask(self, identity, supplier, question="What are the payment terms?"):
        return self.client.post(
            "/answers",
            json={"supplier": supplier, "question": question},
            headers={"Authorization": f"Bearer {self.tokens[identity]}"},
        )


@pytest.fixture
def api(client, tokens):
    return Api(client, tokens)


def upsert(event_id, doc, rev, supplier="Kite Bearings", visibility="operations", excerpt="Payment terms: net 30 days."):
    return {"event_id": event_id, "document_id": doc, "revision": rev, "operation": "upsert",
            "supplier": supplier, "visibility": visibility, "excerpt": excerpt}


def withdraw(event_id, doc, rev):
    return {"event_id": event_id, "document_id": doc, "revision": rev, "operation": "withdraw"}


def doc_state(conn, company, doc):
    return conn.execute(
        "SELECT revision, withdrawn, supplier, visibility, excerpt FROM documents WHERE company_id = %s AND document_id = %s",
        (company, doc),
    ).fetchone()


def counts(conn):
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("events", "document_revisions", "documents")}
