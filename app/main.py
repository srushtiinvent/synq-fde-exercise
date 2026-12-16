import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool, PoolTimeout
from starlette.concurrency import run_in_threadpool

from .answers import UnsupportedQuestion, answer, parse_request
from .auth import caller_from_header
from .ingest import EventConflict, ingest_event
from .validation import InvalidEvent, validate_event

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
INVALID_JSON = object()


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {"level": record.levelname, "msg": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
log = logging.getLogger("synq")
log.addHandler(handler)
log.setLevel(logging.INFO)
log.propagate = False


def make_pool(url: str) -> ConnectionPool:
    # prepare_threshold=None: no server-side prepared statements, required by Neon's pooler.
    return ConnectionPool(
        url,
        min_size=1,
        max_size=int(os.environ.get("DB_POOL_SIZE", "5")),
        timeout=10,
        kwargs={"autocommit": True, "prepare_threshold": None},
        open=False,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(app.state, "pool", None) is None:  # tests may inject their own pool
        app.state.pool = make_pool(os.environ["DATABASE_URL"])
    app.state.pool.open()
    yield
    app.state.pool.close()


app = FastAPI(title="Synq procurement evidence service", lifespan=lifespan)


def error(http_status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": code, "message": message}, status_code=http_status)


def log_request(route: str, http_status: int, started: float, **fields):
    # Never log tokens, excerpts, supplier names or bodies.
    fields.update(route=route, http_status=http_status, ms=round((time.perf_counter() - started) * 1000, 1))
    log.info("request", extra={"fields": fields})


async def read_json(request: Request):
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return INVALID_JSON


@app.post("/events")
async def post_events(request: Request):
    body = await read_json(request)
    return await run_in_threadpool(_post_events, request, body)


def _post_events(request: Request, body):
    started = time.perf_counter()
    try:
        with request.app.state.pool.connection() as conn:
            caller = caller_from_header(conn, request.headers.get("authorization"))
            if caller is None:
                log_request("/events", 401, started)
                return error(401, "unauthorized", "missing or invalid credential")
            who = {"identity": caller.identity, "company": caller.company_id}
            if caller.role != "feed":
                log_request("/events", 403, started, **who)
                return error(403, "forbidden", "only feed credentials can send events")
            if body is INVALID_JSON:
                log_request("/events", 400, started, **who)
                return error(400, "invalid_json", "the body is not valid JSON")
            try:
                event = validate_event(body)
            except InvalidEvent as exc:
                log_request("/events", 422, started, **who)
                return error(422, "invalid_event", str(exc))
            who["event_id"] = event["event_id"]
            try:
                result = ingest_event(conn, caller.company_id, event)
            except EventConflict as exc:
                log_request("/events", 409, started, **who, outcome="conflict")
                return error(409, "conflict", str(exc))
    except (PoolTimeout, psycopg.Error) as exc:
        log.error("database error", extra={"fields": {"route": "/events", "error": type(exc).__name__}})
        return error(503, "database_unavailable", "temporary database problem; retrying the same event is safe")

    payload = {"status": result.status, "event_id": event["event_id"]}
    if result.original_status:
        payload["original_status"] = result.original_status
    log_request("/events", 200, started, **who, outcome=result.status)
    return JSONResponse(payload, status_code=200)


@app.post("/answers")
async def post_answers(request: Request):
    body = await read_json(request)
    return await run_in_threadpool(_post_answers, request, body)


def _post_answers(request: Request, body):
    started = time.perf_counter()
    try:
        with request.app.state.pool.connection() as conn:
            caller = caller_from_header(conn, request.headers.get("authorization"))
            if caller is None:
                log_request("/answers", 401, started)
                return error(401, "unauthorized", "missing or invalid credential")
            who = {"identity": caller.identity, "company": caller.company_id}
            if caller.role != "reader":
                log_request("/answers", 403, started, **who)
                return error(403, "forbidden", "only reader credentials can ask questions")
            if body is INVALID_JSON:
                log_request("/answers", 400, started, **who)
                return error(400, "invalid_json", "the body is not valid JSON")
            try:
                supplier, _ = parse_request(body)
            except UnsupportedQuestion as exc:
                log_request("/answers", 400, started, **who)
                return error(400, "unsupported_question", str(exc))
            result = answer(conn, caller.company_id, caller.can_see, supplier)
    except (PoolTimeout, psycopg.Error) as exc:
        log.error("database error", extra={"fields": {"route": "/answers", "error": type(exc).__name__}})
        return error(503, "database_unavailable", "temporary database problem; please retry")

    log_request("/answers", 200, started, **who, outcome=result["status"], citations=len(result["citations"]))
    return JSONResponse(result, status_code=200)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz(request: Request):
    expected = sorted(p.stem for p in MIGRATIONS_DIR.glob("*.sql"))
    try:
        with request.app.state.pool.connection() as conn:
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    except (PoolTimeout, psycopg.Error) as exc:
        return JSONResponse({"ready": False, "reason": type(exc).__name__}, status_code=503)
    missing = [v for v in expected if v not in applied]
    if missing:
        return JSONResponse({"ready": False, "reason": "migrations not applied", "missing": missing}, status_code=503)
    return {"ready": True, "migrations": expected}
