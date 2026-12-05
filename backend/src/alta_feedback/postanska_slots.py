"""Free appointment slots of the Poštanska deposit-payout form, shown read-only on our site.

The bank's form (info.posted.co.rs) does not open from some countries, our server reaches it. The
source is the open JSON the form itself loads: no personal data and no captcha. We only mirror free
times; nothing is booked here. The bank is polled gently: one refresh every 15 minutes in a background
thread, a pause between requests, and on any error the last good snapshot is served (flagged stale);
with no snapshot at all the answer says "no data", never a guess.
"""

import json
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SOURCE = "https://info.posted.co.rs/osiguranje/inc/osiguranje_termini.php"
TYPES = ("specijalizovana", "isplatna")
TTL = timedelta(minutes=15)
# After a failed refresh the next try waits this long instead of hitting the bank on every page view.
RETRY_AFTER = timedelta(minutes=2)
TIMEOUT = 10
PAUSE = 0.5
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


class Slots:
    def __init__(
        self,
        fetch: Fetch = http_fetch,
        path: Path | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.fetch = fetch
        self.path = path
        self.clock = clock or (lambda: datetime.now(UTC))
        self.sleep = sleep
        self.snapshot: dict | None = self.load()
        self.failed_at: datetime | None = None
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def load(self) -> dict | None:
        if self.path is None or not self.path.is_file():
            return None
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save(self, snapshot: dict) -> None:
        if self.path is None:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def refresh(self) -> bool:
        """One pass over the bank's form; True when a new snapshot replaced the old one."""
        try:
            branches = collect(self.fetch, self.sleep)
        except (OSError, ValueError, KeyError, TypeError):
            self.failed_at = self.clock()
            return False
        snapshot = {"updated_at": self.clock().isoformat(timespec="seconds"), "branches": branches}
        self.snapshot = snapshot
        self.failed_at = None
        self.save(snapshot)
        return True

    def due(self) -> bool:
        now = self.clock()
        if self.failed_at is not None and now - self.failed_at < RETRY_AFTER:
            return False
        if self.snapshot is None:
            return True
        return now - datetime.fromisoformat(self.snapshot["updated_at"]) >= TTL

    def ensure_fresh(self) -> None:
        """Start a background refresh when the snapshot is old; a page view never waits for the bank."""
        with self.lock:
            if (self.thread and self.thread.is_alive()) or not self.due():
                return
            self.thread = threading.Thread(target=self.refresh, daemon=True)
            self.thread.start()

    def view(self) -> dict:
        self.ensure_fresh()
        refreshing = bool(self.thread and self.thread.is_alive())
        snapshot = self.snapshot
        if snapshot is None:
            return {"status": "none", "stale": False, "refreshing": refreshing, "updated_at": None,
                    "branches": []}
        age = self.clock() - datetime.fromisoformat(snapshot["updated_at"])
        stale = self.failed_at is not None or age >= 2 * TTL
        return {"status": "stale" if stale else "ok", "stale": stale, "refreshing": refreshing, **snapshot}
