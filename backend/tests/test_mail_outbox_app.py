import re
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from alta_feedback.mail_auth import MailConfig, widget_hash
from alta_feedback.mail_send import Outgoing, SendResult
from alta_feedback.main import create_app

BOT_TOKEN = "123456:test-token"
OWNER_ID = 9000001
MEMBER_ID = 9000002
CONFIG = MailConfig(BOT_TOKEN, "alta_test_bot", "-1009000000000", OWNER_ID)
ORIGIN = {"Origin": "https://testserver"}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Resend:
    """The Resend side: records what would be sent; `failing` makes every send fail."""

    def __init__(self) -> None:
        self.sent: list[Outgoing] = []
        self.failing = False

    def __call__(self, mail: Outgoing) -> SendResult:
        if self.failing:
            return SendResult(False, error="Resend 500: down")
        self.sent.append(mail)
        return SendResult(True, provider_id=f"id{len(self.sent)}")


class Notices(list):
    def __call__(self, text: str) -> None:
        self.append(text)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def resend() -> Resend:
    return Resend()


@pytest.fixture
def notices() -> Notices:
    return Notices()


@pytest.fixture
def client(tmp_path, clock, resend, notices) -> TestClient:
    app = create_app(
        data_dir=tmp_path, admin_token="t", ip_salt="salt", clock=clock, mail=CONFIG,
        mail_members=lambda user_id: True, mail_sender=resend, mail_notifier=notices,
    )
    return TestClient(app, base_url="https://testserver")


def sign_in(client: TestClient, clock: Clock, user_id: int) -> None:
    clock.now += timedelta(seconds=1)
    client.cookies.clear()
    data = {"id": str(user_id), "first_name": f"User{user_id}", "auth_date": str(int(clock.now.timestamp()))}
    client.get("/pochta/login", params={**data, "hash": widget_hash(data, BOT_TOKEN)})


def csrf(client: TestClient) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/pochta/").text).group(1)


def as_member(client: TestClient, clock: Clock, role: str) -> None:
    sign_in(client, clock, MEMBER_ID)
    sign_in(client, clock, OWNER_ID)
    client.post(f"/pochta/users/{MEMBER_ID}/role", data={"role": role, "csrf": csrf(client)}, headers=ORIGIN)
    sign_in(client, clock, MEMBER_ID)


def preview(client: TestClient, to: str = "Ivan Testov <ivan@example.com>", mode: str = "send", **fields):
    data = {"to": to, "subject": "Новости по выплате", "body": "Здравствуйте, {{name}}: новости.",
            "mode": mode, "csrf": csrf(client), **fields}
    return client.post("/pochta/compose", data=data, headers=ORIGIN, follow_redirects=False)


def draft_path(client: TestClient, **kwargs) -> str:
    return preview(client, **kwargs).headers["location"]


def send(client: TestClient, path: str, **fields):
    return client.post(f"{path}/send", data={"csrf": csrf(client), **fields}, headers=ORIGIN)


@pytest.fixture
def sender(client, clock) -> TestClient:
    as_member(client, clock, "sender")
    return client


@pytest.fixture
def owner(client, clock) -> TestClient:
    sign_in(client, clock, OWNER_ID)
    return client


def test_reader_cannot_compose(client, clock) -> None:
    sign_in(client, clock, MEMBER_ID)
    assert client.get("/pochta/compose").status_code == 403


def test_replier_cannot_write_a_new_letter(client, clock) -> None:
    as_member(client, clock, "replier")
    assert preview(client).status_code == 403


def test_preview_sends_nothing(sender, resend) -> None:
    draft_path(sender)
    assert resend.sent == []


def test_preview_shows_the_letter_with_the_recipients_name(sender) -> None:
    page = sender.get(draft_path(sender)).text
    assert "Здравствуйте, Ivan Testov!" in page


def test_preview_frame_is_sandboxed(sender) -> None:
    assert "<iframe class=\"frame\" sandbox" in sender.get(draft_path(sender)).text


def test_markup_in_the_body_does_not_reach_the_admin_page(sender) -> None:
    page = sender.get(draft_path(sender, body="<script>alert(1)</script>")).text
    assert "<script>alert" not in page


def test_send_from_preview_delivers_one_letter_per_recipient(sender, resend) -> None:
    send(sender, draft_path(sender, to="a@example.com, b@example.com"))
    assert sorted(mail.to for mail in resend.sent) == ["a@example.com", "b@example.com"]


def test_letter_carries_the_signature_and_links(sender, resend) -> None:
    send(sender, draft_path(sender))
    html = resend.sent[0].html
    assert all(part in html for part in ("Инициативная группа вкладчиков ALTA", "https://t.me/altabank_closed"))


def test_second_click_on_send_does_not_send_again(sender, resend) -> None:
    path = draft_path(sender)
    send(sender, path)
    send(sender, path)
    assert len(resend.sent) == 1


def test_same_recipient_gets_one_letter_a_day(sender, resend) -> None:
    send(sender, draft_path(sender))
    send(sender, draft_path(sender, subject="Другая тема"))
    assert len(resend.sent) == 1


def test_same_recipient_can_get_a_letter_next_day(sender, resend, clock) -> None:
    send(sender, draft_path(sender))
    clock.now += timedelta(days=1, minutes=1)
    sign_in(sender, clock, MEMBER_ID)
    send(sender, draft_path(sender, subject="Другая тема"))
    assert len(resend.sent) == 2


def test_identical_letter_is_not_resent_even_days_later(sender, resend, clock) -> None:
    send(sender, draft_path(sender))
    clock.now += timedelta(days=3)
    sign_in(sender, clock, MEMBER_ID)
    send(sender, draft_path(sender))
    assert len(resend.sent) == 1


def test_sender_cannot_mail_more_than_five(sender, resend) -> None:
    send(sender, draft_path(sender, to=", ".join(f"u{n}@example.com" for n in range(6))))
    assert resend.sent == []


def test_owner_mass_letter_waits_for_the_confirmation(owner, resend) -> None:
    send(owner, draft_path(owner, to=", ".join(f"u{n}@example.com" for n in range(6))))
    assert resend.sent == []


def test_owner_mass_letter_goes_out_after_confirmation(owner, resend) -> None:
    send(owner, draft_path(owner, to=", ".join(f"u{n}@example.com" for n in range(6))), confirm="yes")
    assert len(resend.sent) == 6


def global_cap(owner: TestClient, value: int) -> None:
    page = owner.get("/pochta/settings").text
    fields = dict(re.findall(r'name="([a-z_]+)"[^>]*value="([^"]*)"', page))
    owner.post("/pochta/settings", data={**fields, "global_day": str(value)}, headers=ORIGIN)


def test_global_cap_stops_the_send(owner, resend) -> None:
    global_cap(owner, 1)
    send(owner, draft_path(owner, to="a@example.com, b@example.com"))
    assert resend.sent == []


def test_global_cap_notifies_the_owner_once_a_day(owner, notices) -> None:
    global_cap(owner, 0)
    send(owner, draft_path(owner, to="a@example.com"))
    send(owner, draft_path(owner, to="b@example.com"))
    assert len(notices) == 1


def test_failed_send_is_shown_and_does_not_eat_the_daily_letter(sender, resend) -> None:
    resend.failing = True
    send(sender, draft_path(sender))
    resend.failing = False
    send(sender, draft_path(sender, subject="Повтор"))
    assert [mail.to for mail in resend.sent] == ["ivan@example.com"]


def test_test_needs_own_address_first(sender) -> None:
    assert preview(sender, mode="test").status_code == 400


def test_test_goes_only_to_own_address(sender, resend) -> None:
    own = {"test_email": "me@example.com", "csrf": csrf(sender)}
    sender.post("/pochta/me/test-email", data=own, headers=ORIGIN)
    send(sender, draft_path(sender, to="someone@example.com", mode="test"))
    assert [mail.to for mail in resend.sent] == ["me@example.com"]


def test_settings_change_the_signature(owner, resend) -> None:
    page = owner.get("/pochta/settings").text
    fields = dict(re.findall(r'name="([a-z_]+)"[^>]*value="([^"]*)"', page))
    owner.post("/pochta/settings", data={**fields, "signature_name": "Группа ALTA"}, headers=ORIGIN)
    send(owner, draft_path(owner))
    assert "<strong>Группа ALTA</strong>" in resend.sent[0].html


def test_member_cannot_open_settings(sender) -> None:
    assert sender.get("/pochta/settings").status_code == 403


def test_send_is_in_the_audit_log(sender, clock, client) -> None:
    send(sender, draft_path(sender))
    sign_in(client, clock, OWNER_ID)
    assert "отправил письмо" in client.get("/pochta/journal").text


def test_someone_elses_draft_cannot_be_sent(client, clock, resend) -> None:
    sign_in(client, clock, OWNER_ID)
    path = draft_path(client)
    as_member(client, clock, "sender")
    send(client, path)
    assert resend.sent == []
