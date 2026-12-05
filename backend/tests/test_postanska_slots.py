import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from alta_feedback.main import create_app
from alta_feedback.postanska_slots import MICRO_CACHE, HourlyLimit, Slots, latin
from alta_feedback.pow import Challenge, encode_payload, solve

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "postanska_slots.json").read_text("utf-8"))
START = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
API = "/api/postanska-slots"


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


def service(bank: Bank, clock: Clock, pauses: list[float] | None = None) -> Slots:
    sleeps = pauses if pauses is not None else []
    return Slots(fetch=bank, clock=clock, sleep=sleeps.append)


def test_head_office_comes_first_with_normalized_days():
    view = service(Bank(), Clock()).get()
    branches = view["branches"]
    assert view["fetched_at"] == START.isoformat(timespec="seconds")
    assert [b["tip"] for b in branches] == ["specijalizovana", "isplatna"]
    head = branches[0]
    assert head["id"] == "864"
    assert head["city_lat"] == "Beograd - Palilula"
    assert "Kraljice Marije 3" in head["name_lat"]
    closed, open_day = head["days"][0], head["days"][1]
    assert closed == {"date": "2026-12-07", "closed": True, "slots": []}
    assert open_day["closed"] is False
    assert open_day["slots"][0] == "09:30"


def test_pause_between_requests_but_not_before_the_first():
    pauses: list[float] = []
    service(Bank(), Clock(), pauses).get()
    assert pauses and all(p >= 0.5 for p in pauses)
    assert len(pauses) == 1  # the first form request goes without a pause


def test_requests_within_a_minute_share_one_pass_over_the_bank():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.get()
    made = len(bank.calls)
    clock.now += MICRO_CACHE - timedelta(seconds=1)
    slots.get()
    assert len(bank.calls) == made


def test_after_a_minute_data_is_fetched_again():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.get()
    made = len(bank.calls)
    clock.now += MICRO_CACHE
    view = slots.get()
    assert len(bank.calls) == 2 * made
    assert view["fetched_at"] == clock.now.isoformat(timespec="seconds")


def test_failed_refresh_serves_last_snapshot_as_stale():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.get()
    bank.down = True
    clock.now += MICRO_CACHE
    view = slots.get()
    assert view["status"] == "stale" and view["stale"] is True
    assert view["fetched_at"] == START.isoformat(timespec="seconds")
    assert view["branches"]


def test_no_snapshot_and_bank_down_says_no_data():
    bank = Bank()
    bank.down = True
    view = service(bank, Clock()).get()
    assert view == {"status": "none", "stale": False, "fetched_at": None, "branches": []}


def test_bank_down_is_not_hammered_on_every_request():
    bank, clock = Bank(), Clock()
    bank.down = True
    slots = service(bank, clock)
    slots.get()
    made = len(bank.calls)
    slots.get()
    assert len(bank.calls) == made


def test_malformed_answer_is_no_data_not_invented():
    slots = Slots(fetch=lambda params: {"success": True}, clock=Clock(), sleep=lambda s: None)
    assert slots.get()["status"] == "none"


def test_hourly_limit_per_key():
    limit = HourlyLimit(limit=2)
    assert limit.allow("a", START) and limit.allow("a", START)
    assert not limit.allow("a", START + timedelta(minutes=59))
    assert limit.allow("b", START)
    assert limit.allow("a", START + timedelta(hours=1))


@pytest.mark.parametrize(("source", "expected"), [("Краљице Марије", "Kraljice Marije"), ("Џ Ђ", "Dž Đ")])
def test_transliteration(source, expected):
    assert latin(source) == expected


@pytest.fixture
def bank() -> Bank:
    return Bank()


@pytest.fixture
def client(tmp_path, bank) -> TestClient:
    app = create_app(data_dir=tmp_path, admin_token="t", ip_salt="salt", pow_max_number=50, slots_fetch=bank)
    app.state.slots.sleep = lambda seconds: None
    return TestClient(app)


def token(client: TestClient) -> str:
    task = client.get("/account/challenge").json()
    challenge = Challenge(
        task["algorithm"], task["challenge"], task["salt"], task["signature"], task["maxnumber"]
    )
    return encode_payload(challenge, solve(challenge))


def test_endpoint_without_pow_is_forbidden_and_does_not_touch_the_bank(client, bank):
    assert client.post(API, json={}).status_code == 403
    assert client.post(API, json={"altcha": "garbage"}).status_code == 403
    assert client.post(API, content="not json").status_code == 403
    assert bank.calls == []


def test_get_is_not_served(client):
    assert client.get(API).status_code in (404, 405)


def test_endpoint_with_pow_returns_fresh_data(client):
    response = client.post(API, json={"altcha": token(client)})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "ok" and body["branches"][0]["id"] == "864" and body["fetched_at"]


def test_pow_token_cannot_be_replayed(client):
    payload = token(client)
    assert client.post(API, json={"altcha": payload}).status_code == 200
    assert client.post(API, json={"altcha": payload}).status_code == 403


def test_twenty_requests_an_hour_per_ip(client):
    for _ in range(20):
        assert client.post(API, json={"altcha": token(client)}).status_code == 200
    assert client.post(API, json={"altcha": token(client)}).status_code == 429


def test_endpoint_is_apart_from_the_admin_cookie(client):
    client.cookies.set("alta_mail", "forged")
    response = client.post(API, json={"altcha": token(client)})
    assert response.status_code == 200
    assert "set-cookie" not in response.headers
    # Being on this endpoint grants nothing under /pochta: the answer is the same as for a stranger.
    with_cookie = client.get("/pochta/", follow_redirects=False)
    client.cookies.clear()
    stranger = client.get("/pochta/", follow_redirects=False)
    assert (with_cookie.status_code, with_cookie.text) == (stranger.status_code, stranger.text)
    assert "set-cookie" not in with_cookie.headers
