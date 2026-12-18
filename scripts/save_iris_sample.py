"""Save a raw HCR response for one time window as a test fixture."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

from scrapers.iris import _fetch_window

start = datetime.fromisoformat(sys.argv[1]).replace(tzinfo=UTC)
stop = datetime.fromisoformat(sys.argv[2]).replace(tzinfo=UTC)
out = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / sys.argv[3]

with httpx.Client(timeout=30) as client:
    events = _fetch_window(client, start, stop)

out.write_text(json.dumps({"Events": events}, indent=2))
print(f"saved {len(events)} events to {out}")
