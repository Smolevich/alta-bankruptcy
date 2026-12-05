import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from alta_feedback.main import create_app
from alta_feedback.postanska_slots import TTL, Slots, latin

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "postanska_slots.json").read_text("utf-8"))
START = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


class Bank:
    """The HTTP boundary: answers from the recorded form JSON, or fails on demand."""

    def __init__(self) -> None:
        self.down = False
        self.calls: list[dict[str, str]] = []

    def __call__(self, params: dict[str, str]) -> dict:
        self.calls.append(params)
        if self.down:
            raise OSError("connection timed out")
        key = f"{params['akcija']}:{params['tip']}"
        if params["akcija"] == "termini":
            key += f":{params['ekspozitura']}"
        return FIXTURE[key]


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def service(bank: Bank, clock: Clock, pauses: list[float] | None = None, path: Path | None = None) -> Slots:
    sleeps = pauses if pauses is not None else []
    return Slots(fetch=bank, path=path, clock=clock, sleep=sleeps.append)


def test_head_office_comes_first_with_normalized_days():
    slots = service(Bank(), Clock())
    assert slots.refresh()
    branches = slots.view()["branches"]
    assert [b["tip"] for b in branches] == ["specijalizovana", "isplatna"]
    head = branches[0]
    assert head["id"] == "864"
    assert head["city_lat"] == "Beograd - Palilula"
    assert "Kraljice Marije 3" in head["name_lat"]
    closed, open_day = head["days"][0], head["days"][1]
    assert closed == {"date": "2026-12-07", "closed": True, "slots": []}
    assert open_day["closed"] is False
    assert open_day["slots"][0] == "09:30"


def test_pauses_between_requests_but_not_before_the_first():
    pauses: list[float] = []
    service(Bank(), Clock(), pauses).refresh()
    assert pauses and all(p >= 0.5 for p in pauses)
    assert len(pauses) == 1  # the first form request goes without a pause


def test_failed_refresh_serves_last_snapshot_as_stale():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.refresh()
    bank.down = True
    clock.now += TTL + timedelta(minutes=1)
    assert not slots.refresh()
    view = slots.view()
    assert view["status"] == "stale" and view["stale"] is True
    assert view["updated_at"] == START.isoformat(timespec="seconds")
    assert view["branches"]


def test_no_snapshot_and_bank_down_says_no_data():
    bank = Bank()
    bank.down = True
    slots = service(bank, Clock())
    assert not slots.refresh()
    assert slots.view() == {
        "status": "none", "stale": False, "refreshing": False, "updated_at": None, "branches": [],
    }


def test_malformed_answer_is_a_failed_refresh_not_invented_data():
    bank = Bank()
    slots = service(bank, Clock())
    slots.fetch = lambda params: {"success": True}
    assert not slots.refresh()
    assert slots.snapshot is None


def test_snapshot_survives_restart(tmp_path):
    path = tmp_path / "slots.json"
    service(Bank(), Clock(), path=path).refresh()
    again = service(Bank(), Clock(), path=path)
    assert again.snapshot is not None and again.snapshot["branches"][0]["id"] == "864"


def test_fresh_snapshot_does_not_hit_the_bank_again():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.refresh()
    made = len(bank.calls)
    clock.now += timedelta(minutes=10)
    assert slots.view()["status"] == "ok"
    assert len(bank.calls) == made


def test_failed_refresh_is_not_retried_on_every_view():
    bank, clock = Bank(), Clock()
    bank.down = True
    slots = service(bank, clock)
    slots.refresh()
    made = len(bank.calls)
    slots.view()
    if slots.thread:
        slots.thread.join()
    assert len(bank.calls) == made


@pytest.mark.parametrize(("source", "expected"), [("Краљице Марије", "Kraljice Marije"), ("Џ Ђ", "Dž Đ")])
def test_transliteration(source, expected):
    assert latin(source) == expected


def test_endpoint_returns_json(tmp_path):
    client = TestClient(create_app(data_dir=tmp_path, admin_token="t", ip_salt="salt", slots_fetch=Bank()))
    first = client.get("/api/postanska-slots")
    assert first.status_code == 200
    app_slots = client.app.state.slots
    app_slots.thread.join()
    body = client.get("/api/postanska-slots").json()
    assert body["status"] == "ok"
    assert body["branches"][0]["id"] == "864"
