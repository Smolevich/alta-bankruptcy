"""The only place where images from strangers are opened: just the formats we accept."""

import io
import sys

import pillow_heif
from PIL import Image

pillow_heif.register_heif_opener()

# GHSA-rr9w-vmjp-9cg9: ImageMath crashes the process on a crafted image, and no Pillow release fixes it.
# We never need the module, so importing it fails for our code and for any library in this process.
sys.modules["PIL.ImageMath"] = None  # type: ignore[assignment]

FORMATS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "heic": "HEIF"}


def open_image(data: bytes, kind: str) -> Image.Image:
    """Opens the image strictly as `kind`; anything else raises UnidentifiedImageError."""
    return Image.open(io.BytesIO(data), formats=[FORMATS[kind]])
