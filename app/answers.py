import re

from psycopg import Connection

SUPPORTED_QUESTION = "what are the payment terms?"

TERMS_LINE = re.compile(r"Payment terms: net (\d+) days\.")


class UnsupportedQuestion(ValueError):
    pass


def parse_request(body) -> tuple[str, str]:
    if not isinstance(body, dict):
        raise UnsupportedQuestion("the body must be a JSON object")
    unknown = set(body) - {"supplier", "question"}
    if unknown:
        raise UnsupportedQuestion(f"unknown fields: {', '.join(sorted(unknown))}")
    supplier, question = body.get("supplier"), body.get("question")
    if not isinstance(supplier, str) or not supplier.strip():
        raise UnsupportedQuestion("supplier must be a non-empty string")
    if not isinstance(question, str) or question.strip().lower() != SUPPORTED_QUESTION:
        raise UnsupportedQuestion("only 'What are the payment terms?' is supported")
    return supplier, question


def supporting_lines(excerpt: str) -> list[tuple[str, int]]:
    found = []
    for raw_line in excerpt.splitlines():
        line = raw_line.strip()
        match = TERMS_LINE.fullmatch(line)
        if match and int(match.group(1)) > 0:
            found.append((line, int(match.group(1))))
    return found


def answer(conn: Connection, company_id: str, can_see: list[str], supplier: str) -> dict:
    rows = conn.execute(
        """SELECT document_id, revision, excerpt
             FROM documents
            WHERE company_id = %s
              AND NOT withdrawn
              AND visibility = ANY(%s)
              AND lower(btrim(supplier)) = lower(btrim(%s))
            ORDER BY document_id""",
        (company_id, can_see, supplier),
    ).fetchall()

    citations, values = [], set()
    for document_id, revision, excerpt in rows:
        for line, days in supporting_lines(excerpt):
            citations.append({"document_id": document_id, "revision": revision, "line": line})
            values.add(days)

    # Same shape for every outcome: hidden and missing suppliers look identical.
    if not citations:
        return {"status": "insufficient_evidence", "net_days": None, "citations": []}
    if len(values) > 1:
        return {"status": "conflicting_evidence", "net_days": None, "citations": citations}
    return {"status": "answered", "net_days": values.pop(), "citations": citations}
