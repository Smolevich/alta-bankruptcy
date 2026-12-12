import html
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
    frame = 'sandbox="allow-popups allow-popups-to-escape-sandbox" srcdoc='
    assert frame in response.text and "img-src 'self' data:;" in csp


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


def raw_html_letter(html_part: str, text_part: str | None = None) -> bytes:
    message = EmailMessage()
    message["From"] = "Facebook <notification@facebookmail.com>"
    message["To"] = "contact@alta.smolevich.com"
    message["Subject"] = "Confirm your business email"
    message["Message-ID"] = "<fb1@example.com>"
    message.set_content(text_part or "Confirm your business email")
    message.add_alternative(html_part, subtype="html")
    return message.as_bytes()


def letter_page(client: TestClient, clock: Clock, raw: bytes) -> str:
    deliver(client, clock, raw)
    sign_in(client, clock, MEMBER_ID)
    return client.get("/pochta/inbox/1").text


def frame_document(page: str) -> str:
    return html.unescape(re.search(r'srcdoc="([^"]*)"', page).group(1))


# Regression (PP-2237): «Confirm now» in a Facebook letter could not be clicked.
def test_link_in_html_letter_opens_in_a_new_tab(client, clock) -> None:
    facebook = (
        "<table><tr><td><h1>Confirm your business email</h1>"
        "<p style='color:red'>Hi, confirm this address.</p>"
        "<a href='https://business.facebook.com/confirm?code=1&amp;x=2' style='x'>"
        "Confirm now</a>"
        "</td></tr></table>"
    )
    document = frame_document(letter_page(client, clock, raw_html_letter(facebook)))
    expected = (
        '<a href="https://business.facebook.com/confirm?code=1&amp;x=2" '
        'target="_blank" rel="noopener noreferrer nofollow">Confirm now</a>'
    )
    assert expected in document


def test_frame_allows_links_to_open_but_not_scripts(client, clock) -> None:
    page = letter_page(client, clock, raw_html_letter("<a href='https://example.com'>x</a>"))
    assert 'sandbox="allow-popups allow-popups-to-escape-sandbox"' in page


@pytest.mark.parametrize("attack", [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "<a href='javascript:alert(1)'>go</a>",
    "<a href='JaVaScRiPt:alert(1)'>go</a>",
    "<iframe src='https://evil.example'></iframe>",
    "<form action='https://evil.example'><input name=p></form>",
    "<svg onload=alert(1)></svg>",
    "<p onclick=alert(1)>hi</p>",
])
def test_letter_html_drops_active_content(client, clock, attack) -> None:
    document = frame_document(letter_page(client, clock, raw_html_letter(f"<p>hello</p>{attack}")))
    assert not re.search(r"<script|<iframe|<form|<svg|\son\w+=|javascript:", document, re.IGNORECASE)


def test_only_https_images_are_kept(client, clock) -> None:
    letter = "<img src='http://a.example/1.png'><img src='https://b.example/2.png'><img src='data:x'>"
    document = frame_document(letter_page(client, clock, raw_html_letter(letter)))
    assert re.findall(r'<img src="([^"]+)"', document) == ["https://b.example/2.png"]


def test_url_in_text_only_letter_is_a_link(client, clock) -> None:
    message = EmailMessage()
    message["From"] = "ivan@example.com"
    message["To"] = "contact@alta.smolevich.com"
    message["Message-ID"] = "<t1@example.com>"
    message.set_content("Confirm: https://example.com/c?a=1&b=2. <b>not bold</b>")
    page = letter_page(client, clock, message.as_bytes())
    assert (
        '<a href="https://example.com/c?a=1&amp;b=2" target="_blank" rel="noopener noreferrer nofollow">'
        "https://example.com/c?a=1&amp;b=2</a>. &lt;b&gt;not bold&lt;/b&gt;"
    ) in page
