"""Images on their way to a generation model, at a size the model can take.

The realism pass (tools/graphics/realism.py) enlarges a picture 2x, so a 1536x1024 photo comes back
at 3072x2048 (about 6 megapixels, 10 MB and more as a PNG). The video models work at 480P or 768P
and the image edits at about 1.5K, so they are sent a copy reduced to 2048 pixels on the long side:
nothing they could use is lost, and a request carrying the image inline stays small. Pictures that
are already small enough go as they are, so nothing changes for jobs without the pass.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

MODEL_INPUT_LONG_SIDE = 2048
MODEL_INPUT_MAX_BYTES = 8 * 1024 * 1024


def model_ready_image(path: str | Path) -> Path:
    """``path``, or a reduced copy of it when it is larger than a model needs. A copy keeps any
    transparency (as PNG); otherwise it is a high-quality JPEG. Never raises: on any problem the
    original goes, as it always did."""
    source = Path(path)
    try:
        from PIL import Image

        stat = source.stat()
        with Image.open(source) as image:
            width, height = image.size
            if max(width, height) <= MODEL_INPUT_LONG_SIDE and stat.st_size <= MODEL_INPUT_MAX_BYTES:
                return source
            scale = min(1.0, MODEL_INPUT_LONG_SIDE / max(width, height))
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            lanczos = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
            alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
            stamp = hashlib.sha1(f"{source.resolve()}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:12]
            folder = Path(tempfile.gettempdir()) / "openmontage_model_inputs"
            folder.mkdir(parents=True, exist_ok=True)
            if alpha:
                target = folder / f"{source.stem}-{stamp}.png"
                if not target.is_file():
                    image.convert("RGBA").resize(size, lanczos).save(target, "PNG", optimize=True)
            else:
                target = folder / f"{source.stem}-{stamp}.jpg"
                if not target.is_file():
                    image.convert("RGB").resize(size, lanczos).save(target, "JPEG", quality=95)
            return target
    except Exception:
        return source
