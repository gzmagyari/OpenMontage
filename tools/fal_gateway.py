"""A fal-compatible gateway on our own GPU, for local test runs (FalClone).

Off unless ``OPENMONTAGE_LOCAL_FAL_URL`` is set. Then the H3 Max takes and clips
(``tools/avatar/fal_avatar.py``, ``tools/video/h3_max_video.py``) are made by that gateway instead
of fal: sent to its own routes in its own fields, booked at $0, and made one at a time on the GPU
(the ``local_gpu`` line, ``engine/jobs/limits.py``). Every other call still goes to fal exactly as
before. With the setting unset nothing here changes anything: no endpoint has a local route, and
every check answers as it always did.

Each clip is made in the shape of the job's frame: a picture is cut to the frame before it is sent,
and a clip made without one is asked for the frame's shape (``framed``).

The gateway is FalClone: the open MiniMax H3 behind fal's queue contract (submit, status, result,
cancel), on one GPU, first in first out. fal's H3 Max and H3 Max Turbo are fal's own post-trained
models of H3, so a local run proves the run, the director, the timing and the bill, not the picture
customers get.

Plan: MultiSaaS/plans/dev_plans/openmontage_local_falclone.md.
"""

from __future__ import annotations

import base64
import math
import mimetypes
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

URL_ENV = "OPENMONTAGE_LOCAL_FAL_URL"
KEY_ENV = "OPENMONTAGE_LOCAL_FAL_KEY"
MODE_ENV = "OPENMONTAGE_LOCAL_FAL_MODE"
SLOTS_ENV = "OPENMONTAGE_LOCAL_FAL_SLOTS"
WAIT_ENV = "OPENMONTAGE_LOCAL_FAL_WAIT_MINUTES"
SETTINGS = (URL_ENV, KEY_ENV, MODE_ENV, SLOTS_ENV, WAIT_ENV)
# What a director's box may see of them: the key stays with the desk.
BOX_SETTINGS = (URL_ENV, MODE_ENV, SLOTS_ENV, WAIT_ENV)

GATEWAY = "local"        # a job record's mark: this work was sent to the gateway
PROVIDER = "local GPU"   # what a result names as its provider

FAL_QUEUE_HOST = "queue.fal.run"

# fal's routes that the gateway makes, each with the gateway's own route for it. fal's H3 Max and
# H3 Max Turbo are both the open H3 there, made in the mode of OPENMONTAGE_LOCAL_FAL_MODE.
ROUTES: dict[str, str] = {
    "minimax/h3-max-turbo/image-to-video": "minimax/h3/image-to-video",
    "minimax/h3-max/image-to-video": "minimax/h3/image-to-video",
    "minimax/h3-max-turbo/text-to-video": "minimax/h3/text-to-video",
    "minimax/h3-max/text-to-video": "minimax/h3/text-to-video",
    "minimax/h3-max/reference-to-video": "minimax/h3/reference-to-video",
}

MODES = ("turbo", "fast", "quality")
DEFAULT_MODE = "turbo"
DEFAULT_WAIT_MINUTES = 90.0
POLL_SECONDS = 5.0
# A status or result call that times out or cannot connect is tried again this many times in a row before the
# gateway is taken as down: FalClone can be slow to answer for a moment while it is busy (a big upload, a
# finished render being copied), and giving up at once left the GPU job running with nobody waiting for it.
POLL_MISSES = 6

# The clip the gateway makes for each whole-second duration it takes, in frames at 24 a second
# (FalClone's FRAME_COUNTS). fal makes the same for every duration but 6 s (158 frames where this
# makes 141), and the gateway takes nothing under 5 s.
FPS = 24
FRAME_COUNTS: dict[int, int] = {5: 124, 6: 141, 7: 175, 8: 192, 9: 226, 10: 243,
                                11: 277, 12: 294, 13: 328, 14: 345, 15: 362}
MIN_SECONDS, MAX_SECONDS = 5, 15

_SUBMIT_DOWN = ("the local GPU gateway at {url} is not answering. Start FalClone (START-FALCLONE.bat) "
                "and make this call again; do not switch to another tool")
_POLL_DOWN = ("the local GPU gateway at {url} stopped answering. Start FalClone again and resume the "
              "existing job; do not make it again")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class GatewayError(ValueError):
    """The local gateway is set up wrongly, or a request cannot be made on it."""


class GatewayUnreachable(RuntimeError):
    """The local gateway did not answer."""


# -- settings ---------------------------------------------------------------------------------------
def _raw_url() -> str:
    return (os.environ.get(URL_ENV) or "").strip()


def enabled() -> bool:
    """Whether local mode is on: the gateway's address is set."""
    return bool(_raw_url())


def base_url() -> str:
    """The gateway's address as this process reaches it, without a trailing slash."""
    raw = _raw_url().rstrip("/")
    parts = urlsplit(raw)
    try:
        parts.port
    except ValueError as exc:
        raise GatewayError(f"{URL_ENV} has a port that is not a number: {raw!r}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path or parts.query or parts.fragment:
        raise GatewayError(f"{URL_ENV} must be a plain http(s) address such as "
                           f"http://host.docker.internal:8765, not {raw!r}")
    return raw


def describe() -> str:
    return f"the local GPU gateway at {base_url()}"


def mode() -> str:
    """FalClone's performance_mode for every local call."""
    value = (os.environ.get(MODE_ENV) or DEFAULT_MODE).strip().lower()
    if value not in MODES:
        raise GatewayError(f"{MODE_ENV} must be one of {', '.join(MODES)}, not {value!r}")
    return value


def slots() -> int:
    """Generations the gateway makes at once: 1 for one GPU."""
    try:
        return max(1, int((os.environ.get(SLOTS_ENV) or "1").strip()))
    except ValueError:
        return 1


def wait_seconds() -> float:
    """How long one generation may take once it is on the GPU (queue time is the line's)."""
    try:
        minutes = float((os.environ.get(WAIT_ENV) or "").strip() or DEFAULT_WAIT_MINUTES)
    except ValueError:
        minutes = DEFAULT_WAIT_MINUTES
    return max(60.0, minutes * 60.0)


def headers() -> dict[str, str]:
    """What a request to the gateway carries. The fal key never goes there."""
    out = {"Content-Type": "application/json"}
    key = (os.environ.get(KEY_ENV) or "").strip()
    if key:
        out["Authorization"] = f"Key {key}"
    return out


def box_settings() -> dict[str, str]:
    """The settings a director's box gets, so that what it quotes there is what the desk quotes."""
    return {name: os.environ[name] for name in BOX_SETTINGS if os.environ.get(name)}


def uses_local_gpu(tool: Any, inputs: Any) -> bool:
    """Whether a tool call will be made on the gateway, and so waits for a place on the GPU."""
    if not enabled() or not isinstance(inputs, dict):
        return False
    check = getattr(tool, "uses_local_gpu", None)
    if check is None:
        return False
    try:
        return bool(check(inputs))
    except Exception:
        return False


# -- routes and links -------------------------------------------------------------------------------
def local_route(endpoint: Any) -> str | None:
    """The gateway's route for one of fal's, or None: then the call goes to fal."""
    if not enabled() or not endpoint:
        return None
    return ROUTES.get(str(endpoint))


def _origin(url: Any) -> tuple[str, str, int] | None:
    if not isinstance(url, str):
        return None
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return scheme, parts.hostname.lower(), port


def _gateway_origin() -> tuple[str, str, int] | None:
    if not enabled():
        return None
    try:
        return _origin(base_url())
    except GatewayError:
        return None


def is_gateway_link(url: Any) -> bool:
    """True only for a link at exactly the configured gateway: scheme, host and port."""
    mine = _gateway_origin()
    return mine is not None and _origin(url) == mine


def localize_link(url: Any) -> Any:
    """A link the gateway gave, read through the address this process reaches it at. FalClone names
    itself as it was started, by default http://127.0.0.1:8765, which inside the engine's container
    is the container itself."""
    mine = _gateway_origin()
    theirs = _origin(url)
    if mine is None or theirs is None or theirs == mine:
        return url
    if theirs[1] in _LOOPBACK and theirs[2] == mine[2]:
        parts, base = urlsplit(url.strip()), urlsplit(base_url())
        return urlunsplit((base.scheme, base.netloc, parts.path, parts.query, parts.fragment))
    return url


def localize(value: Any) -> Any:
    """Every link in a gateway answer, however deeply nested, read through our address."""
    if isinstance(value, str):
        return localize_link(value)
    if isinstance(value, dict):
        return {key: localize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [localize(item) for item in value]
    return value


def job_link_ok(url: Any, *, local: bool) -> bool:
    """Whether a job's status or result link may be called: fal's queue as always, or for work sent
    to the gateway, exactly the gateway."""
    if local:
        return is_gateway_link(url)
    parts = urlsplit(str(url))
    return parts.scheme == "https" and parts.netloc == FAL_QUEUE_HOST


def _route_or_refuse(endpoint: str) -> str:
    route = local_route(endpoint)
    if route is None:
        raise GatewayError(f"{endpoint} is not made on the local GPU gateway")
    return route


def submit_url(endpoint: str) -> str:
    return f"{base_url()}/{_route_or_refuse(endpoint)}"


def _request_link(endpoint: str, request_id: Any, suffix: str = "") -> str:
    if not _REQUEST_ID.match(str(request_id or "")):
        raise GatewayError(f"the local GPU gateway answered with an unusable request id: {request_id!r}")
    return f"{base_url()}/{_route_or_refuse(endpoint)}/requests/{request_id}{suffix}"


def status_url(endpoint: str, request_id: Any) -> str:
    return _request_link(endpoint, request_id, "/status")


def result_url(endpoint: str, request_id: Any) -> str:
    return _request_link(endpoint, request_id)


# -- clip lengths -----------------------------------------------------------------------------------
def seconds_for(duration: Any) -> int:
    """The whole seconds the gateway is asked for in place of a duration fal would take: rounded up,
    and between 5 and 15."""
    try:
        value = float(duration)
    except (TypeError, ValueError):
        value = float(MIN_SECONDS)
    return int(min(MAX_SECONDS, max(MIN_SECONDS, math.ceil(value - 1e-9))))


def clip_frames(seconds: Any) -> int:
    """Frames of the clip the gateway makes when it is asked for this many seconds."""
    return FRAME_COUNTS[seconds_for(seconds)]


# -- requests ---------------------------------------------------------------------------------------
def data_uri(path: str | Path) -> str:
    """A local file as a data URI. A local call's inputs travel inline, so nothing is uploaded."""
    target = Path(path)
    kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return f"data:{kind};base64,{base64.b64encode(target.read_bytes()).decode('ascii')}"


def _inline(value: Any) -> Any:
    """An input link at the gateway (a clip it made earlier) sent inline instead: the gateway reads
    links from where it runs, where our address for it may mean nothing."""
    if not is_gateway_link(value):
        return value
    import requests

    response = requests.get(value, headers=headers(), timeout=300)
    response.raise_for_status()
    kind = (str((getattr(response, "headers", None) or {}).get("content-type") or "").split(";")[0].strip()
            or mimetypes.guess_type(urlsplit(value).path)[0] or "application/octet-stream")
    return f"data:{kind};base64,{base64.b64encode(response.content).decode('ascii')}"


# fal's H3 Max fields: kept as they are, or dropped because they only say how fal hands the file back.
_SAME = ("prompt", "seed", "enable_safety_checker")
_DROPPED = ("sync_mode",)
_RESOLUTIONS = {"480P": "480P", "768P": "768P", "1080P": "768P"}

# The frame each recipe's video is cut to (engine/agent/brief.py canvas_size): YouTube's is wide,
# the others are vertical. Width over height, and the gateway's name for the shape.
_FRAMES: dict[str, tuple[float, str]] = {"youtube": (16 / 9, "16:9"), "tiktok": (9 / 16, "9:16"),
                                         "ugc-ad": (9 / 16, "9:16")}


def frame() -> tuple[float, str] | None:
    """The shape of the job's frame, or None when the call is not made for a known job."""
    from tools import job_options

    return _FRAMES.get(job_options.job_profile() or "")


def framed(value: Any) -> Any:
    """A picture for an image-to-video call, cut to the job's frame when it lies the same way.

    The gateway makes an image-to-video clip in its picture's shape, the nearest of six (21:9, 16:9,
    4:3, 1:1, 3:4, 9:16). A 3:2 picture came back 4:3 (1024x768 at 768P), and the edit then cut a
    quarter of its height away to fill a 16:9 frame. Cut to the frame first, keeping its middle as
    the edit would, the clip is made in the frame's own shape at the full size (1344x768 at 768P).
    A square picture, one that lies the other way, one already in shape and anything that is not an
    inline picture go as they are; so does one that cannot be read."""
    shape = frame()
    if shape is None or not isinstance(value, str) or not value.startswith("data:image/"):
        return value
    header, _, encoded = value.partition(",")
    if not header.endswith(";base64"):
        return value
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(base64.b64decode(encoded))) as image:
            image.load()
            width, height = image.size
            want, have = shape[0], width / height
            if width == height or (have > 1) != (want > 1) or abs(have - want) <= want * 0.01:
                return value
            if have > want:  # wider than the frame: the sides go
                keep = round(height * want)
                box = ((width - keep) // 2, 0, (width - keep) // 2 + keep, height)
            else:  # taller than the frame: the top and the bottom go
                keep = round(width / want)
                box = (0, (height - keep) // 2, width, (height - keep) // 2 + keep)
            cut = image.crop(box)
            out = BytesIO()
            if header == "data:image/png;base64":
                cut.save(out, format="PNG")
                kind = "image/png"
            else:
                cut.convert("RGB").save(out, format="JPEG", quality=95)
                kind = "image/jpeg"
    except Exception:
        return value
    return f"data:{kind};base64,{base64.b64encode(out.getvalue()).decode('ascii')}"


def translate(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
    """fal's request for one of its H3 Max routes as the gateway's request for its own route. A field
    the gateway does not have, whose loss would change the clip, is refused before anything is sent."""
    route = _route_or_refuse(endpoint)
    kind = route.rsplit("/", 1)[-1]  # image-to-video, text-to-video or reference-to-video
    body: dict[str, Any] = {}
    refused: list[str] = []
    for key, value in payload.items():
        if value is None or key in _DROPPED:
            continue
        if key in _SAME:
            body[key] = value
        elif key == "prompt_expansion_mode":
            body["enable_prompt_expansion"] = str(value).lower() != "disabled"
        elif key == "duration":
            body["duration"] = seconds_for(value)
        elif key == "resolution":
            body["resolution"] = _RESOLUTIONS.get(str(value).upper(), "768P")
        elif key == "aspect_ratio" and kind in ("text-to-video", "reference-to-video"):
            body["aspect_ratio"] = value
        elif key in ("image_url", "end_image_url") and kind == "image-to-video":
            body[key] = framed(_inline(value))
        elif key == "target_audio_url" and kind == "image-to-video":
            body["reference_audio_urls"] = [_inline(value)]
        elif key in ("reference_image_urls", "reference_video_urls", "reference_audio_urls") \
                and kind == "reference-to-video":
            body[key] = [_inline(item) for item in (value or [])]
        else:
            refused.append(key)
    if refused:
        raise GatewayError(f"the local GPU gateway cannot make {endpoint} with {', '.join(sorted(refused))}; "
                           "leave them out for a local run")
    # A clip with no picture to take its shape from is asked for the job's frame.
    shape = frame() if kind in ("text-to-video", "reference-to-video") else None
    if shape is not None:
        body.setdefault("aspect_ratio", shape[1])
    # fal's default size; the gateway's own default would be its 2K label.
    body.setdefault("resolution", "768P")
    wanted = mode()
    # The reference route has no 8-step accelerator there; its 4-step one is the nearest.
    body["performance_mode"] = "turbo" if (kind == "reference-to-video" and wanted == "fast") else wanted
    return body


def submit(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Send one of fal's H3 Max requests to the gateway. Returns what the job record keeps: the
    request id and the links to follow it, built from our own address for the gateway."""
    import requests

    body = translate(endpoint, payload)
    try:
        response = requests.post(submit_url(endpoint), headers=headers(), json=body, timeout=120)
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise GatewayUnreachable(_SUBMIT_DOWN.format(url=base_url())) from exc
    if response.status_code >= 400:
        raise RuntimeError(f"the local GPU gateway refused the request ({response.status_code}): "
                           f"{str(response.text)[:800]}")
    request_id = str((response.json() or {}).get("request_id") or "")
    return {"request_id": request_id, "status_url": status_url(endpoint, request_id),
            "response_url": result_url(endpoint, request_id), "gateway": GATEWAY,
            "gateway_route": local_route(endpoint)}


def fetch_result(url: str) -> dict[str, Any]:
    """A finished job's result from the gateway, every link in it read through our address."""
    import requests

    misses = 0
    while True:
        try:
            response = requests.get(url, headers=headers(), timeout=60)
            break
        except (requests.ConnectionError, requests.Timeout) as exc:
            misses += 1
            if misses > POLL_MISSES:
                raise GatewayUnreachable(_POLL_DOWN.format(url=base_url())) from exc
            time.sleep(POLL_SECONDS)
    if response.status_code >= 400:
        # The gateway, like fal, reports a failed job as finished and says why in its result.
        raise RuntimeError(f"the local GPU gateway could not make it ({response.status_code}): "
                           f"{str(response.text)[:800]}")
    return localize(response.json())


def wait_for(job: dict[str, Any], *, interval: float = POLL_SECONDS) -> dict[str, Any]:
    """Follow a job on the gateway until it is done, for at most the generation wait, and return its
    result. A job still running then raises TimeoutError: resume it, never make it again."""
    import requests

    if not enabled():
        raise GatewayError(f"this was sent to the local GPU gateway, which is not set up now ({URL_ENV})")
    for field in ("status_url", "response_url"):
        if not job_link_ok(job.get(field), local=True):
            raise ValueError("Invalid local gateway job URL")
    deadline = time.monotonic() + wait_seconds()
    misses = 0
    while True:
        try:
            response = requests.get(job["status_url"], headers=headers(), timeout=20)
        except (requests.ConnectionError, requests.Timeout) as exc:
            misses += 1
            if misses > POLL_MISSES:
                raise GatewayUnreachable(_POLL_DOWN.format(url=base_url())) from exc
            time.sleep(interval)
            continue
        misses = 0
        response.raise_for_status()
        status = str((response.json() or {}).get("status") or "UNKNOWN").upper()
        if status == "COMPLETED":
            return fetch_result(job["response_url"])
        if status in {"FAILED", "CANCELLED"}:
            raise RuntimeError(f"the local GPU gateway's job was {status.lower()}")
        if time.monotonic() >= deadline:
            raise TimeoutError("the local GPU has not finished this yet; resume the existing job, "
                               "do not make it again")
        time.sleep(interval)


# -- start-up ---------------------------------------------------------------------------------------
def startup_report(settings: Any = None) -> list[tuple[str, str]]:
    """What the engine says about local mode when it starts, as (level, message) pairs: nothing when
    it is off. Never fatal: a video that needs the gateway fails then, by name."""
    if not enabled():
        return []
    try:
        url, wanted = base_url(), mode()
    except GatewayError as exc:
        return [("error", f"local GPU mode is set up wrongly: {exc}")]
    report = [("info", f"local GPU mode: H3 takes and clips go to {url} (mode {wanted}, {slots()} at a "
                       f"time, up to {wait_seconds() / 60:.0f} minutes a generation)")]
    try:
        import requests

        ready = requests.get(f"{url}/ready", headers=headers(), timeout=3)
        report.append(("info" if ready.status_code == 200 else "warning",
                       f"the local GPU gateway's /ready answered {ready.status_code}"))
    except Exception as exc:
        report.append(("warning", f"the local GPU gateway does not answer yet ({type(exc).__name__}); "
                                  "start FalClone before the first video"))
    sessions = int(getattr(settings, "agent_concurrency", 0) or 0)
    if sessions > slots():
        report.append(("warning", f"AGENT_CONCURRENCY is {sessions}, above the GPU's {slots()}: several "
                                  "directors then wait for the GPU with their session clocks running"))
    if not (os.environ.get("AGENT_BASH_TIMEOUT_MINUTES") or "").strip():
        report.append(("warning", "AGENT_BASH_TIMEOUT_MINUTES is not set: a director waits at most 30 "
                                  "minutes on one command, too little for a burst on one GPU"))
    wall = float(getattr(settings, "agent_wall_time_minutes", 45) or 45)
    if wall <= 45:
        report.append(("warning", f"AGENT_WALL_TIME_MINUTES is {wall:g}: too short for a chapter made on "
                                  "one GPU"))
    return report
