"""Read recent Antigravity model diagnostics locally; never retain conversation content."""

from collections import deque
from datetime import datetime
import json
import re
import time


WINDOW = 90
TAIL_BYTES = 512 * 1024
ACCOUNT = re.compile(
    r"unauthenticated|invalid.grant|permission.denied|resource.exhausted|\bquota\b|rate.limit|"
    r"(?:http(?:/\d[.\d]*)?\s+|code[\x22\x27]?\s*:\s*)(?:401|403|429)\b|not (?:logged in|eligible)|billing|verify your|age verification",
    re.I,
)
NETWORK = re.compile(
    r"\bEOF\b|connection (?:reset|refused|closed)|broken pipe|goaway|stream reset|"
    r"no such host|network is unreachable|timed? ?out|deadline exceeded|tls handshake|"
    r"\b(?:502|503|504)\b",
    re.I,
)


class ModelFailures:
    def __init__(self, root):
        self.root = root
        self.reset()

    def reset(self):
        self.since = time.time()
        self.stamps = {}
        self.last_step = {}
        self.failures = {}

    def poll(self):
        """Return a new account restriction, or an active streak's conversation path."""
        now = time.time()
        blocked = False
        for p in self.root.glob("*/.system_generated/logs/transcript_full.jsonl"):
            try:
                stat = p.stat()
                stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
                if stat.st_mtime < self.since or self.stamps.get(p) == stamp:
                    continue
                with p.open("rb") as f:
                    if stat.st_size > TAIL_BYTES:
                        f.seek(-TAIL_BYTES, 2)
                        f.readline()
                    data = f.read(TAIL_BYTES)
                self.stamps[p] = stamp
            except OSError:
                continue
            for row in data.splitlines():
                if not any(
                    key in row for key in (b'"ERROR_MESSAGE"', b'"PLANNER_RESPONSE"', b'"USER_INPUT"')
                ):
                    continue
                try:
                    record = json.loads(row)
                    ts = datetime.fromisoformat(record["created_at"].replace("Z", "+00:00")).timestamp()
                    key = (ts, int(record["step_index"]))
                except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
                    continue
                if not self.since < ts <= now or key <= self.last_step.get(p, (0, -1)):
                    continue
                self.last_step[p] = key
                kind = record.get("type")
                if kind == "USER_INPUT" or kind == "PLANNER_RESPONSE" and record.get("status") == "DONE":
                    self.failures.pop(p, None)
                elif kind == "ERROR_MESSAGE" and record.get("source") == "SYSTEM":
                    error = str(record.get("error", ""))
                    region = "user location is not supported" in error.lower()
                    if not region and ACCOUNT.search(error):
                        blocked = True
                    elif region or "streamgeneratecontent" in error.lower() and NETWORK.search(error):
                        self.failures.setdefault(p, deque(maxlen=2)).append(ts)
                    else:
                        self.failures.pop(p, None)
        trigger = next(
            (p for p, times in self.failures.items() if len(times) == 2 and times[0] >= now - WINDOW), None
        )
        return blocked, trigger
