# Procurement evidence service (Synq AI FDE exercise)

A small Python service that ingests a supplier-document feed and answers
"What are the payment terms?" for a supplier, citing the exact lines it used. It refuses to answer
confidently when the evidence is missing, hidden from the caller, or contradictory.

- **Stack:** Python 3.12, FastAPI, psycopg 3 (plain SQL, no ORM), Postgres (Neon when deployed), Docker.
- **Live demo:** https://synq-fde-exercise.onrender.com (Render, Ohio; Neon Postgres in AWS us-east-2; demo tokens shared privately). It runs on Render's free plan, so the first request after about 15 idle minutes can take up to a minute while it wakes.
- **Operations note:** [OPERATIONS.md](OPERATIONS.md). **Deployment evidence** (smoke check, replay, migration rehearsal): [EVIDENCE.md](EVIDENCE.md).

## How it works

```
POST /events  (feed credential)                 POST /answers  (reader credential)
  validate JSON (422, nothing written)            check question + supplier (400)
  BEGIN                                           SELECT current documents
    1 claim event_id          -> retry / 409          WHERE company = caller's company
    2 claim (doc, revision)   -> duplicate / 409        AND NOT withdrawn
    3 upsert document only if revision is higher        AND visibility in caller's scope
    4 store outcome on the event                        AND supplier matches (trim, case-insensitive)
  COMMIT  -> applied | stale | duplicate_revision     keep lines "Payment terms: net N days."
                                                      -> answered | conflicting_evidence | insufficient_evidence
```

**Why it is safe with simultaneous requests** (Postgres default isolation, READ COMMITTED):

- Same `event_id` twice: the primary key makes the second `INSERT` wait for the first transaction. If the first commits, the second becomes a retry or a 409; if it rolls back, the second proceeds as if it were first.
- Different events for the same `(document, revision)`: the same mechanism on `document_revisions`.
- Different revisions of one document: `INSERT ... ON CONFLICT DO UPDATE ... WHERE documents.revision < EXCLUDED.revision` locks the row and re-checks the `WHERE` against the latest committed version, so the highest revision wins whatever the arrival order.
- Any error rolls back all four steps, so a failed request leaves nothing behind and can be resent.

| File | What it does |
|---|---|
| `app/validation.py` | Event rules (required/forbidden fields, positive integer revision, unknown fields rejected) and the hashes used for retry and duplicate detection |
| `app/ingest.py` | The ingest transaction (4 steps above) |
| `app/answers.py` | The evidence rules for answers |
| `app/auth.py` | Bearer tokens; only SHA-256 hashes are stored; company and role come from the credential |
| `app/main.py` | HTTP layer: status codes, JSON logs without content, `/healthz`, `/readyz` |
| `migrations/` | Versioned SQL, applied in order by `scripts/migrate.py` |

### Tables

- `events`: every accepted event, keyed by `(company_id, event_id)`, with a hash of its canonical JSON (sorted keys) and its outcome.
- `document_revisions`: the business content first seen for each `(company_id, document_id, revision)`, including stale revisions. This is how a later event that contradicts a revision gets `409`.
- `documents`: one row per document, always at its highest revision. A withdrawal keeps the row with `withdrawn = true` as a marker.
- `credentials`: token hash → identity, company, role, and the visibilities a reader may see.

Every key starts with `company_id`, so two companies can use the same supplier names and document IDs without touching each other.

## API

All requests need `Authorization: Bearer <token>`. Errors are `{"error": "<code>", "message": "..."}`.

### `POST /events` (feed credentials only)

| Result | HTTP | Body |
|---|---|---|
| Newer revision stored | 200 | `{"status": "applied", "event_id": ...}` |
| Older than current revision, recorded, state unchanged | 200 | `{"status": "stale", ...}` |
| Same `event_id`, same JSON (any key order) | 200 | `{"status": "retry", "original_status": "applied"}`; nothing is reapplied |
| New `event_id`, same document, revision and business fields | 200 | `{"status": "duplicate_revision", ...}` |
| Same `event_id` with changed contents | 409 | `conflict` |
| New `event_id`, same document and revision, different business fields (even if stale) | 409 | `conflict` |
| Invalid JSON | 400 | `invalid_json` |
| Invalid event (missing/blank fields, bad revision, bad visibility, content on withdraw, unknown field such as `company`) | 422 | `invalid_event` |
| No or unknown token | 401 | `unauthorized` |
| Reader token | 403 | `forbidden` |
| Database unavailable | 503 | `database_unavailable`; the whole transaction rolled back, so retrying the same event is safe |

Rejected events (4xx) are not recorded and never change document state.

### `POST /answers` (reader credentials only)

Request: `{"supplier": "Kite Bearings", "question": "What are the payment terms?"}`

- The question must equal `What are the payment terms?` ignoring case and surrounding whitespace; anything else is `400 unsupported_question`. Unknown fields are also `400`.
- Supplier names match case-insensitively after trimming; partial matches don't count.
- An excerpt line counts as evidence only if, after trimming the line, it is exactly `Payment terms: net N days.` with `N` a positive integer.
- Operations readers see `operations` documents; finance readers see both. Only each document's latest revision is used, so a withdrawn or hidden latest revision never falls back to an older one.

Every outcome is `200` with the same shape:

```json
{"status": "answered", "net_days": 30,
 "citations": [{"document_id": "PO-100", "revision": 1, "line": "Payment terms: net 30 days."}]}
{"status": "conflicting_evidence", "net_days": null, "citations": [ ...every visible supporting line... ]}
{"status": "insufficient_evidence", "net_days": null, "citations": []}
```

An unknown supplier and a supplier whose only evidence is hidden from the caller give the identical `insufficient_evidence` response, so a reader can't detect restricted documents.

## Setup from a clean checkout

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # fill in the connection strings (never commit .env)
export $(grep -v '^#' .env | xargs)   # load .env (plain `source` breaks on the & in Neon URLs)

python -m scripts.migrate                  # uses MIGRATION_DATABASE_URL (direct connection)
python -m scripts.create_credentials       # writes tokens to .credentials.local.json (git-ignored, mode 600)
uvicorn app.main:app --port 8000           # uses DATABASE_URL (pooled connection)
```

### Replay the fixture

```bash
python -m scripts.replay fixtures/events.jsonl --url http://localhost:8000
```

Each line is sent in file order, one request per line, using the credential of its `feed` label (`alder_feed` → Alder, `birch_feed` → Birch). It prints each status and a summary and continues past expected errors: the last Alder event returns `409` by design. Running it a second time gives `retry` for every recorded event and the same `409`. For a clean run, use a fresh database.

Expected output on a fresh database (also checked by `tests/test_fixture_replay.py`):

```
  1  alder_feed  evt-001  doc=terms-01  rev=1  upsert   -> 200 applied
  2  birch_feed  evt-001  doc=terms-01  rev=1  upsert   -> 200 applied             (other company, independent)
  3  alder_feed  evt-002  doc=terms-01  rev=3  upsert   -> 200 applied
  4  alder_feed  evt-003  doc=terms-01  rev=2  upsert   -> 200 stale
  5  alder_feed  evt-002  doc=terms-01  rev=3  upsert   -> 200 retry
  6  alder_feed  evt-004  doc=terms-01  rev=2  upsert   -> 200 duplicate_revision
  7  alder_feed  evt-005  doc=terms-02  rev=1  upsert   -> 200 applied
  8  alder_feed  evt-006  doc=terms-03  rev=4  withdraw -> 200 applied
  9  alder_feed  evt-007  doc=terms-03  rev=3  upsert   -> 200 stale               (stays withdrawn)
 10  alder_feed  evt-008  doc=terms-04  rev=1  upsert   -> 200 applied
 11  alder_feed  evt-009  doc=terms-05  rev=2  upsert   -> 200 applied
 12  alder_feed  evt-010  doc=terms-01  rev=2  upsert   -> 409 conflict            (rev 2 already recorded with net 60)
```

Answers after the replay:

| Reader | Supplier | Result |
|---|---|---|
| Alder operations | Kite Bearings | answered, net 30, cites terms-02 r1 (terms-01 r3 is finance-only; no fallback to r1) |
| Alder finance | Kite Bearings | conflicting_evidence, cites terms-01 r3 (net 45) and terms-02 r1 (net 30) |
| Birch operations | Kite Bearings | answered, net 90, cites Birch's terms-01 r1 |
| Alder operations | Finch Metals | insufficient_evidence (withdrawn) |
| Alder operations | Cedar Components | insufficient_evidence ("10 days ago" is not a payment-terms line) |
| Alder operations | Wren Plastics | insufficient_evidence (finance-only, same response as an unknown supplier) |
| Alder finance | Wren Plastics | answered, net 75, cites terms-05 r2 |

### Tests (real Postgres, no mocks)

```bash
# Any disposable Postgres. WARNING: every test drops and recreates the public schema.
docker compose up -d db && docker compose exec db createdb -U synq synq_test
export TEST_DATABASE_URL=postgresql://synq:local-only-password@localhost:5433/synq_test
pytest -q                      # 59 tests
pytest -q -s tests/test_concurrency.py   # prints the actual statuses and final state
docker compose down -v
```

A Neon branch URL works as `TEST_DATABASE_URL` too. From far away (for example India to us-east-2), every test rebuilds the schema over the network, so the run takes about 15 minutes; set `PGCONNECT_TIMEOUT=20` so a stuck connection fails instead of hanging, and `DB_POOL_SIZE=30` so the 30-request HTTP concurrency test doesn't hit the pool's 10-second wait limit (which correctly returns `503 database_unavailable`).

| Required case | Test |
|---|---|
| Higher-revision withdrawal, then stale update | `test_events.py::test_withdrawal_at_higher_revision_then_stale_update_stays_withdrawn` |
| Retries and conflicting revisions | `test_retry_with_reordered_keys_is_not_reapplied`, `test_same_event_id_with_changed_contents_is_409`, `test_conflicting_revision_is_409_even_when_already_stale`, ... |
| Database error, then safe retry | `test_database_error_mid_transaction_leaves_nothing_and_retry_succeeds` |
| Wrong company / wrong role | `test_same_ids_in_two_companies_are_independent`, `test_reader_credentials_cannot_ingest`, `test_answers.py::test_other_companys_documents_are_never_returned`, `test_operations_reader_cannot_see_finance_documents`, `test_hidden_latest_revision_does_not_fall_back_to_older_visible_one` |
| Concurrency on separate real connections | `test_concurrency.py` (uses `fixtures/concurrency_events.jsonl`) |
| The provided fixture, line by line, and its answers | `test_fixture_replay.py` |

Example concurrency output (each line: statuses returned by simultaneous requests, then the final document row):

```
ordering:             {'stale': 29, 'applied': 1}               final: (30, False, 'Payment terms: net 30 days.')
same_event:           {'retry': 9, 'applied': 1}                final: (1, False, 'Payment terms: net 15 days.')
duplicate_revision:   {'duplicate_revision': 9, 'applied': 1}   final: (1, False, 'Payment terms: net 20 days.')
conflicting_revision: {'409': 9, 'applied': 1}                  final: (1, False, 'Payment terms: net 41 days.')
withdraw_race:        {'applied': 3, 'stale': 18}               final: (50, True, None)
```

## Deployment

| Piece | Where | Connection |
|---|---|---|
| App container (`Dockerfile`) | Render web service (Docker, Ohio), health check `/healthz` | `DATABASE_URL` = Neon **pooled** URL (`-pooler` host) |
| Migrations and credential setup | Run from a laptop or CI as a release step, never on app start | `MIGRATION_DATABASE_URL` = Neon **direct** URL |

**Secrets** (both URLs) are set as environment variables in the host's dashboard and in a local git-ignored `.env`. Demo tokens exist only in `.credentials.local.json` and are shared privately. The database stores token hashes, and logs contain only identity, company, route, status and timing: never tokens, supplier names, excerpts or bodies.

**Pooled vs direct.** The app opens many short transactions, so it uses Neon's pooler (PgBouncer, transaction mode). That is safe because a request's work is one transaction with no session state: no `SET`, temporary tables, advisory locks, `LISTEN`, or server-side prepared statements kept between transactions (psycopg's automatic prepared statements are turned off with `prepare_threshold=None`). Migrations use the direct URL because they take a session-level advisory lock (so two deploys can't migrate at once) and run DDL.

**Release steps**

```bash
python -m scripts.migrate --status                      # what will run
python -m scripts.migrate                               # direct URL
# deploy the new image; /readyz returns 503 until every migration file is applied
python -m scripts.smoke --url https://synq-fde-exercise.onrender.com           # liveness, readiness (real Neon query), a reader answer, a role check
```

**Migration rehearsal on a Neon branch.** Create a branch from production, point `MIGRATION_DATABASE_URL` at it, run `scripts.migrate`, run `scripts.smoke` against a local app using the branch, then delete the branch. See [OPERATIONS.md](OPERATIONS.md#migration-rehearsal) for the recorded run.

**Stopping a bad release without losing new records.** Migrations are additive only (new tables and columns, never a drop or rename in the same release), so the previous image still works with the new schema. Roll back by redeploying the previous image; the database is untouched, so every event already ingested stays. Events that hit errors during the incident can be resent: retries are idempotent. Restoring the database from a backup or Neon point-in-time restore would discard newly ingested events, so it is a last resort only for corrupted data.

## Fallback if the demo is offline

Everything runs locally with Docker:

```bash
docker compose up -d db
docker compose run --rm api python -m scripts.migrate
docker compose run --rm -v "$PWD:/out" api python -m scripts.create_credentials --out /out/.credentials.local.json
docker compose up -d api
python -m scripts.replay fixtures/events.jsonl --url http://localhost:8000
python -m scripts.smoke --url http://localhost:8000
docker compose down -v
```

CLI example:

```bash
TOKEN=$(python -c "import json; print(json.load(open('.credentials.local.json'))['alder_finance_reader'])")
curl -s localhost:8000/answers -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}'
```

## Use of AI assistance

I used Claude Code as a coding assistant for this exercise. I had four days, which was not enough to write every file by hand, so I used AI to speed up the drafting and spent my own time on the design, integration and checking.

**How I used it**
- I described the structure I wanted: the tables, the endpoints, the one-transaction-per-event design for ingestion, and what each function should do. Claude Code produced a rough first draft of the code from that.
- I integrated the draft with the rest of the project, fixed the errors I found while running it, and added features on top of it.
- Claude Code also helped draft the tests, scripts and parts of this documentation, which I reviewed and edited.

**What I checked myself**
- I read the ingest transaction step by step (claim the event_id, claim the document revision, the conditional upsert, store the outcome) and checked why simultaneous requests cannot overwrite a newer revision.
- I ran the test suite and the fixture replay, and compared each result with the brief: applied, stale, retry, duplicate revision and the 409 conflict.
- I checked the answers endpoint by hand: hidden suppliers look the same as missing ones, withdrawn documents are ignored, and conflicting evidence is reported instead of picking one answer.
- I created a branch of the production database in Neon and used it to rehearse the migration and run the tests against a copy of real data, without touching production. I also set up the Neon project and the Render service myself; the results are recorded in [EVIDENCE.md](EVIDENCE.md).
