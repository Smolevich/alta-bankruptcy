import html
import re
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from alta_feedback import mail_files
from alta_feedback.mail_auth import MailConfig, Membership, widget_hash
from alta_feedback.mail_inbound import Incoming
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
        self.fail_for: set[str] = set()

    def __call__(self, mail: Outgoing) -> SendResult:
        if self.failing or mail.to in self.fail_for:
            return SendResult(False, error="Resend 500: down")
        self.sent.append(mail)
        return SendResult(True, provider_id=f"id{len(self.sent)}")


class Notices(list):
    """The bot side: records (chat, text); chats in `blocked` answer 403 as if Start was never pressed."""

    def __init__(self) -> None:
        super().__init__()
        self.blocked: set[int] = set()

    def __call__(self, chat: int, text: str) -> str:
        if chat in self.blocked:
            return "blocked"
        self.append((chat, text))
        return "delivered"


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
        mail_members=lambda user_id: Membership(True), mail_sender=resend, mail_notifier=notices,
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


def preview(
    client: TestClient, to: str = "Ivan Testov <ivan@example.com>", mode: str = "send",
    files: list[tuple[str, bytes]] | None = None, **fields,
):
    data = {"to": to, "subject": "Новости по выплате", "body": "Здравствуйте, {{name}}: новости.",
            "mode": mode, "csrf": csrf(client), **fields}
    upload = [("attachments", (name, content)) for name, content in files or []]
    return client.post(
        "/pochta/compose", data=data, files=upload or None, headers=ORIGIN, follow_redirects=False
    )


def draft_path(client: TestClient, **kwargs) -> str:
    return preview(client, **kwargs).headers["location"]


def send(client: TestClient, path: str, **fields):
    return client.post(f"{path}/send", data={"csrf": csrf(client), **fields}, headers=ORIGIN)


OWN = "me@example.com"
MANY = ", ".join(f"u{n}@example.com" for n in range(6))


def confirm_link(resend: Resend) -> str:
    """Takes the confirmation letter out of the sent list, so tests count only real letters."""
    letter = resend.sent.pop()
    return re.search(r"https://alta\.smolevich\.com(\S+)", letter.text).group(1)


def set_own_address(client: TestClient, email: str = OWN) -> None:
    client.post("/pochta/me/test-email", data={"test_email": email, "csrf": csrf(client)}, headers=ORIGIN)
    client.get(confirm_link(client.app.state.mail.sender))


def send_test_to_self(client: TestClient, path: str):
    return client.post(f"{path}/test", data={"csrf": csrf(client)}, headers=ORIGIN)


def approve_test(client: TestClient, path: str):
    return client.post(f"{path}/test-ok", data={"csrf": csrf(client)}, headers=ORIGIN)


def draft_tested_only(client: TestClient, **kwargs) -> str:
    """The test reached the author, who has not yet said it looks right."""
    set_own_address(client)
    path = draft_path(client, **kwargs)
    send_test_to_self(client, path)
    return path


def draft_after_test(client: TestClient, **kwargs) -> str:
    path = draft_tested_only(client, **kwargs)
    approve_test(client, path)
    return path


def real_letters(resend: Resend) -> list[str]:
    return [mail.to for mail in resend.sent if mail.to != OWN]


def template_fields(client: TestClient, lang: str) -> dict[str, str]:
    page = client.get(f"/pochta/template?lang={lang}").text
    form = page.split('action="/pochta/template"', 1)[1].split("</form>", 1)[0]
    found = re.findall(r'name="([a-z_]+)"[^>]*value="([^"]*)"', form)
    return {key: html.unescape(value) for key, value in found}


def edit_template(client: TestClient, lang: str, **changes: str):
    data = {**template_fields(client, lang), **changes, "csrf": csrf(client)}
    return client.post("/pochta/template", data=data, headers=ORIGIN, follow_redirects=False)


def restore_template(
    client: TestClient, version: int, lang: str = "sr", token: str = "", headers: dict | None = None,
):
    data = {"csrf": token or csrf(client), "lang": lang}
    path = f"/pochta/template/{version}/restore"
    headers = ORIGIN if headers is None else headers
    return client.post(path, data=data, headers=headers, follow_redirects=False)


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
    page = sender.get(draft_path(sender, body="Novosti.")).text
    assert "Dobar dan, Ivan Testov," in page


def test_preview_frame_is_sandboxed(sender) -> None:
    assert "<iframe class=\"frame\" sandbox" in sender.get(draft_path(sender)).text


def test_markup_in_the_body_does_not_reach_the_admin_page(sender) -> None:
    page = sender.get(draft_path(sender, body="<script>alert(1)</script>")).text
    assert "<script>alert" not in page


def test_send_from_preview_delivers_one_letter_per_recipient(sender, resend) -> None:
    send(sender, draft_after_test(sender, to="a@example.com, b@example.com"), count="2")
    assert sorted(real_letters(resend)) == ["a@example.com", "b@example.com"]


def test_russian_signature(sender, resend) -> None:
    send(sender, draft_path(sender, signature_lang="ru"))
    text = resend.sent[0].text
    expected = "С уважением,\nГруппа кредиторов ALTA BANKA A.D. BEOGRAD – U STEČAJU\nГруппа кредиторов,"
    assert expected in text


SERBIAN_SIGNATURE = "Група поверилаца ALTA BANKE A.D. BEOGRAD – U STEČAJU"
SERBIAN_ABOUT = "Група поверилаца која међусобно сарађује у вези са питањима стечајног поступка ALTA банке."


def test_letter_is_signed_in_serbian_by_default(sender, resend) -> None:
    """Regression: a press release to Serbian media went out signed only in Russian."""
    send(sender, draft_path(sender))
    letter = resend.sent[0]
    signed = [part in letter.text for part in ("S poštovanjem,", SERBIAN_SIGNATURE, SERBIAN_ABOUT, "Sajt: https://")]
    assert (signed, "Группа кредиторов" in letter.html + letter.text) == ([True] * 4, False)


def test_serbian_signature_keeps_the_reply_address_and_links(sender, resend) -> None:
    send(sender, draft_path(sender))
    html = resend.sent[0].html
    assert all(part in html for part in ("mailto:contact@", "https://t.me/altabank_closed", ">Kanal</a>"))


def test_letter_is_sent_under_the_name_in_the_chosen_language(sender, resend) -> None:
    send(sender, draft_path(sender, signature_lang="en"))
    assert resend.sent[0].sender_name == "Group of creditors of ALTA BANKA A.D. BEOGRAD – U STEČAJU"


def test_english_signature(sender, resend) -> None:
    send(sender, draft_path(sender, signature_lang="en"))
    expected = (
        "Kind regards,\nGroup of creditors of ALTA BANKA A.D. BEOGRAD – U STEČAJU\n"
        "A group of creditors cooperating on matters of the ALTA Bank bankruptcy proceedings."
    )
    assert expected in resend.sent[0].text


def test_unknown_signature_language_falls_back_to_serbian(sender, resend) -> None:
    send(sender, draft_path(sender, signature_lang="xx"))
    assert SERBIAN_SIGNATURE in resend.sent[0].text


def test_compose_form_offers_the_signature_language_with_serbian_chosen(sender) -> None:
    page = sender.get("/pochta/compose").text
    checked = re.findall(r'name="signature_lang" value="([a-z]+)"( checked)?', page)
    assert checked == [("sr", " checked"), ("ru", ""), ("en", "")]


def test_compose_form_shows_the_full_signature_of_each_language(sender) -> None:
    page = sender.get("/pochta/compose").text
    blocks = dict(re.findall(r'data-sign="([a-z]+)"[^>]*>(.*?)</div>', page))
    assert (sorted(blocks), SERBIAN_SIGNATURE in blocks["sr"], SERBIAN_ABOUT in blocks["sr"]) == (
        ["en", "ru", "sr"], True, True
    )


def test_draft_page_shows_the_signature_that_will_go_out(sender) -> None:
    page = sender.get(draft_path(sender)).text
    assert all(part in page for part in ("по-сербски", SERBIAN_SIGNATURE, SERBIAN_ABOUT))


def test_live_preview_shows_the_chosen_signature(sender) -> None:
    data = {"subject": "Тема", "body": "Текст", "signature_lang": "en", "csrf": csrf(sender)}
    frame = sender.post("/pochta/compose/preview", data=data, headers=ORIGIN).text
    assert "Group of creditors of ALTA BANKA" in frame


def test_test_to_self_carries_the_same_signature(sender, resend) -> None:
    set_own_address(sender)
    send_test_to_self(sender, draft_path(sender, to=MANY, signature_lang="en"))
    assert "Kind regards," in resend.sent[-1].text


def test_test_signed_in_another_language_does_not_clear_the_mailing(sender, resend) -> None:
    draft_after_test(sender, to=MANY, signature_lang="ru")
    send(sender, draft_path(sender, to=MANY), count="6")
    assert real_letters(resend) == []


def test_history_keeps_the_signature_language(owner, resend) -> None:
    path = draft_path(owner, signature_lang="en")
    send(owner, path)
    pages = (owner.get(path).text, owner.get("/pochta/sent").text)
    assert ("по-английски" in pages[0], "подпись EN" in pages[1]) == (True, True)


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


def test_sender_can_mail_more_than_five_after_a_confirmed_test(sender, resend) -> None:
    send(sender, draft_after_test(sender, to=MANY), count="6")
    assert len(real_letters(resend)) == 6


def test_replier_cannot_mail_more_than_five(client, clock, resend) -> None:
    as_member(client, clock, "replier")
    assert preview(client, to=MANY).status_code == 403


PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def test_attachment_goes_out_with_the_letter(sender, resend) -> None:
    send(sender, draft_path(sender, files=[("press-release.pdf", PDF)]))
    [attached] = resend.sent[0].attachments
    assert (attached.name, attached.data) == ("press-release.pdf", PDF)


def test_sent_history_names_the_attachment(owner, resend) -> None:
    send(owner, draft_path(owner, files=[("press-release.pdf", PDF)]))
    assert "press-release.pdf" in owner.get("/pochta/sent").text


def test_draft_page_lists_the_attachment_before_sending(sender) -> None:
    assert "press-release.pdf" in sender.get(draft_path(sender, files=[("press-release.pdf", PDF)])).text


def test_file_of_another_type_is_refused(sender, resend) -> None:
    response = preview(sender, files=[("run.pdf", b"MZ\x90\x00 not a pdf")])
    assert (response.status_code, "только PDF, DOCX, JPG и PNG" in response.text) == (400, True)


def test_attachments_over_the_size_cap_are_refused(sender) -> None:
    big = PDF + b"0" * mail_files.TOTAL_MAX
    assert preview(sender, files=[("big.pdf", big)]).status_code == 400


def test_file_missing_on_disk_fails_the_letter_instead_of_hanging(sender, resend) -> None:
    path = draft_path(sender, files=[("press-release.pdf", PDF)])
    for stored in sender.app.state.mail.store.outgoing_dir.iterdir():
        stored.unlink()
    send(sender, path)
    assert (resend.sent, "Не отправилось" in sender.get(path).text) == ([], True)


def test_test_to_self_carries_the_attachment(sender, resend) -> None:
    set_own_address(sender)
    send_test_to_self(sender, draft_path(sender, to=MANY, files=[("press-release.pdf", PDF)]))
    assert [item.name for item in resend.sent[-1].attachments] == ["press-release.pdf"]


def test_adding_a_file_after_the_test_needs_a_new_test(sender, resend) -> None:
    draft_after_test(sender, to=MANY)
    send(sender, draft_path(sender, to=MANY, files=[("press-release.pdf", PDF)]), count="6")
    assert real_letters(resend) == []


def test_mass_send_with_attachment_after_a_confirmed_test(sender, resend) -> None:
    path = draft_after_test(sender, to=MANY, files=[("press-release.pdf", PDF)])
    send(sender, path, count="6")
    letters = [mail for mail in resend.sent if mail.to != OWN]
    assert {item.attachments[0].name for item in letters} == {"press-release.pdf"}


def test_mass_send_without_a_test_is_blocked(owner, resend) -> None:
    set_own_address(owner)
    send(owner, draft_path(owner, to=MANY), count="6")
    assert resend.sent == []


def test_mass_send_after_editing_the_tested_letter_is_blocked(owner, resend) -> None:
    draft_after_test(owner, to=MANY)
    send(owner, draft_path(owner, to=MANY, body="Здравствуйте, {{name}}: исправленный текст."), count="6")
    assert real_letters(resend) == []


def test_test_older_than_a_day_does_not_count(owner, resend, clock) -> None:
    path = draft_after_test(owner, to=MANY)
    clock.now += timedelta(hours=25)
    sign_in(owner, clock, OWNER_ID)
    send(owner, path, count="6")
    assert real_letters(resend) == []


def test_mass_send_without_confirming_the_test_is_blocked(owner, resend) -> None:
    send(owner, draft_tested_only(owner, to=MANY), count="6")
    assert real_letters(resend) == []


def test_two_addresses_already_need_a_confirmed_test(sender, resend) -> None:
    set_own_address(sender)
    send(sender, draft_path(sender, to="a@example.com, b@example.com"), count="2")
    assert real_letters(resend) == []


def test_two_addresses_go_out_after_a_confirmed_test(sender, resend) -> None:
    send(sender, draft_after_test(sender, to="a@example.com, b@example.com"), count="2")
    assert sorted(real_letters(resend)) == ["a@example.com", "b@example.com"]


def test_test_cannot_be_confirmed_before_it_was_sent(owner, resend) -> None:
    set_own_address(owner)
    path = draft_path(owner, to=MANY)
    approve_test(owner, path)
    send_test_to_self(owner, path)
    send(owner, path, count="6")
    assert real_letters(resend) == []


def test_edit_after_a_confirmed_test_needs_a_new_confirmation(owner, resend) -> None:
    draft_after_test(owner, to=MANY)
    edited = draft_path(owner, to=MANY, body="Здравствуйте, {{name}}: исправленный текст.")
    send_test_to_self(owner, edited)
    send(owner, edited, count="6")
    assert real_letters(resend) == []


def test_new_test_after_confirmation_needs_confirming_again(owner, resend, clock) -> None:
    path = draft_after_test(owner, to=MANY)
    clock.now += timedelta(minutes=5)
    send_test_to_self(owner, path)
    send(owner, path, count="6")
    assert real_letters(resend) == []


def test_new_test_in_the_same_second_as_the_confirmation_needs_confirming_again(owner, resend) -> None:
    path = draft_after_test(owner, to=MANY)
    send_test_to_self(owner, path)
    send(owner, path, count="6")
    assert real_letters(resend) == []


def test_confirmation_after_the_latest_test_opens_the_send(owner, resend, clock) -> None:
    path = draft_tested_only(owner, to=MANY)
    clock.now += timedelta(minutes=2)
    approve_test(owner, path)
    send(owner, path, count="6")
    assert len(real_letters(resend)) == 6


def demote(client: TestClient, clock: Clock, role: str) -> None:
    sign_in(client, clock, OWNER_ID)
    client.post(f"/pochta/users/{MEMBER_ID}/role", data={"role": role, "csrf": csrf(client)}, headers=ORIGIN)
    sign_in(client, clock, MEMBER_ID)


@pytest.mark.parametrize("count", [2, 5])
def test_sender_demoted_after_the_confirmed_test_cannot_mass_send(sender, clock, resend, count) -> None:
    to = ", ".join(f"u{n}@example.com" for n in range(count))
    path = draft_after_test(sender, to=to)
    demote(sender, clock, "replier")
    response = send(sender, path, count=str(count))
    assert (response.status_code, real_letters(resend)) == (403, [])


def incoming_from(client: TestClient, clock: Clock, email: str) -> int:
    letter = Incoming(f"<q@{email}>", email, "Ivan", "contact@alta.smolevich.com", "Вопрос", "", "", "",
                      "Когда выплата?", "")
    return client.app.state.mail.store.add_incoming(letter, clock.now)


def test_demoted_sender_still_answers_incoming_mail(sender, clock, resend) -> None:
    inbox_id = incoming_from(sender, clock, "ivan@example.com")
    path = draft_path(sender, to="", inbound_id=str(inbox_id))
    demote(sender, clock, "replier")
    send(sender, path)
    assert real_letters(resend) == ["ivan@example.com"]


def test_demoted_sender_cannot_send_a_plain_letter_to_one_address(sender, clock, resend) -> None:
    path = draft_path(sender, to="ivan@example.com")
    demote(sender, clock, "replier")
    response = send(sender, path)
    assert (response.status_code, real_letters(resend)) == (403, [])


def test_demoted_sender_sees_no_send_button_on_a_plain_letter(sender, clock) -> None:
    path = draft_path(sender, to="ivan@example.com")
    demote(sender, clock, "replier")
    assert f'action="{path}/send"' not in sender.get(path).text


def test_template_change_after_a_confirmed_test_blocks_the_send(owner, resend) -> None:
    path = draft_after_test(owner, to=MANY, signature_lang="ru")
    edit_template(owner, "ru", link_site="https://example.com")
    send(owner, path, count="6")
    assert real_letters(resend) == []


def test_confirmation_screen_needs_the_test_confirmed(owner) -> None:
    page = owner.get(f"{draft_tested_only(owner, to=MANY)}/confirm", follow_redirects=False)
    assert "problem=untested" in page.headers["location"]


def test_preview_offers_to_confirm_the_test_once_it_went_out(owner) -> None:
    page = owner.get(draft_tested_only(owner, to=MANY)).text
    assert "Письмо пришло, всё в порядке" in page


def test_mass_send_goes_out_after_test_and_typed_count(owner, resend) -> None:
    send(owner, draft_after_test(owner, to=MANY), count="6")
    assert len(real_letters(resend)) == 6


def test_mass_send_with_a_wrong_count_is_blocked(owner, resend) -> None:
    send(owner, draft_after_test(owner, to=MANY), count="5")
    assert real_letters(resend) == []


def test_test_of_a_mass_draft_goes_only_to_own_address(owner, resend) -> None:
    draft_after_test(owner, to=MANY)
    assert [mail.to for mail in resend.sent] == [OWN]


def test_confirmation_screen_needs_a_test_first(owner) -> None:
    set_own_address(owner)
    page = owner.get(f"{draft_path(owner, to=MANY)}/confirm", follow_redirects=False)
    assert "problem=untested" in page.headers["location"]


def test_confirmation_screen_shows_three_letters(owner) -> None:
    page = owner.get(f"{draft_after_test(owner, to=MANY)}/confirm").text
    assert page.count("<iframe") == 3


def test_confirmation_screen_shows_the_daily_headroom(owner) -> None:
    page = owner.get(f"{draft_after_test(owner, to=MANY)}/confirm").text
    assert "ещё можно всему разделу сегодня (из 90)" in page


def test_single_letter_needs_no_test(sender, resend) -> None:
    send(sender, draft_path(sender))
    assert [mail.to for mail in resend.sent] == ["ivan@example.com"]


def test_mass_send_notifies_owner_and_mass_senders(client, clock, resend, notices) -> None:
    as_member(client, clock, "sender")
    sign_in(client, clock, OWNER_ID)
    send(client, draft_after_test(client, to=MANY), count="6")
    assert sorted(chat for chat, _ in notices) == [OWNER_ID, MEMBER_ID]


def test_notice_carries_counts_initiator_and_journal_link(owner, resend, notices) -> None:
    resend.fail_for = {"u3@example.com"}
    send(owner, draft_after_test(owner, to=MANY), count="6")
    text = notices[-1][1]
    parts = ("6 адресов", "ушло 5", "ошибок 1", f"User{OWNER_ID}", "/pochta/journal/")
    assert all(part in text for part in parts)


def test_single_send_sends_no_notice(sender, notices) -> None:
    send(sender, draft_path(sender))
    assert notices == []


def test_large_mass_send_also_notifies_on_start(owner, notices) -> None:
    global_cap(owner, 200)
    page = owner.get("/pochta/settings").text
    fields = dict(re.findall(r'name="([a-z_]+)"[^>]*value="([^"]*)"', page))
    limits = {"per_user_day": "200", "per_user_hour": "200"}
    owner.post("/pochta/settings", data={**fields, **limits}, headers=ORIGIN)
    many = ", ".join(f"u{n}@example.com" for n in range(50))
    send(owner, draft_after_test(owner, to=many), count="50")
    assert [text.startswith("📨 Началась") for _, text in notices] == [True, False]


def test_bot_403_does_not_break_the_send(client, clock, resend, notices) -> None:
    as_member(client, clock, "sender")
    notices.blocked.add(MEMBER_ID)
    sign_in(client, clock, OWNER_ID)
    send(client, draft_after_test(client, to=MANY), count="6")
    assert len(real_letters(resend)) == 6


def test_bot_403_asks_the_person_to_press_start(client, clock, notices) -> None:
    as_member(client, clock, "sender")
    notices.blocked.add(MEMBER_ID)
    sign_in(client, clock, OWNER_ID)
    send(client, draft_after_test(client, to=MANY), count="6")
    sign_in(client, clock, MEMBER_ID)
    assert "нажмите Start в @alta_test_bot" in client.get("/pochta/").text


def test_dry_run_sends_no_letters(owner, resend) -> None:
    send(owner, draft_after_test(owner, to=MANY), count="6", dry_run="1")
    assert real_letters(resend) == []


def test_dry_run_notifies_only_its_initiator(client, clock, notices) -> None:
    as_member(client, clock, "sender")
    sign_in(client, clock, OWNER_ID)
    send(client, draft_after_test(client, to=MANY), count="6", dry_run="1")
    assert [chat for chat, _ in notices] == [OWNER_ID]


def test_journal_entry_from_the_notice_opens_for_a_mass_sender(client, clock, resend, notices) -> None:
    as_member(client, clock, "sender")
    sign_in(client, clock, OWNER_ID)
    send(client, draft_after_test(client, to=MANY), count="6")
    link = notices[-1][1].rsplit(" ", 1)[1].removeprefix("https://alta.smolevich.com")
    sign_in(client, clock, MEMBER_ID)
    assert "u5@example.com" in client.get(link).text


def global_cap(owner: TestClient, value: int) -> None:
    page = owner.get("/pochta/settings").text
    fields = dict(re.findall(r'name="([a-z_]+)"[^>]*value="([^"]*)"', page))
    owner.post("/pochta/settings", data={**fields, "global_day": str(value)}, headers=ORIGIN)


def test_global_cap_stops_the_send(owner, resend) -> None:
    global_cap(owner, 1)
    send(owner, draft_after_test(owner, to="a@example.com, b@example.com"), count="2")
    assert real_letters(resend) == []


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
    set_own_address(sender, "me@example.com")
    send(sender, draft_path(sender, to="someone@example.com", mode="test"))
    assert [mail.to for mail in resend.sent] == ["me@example.com"]


def propose_address(client: TestClient, email: str) -> None:
    client.post("/pochta/me/test-email", data={"test_email": email, "csrf": csrf(client)}, headers=ORIGIN)


# Regression (PP-1455): any address could be saved as «own», so «тест себе» sent any text anywhere.
def test_unconfirmed_address_gets_no_test(sender, resend) -> None:
    propose_address(sender, "victim@example.com")
    resend.sent.clear()
    send_test_to_self(sender, draft_path(sender))
    assert resend.sent == []


def test_new_address_gets_only_the_fixed_confirmation_letter(sender, resend) -> None:
    propose_address(sender, "victim@example.com")
    letter = resend.sent[-1]
    assert (letter.to, letter.subject) == ("victim@example.com", "Подтвердите адрес для тестов")


def test_unconfirmed_change_keeps_tests_on_the_confirmed_address(sender, resend) -> None:
    set_own_address(sender)
    propose_address(sender, "victim@example.com")
    resend.sent.clear()
    send_test_to_self(sender, draft_path(sender))
    assert [mail.to for mail in resend.sent] == [OWN]


def test_confirmation_link_works_only_for_the_admin_who_asked(client, clock, resend) -> None:
    as_member(client, clock, "replier")
    propose_address(client, "victim@example.com")
    link = confirm_link(resend)
    sign_in(client, clock, OWNER_ID)
    client.get(link)
    assert client.app.state.mail.store.user(OWNER_ID).get("test_email") in (None, "")


def test_wrong_confirmation_token_is_refused(sender, resend) -> None:
    propose_address(sender, "victim@example.com")
    response = sender.get("/pochta/me/test-email/confirm/wrong", follow_redirects=False)
    assert response.headers["location"].endswith("problem=confirm")


def test_member_cannot_change_section_settings(sender) -> None:
    data = {"global_day": "1000", "csrf": csrf(sender)}
    response = sender.post("/pochta/settings", data=data, headers=ORIGIN)
    assert response.status_code == 403


def test_member_settings_page_hides_section_settings(sender) -> None:
    assert 'name="global_day"' not in sender.get("/pochta/settings").text


def test_member_sets_own_test_address_in_settings(sender) -> None:
    assert 'action="/pochta/me/test-email"' in sender.get("/pochta/settings").text


def test_saved_test_address_returns_to_settings(sender) -> None:
    response = sender.post(
        "/pochta/me/test-email", data={"test_email": "", "csrf": csrf(sender)}, headers=ORIGIN,
        follow_redirects=False,
    )
    assert response.headers["location"] == "/pochta/settings?saved=1"


def live(client: TestClient, **fields):
    data = {"to": "Ivan Testov <ivan@example.com>", "subject": "Новости", "body": "Текст.",
            "csrf": csrf(client), **fields}
    return client.post("/pochta/compose/preview", data=data, headers=ORIGIN)


def test_live_preview_greets_the_first_recipient(sender) -> None:
    assert "Здравствуйте, Ivan Testov!" in live(sender, signature_lang="ru").text


def test_live_preview_without_recipients_uses_the_default_greeting(sender) -> None:
    assert "Здравствуйте, уважаемый вкладчик!" in live(sender, to="", signature_lang="ru").text


def test_live_preview_of_a_serbian_letter_has_no_russian_header(sender) -> None:
    assert "вкладчики" not in live(sender, signature_lang="sr").text


def test_live_preview_without_greeting_starts_with_the_text(sender) -> None:
    assert "Dobar dan" not in live(sender, signature_lang="sr", no_greeting="1").text


def test_live_preview_sends_and_saves_nothing(sender, resend) -> None:
    live(sender)
    assert (resend.sent, sender.app.state.mail.store.draft(1)) == ([], None)


def test_live_preview_escapes_markup(sender) -> None:
    assert "<script>alert" not in live(sender, body="<script>alert(1)</script>").text


def test_live_preview_needs_the_csrf_token(sender) -> None:
    assert live(sender, csrf="forged").status_code == 403


def test_replier_gets_no_live_preview_of_a_new_letter(client, clock) -> None:
    as_member(client, clock, "replier")
    assert live(client).status_code == 403


def test_compose_page_runs_only_our_own_script(sender) -> None:
    csp = sender.get("/pochta/compose").headers["content-security-policy"]
    assert "script-src 'self';" in csp


def test_compose_page_shows_the_letter_before_typing(sender) -> None:
    assert 'data-live-frame srcdoc="' in sender.get("/pochta/compose").text


# Regression (PP-1455): the journal showed «draft: 4 · of: 1» and no address for a test sent from the
# compose form, so earlier tests to self did not say where they went.
def test_journal_names_the_address_of_a_test_sent_from_compose(sender, clock, client) -> None:
    set_own_address(sender)
    send(sender, draft_path(sender, mode="test"))
    sign_in(client, clock, OWNER_ID)
    assert OWN in client.get("/pochta/journal?kind=tests").text


def test_journal_shows_a_test_to_self_from_the_preview(owner) -> None:
    draft_after_test(owner, to=MANY)
    page = owner.get("/pochta/journal?kind=tests").text
    assert ("тест себе «Новости по выплате»" in page, OWN in page) == (True, True)


def test_journal_hides_raw_field_names(owner) -> None:
    draft_after_test(owner, to=MANY)
    assert "of_draft" not in owner.get("/pochta/journal").text


def test_journal_tests_filter_leaves_out_sign_ins(owner) -> None:
    draft_after_test(owner, to=MANY)
    assert "вход</span>" not in owner.get("/pochta/journal?kind=tests").text


def test_mailing_is_one_row_in_mailings(owner) -> None:
    send(owner, draft_after_test(owner, to=MANY), count="6")
    assert owner.get("/pochta/sent").text.count("ушло все 6") == 1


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


def test_sent_letter_greets_once_when_the_body_starts_with_a_greeting(sender, resend) -> None:
    body = "Здравствуйте, {{name}}.\n\nНовости по выплате."
    send(sender, draft_path(sender, body=body, signature_lang="ru"))
    assert resend.sent[0].text.count("Здравствуйте") == 1


SERBIAN_LETTER = "Poštovani članovi Studentske liste!\n\nNovosti o isplati."


def test_sent_serbian_letter_has_no_russian_greeting(sender, resend) -> None:
    send(sender, draft_path(sender, body="Novosti o isplati.", signature_lang="sr"))
    assert "Здравствуйте" not in resend.sent[0].html


def test_sent_serbian_letter_has_no_russian_header(sender, resend) -> None:
    send(sender, draft_path(sender, body="Novosti o isplati.", signature_lang="sr"))
    assert "вкладчики" not in resend.sent[0].html


def test_sent_letter_with_its_own_salutation_is_not_greeted_twice(sender, resend) -> None:
    send(sender, draft_path(sender, body=SERBIAN_LETTER, signature_lang="sr"))
    assert "Dobar dan" not in resend.sent[0].text


def test_sent_letter_with_the_greeting_switched_off_has_none(sender, resend) -> None:
    send(sender, draft_path(sender, body="Novosti o isplati.", signature_lang="sr", no_greeting="1"))
    assert resend.sent[0].text.startswith("Novosti o isplati.")


def test_preview_says_the_own_salutation_replaces_the_greeting(sender) -> None:
    page = sender.get(draft_path(sender, body=SERBIAN_LETTER)).text
    assert "Текст начинается с вашего обращения" in page


def owners_sent_letter(client: TestClient, clock: Clock) -> str:
    sign_in(client, clock, OWNER_ID)
    path = draft_path(client, subject="Письмо владельца")
    send(client, path)
    return path


def test_owner_sees_mailings(client, clock) -> None:
    owners_sent_letter(client, clock)
    assert "Письмо владельца" in client.get("/pochta/sent").text


def test_mass_sender_sees_mailings_of_others(client, clock) -> None:
    owners_sent_letter(client, clock)
    as_member(client, clock, "sender")
    assert "Письмо владельца" in client.get("/pochta/sent").text


def test_mass_sender_has_mailings_in_the_menu(sender) -> None:
    assert 'href="/pochta/sent"' in sender.get("/pochta/").text


def test_mass_sender_opens_a_mailing_of_others(client, clock) -> None:
    path = owners_sent_letter(client, clock)
    as_member(client, clock, "sender")
    assert client.get(path).status_code == 200


def test_mailing_of_others_offers_no_actions_to_a_mass_sender(client, clock) -> None:
    path = owners_sent_letter(client, clock)
    as_member(client, clock, "sender")
    assert f'action="{path}/' not in client.get(path).text


def test_mailing_of_others_cannot_be_sent_again_by_a_mass_sender(client, clock, resend) -> None:
    path = owners_sent_letter(client, clock)
    as_member(client, clock, "sender")
    send(client, path)
    assert len(resend.sent) == 1


def test_unsent_draft_of_others_stays_closed_to_a_mass_sender(client, clock) -> None:
    sign_in(client, clock, OWNER_ID)
    path = draft_path(client)
    as_member(client, clock, "sender")
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("role", ["replier", "reader"])
def test_mailings_are_denied_without_the_right_to_mass_mail(client, clock, role) -> None:
    as_member(client, clock, role)
    assert client.get("/pochta/sent").status_code == 403


@pytest.mark.parametrize("role", ["replier", "reader"])
def test_mailings_are_not_in_the_menu_without_the_right_to_mass_mail(client, clock, role) -> None:
    as_member(client, clock, role)
    assert 'href="/pochta/sent"' not in client.get("/pochta/").text


def test_mailing_of_others_stays_closed_to_a_replier(client, clock) -> None:
    path = owners_sent_letter(client, clock)
    as_member(client, clock, "replier")
    assert client.get(path).status_code == 404


def test_journal_stays_owner_only_for_a_mass_sender(sender) -> None:
    assert sender.get("/pochta/journal").status_code == 403


def test_mailings_page_has_no_journal_links(client, clock) -> None:
    owners_sent_letter(client, clock)
    as_member(client, clock, "sender")
    assert "/pochta/journal" not in client.get("/pochta/sent").text


OTHER_PDF = b"%PDF-1.4\n% second\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
TWO_FILES = [("press-release.pdf", PDF), ("decision.pdf", OTHER_PDF)]


def test_two_attachments_both_go_out_with_the_letter(sender, resend) -> None:
    send(sender, draft_path(sender, files=TWO_FILES))
    assert [item.name for item in resend.sent[0].attachments] == ["press-release.pdf", "decision.pdf"]


def test_test_to_self_carries_every_attachment(sender, resend) -> None:
    set_own_address(sender)
    send_test_to_self(sender, draft_path(sender, to=MANY, files=TWO_FILES))
    assert [item.name for item in resend.sent[-1].attachments] == ["press-release.pdf", "decision.pdf"]


def test_mass_send_carries_every_attachment(sender, resend) -> None:
    send(sender, draft_after_test(sender, to=MANY, files=TWO_FILES), count="6")
    letters = [mail for mail in resend.sent if mail.to != OWN]
    assert {tuple(item.name for item in mail.attachments) for mail in letters} == {
        ("press-release.pdf", "decision.pdf")
    }


def test_edited_template_goes_into_the_next_letter(owner, resend) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    send(owner, draft_path(owner, body="Novosti.", signature_lang="sr"))
    assert "ALTA — poverioci" in resend.sent[-1].html


def test_edited_group_name_becomes_the_sender_name(owner, resend) -> None:
    edit_template(owner, "en", name="ALTA creditors group")
    send(owner, draft_path(owner, body="News.", signature_lang="en"))
    assert resend.sent[-1].sender_name == "ALTA creditors group"


def test_editing_one_language_leaves_the_others(owner, resend) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    send(owner, draft_path(owner, signature_lang="ru"))
    assert "ALTA — вкладчики" in resend.sent[-1].html


def test_rollback_brings_back_the_earlier_texts(owner, resend) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    restore_template(owner, 1)
    send(owner, draft_path(owner, body="Novosti.", signature_lang="sr"))
    assert "ALTA — štediše" in resend.sent[-1].html


def test_rollback_in_one_tab_keeps_the_other_languages(owner) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    edit_template(owner, "en", header="ALTA — creditors")
    restore_template(owner, 1, lang="sr")
    texts = owner.app.state.mail.store.template()
    assert (texts["sr"]["header"], texts["en"]["header"]) == ("ALTA — štediše", "ALTA — creditors")


def test_rollback_of_a_missing_version_is_not_found(owner) -> None:
    assert restore_template(owner, 99).status_code == 404


def test_template_save_without_csrf_token_is_refused(owner) -> None:
    data = {**template_fields(owner, "sr"), "header": "X", "csrf": "forged"}
    response = owner.post("/pochta/template", data=data, headers=ORIGIN, follow_redirects=False)
    assert (response.status_code, len(owner.app.state.mail.store.template_versions())) == (403, 1)


def test_template_save_from_another_site_is_refused(owner) -> None:
    data = {**template_fields(owner, "sr"), "header": "X", "csrf": csrf(owner)}
    headers = {"Origin": "https://evil.example"}
    response = owner.post("/pochta/template", data=data, headers=headers, follow_redirects=False)
    assert (response.status_code, len(owner.app.state.mail.store.template_versions())) == (403, 1)


def test_rollback_without_csrf_token_is_refused(owner) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    assert restore_template(owner, 1, token="forged").status_code == 403


def test_rollback_from_another_site_is_refused(owner) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    assert restore_template(owner, 1, headers={"Origin": "https://evil.example"}).status_code == 403


def test_rollback_adds_a_version_and_keeps_the_history(owner) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    restore_template(owner, 1)
    page = owner.get("/pochta/template").text
    assert ("Версия 3" in page, "вернул(а) версию 1" in page, "Версия 2" in page) == (True, True, True)


def test_history_shows_who_changed_what(owner) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    page = owner.get("/pochta/template").text
    assert f"User{OWNER_ID}" in page and "<del>ALTA — štediše</del> → <ins>ALTA — poverioci</ins>" in page


def test_history_starts_with_the_texts_from_the_code(owner) -> None:
    assert "исходные тексты из кода" in owner.get("/pochta/template").text


def test_saving_an_unchanged_template_adds_no_version(owner) -> None:
    edit_template(owner, "sr")
    assert len(owner.app.state.mail.store.template_versions()) == 1


def test_template_link_must_be_https(owner) -> None:
    response = edit_template(owner, "ru", link_site="http://alta.smolevich.com")
    assert (response.status_code, len(owner.app.state.mail.store.template_versions())) == (400, 1)


def test_markup_in_the_template_is_escaped_in_the_letter(owner, resend) -> None:
    edit_template(owner, "sr", header="<b>ALTA</b>")
    send(owner, draft_path(owner, body="Novosti.", signature_lang="sr"))
    assert "<b>ALTA</b>" not in resend.sent[-1].html


def test_greeting_with_stray_braces_still_sends(owner, resend) -> None:
    edit_template(owner, "en", greeting_named="Dear {name} {friend},")
    send(owner, draft_path(owner, body="News.", signature_lang="en"))
    assert "Dear Ivan Testov {friend}," in resend.sent[-1].text


def test_sender_sees_the_template_but_cannot_edit_it(sender) -> None:
    data = {"lang": "sr", "header": "X", "csrf": csrf(sender)}
    response = sender.post("/pochta/template", data=data, headers=ORIGIN)
    assert (response.status_code, len(sender.app.state.mail.store.template_versions())) == (403, 1)


def test_sender_cannot_roll_back(owner, client, clock) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    as_member(client, clock, "sender")
    assert restore_template(client, 1).status_code == 403


def test_sender_page_has_no_edit_form(sender) -> None:
    page = sender.get("/pochta/template").text
    assert ("ALTA — štediše" in page, 'action="/pochta/template"' in page) == (True, False)


def test_reader_cannot_open_the_template(client, clock) -> None:
    sign_in(client, clock, MEMBER_ID)
    assert client.get("/pochta/template").status_code == 403


def test_template_edit_is_in_the_journal(owner) -> None:
    edit_template(owner, "sr", header="ALTA — poverioci")
    assert "изменил шаблон письма SR" in owner.get("/pochta/journal").text
