"""Meta's Muse Video 2 on fal: what a "high" quality job makes its footage with.

The director calls the same two tools in every job: ``fal_avatar`` for takes, ``h3_max_video`` for
clips. In a job whose ``options.quality`` is "high" (``job_options.high_quality``) both send the
call here, whatever model it names; in a normal job neither can. That is on purpose: no tool lists
Muse among its models, so the choice is the client's and never the director's.

Measured on 2026-12-18, on the same pictures and the same voice lines as H3:

- whole seconds only, 4 to 30, and a clip is exactly as long as asked (720P, 24 frames a second);
- given a voice line, it says it: the sound came back unshifted in 6 of 6 takes. Its lips close
  about one frame BEFORE the sound, so a take's picture is held back one frame (``take_picture``);
- a clip opens on the picture it is given when that has the clip's own shape. Ours are 2:3, so
  they are cropped here, to the part of them the finished frame shows;
- its files are labelled BT.601, and they are: a colour chart came back 3 levels off on average
  read that way, and 7 (22 at worst) read as BT.709. The label must stay with the picture;
- when Meta is busy a request ends in a server error (504) after 6 to 20 seconds. That is not billed,
  comes in bursts (7 of 18 requests within three minutes, then none) and has nothing to do with the
  picture or the prompt: the two clips that failed three times in a row worked unchanged a minute
  later. So it is sent again for minutes, not for seconds;
- Meta checks the finished video against its content policy, and says the same request can fail
  that check once and pass it the next time.

When there is still no clip after all that, ``NoClip`` tells the tool to make that one on H3 Max, at
the same price a second: no video is ever lost to this model.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import re
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

import requests

MODEL = "muse-video-2"
ROUTES = {
    "text": "meta/muse-video-2/text-to-video",
    "image": "meta/muse-video-2/image-to-video",
    "reference": "meta/muse-video-2/reference-to-video",
}
# fal's list price. Until 1 January 2027 fal bills half of it (billing events, 2026-12-18);
# settlement replaces every estimate with the real bill either way (lib/fal_billing.py).
USD_PER_SECOND = 0.08
MIN_SECONDS, MAX_SECONDS = 4, 30
# A take's clip holds the line and at least this much after it, so the last word is never cut short.
TAKE_TAIL_SECONDS = 0.1

# One clip, every try included: past this the clip is made on H3 Max instead. No try starts after
# _LAST_TRY_SECONDS, because a clip takes 30 to 60 seconds once Meta starts on it.
_GIVE_UP_SECONDS = 360
_LAST_TRY_SECONDS = 250
_POLL_SECONDS = 3
_STATUS_ERRORS = 10  # status reads in a row that may fail before the request counts as lost
_BUSY_PAUSES = (5, 10, 15, 20)  # before each new try of a request that failed on their side; the last repeats
_BLOCKED_TRIES = 2  # a request their content check refused is sent once more, as Meta suggests

# shape -> the size a picture is sent at
SHAPES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "3:4": (1080, 1440), "4:3": (1440, 1080),
          "1:1": (1080, 1080), "21:9": (2520, 1080)}

T = TypeVar("T")


# -- length and price --------------------------------------------------------------------
def whole_seconds(seconds: float) -> int:
    """The clip length asked for, which is also the one that comes back and the one fal bills."""
    return min(MAX_SECONDS, max(MIN_SECONDS, math.ceil(float(seconds) - 1e-6)))


def take_seconds(line_seconds: float) -> int:
    return whole_seconds(float(line_seconds) + TAKE_TAIL_SECONDS)


def price(clip_seconds: float) -> float:
    return round(USD_PER_SECOND * whole_seconds(clip_seconds), 4)


# -- what a call ends in -------------------------------------------------------------------
@dataclass
class Clip:
    """A finished clip. ``abandoned`` are the ids of requests that gave none: kept for the record,
    apart from ``request_id``, because settlement needs a bill for every id it is given and a
    failed request has none."""

    path: Path
    seconds: int
    endpoint: str
    request_id: str
    abandoned: list[str] = field(default_factory=list)
    troubles: list[str] = field(default_factory=list)
    blocked: int = 0

    @property
    def cost_usd(self) -> float:
        return price(self.seconds)

    def operator_note(self, output_path: Any) -> str | None:
        """Content checks are worth knowing about even when the next try passed: how often they
        happen decides whether this model suits the clients' ads. A server error is not."""
        return (f"quality: {Path(str(output_path)).name} was refused by the model's content check and passed "
                "when sent again" if self.blocked else None)


class NoClip(RuntimeError):
    """Every try ended without a clip (or the request is one this model does not take)."""

    def __init__(self, troubles: list[str], abandoned: list[str] | None = None):
        times = {trouble: troubles.count(trouble) for trouble in troubles}  # in order, each said once
        super().__init__("; ".join(f"{trouble}, {n} times" if n > 1 else trouble for trouble, n in times.items()))
        self.abandoned = list(abandoned or [])

    def operator_note(self, output_path: Any) -> str:
        return f"quality: {Path(str(output_path)).name} was made on H3 Max instead: {self}"


class ClipLost(RuntimeError):
    """The clip was made, and billed, and could not be brought here."""

    def __init__(self, message: str, request_id: str, cost_usd: float):
        super().__init__(message)
        self.request_id, self.cost_usd = request_id, cost_usd


class _Busy(Exception):
    """It failed on their side: the same request is worth sending again after a pause."""


class _Blocked(Exception):
    """Their content check refused it."""


class _Refused(Exception):
    """They will not take this request, however often it is sent."""


class _TooLong(Exception):
    """No clip within the time one clip may take."""


# -- pictures --------------------------------------------------------------------------------
def video_shape() -> str:
    from tools.job_options import job_profile

    return "16:9" if job_profile() == "youtube" else "9:16"


def shape_for(width: int, height: int) -> str:
    """The shape of a clip made from a picture this size: the video's own whenever that shows at
    least four fifths of the picture (a 2:3 picture in a 9:16 video does), and for any other (a
    square, a wide one) the nearest shape the model makes, so that little of it is cut away."""
    ratio = width / height

    def shown(shape: str) -> float:
        wide, high = SHAPES[shape]
        return min(ratio * high / wide, wide / high / ratio)

    own = video_shape()
    return own if shown(own) >= 0.8 else max(SHAPES, key=shown)


def _bytes_of(source: str | Path) -> bytes:
    if isinstance(source, str) and source.startswith("data:"):
        return base64.b64decode(source.split(",", 1)[1])
    return Path(source).read_bytes()


def picture(source: str | Path, shape: str | None = None) -> tuple[Path, str]:
    """A local picture (or a data URI) as the model is sent it: cropped around its middle to the
    clip's shape. Returns the file and that shape."""
    from PIL import Image, ImageOps

    raw = _bytes_of(source)
    with Image.open(io.BytesIO(raw)) as opened:
        profile = opened.info.get("icc_profile") if opened.mode == "RGB" else None
        image = ImageOps.exif_transpose(opened)
        if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
            cut_out = image.convert("RGBA")
            image = Image.new("RGB", cut_out.size, "white")
            image.paste(cut_out, mask=cut_out.getchannel("A"))
        image = image.convert("RGB")
        shape = shape or shape_for(*image.size)
        folder = Path(tempfile.gettempdir()) / "openmontage_model_inputs"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{hashlib.sha1(raw).hexdigest()[:16]}-{shape.replace(':', 'x')}.jpg"
        # Takes made at the same time share one portrait: each writes its own file, then puts it in place.
        draft = folder / f"{uuid.uuid4().hex}.jpg"
        lanczos = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        ImageOps.fit(image, SHAPES[shape], method=lanczos).save(
            draft, "JPEG", quality=95, subsampling=0, icc_profile=profile)
    os.replace(draft, target)
    return target, shape


# -- the calls ---------------------------------------------------------------------------------
def _again(free_step: Callable[[], T], tries: int = 3) -> T:
    """A step that costs nothing (an upload, a download) is simply tried again."""
    for left in range(tries - 1, -1, -1):
        try:
            return free_step()
        except Exception:
            if not left:
                raise
            time.sleep(_POLL_SECONDS)
    raise AssertionError("unreachable")


def _upload(path: Path, api_key: str) -> str:
    from tools.avatar.fal_avatar import FalAvatar

    return _again(lambda: FalAvatar._upload(path, api_key))


def _headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Key {api_key}", "Content-Type": "application/json"}


def _reason(text: str) -> str:
    """The sentence in an error answer ({"detail": [{"msg": ...}]}), or the answer as it is."""
    try:
        detail = json.loads(text)["detail"]
        said = "; ".join(str(item["msg"]) for item in detail) if isinstance(detail, list) else str(detail)
    except (ValueError, KeyError, TypeError):
        said = text
    return " ".join(said.split())[:200]


def _problem(response: Any) -> Exception:
    """What an error answer means for the request: worth another try, blocked, or refused."""
    text = str(getattr(response, "text", "") or "")
    code = int(response.status_code)
    said = f"{code} {_reason(text)}".strip()
    if "content_policy" in text.lower():
        return _Blocked(f"its content check refused it ({said})")
    retryable = str((getattr(response, "headers", None) or {}).get("x-fal-retryable", "")).lower() == "true"
    if code >= 500 or code in (408, 425, 429) or retryable:
        return _Busy(f"it failed on their side ({said})")
    return _Refused(f"it was refused ({said})")


def _submit(endpoint: str, payload: dict[str, Any], api_key: str) -> dict[str, Any]:
    try:
        response = requests.post(f"https://queue.fal.run/{endpoint}", headers=_headers(api_key),
                                 json=payload, timeout=60)
    except requests.RequestException as exc:
        raise _Busy(f"it could not be sent ({type(exc).__name__})") from exc
    if response.status_code >= 300:
        raise _problem(response)
    request = response.json()
    for name in ("status_url", "response_url"):
        address = urlparse(str(request.get(name) or ""))
        if address.scheme != "https" or address.netloc != "queue.fal.run":
            raise _Busy("the answer gave no address to follow it")
    return request


def _wait(request: dict[str, Any], api_key: str, deadline: float) -> str:
    """Follow one request to its end. Returns the address of the clip."""
    errors = 0
    while True:
        if time.monotonic() >= deadline:
            _cancel(request, api_key)
            raise _TooLong(f"no clip within {_GIVE_UP_SECONDS // 60} minutes")
        time.sleep(_POLL_SECONDS)
        try:
            answer = requests.get(request["status_url"], headers=_headers(api_key), timeout=20)
            answer.raise_for_status()
            status = str(answer.json().get("status") or "").upper()
        except Exception as exc:
            errors += 1
            if errors >= _STATUS_ERRORS:
                _cancel(request, api_key)
                raise _Busy(f"its status could not be read ({type(exc).__name__})") from exc
            continue
        errors = 0
        if status == "COMPLETED":
            break
        if status in ("FAILED", "CANCELLED", "ERROR"):
            raise _Busy(f"it ended as {status.lower()}")
    try:
        response = _again(lambda: requests.get(request["response_url"], headers=_headers(api_key), timeout=60))
    except requests.RequestException as exc:
        raise _Busy(f"its result could not be read ({type(exc).__name__})") from exc
    if response.status_code >= 300:
        raise _problem(response)
    result = response.json()
    address = (result.get("video") or {}).get("url") if isinstance(result, dict) else None
    if not address:
        raise _Busy("its result named no video")
    return str(address)


def _cancel(request: dict[str, Any], api_key: str) -> None:
    """Ask fal to drop a request given up on while it runs. Best effort: nothing depends on it."""
    address = str(request.get("cancel_url") or "")
    if urlparse(address).netloc != "queue.fal.run":
        return
    try:
        requests.put(address, headers=_headers(api_key), timeout=15)
    except Exception:
        pass


def _download(address: str, path: Path) -> None:
    def fetch() -> bytes:
        response = requests.get(address, timeout=300)
        response.raise_for_status()
        if not response.content:
            raise ValueError("the file was empty")
        return response.content

    content = _again(fetch)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(content)
    os.replace(part, path)


def make(route: str, payload: dict[str, Any], *, output_path: str | Path, api_key: str) -> Clip:
    """One paid clip, sent again when it fails on their side or at their content check. Raises
    ``NoClip`` when there is none to be had, and ``ClipLost`` when one was made and lost."""
    from jsonschema import Draft202012Validator

    from tools.fal_media import CONTRACTS

    endpoint = ROUTES[route]
    payload = {**payload, "resolution": "720p"}
    wrong = next(iter(Draft202012Validator(CONTRACTS[endpoint]["input_schema"]).iter_errors(payload)), None)
    if wrong is not None:
        raise NoClip([f"the request is not one this model takes ({wrong.message[:200]})"])
    started = time.monotonic()
    deadline = started + _GIVE_UP_SECONDS
    troubles: list[str] = []
    abandoned: list[str] = []
    busy = blocked = 0
    while True:
        request: dict[str, Any] = {}
        pause: float | None = None  # None: not worth another try
        try:
            request = _submit(endpoint, payload, api_key)
            address = _wait(request, api_key, deadline)
            break
        except _Busy as exc:
            trouble = exc
            pause = _BUSY_PAUSES[min(busy, len(_BUSY_PAUSES) - 1)]
            busy += 1
        except _Blocked as exc:
            trouble = exc
            blocked += 1
            pause = 0 if blocked < _BLOCKED_TRIES else None
        except (_Refused, _TooLong) as exc:
            trouble = exc
        troubles.append(str(trouble).replace(api_key, "[REDACTED]"))
        if request.get("request_id"):
            abandoned.append(str(request["request_id"]))
        if pause is None or time.monotonic() + pause > started + _LAST_TRY_SECONDS:
            raise NoClip(troubles, abandoned)
        time.sleep(pause)

    target = Path(output_path)
    request_id = str(request.get("request_id") or "")
    clip = Clip(path=target, seconds=int(payload["duration"]), endpoint=endpoint, request_id=request_id,
                abandoned=abandoned, troubles=troubles, blocked=blocked)
    try:
        _download(address, target)
    except Exception as exc:
        raise ClipLost(f"the clip was made but could not be downloaded ({type(exc).__name__})",
                       request_id, clip.cost_usd) from exc
    return clip


# -- takes: a person saying one prepared line ----------------------------------------------------
def spoken_words(audio: str | Path) -> str | None:
    """What a prepared line says, from the kit's own record of it (``work/kit/voice.json``, written
    by `kit voice` beside the audio it lists). None for audio the kit did not prepare."""
    audio = Path(audio)
    folder = audio.resolve().parent  # <project>/assets/audio
    for project in (os.environ.get("OPENMONTAGE_PROJECT_DIR"), folder.parent.parent):
        if not project:
            continue
        try:
            voice = json.loads((Path(project) / "work" / "kit" / "voice.json").read_text(encoding="utf-8"))
            for line in voice.get("lines") or []:
                parts = line.get("parts") or []
                for part in parts:
                    if Path(str(part.get("audio") or "")).name != audio.name:
                        continue
                    text = str(line.get("text") or "")
                    if len(parts) > 1:  # a long line is split over takes: this one says only its own words
                        text = (" " if " " in text.strip() else "").join(str(w.get("text") or "") for w in part["words"])
                    # A direction for the voice ("[laughs]") is not a word of the line.
                    text = " ".join(re.sub(r"\[[^\]]*\]", " ", text).split())
                    return text or None
        except (OSError, ValueError, KeyError, AttributeError):
            continue
    return None


def take_prompt(direction: str, words: str | None, line_seconds: float, clip_seconds: int) -> str:
    """The performance, then second by second who says what. Meta's own line for a voice that must
    come back unchanged stands last, where its guide puts it."""
    said = ('the person from @Image1 says, "' + words.replace('"', "'") + '"' if words
            else "the person from @Image1 says every word of @Audio1")
    return (
        "One continuous shot, no cuts. The clip opens directly on @Image1 as its very first frame and keeps "
        "that exact framing, light and room to the end.\n"
        f"{direction.strip()[:7000]}\n"
        f"0.0-{line_seconds:.1f} s: {said}\n"
        f"{line_seconds:.1f}-{clip_seconds}.0 s: the same person keeps looking into the camera with a closed, "
        "relaxed smile.\n"
        "Copy the audio from @Audio1 exactly without any changes.")


def take(*, image: str | Path, audio: Path, line_seconds: float, direction: str | None,
         output_path: str | Path, api_key: str) -> Clip:
    """The raw clip of one line: the portrait, and the line followed by silence to the clip's end.
    The caller lays the line's own recording over it and cuts it to the line (``take_picture``)."""
    seconds = take_seconds(line_seconds)
    target = Path(output_path)
    if str(image).startswith(("http://", "https://")):
        image_url, shape = str(image), video_shape()
    else:
        file, shape = picture(image)
        image_url = _upload(file, api_key)
    padded = target.with_name(f".{target.stem}.{uuid.uuid4().hex[:8]}.wav")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(audio), "-vn", "-af", f"apad=whole_dur={seconds}",
                        "-t", str(seconds), "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(padded)],
                       check=True, capture_output=True, timeout=120)
        audio_url = _upload(padded, api_key)
    finally:
        padded.unlink(missing_ok=True)
    prompt = take_prompt(direction or "The person talks straight into the camera, natural and energetic.",
                         spoken_words(audio), line_seconds, seconds)
    return make("reference", {"prompt": prompt, "reference_image_urls": [image_url],
                              "reference_audio_urls": [audio_url], "duration": seconds, "aspect_ratio": shape},
                output_path=target, api_key=api_key)


def take_picture() -> str:
    """The ffmpeg filter a take's picture goes through on its way to the delivered file: held back
    by one frame, which puts the lips on the sound."""
    return "tpad=start=1:start_mode=clone"


# -- clips: everything else that moves -------------------------------------------------------------
_SOMEONE_SPEAKS = re.compile(r"\b(?:say|says|saying|speak\w*|talk\w*|sing|sings|singing|shout\w*|whisper\w*|speech)\b", re.I)


def _shot_prompt(prompt: str) -> str:
    """A shot's sound is ours (the voice, the music), and Muse may make people in it talk by itself.
    A prompt that speaks of talking is left as it was written."""
    prompt = str(prompt).strip()[:9000]
    return prompt if _SOMEONE_SPEAKS.search(prompt) else f"{prompt} No speech."


def shot(request: dict[str, Any], *, output_path: str | Path, api_key: str) -> Clip:
    """One clip without a take, from the request H3 Max would have been sent
    (``FalMedia.build_request``): the same prompt, pictures and length on this model."""
    for name, what in (("reference_video_urls", "a reference video"), ("target_audio_url", "a pinned soundtrack"),
                       ("middle_image_url", "a picture for its middle")):
        if request.get(name):
            raise NoClip([f"the request has {what}, which this model does not take"])
    prompt = _shot_prompt(request["prompt"])
    first, last = request.get("image_url"), request.get("end_image_url")
    references = [str(url) for url in request.get("reference_image_urls") or []]
    voices = [str(url) for url in request.get("reference_audio_urls") or []]
    asked = request.get("aspect_ratio")
    shape = asked if asked in SHAPES else None
    payload: dict[str, Any] = {"duration": whole_seconds(request.get("duration") or 5)}

    def frame(source: str) -> str:
        """A picture the clip opens or ends on, in the clip's shape (the first one settles it)."""
        nonlocal shape
        if not source.startswith("data:"):
            return source
        file, shape = picture(source, shape)
        return _upload(file, api_key)

    if first and not last and not references and not voices:
        image_url = frame(first)
        return make("image", {**payload, "prompt": prompt, "image_url": image_url, "aspect_ratio": shape or video_shape()},
                    output_path=output_path, api_key=api_key)
    if not (first or last or references or voices):
        return make("text", {**payload, "prompt": prompt, "aspect_ratio": shape or video_shape()},
                    output_path=output_path, api_key=api_key)

    # Everything else is a reference clip: the prompt calls each picture by its place in the list.
    # H3's "Image 1" is "@Image1" here, and the frames the clip opens and ends on come after them.
    pictures = [url if not url.startswith("data:") else _upload(_plain_file(url), api_key) for url in references]
    prompt = re.sub(r"(?<!@)\b(Image|Audio) (\d+)\b", r"@\1\2", prompt)
    opening = []
    if first:
        pictures.append(frame(first))
        opening.append(f"opens exactly on @Image{len(pictures)} as its very first frame")
    if last:
        pictures.append(frame(last))
        opening.append(f"ends exactly on @Image{len(pictures)} as its very last frame")
    if opening:
        prompt = f"The clip {' and '.join(opening)}.\n{prompt}"
    payload.update(prompt=prompt, aspect_ratio=shape or video_shape())
    if pictures:
        payload["reference_image_urls"] = pictures
    if voices:
        payload["reference_audio_urls"] = voices
    return make("reference", payload, output_path=output_path, api_key=api_key)


def _plain_file(data_uri: str) -> Path:
    """A reference picture sent inline, as a file: a reference is a subject, not a frame, so it is
    never cropped."""
    from PIL import Image

    raw = _bytes_of(data_uri)
    folder = Path(tempfile.gettempdir()) / "openmontage_model_inputs"
    folder.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw)) as image:
        kind = (image.format or "PNG").lower()
    target = folder / f"{uuid.uuid4().hex}.{'jpg' if kind == 'jpeg' else kind}"
    target.write_bytes(raw)
    return target
