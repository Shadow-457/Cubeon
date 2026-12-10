"""Locally imported sharp and frosted artwork for Play instances."""
import base64
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import re

from .atomicio import write_json
from .paths import CUBEON_HOME
from .version_art import frost_cover

ART_DIR = Path(CUBEON_HOME) / "instance_covers"
EXTENSIONS = ("png", "jpg", "jpeg", "webp")
_MAX_INPUT = 20 * 1024 * 1024
_MAX_STORED = 5 * 1024 * 1024
_MAX_EDGE = 2560


@dataclass(frozen=True)
class Cover:
    sharp: bytes
    frost: bytes
    size: tuple[int, int]


def valid_id(cover_id):
    return isinstance(cover_id, str) and re.fullmatch(r"[a-f0-9]{64}", cover_id) is not None


def _encode(image, quality):
    output = io.BytesIO()
    image.save(output, format="WEBP", quality=quality, method=4)
    return output.getvalue()


def import_cover(path):
    """Save a bounded copy without changing the source file or its aspect ratio."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    path = Path(path)
    if path.stat().st_size > _MAX_INPUT:
        raise ValueError("Choose an image smaller than 20 MB.")
    try:
        with Image.open(path, formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > 32_000_000:
                raise ValueError("Choose an image with fewer than 32 million pixels.")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.Resampling.LANCZOS)
            if "A" in image.getbands() or "transparency" in image.info:
                layer = image.convert("RGBA")
                image = Image.new("RGB", layer.size, "#0A0D0B")
                image.paste(layer, mask=layer.getchannel("A"))
            else:
                image = image.convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise ValueError("Choose a readable PNG, JPG or WebP image.") from error
    if max(image.size) > min(image.size) * 8:
        raise ValueError("Choose an image with a less extreme aspect ratio.")

    cover = Cover(_encode(image, 86), _encode(frost_cover(image), 78), image.size)
    if 4 * ((len(cover.sharp) + len(cover.frost) + 4) // 3) + 100 > _MAX_STORED:
        raise ValueError("Choose a smaller or less detailed image.")
    cover_id = hashlib.sha256(cover.sharp).hexdigest()
    write_json(ART_DIR / f"{cover_id}.json", {
        "sharp": base64.b64encode(cover.sharp).decode("ascii"),
        "frost": base64.b64encode(cover.frost).decode("ascii"),
        "size": cover.size,
    }, indent=None)
    return cover_id, cover


def load_cover(cover_id):
    if not valid_id(cover_id):
        return None
    try:
        with (ART_DIR / f"{cover_id}.json").open("rb") as file:
            raw = file.read(_MAX_STORED + 1)
        if len(raw) > _MAX_STORED:
            return None
        data = json.loads(raw)
        width, height = data["size"]
        if not all(type(side) is int and 0 < side <= _MAX_EDGE for side in (width, height)):
            return None
        sharp = base64.b64decode(data["sharp"], validate=True)
        frost = base64.b64decode(data["frost"], validate=True)
        if hashlib.sha256(sharp).hexdigest() == cover_id and frost:
            return Cover(sharp, frost, (width, height))
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return None
