import json

from alta_feedback.mail_compose import SIGNATURE_TEXTS
from alta_feedback.mail_store import MailStore
from alta_feedback.mail_template import changes, default_template, parse_form
from alta_feedback.store import Store


def form(lang: str, **edits: str) -> dict[str, str]:
    return {"lang": lang, **SIGNATURE_TEXTS[lang], **edits}


def test_first_version_is_the_texts_from_the_code(tmp_path) -> None:
    assert MailStore(Store(tmp_path / "feedback.db")).template() == default_template()


def test_first_version_keeps_what_the_old_settings_form_saved(tmp_path) -> None:
    store = Store(tmp_path / "feedback.db")
    with store.connect() as db:
        db.execute("CREATE TABLE mail_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.executemany(
            "INSERT INTO mail_settings VALUES (?, ?)",
            [
                ("link_site", json.dumps("https://example.com")),
                ("greeting_default", json.dumps("дорогой друг")),
            ],
        )
    template = MailStore(store).template()
    kept = (template["sr"]["link_site"], template["ru"]["name_default"])
    assert kept == ("https://example.com", "дорогой друг")


def test_restarting_the_service_adds_no_version(tmp_path) -> None:
    MailStore(Store(tmp_path / "feedback.db"))
    assert len(MailStore(Store(tmp_path / "feedback.db")).template_versions()) == 1


def test_form_changes_only_its_own_language() -> None:
    _, updated, _ = parse_form(form("sr", header="Novo"), default_template())
    assert (updated["sr"]["header"], updated["ru"]) == ("Novo", SIGNATURE_TEXTS["ru"])


def test_line_break_in_a_field_is_flattened() -> None:
    _, updated, _ = parse_form(form("en", name="Group\r\nBcc: x@example.com"), default_template())
    assert updated["en"]["name"] == "Group Bcc: x@example.com"


def test_empty_field_is_an_error() -> None:
    assert parse_form(form("ru", closing="  "), default_template())[2]


def test_changes_list_each_edited_field() -> None:
    _, updated, _ = parse_form(form("sr", header="Novo"), default_template())
    listed = [(change.lang, change.field, change.after) for change in changes(default_template(), updated)]
    assert listed == [("sr", "header", "Novo")]
