import re
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from alta_feedback import mail_admin
from alta_feedback.mail_auth import COOKIE, MailConfig, Membership, is_admin, widget_hash
from alta_feedback.main import create_app

BOT_TOKEN = "123456:test-token"
OWNER_ID = 9000001
MEMBER_ID = 9000002
STRANGER_ID = 9000003
PLAIN_MEMBER_ID = 9000004
EXTRA_ID = 9000005
CONFIG = MailConfig(BOT_TOKEN, "alta_test_bot", "-1009000000000", OWNER_ID, frozenset({EXTRA_ID}))
ORIGIN = {"Origin": "https://testserver"}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Members:
    """The Telegram side: getChatMember status per user; None means Telegram does not answer."""

    def __init__(self) -> None:
        self.status: dict[int, str] = {MEMBER_ID: "administrator", PLAIN_MEMBER_ID: "member"}
        self.down = False
        self.calls = 0

    def __call__(self, user_id: int) -> Membership:
        self.calls += 1
        if self.down:
            return Membership(None, "502 Bad Gateway; admin list unavailable")
        status = self.status.get(user_id, "left")
        return Membership(is_admin({"status": status}), f"status {status}")


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def members() -> Members:
    return Members()


@pytest.fixture
def client(tmp_path, clock, members) -> TestClient:
    app = create_app(
        data_dir=tmp_path, admin_token="t", ip_salt="salt", clock=clock, mail=CONFIG, mail_members=members,
    )
    return TestClient(app, base_url="https://testserver")


def widget_fields(user_id: int, clock: Clock, token: str = BOT_TOKEN) -> dict[str, str]:
    data = {"id": str(user_id), "first_name": f"User{user_id}", "auth_date": str(int(clock.now.timestamp()))}
    return {**data, "hash": widget_hash(data, token)}


def sign_in(client: TestClient, clock: Clock, user_id: int = MEMBER_ID):
    return client.get("/pochta/login", params=widget_fields(user_id, clock), follow_redirects=False)


def csrf_of(client: TestClient, path: str = "/pochta/") -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def test_section_shows_telegram_login_to_a_stranger(client) -> None:
    assert 'data-telegram-login="alta_test_bot"' in client.get("/pochta/").text


def test_login_page_allows_only_the_telegram_widget_script(client) -> None:
    csp = client.get("/pochta/").headers["content-security-policy"]
    assert "script-src https://telegram.org;" in csp


def test_group_admin_signs_in_as_a_reader(client, clock) -> None:
    sign_in(client, clock)
    assert "читатель" in client.get("/pochta/").text


def test_plain_group_member_is_refused_politely(client, clock) -> None:
    response = sign_in(client, clock, PLAIN_MEMBER_ID)
    assert response.status_code == 403 and "только администраторам" in response.text
    assert COOKIE not in response.headers.get("set-cookie", "")


def test_session_cookie_is_http_only_and_secure(client, clock) -> None:
    cookie = sign_in(client, clock).headers["set-cookie"]
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/pochta"))


def test_non_member_is_refused(client, clock) -> None:
    response = sign_in(client, clock, STRANGER_ID)
    assert response.status_code == 403 and COOKIE not in response.headers.get("set-cookie", "")


def test_forged_widget_data_is_refused(client, clock) -> None:
    fields = widget_fields(MEMBER_ID, clock, token="999:another-bot")
    assert client.get("/pochta/login", params=fields, follow_redirects=False).status_code == 403


def test_login_link_cannot_be_replayed(client, clock) -> None:
    fields = widget_fields(MEMBER_ID, clock)
    client.get("/pochta/login", params=fields, follow_redirects=False)
    assert client.get("/pochta/login", params=fields, follow_redirects=False).status_code == 403


def test_telegram_down_at_login_does_not_let_in(client, clock, members) -> None:
    members.down = True
    assert sign_in(client, clock).status_code == 503


def test_refused_sign_in_is_in_the_journal_with_the_reason(client, clock) -> None:
    sign_in(client, clock, PLAIN_MEMBER_ID)
    sign_in(client, clock, OWNER_ID)
    journal = client.get("/pochta/journal").text
    assert "не администратор группы (status member)" in journal


def test_telegram_outage_at_sign_in_is_in_the_journal(client, clock, members) -> None:
    members.down = True
    sign_in(client, clock)
    sign_in(client, clock, OWNER_ID)
    journal = client.get("/pochta/journal").text
    assert "Telegram не ответил (502 Bad Gateway; admin list unavailable)" in journal


def test_forged_sign_in_is_not_written_to_the_journal(client, clock) -> None:
    forged = widget_fields(STRANGER_ID, clock, token="999:another-bot")
    client.get("/pochta/login", params=forged, follow_redirects=False)
    sign_in(client, clock, OWNER_ID)
    assert "вход не удался" not in client.get("/pochta/journal").text


def test_owner_signs_in_even_when_telegram_is_down(client, clock, members) -> None:
    members.down = True
    sign_in(client, clock, OWNER_ID)
    assert "владелец" in client.get("/pochta/").text


def test_person_on_the_exception_list_signs_in_without_being_a_group_admin(client, clock) -> None:
    sign_in(client, clock, EXTRA_ID)
    assert "читатель" in client.get("/pochta/").text


def test_exception_stays_in_after_the_recheck_interval(client, clock) -> None:
    sign_in(client, clock, EXTRA_ID)
    clock.now += timedelta(minutes=11)
    assert "читатель" in client.get("/pochta/").text


def test_owner_can_let_an_exception_send_mailings(client, clock) -> None:
    sign_in(client, clock, EXTRA_ID)
    client.cookies.clear()
    sign_in(client, clock, OWNER_ID)
    token = csrf_of(client, "/pochta/users")
    client.post(f"/pochta/users/{EXTRA_ID}/role", data={"role": "sender", "csrf": token}, headers=ORIGIN)
    client.cookies.clear()
    sign_in(client, clock, EXTRA_ID)
    assert client.get("/pochta/compose").status_code == 200


def grant_on_server(tmp_path, monkeypatch, tg_id: int, role: str) -> int:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return mail_admin.main(["grant", str(tg_id), role])


def test_role_granted_on_the_server_before_first_sign_in_holds(client, clock, tmp_path, monkeypatch) -> None:
    grant_on_server(tmp_path, monkeypatch, EXTRA_ID, "sender")
    sign_in(client, clock, EXTRA_ID)
    assert client.get("/pochta/compose").status_code == 200


def test_role_granted_on_the_server_does_not_let_a_stranger_in(client, clock, tmp_path, monkeypatch) -> None:
    grant_on_server(tmp_path, monkeypatch, STRANGER_ID, "sender")
    sign_in(client, clock, STRANGER_ID)
    assert client.get("/pochta/compose", follow_redirects=False).status_code != 200


def test_server_grant_cannot_demote_the_owner(client, clock, tmp_path, monkeypatch) -> None:
    sign_in(client, clock, OWNER_ID)
    assert grant_on_server(tmp_path, monkeypatch, OWNER_ID, "reader") == 1


def test_member_removed_from_group_loses_access_after_recheck(client, clock, members) -> None:
    sign_in(client, clock)
    members.status.pop(MEMBER_ID)
    clock.now += timedelta(minutes=11)
    assert 'data-telegram-login' in client.get("/pochta/").text


def test_demoted_admin_loses_the_session_at_the_next_recheck(client, clock, members) -> None:
    sign_in(client, clock)
    members.status[MEMBER_ID] = "member"
    clock.now += timedelta(minutes=11)
    client.get("/pochta/")
    members.status[MEMBER_ID] = "administrator"
    assert 'data-telegram-login' in client.get("/pochta/").text


def test_member_removed_then_readded_has_to_sign_in_again(client, clock, members) -> None:
    sign_in(client, clock)
    members.status.pop(MEMBER_ID)
    clock.now += timedelta(minutes=11)
    client.get("/pochta/")
    members.status[MEMBER_ID] = "administrator"
    assert 'data-telegram-login' in client.get("/pochta/").text


def test_membership_is_not_asked_on_every_request(client, clock, members) -> None:
    sign_in(client, clock)
    calls = members.calls
    client.get("/pochta/")
    client.get("/pochta/")
    assert members.calls == calls


def test_short_telegram_outage_keeps_a_confirmed_member_in(client, clock, members) -> None:
    sign_in(client, clock)
    members.down = True
    clock.now += timedelta(minutes=30)
    assert "читатель" in client.get("/pochta/").text


def replay(client: TestClient, cookie: str) -> str:
    client.cookies.clear()
    client.cookies.set(COOKIE, cookie)
    return client.get("/pochta/").text


def test_old_cookie_works_while_the_session_is_open(client, clock) -> None:
    sign_in(client, clock)
    assert "читатель" in replay(client, client.cookies.get(COOKIE))


def test_cookie_saved_before_logout_does_not_work_after_it(client, clock) -> None:
    sign_in(client, clock)
    cookie = client.cookies.get(COOKIE)
    client.post("/pochta/logout", data={"csrf": csrf_of(client)}, headers=ORIGIN)
    assert "data-telegram-login" in replay(client, cookie)


def test_reader_cannot_open_the_member_list(client, clock) -> None:
    sign_in(client, clock)
    assert client.get("/pochta/users").status_code == 403


def owner_sets_role(client: TestClient, clock: Clock, role: str, headers: dict | None = None, csrf: str = ""):
    sign_in(client, clock)
    client.cookies.clear()
    sign_in(client, clock, OWNER_ID)
    token = csrf or csrf_of(client, "/pochta/users")
    return client.post(
        f"/pochta/users/{MEMBER_ID}/role", data={"role": role, "csrf": token},
        headers=ORIGIN if headers is None else headers, follow_redirects=False,
    )


def test_owner_gives_a_member_the_reply_role(client, clock) -> None:
    owner_sets_role(client, clock, "replier")
    client.cookies.clear()
    clock.now += timedelta(seconds=1)
    sign_in(client, clock)
    assert "может отвечать" in client.get("/pochta/").text


def test_role_change_without_csrf_token_is_refused(client, clock) -> None:
    assert owner_sets_role(client, clock, "sender", csrf="forged").status_code == 403


def test_role_change_from_another_site_is_refused(client, clock) -> None:
    response = owner_sets_role(client, clock, "sender", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_nobody_can_be_made_owner_from_the_page(client, clock) -> None:
    assert owner_sets_role(client, clock, "owner").status_code == 400


def test_role_change_is_in_the_journal(client, clock) -> None:
    owner_sets_role(client, clock, "sender")
    assert "смена роли" in client.get("/pochta/journal").text


def test_section_is_off_without_configuration(tmp_path, clock) -> None:
    app = create_app(data_dir=tmp_path, admin_token="t", ip_salt="salt", clock=clock,
                     mail=MailConfig("", "", "", 0))
    client = TestClient(app, base_url="https://testserver")
    assert client.get("/pochta/login", params={"id": "1", "hash": "x"}).status_code == 503


BROWSER_FORM = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}


def test_browser_form_post_under_no_referrer_is_accepted(client, clock) -> None:
    sign_in(client, clock)
    response = client.post(
        "/pochta/logout", data={"csrf": csrf_of(client)}, headers=BROWSER_FORM, follow_redirects=False
    )
    assert response.status_code == 303


def test_section_pages_do_not_send_no_referrer(client) -> None:
    assert client.get("/pochta/").headers["referrer-policy"] == "same-origin"


SECTION_PAGES = ["/pochta/", "/pochta/compose", "/pochta/sent", "/pochta/template", "/pochta/journal",
                 "/pochta/users", "/pochta/settings", "/pochta/logout"]


@pytest.mark.parametrize("path", SECTION_PAGES)
def test_every_section_page_names_who_is_signed_in(client, clock, path) -> None:
    sign_in(client, clock, OWNER_ID)
    page = client.get(path).text
    assert "Вы вошли как" in page and f"User{OWNER_ID}" in page


def test_sign_out_link_only_asks_and_keeps_the_session(client, clock) -> None:
    sign_in(client, clock)
    client.get("/pochta/logout")
    assert "data-telegram-login" not in client.get("/pochta/").text


def test_sign_out_link_page_signs_out_with_its_button(client, clock) -> None:
    sign_in(client, clock)
    client.post("/pochta/logout", data={"csrf": csrf_of(client, "/pochta/logout")}, headers=ORIGIN)
    assert "data-telegram-login" in client.get("/pochta/").text


def test_sign_out_link_for_a_stranger_leads_to_sign_in(client) -> None:
    assert "data-telegram-login" in client.get("/pochta/logout").text


def test_sign_out_without_csrf_keeps_the_session(client, clock) -> None:
    sign_in(client, clock)
    client.post("/pochta/logout", data={"csrf": "forged"}, headers=ORIGIN)
    assert "data-telegram-login" not in client.get("/pochta/").text


def test_after_sign_out_the_sign_in_page_says_so(client, clock) -> None:
    sign_in(client, clock)
    page = client.post("/pochta/logout", data={"csrf": csrf_of(client)}, headers=ORIGIN).text
    assert "Вы вышли из почты." in page


def test_sign_in_page_explains_a_foreign_telegram_account(client) -> None:
    assert "помнит сам Telegram" in client.get("/pochta/").text
