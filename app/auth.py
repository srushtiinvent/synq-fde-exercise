import hashlib
from dataclasses import dataclass

from psycopg import Connection


@dataclass
class Caller:
    identity: str
    company_id: str
    role: str
    can_see: list[str] | None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def caller_from_header(conn: Connection, authorization: str | None) -> Caller | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization[len("Bearer "):].strip()
    if not token:
        return None
    row = conn.execute(
        "SELECT identity, company_id, role, can_see FROM credentials WHERE token_hash = %s",
        (hash_token(token),),
    ).fetchone()
    return Caller(*row) if row else None
