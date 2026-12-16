# Usage: python -m scripts.migrate [--status]   (use the direct, non-pooled URL)
import os
import sys
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
LOCK_ID = 7_250_001  # any constant number, shared by every migrate run


def migration_files():
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def migrate(url: str, status_only: bool = False) -> list[str]:
    applied_now = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        try:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       version    TEXT PRIMARY KEY,
                       applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"""
            )
            done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            for path in migration_files():
                version = path.stem
                if version in done:
                    print(f"  applied  {version}")
                    continue
                if status_only:
                    print(f"  PENDING  {version}")
                    continue
                with conn.transaction():
                    conn.execute(path.read_text())
                    conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
                print(f"  NEW      {version}")
                applied_now.append(version)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
    return applied_now


def main():
    url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("Set MIGRATION_DATABASE_URL (direct connection) or DATABASE_URL")
    migrate(url, status_only="--status" in sys.argv)


if __name__ == "__main__":
    main()
