# Usage: python -m scripts.smoke --url https://<host>
import json
import sys
from pathlib import Path

import httpx


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def check(label, ok, detail):
    print(f"[{'PASS' if ok else 'FAIL'}] {label}: {detail}")
    if not ok:
        sys.exit(1)


def main():
    url = arg("--url", "http://localhost:8000").rstrip("/")
    tokens = json.loads(Path(arg("--creds", ".credentials.local.json")).read_text())
    reader = {"Authorization": f"Bearer {tokens['alder_finance_reader']}"}

    with httpx.Client(base_url=url, timeout=60) as c:
        r = c.get("/healthz")
        check("liveness", r.status_code == 200, r.status_code)

        r = c.get("/readyz")
        check("readiness (Neon query + migrations)", r.status_code == 200, r.text)

        r = c.post("/answers", headers=reader, json={"supplier": "Kite Bearings", "question": "What are the payment terms?"})
        check("reader answer read from Neon", r.status_code == 200 and "status" in r.json(),
              f"{r.status_code} status={r.json().get('status')} citations={len(r.json().get('citations', []))}")

        r = c.post("/events", headers=reader, json={})
        check("reader cannot ingest", r.status_code == 403, r.status_code)

    print("Smoke check passed.")


if __name__ == "__main__":
    main()
