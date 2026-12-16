# Evidence: Neon deployment, smoke check, fixture replay, migration rehearsal

All runs on 16 Dec 2026. Tokens come from `.credentials.local.json` (git-ignored) and never appear here.

## Deployment

- Service: https://synq-fde-exercise.onrender.com (Render web service, Docker, Ohio, free plan).
- Database: Neon project in AWS us-east-2. The app uses the **pooled** URL (`DATABASE_URL`, `-pooler` host).
- Migrations and credentials were run from a laptop against the **direct** URL, before the app was deployed:

```
$ python -m scripts.migrate --status
  PENDING  0001_init
$ python -m scripts.migrate
  NEW      0001_init
$ python -m scripts.create_credentials
Created 6 credentials; tokens written to .credentials.local.json (keep it private).
  alder_feed                 company=alder  role=feed    sees=-
  birch_feed                 company=birch  role=feed    sees=-
  alder_operations_reader    company=alder  role=reader  sees=['operations']
  alder_finance_reader       company=alder  role=reader  sees=['operations', 'finance']
  birch_operations_reader    company=birch  role=reader  sees=['operations']
  birch_finance_reader       company=birch  role=reader  sees=['operations', 'finance']
```

## Smoke check against the deployed service

```
$ python -m scripts.smoke --url https://synq-fde-exercise.onrender.com
[PASS] liveness: 200
[PASS] readiness (Neon query + migrations): {"ready":true,"migrations":["0001_init"]}
[PASS] reader answer read from Neon: 200 status=conflicting_evidence citations=2
[PASS] reader cannot ingest: 403
Smoke check passed.
```

`/readyz` runs a real query (`SELECT version FROM schema_migrations`) on Neon through the pooler, and the reader answer
is read from the `documents` table in Neon.

## Fixture replay on Neon

First run, on the fresh Neon database, from the app running locally with `DATABASE_URL` set to the Neon pooled URL (before the Render deploy):

```
$ python -m scripts.replay fixtures/events.jsonl --url http://localhost:8077
  1  alder_feed  evt-001        doc=terms-01   rev=1   upsert   -> 200 applied
  2  birch_feed  evt-001        doc=terms-01   rev=1   upsert   -> 200 applied
  3  alder_feed  evt-002        doc=terms-01   rev=3   upsert   -> 200 applied
  4  alder_feed  evt-003        doc=terms-01   rev=2   upsert   -> 200 stale
  5  alder_feed  evt-002        doc=terms-01   rev=3   upsert   -> 200 retry (first time: applied)
  6  alder_feed  evt-004        doc=terms-01   rev=2   upsert   -> 200 duplicate_revision
  7  alder_feed  evt-005        doc=terms-02   rev=1   upsert   -> 200 applied
  8  alder_feed  evt-006        doc=terms-03   rev=4   withdraw -> 200 applied
  9  alder_feed  evt-007        doc=terms-03   rev=3   upsert   -> 200 stale
 10  alder_feed  evt-008        doc=terms-04   rev=1   upsert   -> 200 applied
 11  alder_feed  evt-009        doc=terms-05   rev=2   upsert   -> 200 applied
 12  alder_feed  evt-010        doc=terms-01   rev=2   upsert   -> 409 conflict

Summary:
  200 applied                  7
  200 duplicate_revision       1
  200 retry                    1
  200 stale                    2
  409 conflict                 1
```

Second run, against the deployed service (every event is already recorded, so nothing changes):

```
$ python -m scripts.replay fixtures/events.jsonl --url https://synq-fde-exercise.onrender.com
  1  alder_feed  evt-001        doc=terms-01   rev=1   upsert   -> 200 retry (first time: applied)
  2  birch_feed  evt-001        doc=terms-01   rev=1   upsert   -> 200 retry (first time: applied)
  3  alder_feed  evt-002        doc=terms-01   rev=3   upsert   -> 200 retry (first time: applied)
  4  alder_feed  evt-003        doc=terms-01   rev=2   upsert   -> 200 retry (first time: stale)
  5  alder_feed  evt-002        doc=terms-01   rev=3   upsert   -> 200 retry (first time: applied)
  6  alder_feed  evt-004        doc=terms-01   rev=2   upsert   -> 200 retry (first time: duplicate_revision)
  7  alder_feed  evt-005        doc=terms-02   rev=1   upsert   -> 200 retry (first time: applied)
  8  alder_feed  evt-006        doc=terms-03   rev=4   withdraw -> 200 retry (first time: applied)
  9  alder_feed  evt-007        doc=terms-03   rev=3   upsert   -> 200 retry (first time: stale)
 10  alder_feed  evt-008        doc=terms-04   rev=1   upsert   -> 200 retry (first time: applied)
 11  alder_feed  evt-009        doc=terms-05   rev=2   upsert   -> 200 retry (first time: applied)
 12  alder_feed  evt-010        doc=terms-01   rev=2   upsert   -> 409 conflict

Summary:
  200 retry                    11
  409 conflict                 1
```

## Answers from the deployed service

```
alder_operations_reader  Kite Bearings     200 answered               net_days=30    cites=[('terms-02', 1, 'Payment terms: net 30 days.')]
alder_finance_reader     Kite Bearings     200 conflicting_evidence   net_days=None  cites=[('terms-01', 3, 'Payment terms: net 45 days.'), ('terms-02', 1, 'Payment terms: net 30 days.')]
birch_operations_reader  Kite Bearings     200 answered               net_days=90    cites=[('terms-01', 1, 'Payment terms: net 90 days.')]
alder_operations_reader  Finch Metals      200 insufficient_evidence  net_days=None  cites=[]
alder_operations_reader  Cedar Components  200 insufficient_evidence  net_days=None  cites=[]
alder_operations_reader  Wren Plastics     200 insufficient_evidence  net_days=None  cites=[]
alder_finance_reader     Wren Plastics     200 answered               net_days=75    cites=[('terms-05', 2, 'Payment terms: net 75 days.')]
no token                                   401 unauthorized
```

## Migration rehearsal on a Neon branch

Branch `rehearsal` was created from `production` in the Neon console (it was set to expire after one day and was deleted after the run).
`MIGRATION_DATABASE_URL` and `DATABASE_URL` pointed at the branch's direct URL for these commands; production was never touched.

```
$ # 1. the branch starts as a copy of production: same migrations, same data
$ python -m scripts.migrate --status
  applied  0001_init
events on branch: 10   documents: 6
$ python -m scripts.migrate                     # re-running on an up-to-date database changes nothing
  applied  0001_init

$ # 2. rebuild the branch from an empty schema
$ python -m scripts.migrate --status
  PENDING  0001_init
$ python -m scripts.migrate
  NEW      0001_init
$ python -m scripts.migrate --status
  applied  0001_init
$ python -m scripts.create_credentials --out <scratch file>
Created 6 credentials; tokens written to <scratch file> (keep it private).

$ # 3. the app against the rebuilt branch: clean fixture replay, then smoke check
$ python -m scripts.replay fixtures/events.jsonl --url http://localhost:8078 --creds <scratch file>
Summary:
  200 applied                  7
  200 duplicate_revision       1
  200 retry                    1
  200 stale                    2
  409 conflict                 1
$ python -m scripts.smoke --url http://localhost:8078 --creds <scratch file>
[PASS] liveness: 200
[PASS] readiness (Neon query + migrations): {"ready":true,"migrations":["0001_init"]}
[PASS] reader answer read from Neon: 200 status=conflicting_evidence citations=2
[PASS] reader cannot ingest: 403
Smoke check passed.

$ # 4. production afterwards
$ python -m scripts.migrate --status
  applied  0001_init
events on production: 10   documents: 6
```

### Test suite against the Neon branch

The suite was also run with `TEST_DATABASE_URL` set to the branch, from a laptop in India (about 250 ms to us-east-2).
58 of the 59 tests passed on real Neon, including all five database-level concurrency tests (separate real connections
released together by a barrier). The first run was cut short by a local DNS failure, so the affected files were rerun:

```
$ PGCONNECT_TIMEOUT=20 pytest -v                       # first run
34 passed; 24 errors: "failed to resolve host" (local network), 1 failed (below)
$ DB_POOL_SIZE=30 PGCONNECT_TIMEOUT=20 pytest -v tests/test_events.py tests/test_fixture_replay.py \
      tests/test_concurrency.py::test_concurrent_http_requests_through_the_api
30 passed, 1 failed
```

The one test that does not pass from India is `test_concurrent_http_requests_through_the_api`: 30 simultaneous HTTP
requests, while the app's pool has to open its connections to Neon across the world. Some requests waited longer than the
pool's 10-second limit and got `503 database_unavailable` (logged as `PoolTimeout`), which is the designed safe outcome:
the transaction never started, nothing was written, and resending the same event is a retry. The test expects every
request to succeed, so it fails here; it passes against a Postgres in the same region, and the deployed app runs in the
same region as Neon.
