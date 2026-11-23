"""The thumbnail: one strong picture and a few big words, 1280x720.

A frame of the video is a cover, not a thumbnail: on a results page a video is chosen by a
picture made to be read at the size of a stamp. The director supplies the picture (the
presenter or the subject, with calm room on one side) and the words; the words are DRAWN
here, in the look's accent colour, so they are never misspelt and always readable.

`kit thumbnail --image <picture> --words "STOP WASTING" --accent "YOUR MORNINGS" [--side right]`
writes exports/thumbnail.jpg and records what it was made from in work/kit/thumbnail.json.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from lib.videokit import REPO_ROOT

THUMBNAIL_PATH = "exports/thumbnail.jpg"
RECORD_PATH = "work/kit/thumbnail.json"
SIZE = (1280, 720)
MAX_WORDS = 6
_DISPLAY_FONT = REPO_ROOT / "remotion-composer" / "node_modules" / "@fontsource" / "anton" / "files" / "anton-latin-400-normal.woff"
_INK = (14, 15, 19)
_PAPER = (255, 255, 255)
_DEFAULT_ACCENT = "#FFC53D"


class ThumbnailError(Exception):
    pass


def _lines(text: str | None) -> list[str]:
    """The lines of one colour: "|" or a line break starts a new line."""
    return [" ".join(part.split()) for part in re.split(r"[|\n]", text or "") if part.strip()]


def look_accent(project: Path) -> str:
    """The accent colour of the job's look (composition/src/look/tokens.ts), as #RRGGBB."""
    try:
        text = (project / "composition" / "src" / "look" / "tokens.ts").read_text(encoding="utf-8")
    except OSError:
        return _DEFAULT_ACCENT
    found = re.search(r"\baccent\s*:\s*['\"](#[0-9A-Fa-f]{6})['\"]", text)
    return found.group(1) if found else _DEFAULT_ACCENT


def _rgb(colour: str) -> tuple[int, int, int]:
    found = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(colour).strip())
    if not found:
        raise ThumbnailError(f"a colour is written like #FFC53D (got {colour!r})")
    value = found.group(1)
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _font_file(text: str) -> str:
    """The heavy display face for Latin words; a bold Noto face for any other script."""
    if all(ord(ch) < 0x250 for ch in text) and _DISPLAY_FONT.is_file():
        return str(_DISPLAY_FONT)
    try:
        found = subprocess.run(["fc-match", "-f", "%{file}", "Noto Sans:bold"], capture_output=True, text=True, timeout=20)
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    if _DISPLAY_FONT.is_file():
        return str(_DISPLAY_FONT)
    raise ThumbnailError("no font to draw the words with")


def make(project: Path, *, image: str, words: str, accent: str | None = None, side: str = "right",
         colour: str | None = None) -> dict[str, Any]:
    """Draw the thumbnail. `words` are the white lines, `accent` the lines in the accent colour
    under them; `side` is the side of the frame the words stand on (the side the face is not)."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont

    source = Path(image) if Path(image).is_absolute() else project / image
    if not source.is_file():
        raise ThumbnailError(f"the picture {image} does not exist")
    white, marked = _lines(words), _lines(accent)
    if not white and not marked:
        raise ThumbnailError('give the words to draw: --words "..." (and --accent "..." for the line in the accent colour)')
    count = sum(len(line.split()) for line in white + marked)
    if count > MAX_WORDS:
        raise ThumbnailError(f"a thumbnail carries at most {MAX_WORDS} words (got {count}): it is read at the size of a stamp")
    if side not in ("left", "right"):
        raise ThumbnailError('--side is "left" or "right": the side of the frame the words stand on')
    accent_rgb = _rgb(colour or look_accent(project))
    width, height = SIZE

    try:
        picture = Image.open(source).convert("RGB")
    except Exception as exc:  # noqa: BLE001 - any unreadable picture is the director's to fix
        raise ThumbnailError(f"the picture {image} cannot be read: {exc}") from None
    scale = max(width / picture.width, height / picture.height)
    picture = picture.resize((max(width, round(picture.width * scale)), max(height, round(picture.height * scale))), Image.Resampling.LANCZOS)
    left, top = (picture.width - width) // 2, (picture.height - height) // 2
    canvas = picture.crop((left, top, left + width, top + height))
    canvas = ImageEnhance.Color(ImageEnhance.Contrast(canvas).enhance(1.06)).enhance(1.12)

    # A shade under the words' side, so white type holds on any picture.
    shade = Image.new("L", SIZE, 0)
    reach = int(width * 0.62)
    flip = Image.Transpose.FLIP_LEFT_RIGHT
    ramp = Image.linear_gradient("L").rotate(90, expand=True).resize((reach, height))
    if ramp.getpixel((0, 0)) > ramp.getpixel((reach - 1, 0)):
        ramp = ramp.transpose(flip)  # now dark at its left edge, full at its right
    if side == "left":
        ramp = ramp.transpose(flip)
    shade.paste(ramp, (width - reach, 0) if side == "right" else (0, 0))
    shade = shade.point(lambda value: int(value * 0.66))
    canvas.paste(Image.new("RGB", SIZE, _INK), (0, 0), shade)

    margin = 44
    box_width = int(width * 0.5) - margin
    rows: list[tuple[str, Any, Any, tuple[int, int, int]]] = []
    for line, fill, biggest in [(l.upper(), _PAPER, 210) for l in white] + [(l.upper(), accent_rgb, 210) for l in marked]:
        file = _font_file(line)
        size = biggest
        while size > 34:
            font = ImageFont.truetype(file, size)
            box = font.getbbox(line)
            if box[2] - box[0] <= box_width:
                break
            size -= 4
        font = ImageFont.truetype(file, size)
        rows.append((line, font, font.getbbox(line), fill))
    gap = 16
    block = sum(box[3] - box[1] for _, _, box, _ in rows) + gap * (len(rows) - 1)
    # Too tall for the frame: shrink every line by the same factor.
    room = height - 2 * margin
    if block > room:
        factor = room / block
        shrunk = []
        for line, font, _box, fill in rows:
            font = ImageFont.truetype(font.path, max(30, int(font.size * factor)))
            shrunk.append((line, font, font.getbbox(line), fill))
        rows = shrunk
        block = sum(box[3] - box[1] for _, _, box, _ in rows) + gap * (len(rows) - 1)
    draw = ImageDraw.Draw(canvas)
    y = (height - block) // 2
    for line, font, box, fill in rows:
        line_width = box[2] - box[0]
        x = width - margin - line_width if side == "right" else margin
        stroke = max(3, int(font.size * 0.05))
        offset = max(3, int(font.size * 0.045))
        draw.text((x - box[0] + offset, y - box[1] + offset), line, font=font, fill=_INK, stroke_width=stroke, stroke_fill=_INK)
        draw.text((x - box[0], y - box[1]), line, font=font, fill=fill, stroke_width=stroke, stroke_fill=_INK)
        y += (box[3] - box[1]) + gap

    target = project / THUMBNAIL_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(".thumbnail.part.jpg")
    canvas.save(part, "JPEG", quality=90, optimize=True)
    part.replace(target)
    made = {"file": THUMBNAIL_PATH, "image": str(image), "words": white, "accent": marked, "side": side,
            "width": width, "height": height, "bytes": target.stat().st_size}
    record = project / RECORD_PATH
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(made, indent=1), encoding="utf-8")
    return made
