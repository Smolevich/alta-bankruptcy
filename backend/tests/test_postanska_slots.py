import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from alta_feedback.main import create_app
from alta_feedback.postanska_slots import (
    DIRECTORY_CACHE,
    MICRO_CACHE,
    SESSION_TTL,
    HourlyLimit,
    Slots,
    latin,
    session_valid,
    sign_session,
)
from alta_feedback.pow import Challenge, encode_payload, solve

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "postanska_slots.json").read_text("utf-8"))
START = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
API = "/api/postanska-slots"
KEY = b"k" * 32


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


def service(bank: Bank, clock: Clock) -> Slots:
    return Slots(fetch=bank, clock=clock)


def test_directory_lists_head_office_first_without_asking_for_times():
    bank = Bank()
    view = service(bank, Clock()).directory()
    assert [b["tip"] for b in view["branches"]] == ["specijalizovana", "isplatna"]
    assert view["branches"][0]["city_lat"] == "Beograd - Palilula"
    assert "Kraljice Marije 3" in view["branches"][0]["name_lat"]
    assert "days" not in view["branches"][0]
    assert all(call["akcija"] == "ekspoziture" for call in bank.calls)


def test_directory_is_kept_for_hours_then_refreshed():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.directory()
    clock.now += DIRECTORY_CACHE - timedelta(seconds=1)
    slots.directory()
    assert len(bank.calls) == 2
    clock.now += timedelta(seconds=1)
    slots.directory()
    assert len(bank.calls) == 4


def test_branch_has_normalized_days():
    answer = service(Bank(), Clock()).branch("specijalizovana", "864")
    assert answer["fetched_at"] == START.isoformat(timespec="seconds")
    closed, open_day = answer["branch"]["days"][0], answer["branch"]["days"][1]
    assert closed == {"date": "2026-12-07", "closed": True, "slots": []}
    assert open_day["closed"] is False and open_day["slots"][0] == "09:30"


def test_unknown_branch_is_none_and_the_bank_is_not_asked_for_times():
    bank = Bank()
    slots = service(bank, Clock())
    assert slots.branch("specijalizovana", "999") is None
    assert slots.branch("isplatna", "864") is None
    assert not any(call["akcija"] == "termini" for call in bank.calls)


def test_branch_micro_cache_is_per_branch():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.branch("specijalizovana", "864")
    clock.now += MICRO_CACHE - timedelta(seconds=1)
    slots.branch("specijalizovana", "864")
    times = [c for c in bank.calls if c["akcija"] == "termini"]
    assert len(times) == 1
    slots.branch("isplatna", "870")
    assert len([c for c in bank.calls if c["akcija"] == "termini"]) == 2
    clock.now += timedelta(seconds=1)
    slots.branch("specijalizovana", "864")
    assert len([c for c in bank.calls if c["akcija"] == "termini"]) == 3


def test_failed_branch_refresh_serves_last_copy_as_stale():
    bank, clock = Bank(), Clock()
    slots = service(bank, clock)
    slots.branch("specijalizovana", "864")
    bank.down = True
    clock.now += MICRO_CACHE
    answer = slots.branch("specijalizovana", "864")
    assert answer["status"] == "stale" and answer["stale"] is True
    assert answer["fetched_at"] == START.isoformat(timespec="seconds")
    assert answer["branch"]["days"]


def test_bank_down_with_no_copy_says_no_data_and_is_not_hammered():
    bank = Bank()
    bank.down = True
    slots = service(bank, Clock())
    assert slots.directory() == {"status": "none", "stale": False, "fetched_at": None, "branches": []}
    made = len(bank.calls)
    slots.directory()
    assert len(bank.calls) == made


def test_malformed_answer_is_no_data_not_invented():
    slots = Slots(fetch=lambda params: {"success": True}, clock=Clock())
    assert slots.directory()["status"] == "none"


def test_hourly_limit_per_key():
    limit = HourlyLimit(limit=2)
    assert limit.allow("a", START) and limit.allow("a", START)
    assert not limit.allow("a", START + timedelta(minutes=59))
    assert limit.allow("b", START)
    assert limit.allow("a", START + timedelta(hours=1))


def test_session_signature_and_expiry():
    good = sign_session(KEY, START)
    assert session_valid(KEY, good, START)
    assert not session_valid(KEY, good, START + SESSION_TTL)
    expires, _, mac = good.partition(".")
    assert not session_valid(KEY, f"{int(expires) + 3600}.{mac}", START)
    assert not session_valid(b"x" * 32, good, START)
    assert not session_valid(KEY, "", START) and not session_valid(KEY, "garbage", START)


@pytest.mark.parametrize(("source", "expected"), [("Краљице Марије", "Kraljice Marije"), ("Џ Ђ", "Dž Đ")])
def test_transliteration(source, expected):
    assert latin(source) == expected


@pytest.fixture
def bank() -> Bank:
    return Bank()


@pytest.fixture
def client(tmp_path, bank) -> TestClient:
    app = create_app(data_dir=tmp_path, admin_token="t", ip_salt="salt", pow_max_number=50, slots_fetch=bank)
    return TestClient(app)


def token(client: TestClient) -> str:
    task = client.get("/account/challenge").json()
    challenge = Challenge(
        task["algorithm"], task["challenge"], task["salt"], task["signature"], task["maxnumber"]
    )
    return encode_payload(challenge, solve(challenge))


def open_session(client: TestClient):
    return client.post(f"{API}/branches", json={"altcha": token(client)})


HEAD = f"{API}/branch/specijalizovana/864"


def test_old_endpoint_is_gone(client):
    assert client.post(API, json={"altcha": token(client)}).status_code in (404, 405)


def test_branches_without_pow_is_forbidden_and_does_not_touch_the_bank(client, bank):
    assert client.post(f"{API}/branches", json={}).status_code == 403
    assert client.post(f"{API}/branches", json={"altcha": "garbage"}).status_code == 403
    assert client.post(f"{API}/branches", content="not json").status_code == 403
    assert bank.calls == []


def test_get_is_not_served(client):
    assert client.get(f"{API}/branches").status_code in (404, 405)


def test_pow_gives_directory_and_a_session_cookie(client):
    response = open_session(client)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["branches"][0]["id"] == "864"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("alta_slots=") and "HttpOnly" in cookie and "Path=/api/postanska-slots" in cookie
    assert "alta_mail" not in cookie


def test_pow_token_cannot_be_replayed(client):
    payload = token(client)
    assert client.post(f"{API}/branches", json={"altcha": payload}).status_code == 200
    client.cookies.clear()
    assert client.post(f"{API}/branches", json={"altcha": payload}).status_code == 403


def test_branch_without_a_session_is_forbidden_and_does_not_touch_the_bank(client, bank):
    assert client.post(HEAD).status_code == 403
    client.cookies.set("alta_slots", "garbage")
    assert client.post(HEAD).status_code == 403
    assert bank.calls == []


def test_branch_with_a_session_serves_without_new_pow(client):
    open_session(client)
    for _ in range(3):
        response = client.post(HEAD)
        assert response.status_code == 200
        assert response.json()["branch"]["days"][1]["slots"][0] == "09:30"


def test_forged_and_expired_sessions_are_forbidden(client):
    key = client.app.state.slots_key
    client.cookies.set("alta_slots", sign_session(b"x" * 32, datetime.now(UTC)))
    assert client.post(HEAD).status_code == 403
    expired_at = datetime.now(UTC) - SESSION_TTL - timedelta(seconds=1)
    client.cookies.set("alta_slots", sign_session(key, expired_at))
    assert client.post(HEAD).status_code == 403
    client.cookies.set("alta_slots", sign_session(key, datetime.now(UTC)))
    assert client.post(HEAD).status_code == 200


def test_unknown_branch_is_404(client):
    open_session(client)
    assert client.post(f"{API}/branch/isplatna/864").status_code == 404
    assert client.post(f"{API}/branch/other/870").status_code == 404
    assert client.post(f"{API}/branch/isplatna/abc").status_code == 404


def test_sixty_branch_requests_an_hour_per_ip(client):
    open_session(client)
    for _ in range(60):
        assert client.post(HEAD).status_code == 200
    assert client.post(HEAD).status_code == 429


def test_slots_session_is_apart_from_the_admin_cookie(client):
    client.cookies.set("alta_mail", "forged")
    response = open_session(client)
    assert response.status_code == 200
    assert "alta_mail" not in response.headers["set-cookie"]
    # The admin cookie opens nothing on the slots API, and the slots session nothing under /pochta.
    client.cookies.delete("alta_slots", path=API)
    assert client.post(HEAD).status_code == 403
    open_session(client)
    with_session = client.get("/pochta/", follow_redirects=False)
    client.cookies.clear()
    stranger = client.get("/pochta/", follow_redirects=False)
    assert (with_session.status_code, with_session.text) == (stranger.status_code, stranger.text)
    assert "set-cookie" not in with_session.headers
