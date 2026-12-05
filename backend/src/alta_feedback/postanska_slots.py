"""Free appointment slots of the Poštanska deposit-payout form, shown read-only on our site.

The bank's form (info.posted.co.rs) does not open from some countries, our server reaches it. The
source is the open JSON the form itself loads: no personal data and no captcha. We only mirror free
times; nothing is booked here.

Two steps, both on demand (after the proof-of-work check or a slots session, see main): the directory of
branches (a reference book, kept for hours) and the free times of one branch (micro-cache of a minute per
branch, so a burst of clicks does not hammer the bank). On a bank error the last good copy is served
flagged stale; with none at all the answer says "no data", never a guess.

The slots session is a short-lived signed token: one proof-of-work buys a few minutes of clicks.
"""

import hashlib
import hmac
import json
import threading
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SOURCE = "https://info.posted.co.rs/osiguranje/inc/osiguranje_termini.php"
TYPES = ("specijalizovana", "isplatna")
MICRO_CACHE = timedelta(seconds=60)
DIRECTORY_CACHE = timedelta(hours=6)
SESSION_TTL = timedelta(minutes=15)
TIMEOUT = 10
PER_HOUR = 60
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


def sign_session(key: bytes, now: datetime) -> str:
    """`<expiry unix time>.<hmac>`: carries nothing about the visitor, only how long it is good for."""
    expires = str(int((now + SESSION_TTL).timestamp()))
    return f"{expires}.{_mac(key, expires)}"


def session_valid(key: bytes, token: str, now: datetime) -> bool:
    expires, _, mac = token.partition(".")
    if not expires.isdigit() or not hmac.compare_digest(mac, _mac(key, expires)):
        return False
    return now.timestamp() < int(expires)


def _mac(key: bytes, expires: str) -> str:
    return hmac.new(key, f"slots-session:{expires}".encode(), hashlib.sha256).hexdigest()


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
    def __init__(self, fetch: Fetch = http_fetch, clock: Callable[[], datetime] | None = None) -> None:
        self.fetch = fetch
        self.clock = clock or (lambda: datetime.now(UTC))
        self.directory_copy: tuple[datetime, list[dict]] | None = None
        self.directory_failed_at: datetime | None = None
        self.branch_copies: dict[tuple[str, str], tuple[datetime, dict]] = {}
        self.branch_failed_at: dict[tuple[str, str], datetime] = {}
        # One request to the bank at a time: callers queued behind it get its result from the cache.
        self.lock = threading.Lock()

    def directory(self) -> dict:
        """Specialised counter (the bank's head office) first, then the payout branches."""
        with self.lock:
            now = self.clock()
            copy = self.directory_copy
            expired = copy is None or now - copy[0] >= DIRECTORY_CACHE
            if expired and not self.recently_failed(self.directory_failed_at, now):
                try:
                    self.directory_copy = (now, self.load_directory())
                    self.directory_failed_at = None
                except (OSError, ValueError, KeyError, TypeError):
                    self.directory_failed_at = now
            return self.view(self.directory_copy, self.directory_failed_at, "branches")

    def load_directory(self) -> list[dict]:
        branches: list[dict] = []
        for tip in TYPES:
            for item in self.fetch({"akcija": "ekspoziture", "tip": tip})["ekspoziture"]:
                name, city = item["naziv"], item["grad"]
                branches.append({
                    "id": str(item["id"]), "tip": tip, "name": name, "city": city,
                    "name_lat": latin(name), "city_lat": latin(city),
                })
        return branches

    def branch(self, tip: str, branch_id: str) -> dict | None:
        """Free times of one branch; None when the directory does not know it (the bank is not asked)."""
        listing = self.directory()
        if listing["status"] == "none":
            return {"status": "none", "stale": False, "fetched_at": None, "branch": None}
        info = next((b for b in listing["branches"] if (b["tip"], b["id"]) == (tip, branch_id)), None)
        if info is None:
            return None
        key = (tip, branch_id)
        with self.lock:
            now = self.clock()
            copy = self.branch_copies.get(key)
            expired = copy is None or now - copy[0] >= MICRO_CACHE
            if expired and not self.recently_failed(self.branch_failed_at.get(key), now):
                try:
                    raw = self.fetch({"akcija": "termini", "tip": tip, "ekspozitura": branch_id})
                    self.branch_copies[key] = (now, {**info, "days": normalize_days(raw)})
                    self.branch_failed_at.pop(key, None)
                except (OSError, ValueError, KeyError, TypeError):
                    self.branch_failed_at[key] = now
            return self.view(self.branch_copies.get(key), self.branch_failed_at.get(key), "branch")

    @staticmethod
    def recently_failed(failed_at: datetime | None, now: datetime) -> bool:
        return failed_at is not None and now - failed_at < MICRO_CACHE

    @staticmethod
    def view(copy: tuple[datetime, object] | None, failed_at: datetime | None, field: str) -> dict:
        if copy is None:
            empty = None if field == "branch" else []
            return {"status": "none", "stale": False, "fetched_at": None, field: empty}
        stale = failed_at is not None
        return {
            "status": "stale" if stale else "ok", "stale": stale,
            "fetched_at": copy[0].isoformat(timespec="seconds"), field: copy[1],
        }
