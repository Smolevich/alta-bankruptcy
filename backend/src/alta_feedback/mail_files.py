"""Files attached to an outgoing letter of the «Почта» section: which ones are accepted and how big.

Pure rules; the files are stored by `mail_store.py` and sent by `mail_send.py`.
"""

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from alta_feedback.safe_images import open_image
from alta_feedback.uploads import sniff

FILES_MAX = 5
# Every letter of a mailing carries the files again, and a mass send runs inside one request behind
# Cloudflare's 100-second timeout; Resend itself takes up to 40 MB after Base64.
TOTAL_MAX = 10 * 1024 * 1024
NAME_MAX = 120
TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "jpg": "image/jpeg",
    "png": "image/png",
}
EXTENSIONS = {"pdf": "pdf", "docx": "docx", "jpg": "jpg", "jpeg": "jpg", "png": "png"}
# Bidi controls too: «release\u202efdp.exe» would read as an .exe to the recipient.
UNSAFE_NAME = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|\u200e\u200f\u202a-\u202e\u2066-\u2069]+')


@dataclass(frozen=True)
class Attachment:
    name: str
    content_type: str
    data: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def is_docx(data: bytes) -> bool:
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def kind_of(data: bytes) -> str | None:
    """Type by content, not by the name or the browser's Content-Type."""
    found = sniff(data[:16])
    if found == "jpeg":
        return "jpg"
    if found in ("png", "pdf"):
        return found
    return "docx" if is_docx(data) else None


def without_metadata(data: bytes, kind: str) -> bytes | None:
    """A photo is saved again at full size, so EXIF (geotag, phone model) does not reach the press."""
    try:
        with open_image(data, kind) as img:
            img.load()
            image = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None
    out = io.BytesIO()
    if kind == "png":
        image.save(out, format="PNG", optimize=True)
    else:
        image = image if image.mode in {"RGB", "L"} else image.convert("RGB")
        image.save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue()


def clean_name(raw: str, kind: str) -> str:
    """The name the recipient sees: no path, no control characters, the extension of the real type."""
    base = UNSAFE_NAME.sub("_", raw.replace("\\", "/").rsplit("/", 1)[-1]).strip(" ._") or "file"
    stem, dot, ext = base.rpartition(".")
    if not dot or EXTENSIONS.get(ext.lower()) != kind:
        stem = base
    return f"{stem[: NAME_MAX - len(kind) - 1]}.{kind}"


def check_attachments(files: list[tuple[str, bytes]]) -> tuple[list[Attachment], list[str]]:
    """(name as uploaded, bytes) → accepted files and error texts for the compose form."""
    accepted: list[Attachment] = []
    errors: list[str] = []
    if len(files) > FILES_MAX:
        errors.append(f"Не больше {FILES_MAX} вложений в одном письме.")
    for raw_name, data in files:
        kind = kind_of(data)
        if kind is None:
            errors.append(f"«{raw_name[:80]}»: можно прикладывать только PDF, DOCX, JPG и PNG.")
            continue
        if kind in ("jpg", "png"):
            data = without_metadata(data, kind)
            if data is None:
                errors.append(f"«{raw_name[:80]}»: картинка не открывается, файл повреждён.")
                continue
        accepted.append(Attachment(clean_name(raw_name, kind), TYPES[kind], data))
    if sum(len(item.data) for item in accepted) > TOTAL_MAX:
        errors.append(f"Вложения вместе больше {TOTAL_MAX // (1024 * 1024)} МБ.")
    return accepted, errors
