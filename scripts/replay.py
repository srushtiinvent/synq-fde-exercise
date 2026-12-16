# Usage: python -m scripts.replay fixtures/events.jsonl [--url http://localhost:8000]
import json
import sys
from collections import Counter
from pathlib import Path

import httpx


def arg(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    if len(sys.argv) < 2 or sys.argv[1].startswith("--"):
        sys.exit(__doc__)
    path = Path(sys.argv[1])
    url = arg("--url", "http://localhost:8000").rstrip("/")
    tokens = json.loads(Path(arg("--creds", ".credentials.local.json")).read_text())

    summary = Counter()
    with httpx.Client(base_url=url, timeout=30) as client:
        for line_no, line in enumerate(path.read_text().splitlines(), start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            feed, event = record["feed"], record["event"]
            resp = client.post("/events", json=event, headers={"Authorization": f"Bearer {tokens[feed]}"})
            body = resp.json()
            outcome = body.get("status") or body.get("error")
            if body.get("original_status"):
                outcome += f" (first time: {body['original_status']})"
            summary[f"{resp.status_code} {body.get('status') or body.get('error')}"] += 1
            print(f"{line_no:>3}  {feed:<11} {str(event.get('event_id')):<14} "
                  f"doc={str(event.get('document_id')):<10} rev={str(event.get('revision')):<3} "
                  f"{event.get('operation', '?'):<8} -> {resp.status_code} {outcome}")

    print("\nSummary:")
    for key, count in sorted(summary.items()):
        print(f"  {key:<28} {count}")


if __name__ == "__main__":
    main()
