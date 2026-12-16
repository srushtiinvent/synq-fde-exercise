# Usage: python -m scripts.create_credentials [--out .credentials.local.json]
import json
import os
import secrets
import sys
from pathlib import Path

import psycopg

from app.auth import hash_token

IDENTITIES = [
    ("alder_feed",              "alder",  "feed",   None),
    ("birch_feed",              "birch",  "feed",   None),
    ("alder_operations_reader", "alder",  "reader", ["operations"]),
    ("alder_finance_reader",    "alder",  "reader", ["operations", "finance"]),
    ("birch_operations_reader", "birch",  "reader", ["operations"]),
    ("birch_finance_reader",    "birch",  "reader", ["operations", "finance"]),
]


def create(conn, out_path: Path) -> dict[str, str]:
    tokens = {}
    with conn.transaction():
        for identity, company, role, can_see in IDENTITIES:
            token = secrets.token_urlsafe(32)
            conn.execute(
                """INSERT INTO credentials (token_hash, identity, company_id, role, can_see)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (identity) DO UPDATE
                      SET token_hash = EXCLUDED.token_hash, company_id = EXCLUDED.company_id,
                          role = EXCLUDED.role, can_see = EXCLUDED.can_see""",
                (hash_token(token), identity, company, role, can_see),
            )
            tokens[identity] = token
    out_path.write_text(json.dumps(tokens, indent=2) + "\n")
    os.chmod(out_path, 0o600)
    return tokens


def main():
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else Path(".credentials.local.json")
    url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("Set DATABASE_URL")
    with psycopg.connect(url, autocommit=True) as conn:
        create(conn, out)
    print(f"Created {len(IDENTITIES)} credentials; tokens written to {out} (keep it private).")
    for identity, company, role, can_see in IDENTITIES:
        print(f"  {identity:<26} company={company:<6} role={role:<7} sees={can_see or '-'}")


if __name__ == "__main__":
    main()
