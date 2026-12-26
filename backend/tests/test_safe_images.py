import importlib
import io
import tomllib
from pathlib import Path

import pytest
from PIL import Image, UnidentifiedImageError

from alta_feedback.safe_images import FORMATS, open_image

SRC = Path(__file__).resolve().parents[1] / "src" / "alta_feedback"


def picture(fmt: str, mode: str = "RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, (4, 4)).save(out, format=fmt)
    return out.getvalue()


def test_vulnerable_image_math_cannot_be_imported():
    with pytest.raises(ImportError):
        importlib.import_module("PIL.ImageMath")


@pytest.mark.parametrize("kind", ["jpg", "jpeg", "png", "heic"])
def test_accepted_formats_still_open(kind):
    assert open_image(picture(FORMATS[kind]), kind).size == (4, 4)


@pytest.mark.parametrize("kind", ["jpg", "png", "heic"])
def test_tiff_from_the_advisory_is_refused(kind):
    with pytest.raises(UnidentifiedImageError):
        open_image(picture("TIFF", "I"), kind)


def test_images_are_opened_only_through_the_safe_module():
    direct = [p.name for p in SRC.rglob("*.py") if "Image.open(" in p.read_text()]
    assert direct == ["safe_images.py"]


def test_exception_goes_away_when_pillow_is_updated():
    """The audit exception covers Pillow up to 13.0.0; on the next version remove it from ci.yml."""
    lock = tomllib.loads((SRC.parents[1] / "uv.lock").read_text())
    version = next(p["version"] for p in lock["package"] if p["name"] == "pillow")
    assert tuple(map(int, version.split("."))) <= (13, 0, 0)
