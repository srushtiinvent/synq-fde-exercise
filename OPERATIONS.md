# Operations note

## Is it ready?

| Check | Meaning | If it fails |
|---|---|---|
| `GET /healthz` → 200 | the process is up (no database call) | the container is crashing or not started; check the host's deploy log |
| `GET /readyz` → 200 `{"ready": true}` | the app can query Neon **and** every migration file in the image is applied | 503 `missing: [...]`: run `python -m scripts.migrate`. 503 with an error name: database unreachable or wrong `DATABASE_URL` |
| `python -m scripts.smoke --url <URL>` | liveness, readiness, an authenticated answer read from Neon, and a role check | the failing line says which layer broke |

Point the host's health check at `/readyz`, so traffic isn't sent to an instance that can't reach the database.

## Repeated errors after a deploy

Every request writes one JSON log line: `identity`, `company`, `route`, `http_status`, `outcome`, `ms`. Bodies, tokens, supplier names and excerpts are never logged.

1. **Group by `http_status` and `route`.** Then:
   - **Mostly 503** with `"msg": "database error"`: the `error` field gives the class (`OperationalError`, `PoolTimeout`). Check `/readyz`, Neon's status, and whether `DATABASE_URL` was changed. Many `PoolTimeout`s mean the pool is too small or queries are slow: raise `DB_POOL_SIZE` or check Neon's dashboard.
   - **Mostly 401:** a credential changed. Was `create_credentials` run against this database, rotating every token?
   - **Mostly 422 from one feed `identity`:** the upstream format changed. Compare a failing event with the rules in `app/validation.py`.
   - **409s:** the upstream is reusing event IDs or revisions with different content. That is a data problem to report to the feed owner, not a service bug. The event IDs are in the logs.
2. **Did the errors start with the release?** If yes, roll back to the previous image. Migrations are additive, so the old image still works, and no ingested data is lost. Ask the feed owner to resend events that got 5xx. Retries are safe: an event that was recorded returns `retry`; one that wasn't is applied normally.

## Helping the customer verify an answer

Explaining it to someone who doesn't read code:

> "The answer always shows where it came from: the document, the version, and the exact sentence it quoted. Open that document and version in your system and you should find that sentence word for word. If two of your documents state different payment terms, we don't pick one: we show you both. If we can't find a clear statement you're allowed to see, we say 'insufficient evidence' instead of guessing."

If they believe the answer is wrong, check, in order:
1. **Is the cited revision the latest one they expect?** A newer revision may not have arrived yet. The `events` table shows each received revision and its outcome (`applied` or `stale`).
2. **Was a document withdrawn?** Withdrawn documents never count.
3. **Is the reader's role right?** An operations reader never sees finance-only documents, so a finance reader can get a different answer.
4. **Does the line use the exact form `Payment terms: net N days.`?** Lines worded differently, such as "Net 30" or "30 days from invoice", are deliberately not used. This is the most likely reason for an "insufficient evidence" the customer doesn't expect.

## Migration rehearsal

Done on a disposable Neon branch (`rehearsal`, created from `production`, deleted afterwards). The branch started identical to production (`0001_init` applied, 10 events); re-running `scripts.migrate` changed nothing; after dropping the schema, `--status` showed `PENDING`, `migrate` applied it, and a clean fixture replay plus `scripts.smoke` against an app pointed at the branch passed. Production was unchanged afterwards. Full output: [EVIDENCE.md](EVIDENCE.md#migration-rehearsal-on-a-neon-branch).

## Known gaps

- **Only one phrasing of payment terms is recognised.** Real documents say "Net 30", "30 days EOM" and so on. This is intentional for the pilot (wrong confidence is worse than no answer), but it will cause many `insufficient_evidence` answers.
- **No token expiry, rate limiting or admin API.** Credentials are rotated by re-running the script, which rotates all of them.
- **The `events` table grows without limit;** there is no retention policy.
- **Supplier matching is exact after trimming and case-folding,** so "Kite Bearings Ltd" and "Kite Bearings" are different suppliers.
- **The fixture replay is sequential;** at much higher feed volume, ingest would need batching.

**Next priority:** supplier name aliases per company, plus a reviewed list of other payment-term phrasings, each with tests, because that is what would most improve answer coverage without adding wrong answers.

## One implementation decision

**The document update is a single conditional upsert in Postgres**
(`INSERT ... ON CONFLICT DO UPDATE ... WHERE documents.revision < EXCLUDED.revision`),
**not "read the current revision in Python, then write".** The database locks the row and re-checks the condition against the latest committed version, so the highest revision wins even when requests arrive at the same moment. It also needs no session state, so it runs safely through Neon's pooler.

## One test that caught my own mistake

`tests/test_concurrency.py::test_shuffled_revisions_at_once_highest_wins`.

The "read then write" version described above passes all the sequential tests (51 at the time; the two fixture-replay tests were added later). I swapped it in and ran the suite three times. Every run failed this test and the withdrawal-race test, and one run also failed the HTTP concurrency test. Two transactions both read revision 12, both decided their own revision was higher, and the lower one could commit last. Only a test with simultaneous transactions on separate connections shows this; a mock or a sequential test cannot.
