import io
import json
import urllib.request
import zipfile

from PIL import Image

from alta_feedback import mail_send
from alta_feedback.mail_files import TOTAL_MAX, Attachment, check_attachments, clean_name, kind_of
from alta_feedback.mail_send import Outgoing, ResendSender

PDF = b"%PDF-1.4\n%%EOF\n"


def image_bytes(fmt: str, **save) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, format=fmt, **save)
    return out.getvalue()


PNG = image_bytes("PNG")


def docx_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    return buffer.getvalue()


def test_docx_is_recognised_by_content() -> None:
    assert kind_of(docx_bytes()) == "docx"


def test_other_zip_is_not_a_docx() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("payload.exe", "MZ")
    assert kind_of(buffer.getvalue()) is None


def test_name_gets_the_extension_of_the_real_type() -> None:
    assert clean_name("photo.pdf", "png") == "photo.pdf.png"


def test_name_loses_its_path() -> None:
    assert clean_name("C:\\Users\\lina\\релиз.pdf", "pdf") == "релиз.pdf"


def test_jpeg_extension_is_normalised() -> None:
    assert clean_name("scan.JPEG", "jpg") == "scan.jpg"


def test_name_loses_bidi_controls() -> None:
    assert "\u202e" not in clean_name("release\u202efdp.exe.pdf", "pdf")


def test_photo_goes_out_without_exif() -> None:
    exif = Image.Exif()
    exif[0x010F] = "PhonemakerGPS"
    [photo], _ = check_attachments([("p.jpg", image_bytes("JPEG", exif=exif.tobytes()))])
    assert b"PhonemakerGPS" not in photo.data


def test_broken_image_is_refused() -> None:
    assert check_attachments([("p.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)])[1]


def test_more_than_five_files_are_refused() -> None:
    assert check_attachments([(f"{n}.pdf", PDF) for n in range(6)])[1]


def test_total_size_over_the_cap_is_refused() -> None:
    half = PDF + b"0" * (TOTAL_MAX // 2)
    assert check_attachments([("a.pdf", half), ("b.pdf", half)])[1]


def test_allowed_files_pass() -> None:
    files, errors = check_attachments([("a.pdf", PDF), ("b.png", PNG), ("c.docx", docx_bytes())])
    assert ([item.content_type.split("/")[0] for item in files], errors) == (
        ["application", "image", "application"], []
    )


def test_resend_gets_the_file_base64_encoded(monkeypatch) -> None:
    sent = {}

    def urlopen(request, timeout):
        sent.update(json.loads(request.data))
        return io.BytesIO(b'{"id": "x"}')

    monkeypatch.setattr(mail_send.urllib.request, "urlopen", urlopen)
    attached = (Attachment("r.pdf", "application/pdf", PDF),)
    ResendSender("key")(Outgoing("ALTA", "a@example.com", "s", "<p>h</p>", "t", "k", {}, attached))
    expected = {"filename": "r.pdf", "content": "JVBERi0xLjQKJSVFT0YK", "content_type": "application/pdf"}
    assert sent["attachments"] == [expected]


def test_rate_limited_send_is_retried_once(monkeypatch) -> None:
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        if len(calls) == 1:
            raise urllib.error.HTTPError("u", 429, "x", {"retry-after": "0"}, io.BytesIO(b"{}"))
        return io.BytesIO(b'{"id": "x"}')

    monkeypatch.setattr(mail_send.urllib.request, "urlopen", urlopen)
    result = ResendSender("key")(Outgoing("ALTA", "a@example.com", "s", "h", "t", "k"))
    assert (result.ok, len(calls)) == (True, 2)
