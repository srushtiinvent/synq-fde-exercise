from dataclasses import dataclass

from psycopg import Connection

from .validation import business_hash, payload_hash


class EventConflict(Exception):
    pass


@dataclass
class IngestResult:
    status: str
    original_status: str | None = None


def ingest_event(conn: Connection, company_id: str, event: dict) -> IngestResult:
    p_hash = payload_hash(event)
    b_hash = business_hash(event)
    doc_id, revision, operation = event["document_id"], event["revision"], event["operation"]

    with conn.transaction():
        # 1. claim the event_id
        claimed = conn.execute(
            """INSERT INTO events (company_id, event_id, payload_hash, document_id, revision, operation, status)
               VALUES (%s, %s, %s, %s, %s, %s, 'pending')
               ON CONFLICT (company_id, event_id) DO NOTHING
               RETURNING 1""",
            (company_id, event["event_id"], p_hash, doc_id, revision, operation),
        ).fetchone()

        if not claimed:
            stored_hash, stored_status = conn.execute(
                "SELECT payload_hash, status FROM events WHERE company_id = %s AND event_id = %s",
                (company_id, event["event_id"]),
            ).fetchone()
            if stored_hash != p_hash:
                raise EventConflict("event_id was already used with different contents")
            return IngestResult("retry", original_status=stored_status)

        # 2. claim the (document, revision)
        new_revision = conn.execute(
            """INSERT INTO document_revisions (company_id, document_id, revision, business_hash, first_event_id)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (company_id, document_id, revision) DO NOTHING
               RETURNING 1""",
            (company_id, doc_id, revision, b_hash, event["event_id"]),
        ).fetchone()

        if not new_revision:
            (stored_business_hash,) = conn.execute(
                """SELECT business_hash FROM document_revisions
                   WHERE company_id = %s AND document_id = %s AND revision = %s""",
                (company_id, doc_id, revision),
            ).fetchone()
            if stored_business_hash != b_hash:
                raise EventConflict("this document revision was already recorded with different contents")
            status = "duplicate_revision"
        else:
            # 3. only a higher revision overwrites; Postgres re-checks the WHERE under the row lock,
            #    so this stays correct when requests arrive at the same time
            withdrawn = operation == "withdraw"
            written = conn.execute(
                """INSERT INTO documents (company_id, document_id, revision, withdrawn, supplier, visibility, excerpt)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (company_id, document_id) DO UPDATE
                      SET revision   = EXCLUDED.revision,
                          withdrawn  = EXCLUDED.withdrawn,
                          supplier   = EXCLUDED.supplier,
                          visibility = EXCLUDED.visibility,
                          excerpt    = EXCLUDED.excerpt,
                          updated_at = now()
                    WHERE documents.revision < EXCLUDED.revision
                   RETURNING 1""",
                (
                    company_id, doc_id, revision, withdrawn,
                    event.get("supplier"), event.get("visibility"), event.get("excerpt"),
                ),
            ).fetchone()
            status = "applied" if written else "stale"

        # 4. store the outcome so later retries can return it
        conn.execute(
            "UPDATE events SET status = %s WHERE company_id = %s AND event_id = %s",
            (status, company_id, event["event_id"]),
        )

    return IngestResult(status)
