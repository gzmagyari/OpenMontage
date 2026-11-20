"""PhotoRealify's realism pass, for the images a video is made from.

A job asks for it with ``options.realism`` (``basic``, ``high`` or ``extreme``; off by default),
and ``openai_image`` runs it on every photo it makes before the call returns, so the takes,
clips and stills of the video all start from the realistic picture. A call can opt out with
``realism: false`` (graphics with text: screens of apps, diagrams, text cards, logos), and a
cut-out with a transparent background never gets it.

It is the same two calls PhotoRealify makes (MultiSaaS ``apps/upscale/backend/handler.py``; keep
the prompts and settings the same, a test pins them):

1. an OpenAI image edit with the level's prompt, GPT Image 2.5 Sunburst, quality high, size
   auto (the owner's choice, 2026-11-20: 2.6 Sunburst is slower, 2.6 Flare weaker);
2. fal's Topaz generative upscale with the Wonder 3.5 model at 2x and PhotoRealify's face
   enhancement settings.

PhotoRealify's production figures: the edit averages 33 s (50 s at most) and costs about $0.05
to $0.07; the 2x upscale takes about 15 s and costs $0.08 per started 8 megapixels of output.
Each step gets up to three rounds (a safety refusal is random, so a new round often passes; an
outage or a stuck request is given up and sent again), all inside one deadline, so an image call
stays well inside an agent's 10-minute command. A step that still fails never fails the image:
the picture is kept as it is and the operator is told.
"""

from __future__ import annotations

import base64
import io
import math
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

REALISM_MODEL = os.environ.get("OPENMONTAGE_REALISM_MODEL") or "gpt-image-2.5-sunburst"
REALISM_QUALITY = "high"
REALISM_SIZE = "auto"
REALISM_PROMPTS = {
    "basic": "make the image realistic",
    "high": "make this image ultra realistic",
    "extreme": ("make this image hyper realistic, with ultra-detailed natural textures, realistic "
                "lighting and shadows, 4k photo quality"),
}
LEVELS = tuple(REALISM_PROMPTS)

UPSCALE_ENDPOINT = "topaz/upscale/image/generative"
UPSCALE_MODEL = "Wonder 3.5"
UPSCALE_FACTOR = 2.0
UPSCALE_SETTINGS = {"crop_to_fill": False, "face_enhancement": True, "face_enhancement_strength": 0.8}
UPSCALE_BLOCK_USD = 0.08
UPSCALE_BLOCK_MEGAPIXELS = 8.0
# PhotoRealify's own allowance for the edit; the bill is the usage OpenAI reports.
EDIT_QUOTE_USD = 0.07
PASS_QUOTE_USD = EDIT_QUOTE_USD + UPSCALE_BLOCK_USD

ROUNDS = 3
DEADLINE_SECONDS = 360.0
EDIT_TIMEOUT_SECONDS = 150.0
# Past these an upscale request is stuck: the queue wait (normal at busy times) and the run
# (about 15 s at 2x in production).
MAX_QUEUE_SECONDS = 180.0
MAX_RUN_SECONDS = 120.0
POLL_SECONDS = 2.0
RAW_FOLDER = ".realism_raw"

_FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
_MIME = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}
_clock: Any = time  # tests replace it with a fake clock


class _Again(Exception):
    """This round failed in a way a new round may fix: an outage, a stuck request, a refusal."""


class _Final(Exception):
    """Another round cannot help: the keys, the endpoint or the request itself is wrong."""


class _GaveUp(Exception):
    """Every round of a step failed (the message says why, round by round)."""


@dataclass
class PassOutcome:
    path: str
    level: str
    applied: bool = False  # the realism edit replaced the picture
    upscaled: bool = False  # and the upscale enlarged it
    cost_usd: float = 0.0
    edit_usd: float = 0.0
    upscale_usd: float = 0.0
    edit_usage: dict[str, Any] | None = None
    fal_request_ids: list[str] = field(default_factory=list)
    abandoned_request_ids: list[str] = field(default_factory=list)
    seconds: float = 0.0
    note: str | None = None  # for the operator: what was skipped and why

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def wants_realism(inputs: dict[str, Any]) -> str | None:
    """The realism level an ``openai_image`` call gets: the job's, unless the call opts out with
    ``realism: false`` or asks for a transparent cut-out."""
    if inputs.get("realism") is False or inputs.get("background") == "transparent":
        return None
    from tools.job_options import job_realism

    return job_realism()


def realify_all(paths: list[Path], level: str) -> list[PassOutcome]:
    """The pass on every picture of one call (at most four), side by side."""
    if len(paths) <= 1:
        return [realify(path, level) for path in paths]
    with ThreadPoolExecutor(max_workers=len(paths)) as pool:
        return list(pool.map(lambda path: realify(path, level), paths))


def realify(path: str | Path, level: str, *, deadline_seconds: float = DEADLINE_SECONDS) -> PassOutcome:
    """Run the pass on ``path`` in place: the realism edit, then the 2x upscale. The picture as it
    was made is kept in a ``.realism_raw`` folder beside it, for the operator."""
    path = Path(path)
    level = level if level in REALISM_PROMPTS else "high"
    outcome = PassOutcome(path=str(path), level=level)
    started = _clock.monotonic()
    deadline = started + deadline_seconds
    fmt = _FORMATS.get(path.suffix.lower(), "png")
    try:
        raw = path.parent / RAW_FOLDER / path.name
        raw.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, raw)
    except OSError:
        pass  # the copy is for the operator only

    try:
        data, usage = _rounds(lambda left: _edit_once(path, level, fmt, left), deadline)
    except _GaveUp as exc:
        outcome.note = f"{path.name} kept as generated, the realism step failed ({exc})"
        outcome.seconds = round(_clock.monotonic() - started, 1)
        return outcome
    path.write_bytes(data)
    outcome.applied = True
    outcome.edit_usage = usage
    outcome.edit_usd = _edit_cost(usage)

    if fmt == "webp":
        outcome.note = f"{path.name} made realistic but not enlarged (the upscale takes PNG or JPEG)"
    else:
        try:
            big, request_id, megapixels = _rounds(
                lambda left: _upscale_once(path, fmt, left, outcome.abandoned_request_ids), deadline)
            path.write_bytes(big)
            outcome.upscaled = True
            outcome.fal_request_ids.append(request_id)
            outcome.upscale_usd = round(
                math.ceil(megapixels / UPSCALE_BLOCK_MEGAPIXELS - 1e-9) * UPSCALE_BLOCK_USD, 4)
        except _GaveUp as exc:
            outcome.note = f"{path.name} made realistic but not enlarged, the upscale failed ({exc})"
    outcome.cost_usd = round(outcome.edit_usd + outcome.upscale_usd, 6)
    outcome.seconds = round(_clock.monotonic() - started, 1)
    return outcome


def _rounds(attempt: Callable[[float], Any], deadline: float) -> Any:
    reasons: list[str] = []
    for number in range(1, ROUNDS + 1):
        left = deadline - _clock.monotonic()
        if left <= 5:
            reasons.append("no time left")
            break
        try:
            return attempt(left)
        except _Final as exc:
            reasons.append(f"round {number}: {exc}")
            break
        except _Again as exc:
            reasons.append(f"round {number}: {exc}")
            if number < ROUNDS:
                _clock.sleep(min(5.0 * number, max(0.0, deadline - _clock.monotonic() - 5)))
    raise _GaveUp("; ".join(reasons))


def _edit_cost(usage: dict[str, Any] | None) -> float:
    from tools.graphics.openai_image import OpenAIImage

    cost = OpenAIImage._usage_cost(usage)
    return round(cost if cost is not None else EDIT_QUOTE_USD, 6)


# -- step 1: the OpenAI edit -------------------------------------------------------------
def _edit_once(path: Path, level: str, fmt: str, left: float) -> tuple[bytes, dict[str, Any] | None]:
    if not os.environ.get("OPENAI_API_KEY"):
        raise _Final("no OpenAI key")
    from openai import OpenAI

    client = OpenAI(max_retries=0, timeout=max(10.0, min(EDIT_TIMEOUT_SECONDS, left)))
    try:
        with open(path, "rb") as image:
            response = client.images.edit(model=REALISM_MODEL, image=image, prompt=REALISM_PROMPTS[level],
                                          quality=REALISM_QUALITY, size=REALISM_SIZE, output_format=fmt)
    except Exception as exc:
        raise _openai_verdict(exc) from exc
    items = getattr(response, "data", None) or []
    if not items or not getattr(items[0], "b64_json", None):
        raise _Again("the edit returned no picture")
    usage = getattr(response, "usage", None)
    usage = usage.model_dump() if usage is not None and hasattr(usage, "model_dump") else None
    return base64.b64decode(items[0].b64_json), usage


def _openai_verdict(exc: Exception) -> Exception:
    status = getattr(exc, "status_code", None)
    if status is None:  # a timeout or a dropped connection
        return _Again(f"no answer ({type(exc).__name__})")
    if status == 429 or status >= 500:
        return _Again(f"HTTP {status}")
    text = str(exc)[:300]
    if status == 400 and any(word in text.lower() for word in ("moderation", "safety", "content_policy",
                                                               "content policy")):
        return _Again("refused by the safety system")
    return _Final(f"HTTP {status}: {text}")


# -- step 2: the fal upscale --------------------------------------------------------------
def _upscale_once(path: Path, fmt: str, left: float, abandoned: list[str]) -> tuple[bytes, str, float]:
    key = os.environ.get("FAL_KEY") or os.environ.get("FAL_AI_API_KEY")
    if not key:
        raise _Final("no fal key")
    import requests

    headers = {"Authorization": f"Key {key}"}
    payload = {
        "image_url": f"data:{_MIME[fmt]};base64,{base64.b64encode(path.read_bytes()).decode()}",
        "model": UPSCALE_MODEL,
        "upscale_factor": UPSCALE_FACTOR,
        "output_format": "png" if fmt == "png" else "jpeg",
        **UPSCALE_SETTINGS,
    }
    try:
        response = requests.post(f"https://queue.fal.run/{UPSCALE_ENDPOINT}", json=payload, headers=headers,
                                 timeout=max(10.0, min(60.0, left)))
    except Exception as exc:
        raise _Again(f"it could not be sent ({type(exc).__name__})") from exc
    if response.status_code in (401, 402, 403, 404):
        raise _Final(f"fal refused the call ({response.status_code})")
    if response.status_code >= 300:
        # A refused image may pass in a new round (PhotoRealify's rounds); so may an outage.
        raise _Again(f"fal answered {response.status_code} when it was sent")
    queued = response.json() if callable(getattr(response, "json", None)) else {}
    request_id = str((queued or {}).get("request_id") or "")
    if not request_id:
        raise _Again("fal's answer named no request")
    sent = _clock.monotonic()
    base = f"https://queue.fal.run/{UPSCALE_ENDPOINT}/requests/{request_id}"
    status_url = str(queued.get("status_url") or base + "/status")
    response_url = str(queued.get("response_url") or base)
    cancel_url = str(queued.get("cancel_url") or base + "/cancel")
    try:
        result = _follow(requests, headers, status_url, response_url, left)
    except _Again:
        abandoned.append(request_id)
        try:
            requests.put(cancel_url, headers=headers, timeout=15)
        except Exception:
            pass
        raise
    image = result.get("image") if isinstance(result, dict) else None
    url = (image or {}).get("url")
    if not url:
        raise _Again("the result named no picture")
    data = _download(requests, url, left - (_clock.monotonic() - sent))
    width, height = (image or {}).get("width"), (image or {}).get("height")
    if not (width and height):
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as picture:
                width, height = picture.size
        except Exception:
            width, height = 0, 0
    megapixels = (float(width) * float(height) / 1_000_000) if width and height else UPSCALE_BLOCK_MEGAPIXELS
    return data, request_id, megapixels


def _follow(requests: Any, headers: dict[str, str], status_url: str, response_url: str, left: float) -> dict:
    submitted = _clock.monotonic()
    running_since: float | None = None
    errors = 0
    while True:
        now = _clock.monotonic()
        if now - submitted > left:
            raise _Again("no result in the time left")
        if running_since is None and now - submitted > MAX_QUEUE_SECONDS:
            raise _Again(f"waited {now - submitted:.0f} s in fal's queue without starting")
        if running_since is not None and now - running_since > MAX_RUN_SECONDS:
            raise _Again(f"still running after {now - running_since:.0f} s")
        _clock.sleep(POLL_SECONDS)
        try:
            observed = requests.get(status_url, headers=headers, timeout=20)
            if observed.status_code not in (200, 202):
                raise RuntimeError(f"HTTP {observed.status_code}")
            body = observed.json()
            status = str(body.get("status") or "").upper()
        except Exception as exc:
            errors += 1
            if errors >= 5:
                raise _Again(f"its status could not be read ({exc})") from exc
            continue
        errors = 0
        if status == "IN_PROGRESS":
            if running_since is None:
                running_since = _clock.monotonic()
        elif status == "COMPLETED":
            if body.get("error"):
                raise _Again(f"fal finished it with an error: {str(body.get('error'))[:200]}")
            break
    answer = requests.get(response_url, headers=headers, timeout=60)
    if answer.status_code != 200:
        raise _Again(f"the result was not available ({answer.status_code}): {str(answer.text)[:200]}")
    return answer.json()


def _download(requests: Any, url: str, left: float) -> bytes:
    problem = "no answer"
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=max(10.0, min(120.0, left)))
            response.raise_for_status()
            if response.content:
                return response.content
            problem = "the file was empty"
        except Exception as exc:
            problem = str(exc)[:200]
        if attempt < 2:
            _clock.sleep(POLL_SECONDS)
    raise _Again(f"the enlarged picture could not be downloaded ({problem})")
