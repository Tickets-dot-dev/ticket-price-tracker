"""Ticket price tracker for one event, using the Tickets.dev API.

Usage:
    python tracker.py EVENT --estimate    # how many API credits the remaining schedule will use
    python tracker.py EVENT --once        # do a single run right now
    python tracker.py EVENT               # keep running on the schedule until the event starts
    python tracker.py EVENT --serve 8080  # run on the schedule and serve the chart (--serve alone uses $PORT)

EVENT is any marketplace event URL (Ticketmaster, StubHub, SeatGeek, ...) or a
search such as "eagles sphere". It's looked up once and remembered in
event.json, so later runs can leave it out. It can also come from the
TRACK_EVENT environment variable.

Needs TICKETS_DEV_KEY. Set it to tk_test_sandbox to try it free: the sandbox
returns fixed sample listings and never spends a credit. If DATABASE_URL is
set, captures go to that Postgres database (pip install "psycopg[binary]");
otherwise they go to a local SQLite file, prices.db.
"""

import argparse
import http.server
import json
import os
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

import requests

import chart

API = "https://api.tickets.dev/v1"
HERE = Path(__file__).parent
EVENT_FILE = HERE / "event.json"
SQLITE_FILE = HERE / "prices.db"
CHART_FILE = HERE / "site" / "index.html"
TIMEOUT_SECONDS = 120
# Plans cap how many captures run at once, so keep the pool small.
MAX_PARALLEL_CAPTURES = 4
ATTEMPTS = 3


class CaptureFailed(Exception):
    pass


def api_key():
    key = os.environ.get("TICKETS_DEV_KEY")
    if not key:
        sys.exit("TICKETS_DEV_KEY is not set. Use tk_test_sandbox to try it free.")
    return key


def api_get(path, **params):
    """One API call, retrying only what the API marks as retryable (such as
    429 rate_limited), and waiting as long as Retry-After asks."""
    failure, wait = "no attempt", 0
    for _ in range(ATTEMPTS):
        time.sleep(wait)
        try:
            resp = requests.get(f"{API}/{path}", params=params,
                                headers={"x-api-key": api_key()}, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            failure, wait = exc.__class__.__name__, 10
            continue
        if resp.ok:
            return resp.json()
        try:
            error = resp.json()["error"]
        except (ValueError, KeyError, TypeError):
            error = {"code": f"HTTP {resp.status_code}"}
        if not error.get("retryable"):
            raise CaptureFailed(error.get("code", f"HTTP {resp.status_code}"))
        retry_after = resp.headers.get("Retry-After", "")
        failure, wait = error.get("code", "retryable"), int(retry_after) if retry_after.isdigit() else 10
    raise CaptureFailed(failure)


# --- Event lookup -----------------------------------------------------------

def resolve_event(query):
    """The event to track: looked up once through /v1/events (never billed),
    then remembered in event.json until a different EVENT is given."""
    cached = json.loads(EVENT_FILE.read_text()) if EVENT_FILE.exists() else None
    if query is None:
        if cached:
            return cached
        sys.exit("Say which event to track: python tracker.py <marketplace event URL or search>")
    if cached and cached.get("query") == query:
        return cached
    try:
        events = api_get("events", query=query)["events"]
    except CaptureFailed as exc:
        sys.exit(f"Event lookup failed: {exc}")
    if not events:
        sys.exit(f"Tickets.dev found no upcoming event for {query!r}")
    if len(events) > 1:
        print(f"{len(events)} events match, tracking the first. "
              "Pass a marketplace event URL to pick one exactly.", flush=True)
    ev = events[0]
    event = {
        "query": query,
        "id": ev["id"],
        "name": ev["name"],
        "venue": ev.get("venue", {}).get("name"),
        "eventDateUtc": ev["eventDateUtc"],
        "eventDateLocal": ev.get("eventDateLocal"),
        "sources": [{"marketplace": s["marketplace"], "url": s["url"]} for s in ev["sources"]],
    }
    EVENT_FILE.write_text(json.dumps(event, indent=2) + "\n")
    print(f"Tracking {event['name']} at {event['venue']}, {event['eventDateLocal']}, "
          f"on {len(event['sources'])} marketplaces", flush=True)
    return event


def event_start(event):
    return datetime.fromisoformat(event["eventDateUtc"].replace("Z", "+00:00"))


# --- Schedule ---------------------------------------------------------------

def interval_before(start, now):
    """How long to wait between runs, given how far away the event is."""
    remaining = start - now
    if remaining > timedelta(days=7):
        return timedelta(hours=12)
    if remaining > timedelta(days=1):
        return timedelta(hours=1)
    return timedelta(minutes=15)


def is_due(start, last_run, now):
    if now >= start:
        return False
    return last_run is None or now - last_run >= interval_before(start, now)


def planned_runs(start, last_run, now):
    """Count the runs the schedule will make from now until the event starts."""
    t = now
    if last_run is not None and not is_due(start, last_run, now):
        t = last_run + interval_before(start, now)
    runs = 0
    while t < start:
        runs += 1
        t += interval_before(start, t)
    return runs


# --- Storage ----------------------------------------------------------------

class Store:
    """Captures and runs for one event. One database can hold several events."""

    def __init__(self, event_id):
        self.event_id = event_id
        url = os.environ.get("DATABASE_URL")
        if url:
            try:
                import psycopg
                from psycopg.types.json import Jsonb
            except ImportError:
                sys.exit('DATABASE_URL is set but psycopg is not installed: pip install "psycopg[binary]"')
            self.pg = True
            self.jsonb = Jsonb
            self.conn = psycopg.connect(url, autocommit=True)
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS captures (
                    id BIGSERIAL PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    captured_at TIMESTAMPTZ NOT NULL,
                    marketplace TEXT NOT NULL,
                    url TEXT NOT NULL,
                    listing_count INTEGER,
                    get_in_price NUMERIC,
                    median_price NUMERIC,
                    response JSONB NOT NULL)""")
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    id BIGSERIAL PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    started_at TIMESTAMPTZ NOT NULL,
                    succeeded INTEGER NOT NULL,
                    failed INTEGER NOT NULL)""")
        else:
            self.pg = False
            self.conn = sqlite3.connect(SQLITE_FILE)
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS captures (
                    id INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    marketplace TEXT NOT NULL,
                    url TEXT NOT NULL,
                    listing_count INTEGER,
                    get_in_price REAL,
                    median_price REAL,
                    response TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    succeeded INTEGER NOT NULL,
                    failed INTEGER NOT NULL);""")

    def _sql(self, sql):
        return sql if self.pg else sql.replace("%s", "?")

    def _ts(self, dt):
        return dt if self.pg else dt.isoformat()

    def close(self):
        self.conn.close()

    def last_run(self):
        row = self.conn.execute(self._sql("SELECT MAX(started_at) FROM runs WHERE event_id = %s"),
                                (self.event_id,)).fetchone()
        return _as_datetime(row[0]) if row and row[0] else None

    def add_run(self, started_at, succeeded, failed):
        self.conn.execute(self._sql(
            "INSERT INTO runs (event_id, started_at, succeeded, failed) VALUES (%s, %s, %s, %s)"),
            (self.event_id, self._ts(started_at), succeeded, failed))
        if not self.pg:
            self.conn.commit()

    def add_capture(self, captured_at, url, data):
        stats = data.get("stats") or {}
        self.conn.execute(self._sql("""
            INSERT INTO captures (event_id, captured_at, marketplace, url, listing_count,
                                  get_in_price, median_price, response)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"""), (
            self.event_id, self._ts(captured_at), data.get("source"), url,
            stats.get("listingCount"), stats.get("getInPrice"), stats.get("medianPrice"),
            self.jsonb(data) if self.pg else json.dumps(data)))
        if not self.pg:
            self.conn.commit()

    def history(self):
        rows = self.conn.execute(self._sql(
            "SELECT captured_at, marketplace, listing_count, get_in_price, median_price "
            "FROM captures WHERE event_id = %s ORDER BY captured_at"), (self.event_id,)).fetchall()
        return [{"capturedAt": _as_datetime(r[0]).isoformat(), "marketplace": r[1],
                 "listingCount": r[2],
                 "getInPrice": float(r[3]) if r[3] is not None else None,
                 "medianPrice": float(r[4]) if r[4] is not None else None} for r in rows]


def _as_datetime(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    return datetime.fromisoformat(value)


# --- One run ----------------------------------------------------------------

def capture(source):
    """Capture one marketplace. Returns the response, or None if it failed,
    so one marketplace failing doesn't stop the others."""
    try:
        data = api_get("capture", url=source["url"])
        data.setdefault("source", source["marketplace"])
        return data
    except CaptureFailed as exc:
        print(f"  {source['marketplace']}: FAILED ({exc})", flush=True)
        return None


def run_once(event, store):
    started = datetime.now(timezone.utc)
    print(f"{started:%Y-%m-%d %H:%M} UTC: capturing {len(event['sources'])} marketplaces", flush=True)
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_CAPTURES) as pool:
        results = list(pool.map(capture, event["sources"]))
    ok = 0
    for source, data in zip(event["sources"], results):
        if data is None:
            continue
        store.add_capture(datetime.now(timezone.utc), source["url"], data)
        stats = data.get("stats") or {}
        if stats.get("listingCount"):
            print(f"  {data['source']}: {stats['listingCount']} listings, "
                  f"get-in {stats.get('getInPrice')}, median {stats.get('medianPrice')}", flush=True)
        else:
            # Kept in the history, left off the chart: no listings has no price.
            note = f" ({data['note'][:60]})" if data.get("note") else ""
            print(f"  {data['source']}: no listings{note}", flush=True)
        ok += 1
    store.add_run(started, ok, len(results) - ok)
    chart.write(CHART_FILE, event, store.history(), datetime.now(timezone.utc))
    print(f"  {ok} succeeded, {len(results) - ok} failed. Chart: {CHART_FILE}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("event", nargs="?", default=os.environ.get("TRACK_EVENT"),
                        help="marketplace event URL or search (remembered after the first run)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="do a single run now")
    mode.add_argument("--serve", type=int, metavar="PORT", nargs="?", const=int(os.environ.get("PORT", 8080)),
                      help="run on the schedule and also serve the chart on this port (default: $PORT or 8080)")
    mode.add_argument("--estimate", action="store_true", help="estimate remaining API credits")
    args = parser.parse_args()

    event = resolve_event(args.event)
    start = event_start(event)
    store = Store(event["id"])

    if args.estimate:
        runs = planned_runs(start, store.last_run(), datetime.now(timezone.utc))
        n = len(event["sources"])
        print(f"{runs} runs x {n} marketplaces = up to {runs * n} credits until {start:%Y-%m-%d %H:%M} UTC")
        return

    if args.once:
        if datetime.now(timezone.utc) >= start:
            sys.exit(f"{event['name']} started at {start:%Y-%m-%d %H:%M} UTC. Nothing to capture.")
        run_once(event, store)
        return

    if args.serve:
        chart.write(CHART_FILE, event, store.history(), datetime.now(timezone.utc))
        serve_chart(args.serve)

    # Remember the last run in memory and only connect to the database to run, so an idle
    # connection to a hosted database can't time out between runs.
    last_run = store.last_run()
    store.close()
    while datetime.now(timezone.utc) < start:
        if is_due(start, last_run, datetime.now(timezone.utc)):
            store = Store(event["id"])
            run_once(event, store)
            last_run = store.last_run()
            store.close()
        time.sleep(60)
    print("The event has started. No more captures.", flush=True)
    if args.serve:
        threading.Event().wait()  # keep the chart online


def serve_chart(port):
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=CHART_FILE.parent)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Serving the chart on port {port}", flush=True)


if __name__ == "__main__":
    main()
