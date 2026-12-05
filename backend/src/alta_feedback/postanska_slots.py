"""Free appointment slots of the Poštanska deposit-payout form, shown read-only on our site.

The bank's form (info.posted.co.rs) does not open from some countries, our server reaches it. The
source is the open JSON the form itself loads: no personal data and no captcha. We only mirror free
times; nothing is booked here.

Data is fetched when a person asks (after the proof-of-work check, see main.postanska_slots), not on a
schedule. Only a protective micro-cache lives here: requests within a minute share one pass over the
bank, so a burst of clicks does not hammer it. On a bank error the last good snapshot is served flagged
stale; with none at all the answer says "no data", never a guess.
"""

import json
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SOURCE = "https://info.posted.co.rs/osiguranje/inc/osiguranje_termini.php"
TYPES = ("specijalizovana", "isplatna")
MICRO_CACHE = timedelta(seconds=60)
TIMEOUT = 10
PAUSE = 0.5
PER_HOUR = 20
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"

Fetch = Callable[[dict[str, str]], dict]

_CYRILLIC = dict(zip(
    "абвгдђежзијклљмнњопрстћуфхцчџш",
    ["a", "b", "v", "g", "d", "đ", "e", "ž", "z", "i", "j", "k", "l", "lj", "m", "n", "nj", "o", "p",
     "r", "s", "t", "ć", "u", "f", "h", "c", "č", "dž", "š"],
    strict=True,
))


def latin(text: str) -> str:
    """Serbian Cyrillic to Latin, one to one, so the page can show addresses in the reader's script."""
    out = []
    for char in text:
        mapped = _CYRILLIC.get(char.lower())
        if mapped is None:
            out.append(char)
        else:
            out.append(mapped.capitalize() if char.isupper() else mapped)
    return "".join(out)


def http_fetch(params: dict[str, str]) -> dict:
    request = Request(f"{SOURCE}?{urlencode(params)}", headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - fixed https URL
        body = json.load(response)
    if not isinstance(body, dict) or body.get("success") is not True:
        raise ValueError("the form answered without success")
    return body


def normalize_days(raw: dict) -> list[dict]:
    return [
        {
            "date": day["datum"],
            "closed": bool(day.get("zatvoreno")),
            "slots": [str(slot) for slot in day.get("termini") or []],
        }
        for day in raw["dani"]
    ]


def collect(fetch: Fetch, sleep: Callable[[float], None]) -> list[dict]:
    """Specialised counter (the bank's head office) first, then the payout branches by city."""
    branches: list[dict] = []
    first = True
    for tip in TYPES:
        listing = fetch({"akcija": "ekspoziture", "tip": tip})
        for item in listing["ekspoziture"]:
            if not first:
                sleep(PAUSE)
            first = False
            raw = fetch({"akcija": "termini", "tip": tip, "ekspozitura": str(item["id"])})
            name, city = item["naziv"], item["grad"]
            branches.append({
                "id": str(item["id"]), "tip": tip, "name": name, "city": city,
                "name_lat": latin(name), "city_lat": latin(city), "days": normalize_days(raw),
            })
    return branches


class HourlyLimit:
    """Requests per hour per IP hash, in memory only: nothing about the visitor is stored on disk."""

    def __init__(self, limit: int = PER_HOUR) -> None:
        self.limit = limit
        self.seen: dict[str, deque[datetime]] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str, now: datetime) -> bool:
        with self.lock:
            hits = self.seen[key]
            while hits and now - hits[0] >= timedelta(hours=1):
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            if len(self.seen) > 10_000:
                self.seen = defaultdict(deque, {k: v for k, v in self.seen.items() if v})
            return True


class Slots:
    def __init__(
        self,
        fetch: Fetch = http_fetch,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.fetch = fetch
        self.clock = clock or (lambda: datetime.now(UTC))
        self.sleep = sleep
        self.snapshot: dict | None = None
        self.failed_at: datetime | None = None
        # One pass over the bank at a time: callers queued behind it get its result from the micro-cache.
        self.lock = threading.Lock()

    def get(self) -> dict:
        with self.lock:
            now = self.clock()
            if self.snapshot is None or now - self.fetched_at() >= MICRO_CACHE:
                self.refresh(now)
            return self.view()

    def fetched_at(self) -> datetime:
        return datetime.fromisoformat(self.snapshot["fetched_at"])

    def refresh(self, now: datetime) -> None:
        if self.failed_at is not None and now - self.failed_at < MICRO_CACHE:
            return
        try:
            branches = collect(self.fetch, self.sleep)
        except (OSError, ValueError, KeyError, TypeError):
            self.failed_at = self.clock()
            return
        self.failed_at = None
        self.snapshot = {"fetched_at": self.clock().isoformat(timespec="seconds"), "branches": branches}

    def view(self) -> dict:
        if self.snapshot is None:
            return {"status": "none", "stale": False, "fetched_at": None, "branches": []}
        stale = self.failed_at is not None
        return {"status": "stale" if stale else "ok", "stale": stale, **self.snapshot}
