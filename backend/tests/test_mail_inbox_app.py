import re
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from starlette.testclient import TestClient

from alta_feedback.mail_auth import MailConfig, Membership, widget_hash
from alta_feedback.mail_inbound import signature
from alta_feedback.mail_send import Outgoing, SendResult
from alta_feedback.main import create_app

BOT_TOKEN = "123456:test-token"
SECRET = "inbound-secret"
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
    def __init__(self) -> None:
        self.sent: list[Outgoing] = []

    def __call__(self, mail: Outgoing) -> SendResult:
        self.sent.append(mail)
        return SendResult(True, provider_id=f"id{len(self.sent)}")


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def resend() -> Resend:
    return Resend()


@pytest.fixture
def client(tmp_path, clock, resend) -> TestClient:
    app = create_app(
        data_dir=tmp_path, admin_token="t", ip_salt="salt", clock=clock, mail=CONFIG,
        mail_members=lambda user_id: Membership(True),
        mail_sender=resend, mail_notifier=lambda chat, text: "delivered",
        mail_inbound_secret=SECRET,
    )
    return TestClient(app, base_url="https://testserver")


def raw_letter(message_id: str = "<q1@example.com>", attachment: bytes | None = None) -> bytes:
    message = EmailMessage()
    message["From"] = "Ivan Testov <ivan@example.com>"
    message["To"] = "contact@alta.smolevich.com"
    message["Subject"] = "Вопрос про выплату"
    message["Message-ID"] = message_id
    message.set_content("Когда выплата?")
    pixel = "<img src='https://tracker.example/pixel.gif'>"
    message.add_alternative(f"<p>Когда выплата?</p>{pixel}", subtype="html")
    if attachment is not None:
        message.add_attachment(attachment, maintype="text", subtype="html", filename="page.html")
    return message.as_bytes()


def deliver(client: TestClient, clock: Clock, raw: bytes, secret: str = SECRET):
    timestamp = str(int(clock.now.timestamp()))
    headers = {"X-Alta-Timestamp": timestamp, "X-Alta-Signature": signature(secret, timestamp, raw)}
    return client.post("/api/mail/inbound", content=raw, headers=headers)


def sign_in(client: TestClient, clock: Clock, user_id: int) -> None:
    clock.now += timedelta(seconds=1)
    client.cookies.clear()
    data = {"id": str(user_id), "first_name": f"User{user_id}", "auth_date": str(int(clock.now.timestamp()))}
    client.get("/pochta/login", params={**data, "hash": widget_hash(data, BOT_TOKEN)})


def csrf(client: TestClient) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/pochta/").text).group(1)


def as_role(client: TestClient, clock: Clock, role: str) -> None:
    sign_in(client, clock, MEMBER_ID)
    sign_in(client, clock, OWNER_ID)
    client.post(f"/pochta/users/{MEMBER_ID}/role", data={"role": role, "csrf": csrf(client)}, headers=ORIGIN)
    sign_in(client, clock, MEMBER_ID)


def reply(client: TestClient, inbox_id: int, **fields) -> None:
    data = {"inbound_id": str(inbox_id), "subject": "Re: Вопрос про выплату", "body": "Ответ.",
            "mode": "send", "csrf": csrf(client), **fields}
    created = client.post("/pochta/compose", data=data, headers=ORIGIN, follow_redirects=False)
    path = created.headers["location"]
    client.post(f"{path}/send", data={"csrf": csrf(client)}, headers=ORIGIN)


def test_signed_letter_lands_in_the_inbox(client, clock) -> None:
    assert deliver(client, clock, raw_letter()).status_code == 201


def test_unsigned_letter_is_refused(client, clock) -> None:
    assert deliver(client, clock, raw_letter(), secret="wrong").status_code == 401


def test_same_letter_twice_is_stored_once(client, clock) -> None:
    deliver(client, clock, raw_letter())
    assert deliver(client, clock, raw_letter()).json()["duplicate"] is True


def test_reader_sees_the_inbox(client, clock) -> None:
    deliver(client, clock, raw_letter())
    sign_in(client, clock, MEMBER_ID)
    assert "Вопрос про выплату" in client.get("/pochta/").text


def test_stranger_does_not_see_the_letter(client, clock) -> None:
    deliver(client, clock, raw_letter())
    assert "Когда выплата" not in client.get("/pochta/inbox/1").text


def test_letter_html_is_shown_only_in_a_sandboxed_frame_without_remote_images(client, clock) -> None:
    deliver(client, clock, raw_letter())
    sign_in(client, clock, MEMBER_ID)
    response = client.get("/pochta/inbox/1")
    csp = response.headers["content-security-policy"]
    assert "sandbox srcdoc=" in response.text and "img-src 'self' data:;" in csp


def test_attachment_is_always_downloaded_never_rendered(client, clock) -> None:
    deliver(client, clock, raw_letter(attachment=b"<script>alert(1)</script>"))
    sign_in(client, clock, MEMBER_ID)
    response = client.get("/pochta/inbox/1/files/1")
    assert (response.headers["content-type"], response.headers["content-disposition"].split(";")[0]) == (
        "application/octet-stream", "attachment",
    )


# Regression (PP-1455): attachments were written to disk with no quota.
def test_attachments_over_quota_are_not_stored_but_letter_is(client, clock) -> None:
    client.app.state.mail.store.files_quota = 100
    deliver(client, clock, raw_letter(attachment=b"x" * 200))
    sign_in(client, clock, MEMBER_ID)
    page = client.get("/pochta/").text
    assert ("Вопрос про выплату" in page, "вложений" in page) == (True, False)


def test_attachments_within_quota_are_stored(client, clock) -> None:
    client.app.state.mail.store.files_quota = 1000
    deliver(client, clock, raw_letter(attachment=b"x" * 200))
    sign_in(client, clock, MEMBER_ID)
    assert client.get("/pochta/inbox/1/files/1").status_code == 200


def test_reader_cannot_reply(client, clock) -> None:
    deliver(client, clock, raw_letter())
    sign_in(client, clock, MEMBER_ID)
    assert client.get("/pochta/inbox/1/reply").status_code == 403


def test_reply_goes_only_to_the_sender_in_their_thread(client, clock, resend) -> None:
    deliver(client, clock, raw_letter())
    as_role(client, clock, "replier")
    reply(client, 1, to="someone-else@example.com")
    sent = resend.sent[0]
    assert (sent.to, sent.headers["In-Reply-To"]) == ("ivan@example.com", "<q1@example.com>")


def test_second_reply_in_the_thread_the_person_started_is_not_limited_per_day(client, clock, resend) -> None:
    deliver(client, clock, raw_letter())
    as_role(client, clock, "replier")
    reply(client, 1)
    reply(client, 1, body="Ещё уточнение.")
    assert len(resend.sent) == 2


def test_answered_letter_is_marked(client, clock) -> None:
    deliver(client, clock, raw_letter())
    as_role(client, clock, "replier")
    reply(client, 1)
    assert "отвечено" in client.get("/pochta/").text
