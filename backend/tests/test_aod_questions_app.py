import html
import re

import pytest
from starlette.testclient import TestClient

from alta_feedback.main import create_app
from alta_feedback.pow import Challenge, encode_payload, solve

TOKEN = "admin-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PAGE = "/voprosy-aod/"
QUESTION = "Когда AOD ответит на рекламацию, поданную 20 ноября?"


@pytest.fixture
def client(tmp_path) -> TestClient:
    return TestClient(create_app(data_dir=tmp_path, admin_token=TOKEN, ip_salt="salt", pow_max_number=50))


def solved_pow(client: TestClient, path: str = PAGE) -> str:
    page = client.get(path).text

    def attr(name: str) -> str:
        return html.unescape(re.search(rf'data-{name}="([^"]*)"', page).group(1))

    challenge = Challenge(
        attr("algorithm"), attr("challenge"), attr("salt"), attr("signature"), int(attr("maxnumber"))
    )
    return encode_payload(challenge, solve(challenge))


def ask(client: TestClient, ip: str = "203.0.113.5", path: str = PAGE, altcha: str | None = None, **fields):
    data = {
        "altcha": solved_pow(client, path) if altcha is None else altcha,
        "topic": "payout",
        "question": QUESTION,
        "email": "reader@example.com",
        **fields,
    }
    return client.post(path, data=data, headers={"CF-Connecting-IP": ip}, follow_redirects=False)


def admin_items(client: TestClient, **params) -> list[dict]:
    return client.get("/admin/proposals/aod", params=params, headers=AUTH).json()["items"]


def test_question_is_accepted_and_thanks_the_author(client) -> None:
    location = ask(client).headers["location"]
    assert location == "/voprosy-aod/?sent=1"
    assert "попадёт в недельный свод" in client.get(location).text


def test_moderator_sees_question_topic_email_and_form_language(client) -> None:
    ask(client, path="/en/voprosy-aod/")
    item = admin_items(client)[0]
    assert (item["topic"], item["question"], item["email"], item["lang"], item["status"]) == (
        "payout", QUESTION, "reader@example.com", "en", "new",
    )


def test_question_without_email_is_accepted(client) -> None:
    assert ask(client, email="").status_code == 303


def test_empty_question_is_rejected_and_not_stored(client) -> None:
    assert ask(client, question="   \n  ").status_code == 400
    assert admin_items(client) == []


def test_question_over_1500_characters_is_rejected_and_not_stored(client) -> None:
    response = ask(client, question="я" * 1501)
    assert response.status_code == 400 and "длиннее 1500 знаков" in response.text
    assert admin_items(client) == []


def test_question_of_exactly_1500_characters_is_accepted(client) -> None:
    assert ask(client, question="я" * 1500).status_code == 303


def test_unknown_topic_is_rejected(client) -> None:
    assert ask(client, topic="politics").status_code == 400


def test_malformed_email_is_rejected(client) -> None:
    assert ask(client, email="not an email").status_code == 400


def test_rejected_form_keeps_what_was_typed(client) -> None:
    assert QUESTION in ask(client, topic="").text


def test_personal_numbers_are_erased_from_question(client) -> None:
    ask(client, question="Мой JMBG 0101990710011, счёт 160-0000000012345-67, что делать?")
    stored = admin_items(client)[0]["question"]
    assert "0101990710011" not in stored and "0000000012345" not in stored


def test_honeypot_submission_is_not_stored(client) -> None:
    ask(client, website="http://spam.example")
    assert admin_items(client) == []


def test_question_without_bot_check_is_rejected_and_not_stored(client) -> None:
    assert ask(client, altcha="").status_code == 400
    assert admin_items(client) == []


def test_sixth_question_in_hour_is_limited(client) -> None:
    codes = [ask(client).status_code for _ in range(6)]
    assert codes == [303] * 5 + [429]


def test_stored_ip_is_hashed_not_raw(client) -> None:
    ask(client, ip="198.51.100.77")
    assert "198.51.100.77" not in str(admin_items(client))


@pytest.mark.parametrize(
    ("path", "title"),
    [("/voprosy-aod/", "Вопрос в AOD"), ("/en/voprosy-aod/", "A question to AOD"),
     ("/sr/voprosy-aod/", "Pitanje za AOD")],
)
def test_page_exists_in_three_languages(client, path, title) -> None:
    page = client.get(path)
    assert page.status_code == 200 and f"<h1>{title}</h1>" in page.text


def test_page_warns_not_to_write_personal_data(client) -> None:
    assert "Не пишите имя, JMBG, номера паспорта и счетов" in client.get(PAGE).text


def test_english_form_reports_errors_in_english(client) -> None:
    assert "Write your question." in ask(client, path="/en/voprosy-aod/", question="").text


def test_page_without_slash_redirects(client) -> None:
    assert client.get("/voprosy-aod", follow_redirects=False).headers["location"] == PAGE


def test_moderator_changes_status_and_comment(client) -> None:
    ask(client)
    client.post("/admin/proposals/aod/1", json={"status": "duplicate", "comment": "как №3"}, headers=AUTH)
    item = admin_items(client, status="duplicate")[0]
    assert (item["status"], item["comment"]) == ("duplicate", "как №3")


def test_unknown_status_is_rejected(client) -> None:
    ask(client)
    assert client.post("/admin/proposals/aod/1", json={"status": "done"}, headers=AUTH).status_code == 400


def test_update_of_missing_question_is_404(client) -> None:
    assert client.post("/admin/proposals/aod/9", json={"status": "test"}, headers=AUTH).status_code == 404


def test_deleted_question_disappears(client) -> None:
    ask(client)
    client.delete("/admin/proposals/aod/1", headers=AUTH)
    assert admin_items(client) == []


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/admin/proposals/aod"), ("POST", "/admin/proposals/aod/1"),
     ("DELETE", "/admin/proposals/aod/1")],
)
def test_admin_api_requires_token(client, method, path) -> None:
    ask(client)
    assert client.request(method, path, json={"status": "test"}).status_code == 401


def mark_sent(client: TestClient, item_id: int = 1, **fields):
    body = {"status": "sent", "letter_item": "3", "letter_date": "2026-12-09", **fields}
    return client.post(f"/admin/proposals/aod/{item_id}", json=body, headers=AUTH)


def export(client: TestClient, **params):
    return client.get("/admin/proposals/aod/export", params=params, headers=AUTH)


def test_sent_question_keeps_its_number_and_letter_date(client) -> None:
    ask(client)
    mark_sent(client)
    item = admin_items(client)[0]
    assert (item["status"], item["letter_item"], item["letter_date"]) == ("sent", "3", "2026-12-09")


def test_sent_without_letter_number_or_date_is_rejected(client) -> None:
    ask(client)
    assert mark_sent(client, letter_item="").status_code == 400
    assert mark_sent(client, letter_date="").status_code == 400


def test_letter_date_must_be_a_date(client) -> None:
    ask(client)
    assert mark_sent(client, letter_date="9 декабря").status_code == 400


def test_answered_needs_a_link_to_the_answer(client) -> None:
    ask(client)
    update = {"status": "answered", "answer_url": ""}
    assert client.post("/admin/proposals/aod/1", json=update, headers=AUTH).status_code == 400
    update["answer_url"] = "https://www.aod.rs/clan/altabanka/pitanja_odgovori_altabanka"
    assert client.post("/admin/proposals/aod/1", json=update, headers=AUTH).status_code == 200


def test_export_gives_every_question_with_its_mark_in_words(client) -> None:
    ask(client)
    ask(client, question="Второй вопрос")
    mark_sent(client)
    client.post("/admin/proposals/aod/2", json={"status": "spam"}, headers=AUTH)
    marks = [row["mark"] for row in export(client, format="json").json()["items"]]
    assert marks == ["вошёл в вопрос № 3 письма от 09.12.2026", "мусор"]


def test_export_never_carries_the_author_email(client) -> None:
    ask(client)
    assert "reader@example.com" not in export(client).text
    assert "reader@example.com" not in export(client, format="json").text


def test_csv_export_opens_as_a_spreadsheet_file(client) -> None:
    ask(client)
    response = export(client)
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"] and QUESTION in response.text


def test_export_requires_admin(client) -> None:
    assert client.get("/admin/proposals/aod/export").status_code == 401


def test_admin_page_offers_aod_questions(client) -> None:
    assert '<option value="aod">Вопросы в AOD</option>' in client.get("/predlozheniya/admin/").text
