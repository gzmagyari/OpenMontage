"""Generate music with Google Lyria 3.5 through fal.ai.

The default music bed for videos since 2026-11-10: $0.10 a track, flat, against $0.60 per
started minute for ElevenLabs Music. Uses OpenMontage's shared ``FAL_KEY`` credential and the
fal.ai queue API, then downloads the generated MP3 to a project-local path.

What the model does, measured on three tracks (2026-11-10):
- its only input is the prompt: no length field, no negative prompt;
- it returns about a minute (59.8 to 63.4 s) even when the prompt asks for 30 seconds, and
  stretches a timed plan over that minute, so a length here is a wish, not a contract. The
  video kit's mix cuts the music at the video's end and fades it out, so a longer track is
  simply cut; this tool asks for more than the video needs and reports what really came back;
- a section plan with timestamps is followed in order (six asked, six returned), not to the
  second (an intro asked for 4 s ran 10 s);
- asked for an instrumental it returns one, and says so: its ``lyrics`` field then holds
  section markers alone (``[[A0]]``, ``[[B1]]`` ...).

How long it takes, from fal's own request log (47 requests on the account, 2026-11-10 to 19):
generating takes 17 to 37 s (median 26 s), and waiting for a machine 0.4 s typically and 92 s
at worst. One request started at once, generated for 960 s and then failed with a server error
(2026-11-19; fal did not bill it). So a request queued or generating far past those figures is
treated as stuck: it is cancelled and sent once more. fal accepts the cancel but does not stop
a request that is already generating: a live check on 2026-11-19 gave one up after 7 s, and it
ran on, finished and was billed. Giving up too early therefore costs a second track, which the
90 s limit (2.5x the slowest generation) makes rare.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    RetryPolicy,
    ToolResult,
    ToolRuntime,
    ToolStability,
    ToolStatus,
    ToolTier,
)


class _Lost(Exception):
    """A request that will not deliver (stuck, or failed on fal's side): cancel it and send a
    fresh one."""


class _Refused(Exception):
    """fal refused the request itself (its words, the key): the same request would be refused
    again, so it is not sent twice."""


class FalLyriaMusic(BaseTool):
    """Generate a music track with Lyria 3.5 through fal.ai."""

    name = "fal_lyria_music"
    version = "0.1.0"
    tier = ToolTier.GENERATE
    capability = "music_generation"
    provider = "fal.ai"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.ASYNC
    determinism = Determinism.STOCHASTIC
    runtime = ToolRuntime.API

    dependencies = ["env:FAL_KEY"]
    install_instructions = (
        "Set FAL_KEY to a fal.ai API key. "
        "Get one at https://fal.ai/dashboard/keys"
    )
    fallback_tools = ["fal_elevenlabs_music", "music_gen"]
    agent_skills = ["lyria", "music"]

    capabilities = [
        "generate_background_music",
        "generate_instrumental",
    ]
    supports = {
        "instrumental": True,
        "style_control": True,
        "exact_duration": False,
    }
    best_for = [
        "the music bed of a short video: made to order for a flat $0.10",
        "music in a style, mood and instrumentation the client asked for",
        "a section plan followed in order (intro, groove, lift, ending)",
    ]
    not_good_for = [
        "an exact length or a hit on an exact second (use fal_elevenlabs_music)",
        "tracks under a minute as delivered: it returns about a minute and the mix cuts it",
        "offline generation",
    ]

    input_schema = {
        "type": "object",
        "required": ["prompt", "duration_seconds"],
        "properties": {
            "prompt": {
                "type": "string",
                "description": "The music: genre, mood, instruments, tempo, and optionally a section "
                               "plan with timestamps (followed in order, not to the second)",
            },
            "duration_seconds": {
                "type": "number",
                "minimum": 3,
                "maximum": 170,
                "description": "The length the track has to cover: the video's length. The track that "
                               "comes back is longer (about a minute, more when this asks for more); "
                               "`kit mix` cuts it at the video's end and fades it out",
            },
            "force_instrumental": {
                "type": "boolean",
                "default": True,
                "description": "Ask for music without any voice",
            },
            "output_path": {
                "type": "string",
                "default": "fal_lyria_music.mp3",
            },
        },
    }

    resource_profile = ResourceProfile(
        cpu_cores=1,
        ram_mb=256,
        vram_mb=0,
        disk_mb=50,
        network_required=True,
    )
    retry_policy = RetryPolicy(
        max_retries=0,
        retryable_errors=["rate_limit", "timeout"],
    )
    idempotency_key_fields = ["prompt", "duration_seconds", "force_instrumental"]
    side_effects = [
        "writes an MP3 file to output_path",
        "submits one paid fal.ai generation request",
    ]
    user_visible_verification = [
        "Listen to the generated music for mood and mix, and for a voice where none was asked",
    ]

    _MODEL = "google/lyria-3.5"
    _QUEUE_URL = f"https://queue.fal.run/{_MODEL}"
    # fal bills one generation, whatever its length (billing events for three tracks, 2026-11-10).
    _PRICE_USD = 0.10
    _POLL_INTERVAL_SECONDS = 2
    # Past these a request is stuck (see the module notes): 2x the worst queue wait seen, and
    # 2.5x the slowest generation.
    _MAX_QUEUE_SECONDS = 180
    _MAX_RUN_SECONDS = 90
    _ATTEMPTS = 2
    # Every attempt together, so a call always returns inside an agent's 10-minute command.
    _MAX_TOTAL_SECONDS = 480
    _MAX_STATUS_ERRORS = 5
    _FETCH_TRIES = 3
    _INSTRUMENTAL = ("Instrumental only: no lead or backing vocals, no singing, no lyrics, no speech, "
                     "no choir, no humming, no vocal samples.")
    # Section markers ([[A0]]) and timings ([12.0:], [:]) are all an instrumental's `lyrics` holds.
    _LYRIC_MARKS = re.compile(r"\[\[[^\]]*\]\]|\[[\d.:\s]*\]")

    def _get_api_key(self) -> str | None:
        return os.environ.get("FAL_KEY") or os.environ.get("FAL_AI_API_KEY")

    def get_status(self) -> ToolStatus:
        return ToolStatus.AVAILABLE if self._get_api_key() else ToolStatus.UNAVAILABLE

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        """$0.10 a generation, flat."""
        return self._PRICE_USD

    @staticmethod
    def _length_wish(needed_seconds: float) -> str:
        """What the prompt asks for so that the track covers ``needed_seconds``: the model's own
        minute for anything up to 50 s, otherwise the next half minute that leaves 10 s to spare."""
        if needed_seconds <= 50:
            return "A one-minute track."
        seconds = math.ceil((float(needed_seconds) + 10) / 30) * 30
        if seconds % 60 == 0:
            minutes = seconds // 60
            return f"A {minutes}-minute track."
        return f"A {seconds}-second track."

    @classmethod
    def _model_prompt(cls, prompt: str, needed_seconds: float, instrumental: bool) -> str:
        parts = [str(prompt).strip()]
        if instrumental:
            parts.append(cls._INSTRUMENTAL)
        parts.append(cls._length_wish(needed_seconds))
        return " ".join(part for part in parts if part)

    @classmethod
    def _sung_words(cls, lyrics: Any) -> str:
        """The words of the returned ``lyrics`` once its section markers and timings are taken
        out: empty for an instrumental."""
        if not isinstance(lyrics, str):
            return ""
        return " ".join(cls._LYRIC_MARKS.sub(" ", lyrics).split())

    @staticmethod
    def _probe_seconds(path: Path) -> float | None:
        if not shutil.which("ffprobe"):
            return None
        try:
            proc = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                capture_output=True, text=True, timeout=30, check=False)
            return float(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip() else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def _submit(self, requests: Any, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        """Put one request in fal's queue; returns fal's answer with the addresses to follow it."""
        try:
            response = requests.post(self._QUEUE_URL, headers=headers, json=payload, timeout=30)
        except Exception as exc:
            raise _Lost(f"it could not be sent ({exc})") from exc
        code = int(getattr(response, "status_code", 200) or 200)
        if code >= 500 or code == 429:
            raise _Lost(f"fal answered {code} when it was sent")
        if code >= 400:
            raise _Refused(f"fal.ai refused the request ({code}): {str(getattr(response, 'text', ''))[:600]}")
        data = response.json()
        if not isinstance(data, dict) or not data.get("status_url") or not data.get("response_url"):
            raise _Lost("fal's answer gave no address to follow it")
        return data

    def _wait(self, requests: Any, headers: dict[str, str], queue_data: dict[str, Any],
              deadline: float) -> dict[str, Any]:
        """Follow one request to its result. Raises _Lost when it is stuck (queued or generating
        past the limits, or past the call's deadline) or failed on fal's side, and _Refused when
        fal refuses it."""
        submitted = time.monotonic()
        running_since: float | None = None
        status_errors = 0
        while True:
            now = time.monotonic()
            if now >= deadline:
                raise _Lost(f"no result within the call's {self._MAX_TOTAL_SECONDS} s")
            if running_since is None and now - submitted > self._MAX_QUEUE_SECONDS:
                raise _Lost(f"waited {now - submitted:.0f} s in fal's queue without starting")
            if running_since is not None and now - running_since > self._MAX_RUN_SECONDS:
                raise _Lost(f"still generating after {now - running_since:.0f} s "
                            "(a normal run takes under 40 s)")
            time.sleep(self._POLL_INTERVAL_SECONDS)
            try:
                response = requests.get(queue_data["status_url"], headers=headers, timeout=20)
                response.raise_for_status()
                status = str(response.json().get("status") or "").upper()
            except Exception as exc:
                status_errors += 1
                if status_errors >= self._MAX_STATUS_ERRORS:
                    raise _Lost(f"its status could not be read ({exc})") from exc
                continue
            status_errors = 0
            if status == "IN_PROGRESS":
                if running_since is None:
                    running_since = time.monotonic()
            elif status == "COMPLETED":
                break
            elif status in {"FAILED", "CANCELLED", "ERROR"}:
                raise _Lost(f"fal reported it {status.lower()}")

        response, problem = None, ""
        for fetch in range(self._FETCH_TRIES):
            try:
                response = requests.get(queue_data["response_url"], headers=headers, timeout=30)
                break
            except Exception as exc:  # the track exists: fetch it again, never generate it again
                problem = str(exc)
                if fetch + 1 < self._FETCH_TRIES:
                    time.sleep(self._POLL_INTERVAL_SECONDS)
        if response is None:
            raise RuntimeError(f"the finished result could not be fetched ({problem})")
        code = int(getattr(response, "status_code", 200) or 200)
        text = str(getattr(response, "text", ""))
        if code >= 500:
            raise _Lost(f"it ended in a server error ({code}): {text[:300]}")
        if code >= 400:
            # fal's own words (a refused prompt, for one) instead of a bare status code.
            raise _Refused(f"fal.ai result fetch failed ({code}): {text[:600]}")
        data = response.json()
        if not isinstance(data, dict):
            raise _Lost("its result could not be read")
        return data

    @staticmethod
    def _cancel(requests: Any, headers: dict[str, str], queue_data: dict[str, Any]) -> None:
        """Ask fal to stop a request given up on. fal answers 202 but a request already
        generating runs on (see the module notes). Best effort: nothing depends on it."""
        url = str(queue_data.get("cancel_url") or "")
        status_url = str(queue_data.get("status_url") or "")
        if not url and status_url.endswith("/status"):
            url = status_url[: -len("/status")] + "/cancel"
        if not url:
            return
        try:
            requests.put(url, headers=headers, timeout=15)
        except Exception:
            pass

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        api_key = self._get_api_key()
        if not api_key:
            return ToolResult(
                success=False,
                error="No fal.ai API key found. " + self.install_instructions,
            )

        needed = inputs.get("duration_seconds")
        if needed is None:
            return ToolResult(success=False, error="duration_seconds is required")
        needed = float(needed)
        if not 3 <= needed <= 170:
            return ToolResult(
                success=False,
                error="duration_seconds must be between 3 and 170",
            )
        if not str(inputs.get("prompt") or "").strip():
            return ToolResult(success=False, error="prompt is required")

        import requests

        started = time.time()
        deadline = time.monotonic() + self._MAX_TOTAL_SECONDS
        headers = {
            "Authorization": f"Key {api_key}",
            "Content-Type": "application/json",
        }
        instrumental = bool(inputs.get("force_instrumental", True))
        payload = {"prompt": self._model_prompt(inputs["prompt"], needed, instrumental)}
        output_path = Path(inputs.get("output_path", "fal_lyria_music.mp3"))
        lost: list[str] = []  # why each request given up on was given up
        abandoned: list[str] = []  # their fal request ids, for the record

        def failed(message: str, billed_id: str = "") -> ToolResult:
            data: dict[str, Any] = {"attempts": attempt, "abandoned_request_ids": abandoned}
            if billed_id:  # the track was made and billed, then lost on the way here
                data["request_ids"] = [billed_id]
            return ToolResult(
                success=False,
                error=f"fal.ai Lyria music generation failed: {message}".replace(api_key, "[REDACTED]"),
                data=data,
                cost_usd=self._PRICE_USD if billed_id else 0.0,
                duration_seconds=round(time.time() - started, 2),
            )

        attempt = 0
        result_data: dict[str, Any] | None = None
        queue_data: dict[str, Any] = {}
        while result_data is None:
            attempt += 1
            queue_data = {}
            try:
                queue_data = self._submit(requests, headers, payload)
                result_data = self._wait(requests, headers, queue_data, deadline)
            except _Refused as exc:
                return failed(str(exc))
            except _Lost as exc:
                request_id = str(queue_data.get("request_id") or "")
                if queue_data:
                    self._cancel(requests, headers, queue_data)
                if request_id:
                    abandoned.append(request_id)
                lost.append(f"request {attempt}: {exc}")
                if attempt >= self._ATTEMPTS or time.monotonic() >= deadline:
                    return failed("; ".join(lost))
            except Exception as exc:  # unforeseen: a paid call is never resent blind
                return failed(str(exc))

        request_id = str(queue_data.get("request_id") or "")
        try:
            audio_url = result_data["audio"]["url"]
        except (KeyError, TypeError):
            return failed("the result named no audio file", billed_id=request_id)
        content, problem = b"", "no answer"
        for fetch in range(self._FETCH_TRIES):
            try:
                audio_response = requests.get(audio_url, timeout=120)
                audio_response.raise_for_status()
                content = audio_response.content
                if content:
                    break
                problem = "the audio file was empty"
            except Exception as exc:
                problem = str(exc)
            if fetch + 1 < self._FETCH_TRIES:
                time.sleep(self._POLL_INTERVAL_SECONDS)
        if not content:
            return failed(f"the track was made but could not be downloaded ({problem})", billed_id=request_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(content)

        actual = self._probe_seconds(output_path)
        words = self._sung_words(result_data.get("lyrics"))
        notes = []
        if actual is not None and actual + 0.05 < needed:
            notes.append(f"the track is {actual:.1f} s, shorter than the {needed:g} s asked for: the music "
                         "ends before the video does")
        if instrumental and words:
            notes.append("the model returned sung words although an instrumental was asked for; "
                         "listen before using it, or generate again")
        data = {
            "provider": "fal.ai",
            "model": self._MODEL,
            "prompt": inputs["prompt"],
            "model_prompt": payload["prompt"],
            # The file's real length; `needed_seconds` is what the caller asked it to cover.
            "duration_seconds": round(actual, 2) if actual is not None else None,
            "needed_seconds": needed,
            "force_instrumental": instrumental,
            "sung_words": bool(words),
            "output": str(output_path),
            "format": "mp3",
            # For the job's ledger: settlement checks the estimate against fal's billing by id.
            "request_ids": [request_id] if request_id else [],
            "attempts": attempt,
        }
        if notes:
            data["note"] = "; ".join(notes)
        if lost:
            data["abandoned_request_ids"] = abandoned
            data["operator_note"] = (f"fal_lyria_music: {'; '.join(lost)}; given up and sent again, "
                                     f"and request {attempt} made the track")
        return ToolResult(
            success=True,
            data=data,
            artifacts=[str(output_path)],
            cost_usd=self._PRICE_USD,
            duration_seconds=round(time.time() - started, 2),
            model=self._MODEL,
        )
