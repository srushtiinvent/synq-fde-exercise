import hashlib
import json

ALLOWED_FIELDS = {"event_id", "document_id", "revision", "operation", "supplier", "visibility", "excerpt"}
CONTENT_FIELDS = ("supplier", "visibility", "excerpt")
VISIBILITIES = {"operations", "finance"}


class InvalidEvent(ValueError):
    pass


def _non_empty_string(event: dict, field: str) -> str:
    value = event.get(field)
    if not isinstance(value, str) or not value.strip():
        raise InvalidEvent(f"{field} must be a non-empty string")
    return value


def validate_event(event) -> dict:
    if not isinstance(event, dict):
        raise InvalidEvent("the body must be one JSON object")

    unknown = set(event) - ALLOWED_FIELDS
    if unknown:
        raise InvalidEvent(f"unknown fields: {', '.join(sorted(unknown))}")

    _non_empty_string(event, "event_id")
    _non_empty_string(event, "document_id")

    revision = event.get("revision")
    # bool is a subclass of int, so True would otherwise pass as 1
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise InvalidEvent("revision must be a positive integer")
    if revision > 2_147_483_647:
        raise InvalidEvent("revision is too large")

    operation = event.get("operation")
    if operation == "upsert":
        for field in CONTENT_FIELDS:
            _non_empty_string(event, field)
        if event["visibility"] not in VISIBILITIES:
            raise InvalidEvent("visibility must be 'operations' or 'finance'")
    elif operation == "withdraw":
        present = [f for f in CONTENT_FIELDS if f in event]
        if present:
            raise InvalidEvent(f"withdraw must not include: {', '.join(present)}")
    else:
        raise InvalidEvent("operation must be 'upsert' or 'withdraw'")

    return event


def _hash(value) -> str:
    # sort_keys: a retry with reordered keys gives the same hash
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def payload_hash(event: dict) -> str:
    return _hash(event)


def business_hash(event: dict) -> str:
    fields = ("operation",) + (CONTENT_FIELDS if event["operation"] == "upsert" else ())
    return _hash({f: event[f] for f in fields})
