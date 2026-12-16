-- Only token hashes are stored.
CREATE TABLE credentials (
    token_hash  TEXT PRIMARY KEY,
    identity    TEXT NOT NULL UNIQUE,
    company_id  TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('feed', 'reader')),
    can_see     TEXT[] CHECK (role = 'feed' OR can_see IS NOT NULL),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The primary key makes retries of the same event_id safe.
CREATE TABLE events (
    company_id    TEXT        NOT NULL,
    event_id      TEXT        NOT NULL,
    payload_hash  TEXT        NOT NULL,
    document_id   TEXT        NOT NULL,
    revision      INTEGER     NOT NULL CHECK (revision > 0),
    operation     TEXT        NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    status        TEXT        NOT NULL CHECK (status IN ('pending', 'applied', 'stale', 'duplicate_revision')),
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, event_id)
);

-- First content seen per (document, revision), used to detect duplicates and 409s.
CREATE TABLE document_revisions (
    company_id     TEXT    NOT NULL,
    document_id    TEXT    NOT NULL,
    revision       INTEGER NOT NULL CHECK (revision > 0),
    business_hash  TEXT    NOT NULL,
    first_event_id TEXT    NOT NULL,
    PRIMARY KEY (company_id, document_id, revision)
);

-- One row per document at its highest revision; a withdrawal keeps the row as a marker.
CREATE TABLE documents (
    company_id   TEXT    NOT NULL,
    document_id  TEXT    NOT NULL,
    revision     INTEGER NOT NULL CHECK (revision > 0),
    withdrawn    BOOLEAN NOT NULL,
    supplier     TEXT,
    visibility   TEXT CHECK (visibility IN ('operations', 'finance')),
    excerpt      TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id),
    CHECK (withdrawn OR (supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL))
);

CREATE INDEX documents_supplier_idx ON documents (company_id, lower(btrim(supplier)));
