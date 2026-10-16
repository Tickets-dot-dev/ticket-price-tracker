"""Offline tests: retries, giving up, and keeping events apart. No key or network needed.

    python test_tracker.py
"""
import sys, os, json, tempfile, pathlib
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
os.environ["TICKETS_DEV_KEY"] = "tk_test_sandbox"
import tracker
sleeps = []
tracker.time.sleep = lambda s: sleeps.append(s)

class R:
    def __init__(s, status, body, headers=None): s.status_code, s._b, s.headers = status, body, headers or {}
    ok = property(lambda s: 200 <= s.status_code < 300)
    def json(s): return s._b

# 1) 429 retryable with Retry-After, then success
seq = [R(429, {"error": {"code": "rate_limited", "retryable": True}}, {"Retry-After": "7"}), R(200, {"source": "stubhub", "stats": {}})]
tracker.requests.get = lambda *a, **k: seq.pop(0)
assert tracker.api_get("capture", url="x")["source"] == "stubhub"
assert sleeps == [0, 7], sleeps
print("retry on 429 honouring Retry-After: ok")

# 2) retryable failure 3 times -> CaptureFailed
sleeps.clear(); tracker.requests.get = lambda *a, **k: R(503, {"error": {"code": "capture_failed", "retryable": True}})
try: tracker.api_get("capture", url="x"); raise SystemExit("should fail")
except tracker.CaptureFailed as e: assert str(e) == "capture_failed" and sleeps == [0, 10, 10], sleeps
print("gives up after 3 retryable failures: ok")

# 3) non-retryable -> no retry
sleeps.clear(); calls = []
tracker.requests.get = lambda *a, **k: (calls.append(1), R(400, {"error": {"code": "unsupported_url", "retryable": False}}))[1]
try: tracker.api_get("capture", url="x")
except tracker.CaptureFailed as e: assert str(e) == "unsupported_url" and len(calls) == 1
print("non-retryable fails at once: ok")

# 4) two events in one database stay separate
d = pathlib.Path(tempfile.mkdtemp()); tracker.SQLITE_FILE = d / "p.db"
from datetime import datetime, timezone
a, b = tracker.Store("A"), tracker.Store("B")
now = datetime.now(timezone.utc)
a.add_capture(now, "u", {"source": "stubhub", "stats": {"listingCount": 2, "getInPrice": 100}}); a.add_run(now, 1, 0)
assert len(a.history()) == 1 and b.history() == [] and b.last_run() is None and a.last_run() is not None
print("events kept separate in one database: ok")
