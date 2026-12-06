"""Encrypted image-message envelope helpers."""
import base64
import json
import os
from io import BytesIO

from PIL import Image, UnidentifiedImageError

PREFIX = b"MESSENGER_IMAGE_V1:"
# Base64 and authenticated encryption add overhead; this remains below the
# 7 MB encrypted-transport ceiling.
MAX_IMAGE_BYTES = 3_800_000
MAX_IMAGE_PIXELS = 30_000_000


def load_image(path):
    """Return validated image bytes and a safe display name for *path*."""
    try:
        with open(path, "rb") as source:
            data = source.read(MAX_IMAGE_BYTES + 1)
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ValueError("Images must be no larger than 3.8 MB.")
        Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
        with Image.open(BytesIO(data)) as image:
            image.verify()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("Choose a valid image file.") from exc
    return data, os.path.basename(path) or "image"


def pack_image(path):
    data, name = load_image(path)
    return PREFIX + json.dumps(
        {"name": name, "data": base64.b64encode(data).decode("ascii")},
        separators=(",", ":"),
    ).encode("utf-8")


def unpack_image(plaintext):
    """Return ``(name, bytes)`` for an image envelope, otherwise ``None``."""
    if not plaintext.startswith(PREFIX):
        return None
    try:
        payload = json.loads(plaintext[len(PREFIX):].decode("utf-8"))
        name, encoded = payload["name"], payload["data"]
        if not isinstance(name, str) or not isinstance(encoded, str):
            return None
        data = base64.b64decode(encoded, validate=True)
        if not data or len(data) > MAX_IMAGE_BYTES:
            return None
        with Image.open(BytesIO(data)) as image:
            image.verify()
        return os.path.basename(name) or "image", data
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, UnidentifiedImageError,
            Image.DecompressionBombError):
        return None
