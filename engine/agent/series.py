"""A long video made as chapters in parallel, then joined (JobKind.SERIES), and everything that is
later done to it: stopped and resumed, and changed by typing.

One director session is sequential in its thinking, and that thinking grows with the number
of shots: a 55 s video took 8.5 minutes with a paid tool running during only 116 s of them
(job_0a3ec114161bd2f2, 2026-11-19). So a long video is made in three stages:

1. PLAN - one director (the showrunner) decides what must be the same across the whole
   video: the script split into chapters, the presenter portrait, the voice (every line
   spoken in one call), the look, and a description of the music. No footage.
2. CHAPTERS - one ordinary video job per chapter, all started at once by this runner (a
   director that is merely allowed to delegate never does), each seeded with the plan's
   portrait, voice, recordings and look. The wall time is the slowest chapter. Meanwhile
   this runner makes the music bed: only the join needs it, so a slow or stuck music call
   costs no time (one generated for 960 s on 2026-11-19 and held up every chapter).
3. JOIN - the chapter videos in order, one music bed under the joined voice with every
   chapter's music stops moved to their place, loudness, cover, post text, one cost ledger.

A chaptered video is worked on by a CHAIN of jobs that share one project (the first job's) and
one state file in it:

- the SERIES job plans and produces it (`run_series`);
- a RESUME job continues one that was stopped, or that stopped itself because a chapter could not
  be made or the budget could not start the remaining chapters (`resume_series`): the plan is
  never paid twice and finished chapters are kept;
- a REVISE job changes the finished video (`revise_series`): the showrunner's session decides
  which chapters the change touches, each touched chapter is changed by its own director in its
  own project, untouched chapters are not opened, and the join runs again.

Each of those jobs bills only what it adds. Its bill shows its chapters' bills while they are being
made, its chat stream carries their notes and steps, and a change to its budget reaches them.

Plan: MultiSaaS-batch/tikvid/plans/dev_plans/openmontage_segmented_production.md, and
MultiSaaS/plans/dev_plans/youvid_youtube_video_app.md (steps E1, E2 and E9).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.agent.brief import (build_plan_brief, build_series_revise_prompt, clean_quality, clean_resolution,
                                realism_on)
from engine.jobs.context import JobContext, JobFailed, JobStopped
from engine.jobs.models import CostLine, Job, JobKind, JobStatus

log = logging.getLogger(__name__)

AUTO_SEGMENT_ABOVE_SECONDS = 90.0
DEFAULT_CHAPTER_SECONDS = 60.0
CHAPTER_POLL_SECONDS = 3.0
# Speech runs about 2.5 words a second, about 6 characters a word.
_CHARACTERS_PER_SECOND = 15.0
_PRESENTER_REF = "01_presenter_portrait.png"
_STATE = Path("artifacts") / "series_state.json"
# What the client uploaded, as a chapter needs it: file name, role and the client's own note.
_REFERENCES = Path("artifacts") / "references.json"
_UPLOADED_PRESENTER = ("the client's own photo of the presenter. The portrait above was made from it: film from "
                       "the portrait, and hold the likeness against this photo")
# A video site's rules for the chapters it shows in its player.
MIN_VIDEO_CHAPTERS = 3
MIN_VIDEO_CHAPTER_SECONDS = 10.0

# The music bed, made by this runner while the chapters are made.
MUSIC_CALLS = 3  # calls of the music tool; each already resends a stuck request once
MUSIC_PAUSE_SECONDS = 30.0  # between calls, to ride out a short outage
MUSIC_GRACE_SECONDS = 120.0  # how long the join waits for a bed still being made
MUSIC_PRICE_USD = 0.10
# One track is at most this long. A video up to five minutes gets one, looped by the join (as every
# video made so far); a longer one gets several tracks from the one description, crossfaded into
# one bed, so the same two and a half minutes are not heard ten times over half an hour.
MUSIC_TRACK_SECONDS = 170.0
MUSIC_ONE_TRACK_UP_TO_SECONDS = 300.0
MUSIC_MAX_TRACKS = 4
MUSIC_CROSSFADE_SECONDS = 3.0
# A chapter is not started on less paid-generation budget than this.
MIN_START_USD = 0.25
# How long a run that was stopped or cancelled waits for its chapters to end, to take their last
# costs and notes with it.
CHILD_END_SECONDS = 60.0
# The join's picture quality (x264 constant rate factor): the measured 17 up to five minutes, and
# a lighter 20 beyond, where 17 would make a half-hour video about 1.7 GB.
JOIN_CRF = "17"
JOIN_CRF_LONG = "20"
JOIN_LONG_ABOVE_SECONDS = 300.0
DEFAULT_MUSIC_PROMPT = ("An upbeat, modern instrumental bed for a YouTube creator video: tight drums, warm "
                        "bass, bright synths, steady momentum with a small lift mid-way, leaving room for a "
                        "voice over it.")
_MUSIC_LINE = "music bed (fal_lyria_music)"


def wants_segments(options: dict[str, Any]) -> bool:
    """Whether a video request is made in chapters: `segmented` "on" always, "off" never,
    "auto" (the default) only for the youtube profile above 90 seconds. An ad never is."""
    mode = str(options.get("segmented") or "auto").lower()
    if options.get("chapter"):
        return False  # a chapter is never split again
    if mode == "on":
        return True
    if mode == "off":
        return False
    return (options.get("profile") == "youtube"
            and float(options.get("duration_seconds") or 0) > AUTO_SEGMENT_ABOVE_SECONDS)


def chapter_count(total_seconds: float, chapter_seconds: float) -> int:
    return max(2, int(round(float(total_seconds) / max(20.0, float(chapter_seconds)))))


# -- the voice pre-check ----------------------------------------------------------------
def voice_preflight(total_seconds: float) -> dict[str, Any]:
    """Before anything is spent: can the ElevenLabs account carry this video's voice?
    Characters left against what the whole script needs (with a margin for lines spoken
    again), a voice creation left this month, and a saved-voice slot that is free or ours to
    replace. Raises JobFailed in plain words; a chaptered video is never made on a stock voice."""
    from lib import eleven_voices as voices
    from tools.audio.voiceover_tts import VoiceoverTTS

    key = voices.api_key()
    if not key:
        raise JobFailed("voice_unavailable", "This server has no ElevenLabs key, and a chaptered video "
                                             "needs its own designed voice. Nothing was spent.")
    try:
        left = voices.room(voices.account(key))
    except voices.ElevenError as exc:
        raise JobFailed("voice_unavailable", "The ElevenLabs account could not be read to check it can carry "
                                             f"this video's voice ({exc}). Nothing was spent.", retryable=True)
    rate = VoiceoverTTS.MODELS[VoiceoverTTS.DEFAULT_MODEL][1]
    characters = float(total_seconds) * _CHARACTERS_PER_SECOND
    needed = 1000 + math.ceil(characters * rate * 1.3)
    problems = []
    if left.get("characters") is not None and left["characters"] < needed:
        problems.append(f"{left['characters']} characters are left and this video needs about {needed}")
    if left.get("creations") is not None and left["creations"] <= 0:
        problems.append("this month's voice creations are used up")
    if left.get("slots") is not None and left["slots"] <= 0:
        try:
            replaceable = bool(voices.ours(key))
        except voices.ElevenError:
            replaceable = False
        if not replaceable:
            problems.append("no saved-voice slot is free and none of ours can be replaced")
    if problems:
        raise JobFailed("voice_unavailable", "The ElevenLabs account cannot carry this video's voice: "
                        + "; ".join(problems) + ". Nothing was spent.")
    return {"needed": needed, **left}


# -- reading the plan -------------------------------------------------------------------
def _media_seconds(path: Path) -> float | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=60)
        return float(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None
    except Exception:
        return None


def _line_seconds(audio: Path, work: Path) -> float | None:
    """A line's length in the video: its recording with the pauses tightened, exactly as the kit
    and the take tool cut it. The raw recording runs about a fifth longer."""
    try:
        from lib.videokit.voice import trim

        tight = trim(audio, work / f"{audio.stem}.wav")
    except Exception:
        return _media_seconds(audio)
    return _media_seconds(tight) or _media_seconds(audio)


def read_series(project_dir: Path) -> list[dict[str, Any]]:
    """The plan's chapters, checked: every chapter has lines, every line an id, its words and
    its recording. Returns the chapters with `seconds` (the length their lines have in the video),
    `prev_last` and `next_first` filled in. Raises JobFailed when the plan cannot be used."""
    path = project_dir / "artifacts" / "series.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JobFailed("plan_invalid", f"The plan (artifacts/series.json) is missing or unreadable: {exc}",
                        retryable=True)
    chapters = data.get("chapters") if isinstance(data, dict) else None
    if not isinstance(chapters, list) or len(chapters) < 2:
        raise JobFailed("plan_invalid", "The plan has fewer than two chapters.", retryable=True)
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for index, chapter in enumerate(chapters, start=1):
        lines = chapter.get("lines") if isinstance(chapter, dict) else None
        if not isinstance(lines, list) or not lines:
            raise JobFailed("plan_invalid", f"Chapter {index} of the plan has no lines.", retryable=True)
        seconds, clean = 0.0, []
        for line in lines:
            line_id, text = str(line.get("id") or "").strip(), str(line.get("text") or "").strip()
            if not line_id or not text or line_id in seen:
                raise JobFailed("plan_invalid", f"Chapter {index} has a line without a unique id or without words.",
                                retryable=True)
            seen.add(line_id)
            audio = project_dir / "assets" / "audio" / f"{line_id}.mp3"
            length = _line_seconds(audio, project_dir / "work" / "kit" / "lengths") if audio.is_file() else None
            if not length:
                raise JobFailed("plan_invalid", f"Line {line_id} of chapter {index} has no recording.", retryable=True)
            seconds += length
            clean.append({"id": line_id, "text": text})
        out.append({"index": index, "title": str(chapter.get("title") or f"Chapter {index}"),
                    "note": str(chapter.get("note") or ""), "lines": clean, "seconds": round(seconds, 2)})
    for position, chapter in enumerate(out):
        chapter["count"] = len(out)
        chapter["role"] = "opening" if position == 0 else "closing" if position == len(out) - 1 else "middle"
        chapter["prev_last"] = out[position - 1]["lines"][-1]["text"] if position else ""
        chapter["next_first"] = out[position + 1]["lines"][0]["text"] if position < len(out) - 1 else ""
    return out


def check_voice(project_dir: Path) -> dict[str, Any]:
    """The plan's voice must be the video's own (designed), never a stock voice."""
    try:
        record = json.loads((project_dir / "artifacts" / "voice.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    kind = str(record.get("kind") or "")
    if kind not in ("saved", "recording"):
        raise JobFailed("voice_unavailable", "The plan's lines were not spoken in a voice designed for this video "
                        f"(the voice on record is {kind or 'missing'}), and a chaptered video is never made on a "
                        "stock voice. No chapter was started.")
    return record


# -- seeding a chapter's project --------------------------------------------------------
def reference_manifest(references: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The client's uploads as the chapters are told about them (the files themselves are copied
    with the plan's research): each file's name, its role and the note the client gave it."""
    return [{"name": Path(str(ref.get("path"))).name, "role": str(ref.get("role") or "reference"),
             "label": str(ref.get("label") or "")} for ref in references if ref.get("path")]


def seed_chapter(parent: Path, child: Path, chapter: dict[str, Any],
                 references: list[dict[str, Any]] | None = None) -> None:
    """What a chapter's director finds before it starts: the presenter, the voice and its own
    recordings, the look, the plan's research files, and what the client's uploads are."""
    refs = child / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    portrait = parent / "assets" / "images" / "portrait.png"
    if portrait.is_file():
        shutil.copy2(portrait, refs / _PRESENTER_REF)
    for extra in sorted((parent / "refs").glob("*")) if (parent / "refs").is_dir() else []:
        if extra.is_file() and not (refs / extra.name).exists():
            shutil.copy2(extra, refs / extra.name)
    (child / "artifacts").mkdir(parents=True, exist_ok=True)
    (child / _REFERENCES).write_text(json.dumps(references or [], indent=1), encoding="utf-8")
    voice = parent / "artifacts" / "voice.json"
    if voice.is_file():
        shutil.copy2(voice, child / "artifacts" / "voice.json")
    audio = child / "assets" / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    for line in chapter["lines"]:
        shutil.copy2(parent / "assets" / "audio" / f"{line['id']}.mp3", audio / f"{line['id']}.mp3")
    tokens = parent / "composition" / "src" / "look" / "tokens.ts"
    if tokens.is_file():
        (child / "shared").mkdir(parents=True, exist_ok=True)
        shutil.copy2(tokens, child / "shared" / "tokens.ts")


def seeded_references(refs_dir: Path) -> list[dict[str, Any]]:
    """A chapter's reference files as the brief lists them (they were copied in, not uploaded)."""
    try:
        listed = json.loads((refs_dir.parent / _REFERENCES).read_text(encoding="utf-8"))
        uploads = {str(entry.get("name")): entry for entry in listed if isinstance(entry, dict)}
    except (OSError, ValueError, TypeError, AttributeError):
        uploads = {}
    out = []
    for path in sorted(refs_dir.glob("*")) if refs_dir.is_dir() else []:
        if not path.is_file():
            continue
        if path.name == _PRESENTER_REF:
            out.append({"path": str(path), "role": "presenter",
                        "label": "the video's one presenter: every take and every picture of them comes from this portrait"})
        elif path.name in uploads:
            # An upload is what the client said it is (the product, the logo, a style, ...), in
            # every chapter, with the client's own note.
            role = str(uploads[path.name].get("role") or "reference")
            label = " ".join(str(uploads[path.name].get("label") or "").split())
            if role == "presenter":
                role, label = "presenter (the client's photo)", "; ".join(part for part in (label, _UPLOADED_PRESENTER) if part)
            out.append({"path": str(path), "role": role, "label": label or None})
        else:
            out.append({"path": str(path), "role": "reference", "label": "from the plan's research"})
    return out


def chapter_request(parent_request: dict[str, Any], chapter: dict[str, Any], budget_usd: float) -> dict[str, Any]:
    options = dict(parent_request.get("options") or {})
    seconds = min(300.0, max(30.0, float(chapter["seconds"])))
    options.update(profile="youtube", duration_seconds=round(seconds, 1), music=False, segmented="off",
                   max_budget_usd=round(float(budget_usd), 2), chapter=chapter)
    options.pop("max_parallel_chapters", None)
    return {"prompt": parent_request.get("prompt") or "", "references": [], "options": options}


# -- the join ---------------------------------------------------------------------------
def chapter_dips(edit_path: Path, offset: float) -> list[dict[str, float]]:
    """A chapter's music stops, moved to their place on the joined timeline."""
    try:
        edit = json.loads(edit_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for dip in ((edit.get("music") or {}).get("dips") or []):
        try:
            start, end = float(dip["from"]), float(dip["to"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start >= 0:
            moved = {"from": round(start + offset, 3), "to": round(end + offset, 3)}
            if "level" in dip:
                moved["level"] = dip["level"]
            out.append(moved)
    return out


def join_chapters(videos: list[Path], edits: list[Path], music: Path | None, work: Path, output: Path) -> dict[str, Any]:
    """The chapter videos in order with ONE soundtrack: the joined voice, the music bed under
    it (ducked, with every chapter's stops in place), at the kit's loudness."""
    from lib.videokit.mix import TARGET_LUFS, music_filters
    from tools.audio.audio_mixer import AudioMixer

    work.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    lengths = []
    for video in videos:
        seconds = _media_seconds(video)
        if not seconds:
            raise JobFailed("join_failed", f"A chapter's video cannot be read ({video.name}).", retryable=True)
        lengths.append(seconds)
    picture, voice = work / "joined_picture.mp4", work / "joined_voice.wav"
    crf = JOIN_CRF_LONG if sum(lengths) > JOIN_LONG_ABOVE_SECONDS else JOIN_CRF
    command = ["ffmpeg", "-y", "-v", "error"]
    for video in videos:
        command += ["-i", str(video)]
    graph = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(len(videos))) + f"concat=n={len(videos)}:v=1:a=1[v][a]"
    command += ["-filter_complex", graph,
                "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p",
                "-r", "30", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-color_range", "tv", "-an", str(picture),
                "-map", "[a]", "-ar", "48000", "-ac", "2", str(voice)]
    subprocess.run(command, check=True, timeout=3600)
    total = _media_seconds(picture) or sum(lengths)

    dips, offset = [], 0.0
    for edit, seconds in zip(edits, lengths):
        dips += chapter_dips(edit, offset)
        offset += seconds

    tracks: list[dict[str, Any]] = [{"path": str(voice), "role": "speech", "start_seconds": 0.0}]
    if music is not None and music.is_file():
        bed = work / "music_bed.wav"
        filters = music_filters(total, 1.5, dips, limit=400)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", str(music), "-t", f"{total:.3f}",
                        "-af", ",".join(filters), "-ar", "48000", str(bed)], check=True, timeout=600)
        tracks.append({"path": str(bed), "role": "music", "volume": 0.3})
    mix = work / "joined_mix.wav"
    if len(tracks) > 1:
        result = AudioMixer().execute({"operation": "full_mix", "tracks": tracks,
                                       "ducking": {"enabled": True}, "normalize": True,
                                       "loudnorm_target": TARGET_LUFS, "output_path": str(mix),
                                       "target_duration": float(total)})
        if not result.success:
            raise JobFailed("join_failed", f"The joined soundtrack could not be mixed: {result.error}",
                            retryable=True)
    else:
        # No music: the joined voice is the soundtrack. One loudness pass, no mixer (a mix of a
        # single track fails on the image's ffmpeg 5.1).
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(voice), "-af",
                        f"loudnorm=I={TARGET_LUFS}:LRA=11:TP=-1.5", "-ar", "48000", str(mix)],
                       check=True, timeout=600)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(picture), "-i", str(mix), "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(output)],
                   check=True, timeout=600)
    return {"seconds": round(total, 2), "chapter_seconds": [round(s, 2) for s in lengths],
            "music_stops": len(dips), "music": bool(len(tracks) > 1)}


# -- what goes with the joined video: chapter times and subtitles ------------------------
def read_sections(project_dir: Path) -> list[dict[str, str]]:
    """The plan's chapters as a viewer sees them in the player (`"sections"` in the plan file):
    a title and the id of the line each starts on. Empty when the plan names none."""
    try:
        data = json.loads((project_dir / "artifacts" / "series.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for section in (data.get("sections") if isinstance(data, dict) else None) or []:
        if not isinstance(section, dict):
            continue
        title = " ".join(str(section.get("title") or "").split())[:100]
        line = str(section.get("line") or "").strip()
        if title and line:
            out.append({"title": title, "line": line})
    return out


def spoken_timeline(projects: list[Path], lengths: list[float]) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Where every line starts in the joined video, and every spoken word with its time there:
    each chapter's own timing spine (work/kit/voice.json) moved to the chapter's place."""
    from lib.videokit import subs

    starts: dict[str, float] = {}
    words: list[dict[str, Any]] = []
    offset = 0.0
    for project, seconds in zip(projects, lengths):
        try:
            voice = json.loads((project / "work" / "kit" / "voice.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            voice = {}
        for line in (voice.get("lines") if isinstance(voice, dict) else None) or []:
            parts = line.get("parts") or []
            try:
                starts[str(line["id"])] = round(float(parts[0]["start"]) + offset, 3)
            except (KeyError, IndexError, TypeError, ValueError):
                continue
        words += subs.spoken_words(voice if isinstance(voice, dict) else {}, offset)
        offset += float(seconds)
    return starts, words


def _clock(seconds: float) -> str:
    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def video_chapters(sections: list[dict[str, str]], starts: dict[str, float], total: float) -> list[dict[str, Any]]:
    """The chapter list for the player, by the site's own rules: the first at 0:00, at least three,
    each at least ten seconds. A section whose line is not in the video, or that would leave a
    chapter under ten seconds, is left out; when fewer than three remain there is no list."""
    marks = sorted((float(starts[s["line"]]), s["title"]) for s in sections if s.get("line") in starts)
    if not marks:
        return []
    if marks[0][0] < MIN_VIDEO_CHAPTER_SECONDS:
        marks[0] = (0.0, marks[0][1])
    else:
        marks.insert(0, (0.0, "Intro"))
    kept: list[tuple[float, str]] = []
    for at, title in marks:
        if kept and at - kept[-1][0] < MIN_VIDEO_CHAPTER_SECONDS:
            continue
        if total - at < MIN_VIDEO_CHAPTER_SECONDS:
            continue
        kept.append((at, title))
    if len(kept) < MIN_VIDEO_CHAPTERS:
        return []
    return [{"seconds": int(at), "time": _clock(at), "title": title} for at, title in kept]


def seam_sheet(video: Path, seams: list[float], output: Path) -> bool:
    """One picture with the frame just before and just after every seam, for the operator."""
    try:
        frames = []
        for index, at in enumerate(seams):
            for side, t in (("a", max(0.0, at - 0.25)), ("b", at + 0.25)):
                frame = output.parent / f".seam_{index}{side}.jpg"
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                                "-vf", "scale=480:-1", str(frame)], check=True, timeout=120)
                frames.append(frame)
        if not frames:
            return False
        command = ["ffmpeg", "-y", "-v", "error"]
        for frame in frames:
            command += ["-i", str(frame)]
        rows = len(seams)
        command += ["-filter_complex", f"xstack=inputs={len(frames)}:layout="
                    + "|".join(f"{(i % 2) * 480}_{(i // 2) * 270}" for i in range(len(frames))), str(output)]
        subprocess.run(command, check=True, timeout=120)
        for frame in frames:
            frame.unlink(missing_ok=True)
        return rows > 0
    except Exception as exc:
        log.warning("seam sheet skipped: %s", exc)
        return False


# -- the music bed -----------------------------------------------------------------------
def read_music(project_dir: Path) -> str | None:
    """The plan's description of the music bed (`"music": {"prompt": ...}` in the plan file, or
    a plain string), or None when it gives none."""
    try:
        data = json.loads((project_dir / "artifacts" / "series.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    music = data.get("music") if isinstance(data, dict) else None
    if isinstance(music, dict):
        music = music.get("prompt")
    text = " ".join(str(music or "").split())
    return text[:2000] or None


def music_tracks(seconds: float) -> int:
    """How many tracks the bed of a video this long is made of."""
    if float(seconds) <= MUSIC_ONE_TRACK_UP_TO_SECONDS:
        return 1
    return max(2, min(MUSIC_MAX_TRACKS, math.ceil(float(seconds) / MUSIC_TRACK_SECONDS)))


def crossfade_tracks(tracks: list[Path], output: Path) -> None:
    """Several tracks as one bed, each fading into the next."""
    command = ["ffmpeg", "-y", "-v", "error"]
    for track in tracks:
        command += ["-i", str(track)]
    graph, last = [], "[0:a]"
    for index in range(1, len(tracks)):
        out = f"[x{index}]"
        graph.append(f"{last}[{index}:a]acrossfade=d={MUSIC_CROSSFADE_SECONDS:g}:c1=tri:c2=tri{out}")
        last = out
    command += ["-filter_complex", ";".join(graph), "-map", last, "-ar", "48000", str(output)]
    subprocess.run(command, check=True, timeout=600)


def make_music_bed(project_dir: Path, prompt: str, seconds: float) -> dict[str, Any]:
    """The music for the whole video: one call of the music tool, or one call a track for a video
    longer than five minutes (the tool resends a stuck request once by itself). The bed lands in
    assets/audio/music.mp3 only when it is whole; a long video whose later tracks could not be made
    gets the tracks that were."""
    from tools.audio.fal_lyria_music import FalLyriaMusic

    work = project_dir / "work" / "music"
    work.mkdir(parents=True, exist_ok=True)
    wanted = music_tracks(seconds)
    made: list[Path] = []
    usd, request_ids, notes, error = 0.0, [], [], None
    for number in range(1, wanted + 1):
        partial = work / ("bed.mp3" if wanted == 1 else f"bed_{number}.mp3")
        partial.unlink(missing_ok=True)
        asked = prompt if number == 1 else (f"{prompt} Part {number} of one longer score: the same instruments, "
                                            "tempo and mood, with a fresh melody.")
        # The tool asks for at most 170 s; the join loops a shorter bed under a longer video.
        result = FalLyriaMusic().execute({"prompt": asked,
                                          "duration_seconds": min(MUSIC_TRACK_SECONDS, max(3.0, float(seconds))),
                                          "force_instrumental": True, "output_path": str(partial)})
        data = result.data if isinstance(result.data, dict) else {}
        if not result.success or not partial.is_file():
            error = str(result.error or "no track came back")[:600]
            break
        made.append(partial)
        usd += float(result.cost_usd or MUSIC_PRICE_USD)
        request_ids += [str(r) for r in data.get("request_ids") or [] if r]
        if data.get("operator_note"):
            notes.append(str(data["operator_note"]))
    if not made:
        return {"ok": False, "error": error or "no track came back"}
    bed = project_dir / "assets" / "audio" / "music.mp3"
    bed.parent.mkdir(parents=True, exist_ok=True)
    if len(made) == 1:
        made[0].replace(bed)
    else:
        whole = work / "bed_whole.mp3"
        try:
            crossfade_tracks(made, whole)
            whole.replace(bed)
        except Exception as exc:  # the first track alone is still a bed
            log.warning("the music tracks could not be crossfaded: %s", exc)
            notes.append(f"the {len(made)} tracks could not be joined ({exc}); the first one is the bed")
            made[0].replace(bed)
    if len(made) < wanted:
        notes.append(f"{len(made)} of {wanted} tracks were made ({error})")
    outcome: dict[str, Any] = {"ok": True, "usd": usd, "request_ids": request_ids, "note": "; ".join(notes) or None}
    if wanted > 1:
        outcome["tracks"] = len(made)
    return outcome


async def _reconcile_music(ctx: JobContext, record: dict[str, Any]) -> None:
    """Swap the music line's estimate for what fal billed for it, as settlement does for the
    tools a director calls. Best effort: the estimate stays when fal cannot say."""
    from engine.agent import runner as R
    from lib import fal_billing

    ids = [str(r) for r in record.get("request_ids") or [] if r]
    key = fal_billing.admin_key()
    if not ids or not key or record.get("reconciled"):
        return
    try:
        since = ctx.job.created_at.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
        events = await asyncio.wait_for(asyncio.to_thread(fal_billing.fetch_events, ids, since, key), timeout=45)
    except Exception:
        log.exception("fal billing for the music bed could not be read")
        return
    if all(rid in events for rid in ids):
        R._set_line(ctx, _MUSIC_LINE, round(sum(events[rid] for rid in ids), 4), "fal.ai", estimated=False)
        record["reconciled"] = True


def _music_lines(wanted: bool, used: bool, record: dict[str, Any]) -> list[str]:
    """The operator report's account of the music bed."""
    if not wanted:
        return ["Music: none (the client turned music off)."]
    calls = int(record.get("calls") or 0)
    if used and calls:
        lines = [f"Music: one bed under the whole video, made alongside the chapters ({calls} call"
                 f"{'' if calls == 1 else 's'} of the music tool)."]
    elif used:
        lines = ["Music: one bed under the whole video, made with the plan."]
    else:
        lines = ["Music: NONE. The music bed could not be made, so the video was finished without music."]
    if record.get("default_prompt"):
        lines.append("The plan described no music; a default bed was asked for.")
    if record.get("note"):
        lines.append(f"Music tool: {record['note']}")
    lines += [f"Music problem: {error}" for error in record.get("errors") or []]
    return lines


# -- the runs of a chaptered video -----------------------------------------------------------
_CHAPTER_LINE = re.compile(r"^ch\d+ ")
# What a stopped plan's session is told when the client resumes the video.
_PLAN_RESUME_PROMPT = (
    "The client stopped this run before it finished and now wants it finished. You are unattended "
    "again: never pause for approval. Continue the plan in this session: re-check what already exists "
    "in the project directory, reuse it without paying for it again, finish what is missing, and stop "
    "once the plan file, the post text and RUN_REPORT.md exist as briefed."
)
_REVISION = Path("artifacts") / "revision.json"
# What the showrunner may change in a revision, kept as it was until the revision is delivered: a
# revision that fails leaves the video, and everything posted with it, exactly as it was.
_REVISION_KEEPS = (Path("artifacts") / "series.json", Path("artifacts") / "post.json", Path("RUN_REPORT.md"),
                   Path("exports") / "thumbnail.jpg", Path("assets") / "audio" / "music.mp3")


def _load_state(project_dir: Path) -> dict[str, Any]:
    try:
        return json.loads((project_dir / _STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(project_dir: Path, state: dict[str, Any]) -> None:
    path = project_dir / _STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")


def series_root(store: Any, job: Job | None) -> Job | None:
    """The SERIES job a job's chain began with, or None when the job is not one of a chaptered
    video's own runs. A chapter (a VIDEO job started by a run) and the jobs built on a chapter are
    not: they are ordinary video jobs."""
    for _ in range(50):
        if job is None:
            return None
        if job.kind == JobKind.SERIES:
            return job
        if job.kind not in (JobKind.RESUME, JobKind.REVISE) or not job.parent_job_id:
            return None
        job = store.get(job.parent_job_id)
    return None


def _continued(store: Any, job: Job) -> Job | None:
    """The job whose work a RESUME continues: the nearest SERIES or REVISE job above it."""
    above = store.get(job.parent_job_id) if job.parent_job_id else None
    for _ in range(50):
        if above is None or above.kind in (JobKind.SERIES, JobKind.REVISE):
            return above
        above = store.get(above.parent_job_id) if above.parent_job_id else None
    return None


class _Stuck(Exception):
    """Nothing is being made and not everything is made."""

    def __init__(self, broken: list[tuple[int, str]], unstarted: list[int], done: int):
        super().__init__("stuck")
        self.broken, self.unstarted, self.done = broken, unstarted, done


@dataclass
class _Slot:
    """One chapter a run is making or changing: its record in the state file (updated in place)
    and how its job is started."""

    index: int
    chapter: dict[str, Any]
    entry: dict[str, Any]
    first: Callable[[float], Awaitable[str]]  # starts its job on a budget; returns the job id
    again: Callable[[float], Awaitable[str]]  # starts it once more after a failure


@dataclass
class _Run:
    """One job working on a chaptered video. The video's request and project are its first job's
    (`root`); the budget, the bill, the chat stream and the result files are this job's own."""

    ctx: JobContext
    manager: Any
    root: Job
    project_dir: Path
    state: dict[str, Any]
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return float(self.options.get("duration_seconds") or 120)

    @property
    def language(self) -> str:
        return str(self.options.get("language") or "en")

    @property
    def music(self) -> bool:
        return bool(self.options.get("music", True))

    def limit(self, count: int) -> int:
        asked = self.options.get("max_parallel_chapters")
        if asked:
            return max(1, int(asked))
        return max(1, min(count, int(getattr(self.ctx.settings, "agent_concurrency", count) or count)))

    def save(self) -> None:
        _save_state(self.project_dir, self.state)


def _open_run(ctx: JobContext) -> _Run:
    manager = getattr(ctx.services, "manager", None) if ctx.services else None
    if manager is None:
        raise JobFailed("internal_error", "The job manager is not available to the series runner.")
    root = series_root(ctx.store, ctx.job)
    if root is None:
        raise JobFailed("parent_not_found", "This job is not built on a chaptered video.")
    project_dir = ctx.settings.projects_dir / root.id
    if root.id != ctx.job.id and not project_dir.is_dir():
        raise JobFailed("parent_expired", "The video's project directory is gone; submit a new video job instead")
    state = _load_state(project_dir)
    for entry in (state.get("chapters") or {}).values():
        entry.setdefault("owner", root.id)  # a record written before runs were told apart
    return _Run(ctx=ctx, manager=manager, root=root, project_dir=project_dir, state=state,
                options=dict((root.request or {}).get("options") or {}))


# -- a chapter's record ------------------------------------------------------------------------
def _jobs_of(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Every job a chapter has had, oldest first and the current one last, each with the run that
    started it."""
    out = [dict(item) for item in entry.get("past") or [] if isinstance(item, dict) and item.get("job_id")]
    if entry.get("job_id"):
        out.append({"job_id": entry["job_id"], "owner": entry.get("owner")})
    return out


def _shelve(entry: dict[str, Any]) -> None:
    """The chapter's current job becomes its past (a failed try, a stopped one that is resumed, a
    version that is changed)."""
    if entry.get("job_id"):
        entry.setdefault("past", []).append({"job_id": entry["job_id"], "owner": entry.get("owner")})
    entry["job_id"] = None


def _chapter_spend(store: Any, *entries: dict[str, Any] | None) -> float:
    """What a chapter has cost over all its jobs (its record, and its record in a change being made)."""
    ids: list[str] = []
    for entry in entries:
        ids += [item["job_id"] for item in _jobs_of(entry or {}) if item["job_id"] not in ids]
    return round(sum(job.cost.spent_usd for job in map(store.get, ids) if job is not None), 4)


def _project_of(ctx: JobContext, job: Job) -> Path:
    """Where a chapter's job worked: a resume or a revision works in the first job's project."""
    recorded = (job.result or {}).get("project_dir")
    return Path(recorded) if recorded else ctx.settings.projects_dir / job.id


# -- the run's bill, chat stream and budget while its chapters are made ---------------------------
def _generation(lines: list[CostLine]) -> float:
    from engine.agent import runner as R

    return sum(line.usd for line in lines if line.provider not in R._LLM_PROVIDERS)


def mirror_costs(ctx: JobContext, entries: dict[str, dict[str, Any]]) -> None:
    """The run's bill shows its chapters' bills, line for line (`ch2 <item>`), while they are being
    made and when they are done: a client's meter, and its "the balance is used up" check, read the
    run's own job. Only the jobs THIS run started are on it (a resume or a revision bills what it
    adds), a try that failed stays on it, and the lines are rebuilt whole each time, so nothing is
    ever counted twice."""
    lines = [line for line in ctx.job.cost.lines if not _CHAPTER_LINE.match(line.item)]
    for key in sorted(entries, key=int):
        mine = [item for item in _jobs_of(entries[key]) if item.get("owner") == ctx.job.id]
        for position, item in enumerate(mine):
            job = ctx.store.get(item["job_id"])
            if job is None:
                continue
            label = f"ch{key}" if position == len(mine) - 1 else f"ch{key} (try {position + 1})"
            lines += [CostLine(item=f"{label} {line.item}", usd=line.usd, provider=line.provider,
                               estimated=line.estimated) for line in job.cost.lines]
    if [line.model_dump() for line in lines] != [line.model_dump() for line in ctx.job.cost.lines]:
        ctx.job.cost.lines = lines
        ctx.job.cost.spent_usd = round(sum(line.usd for line in lines), 4)
        ctx.store.save(ctx.job)


def relay_notes(ctx: JobContext, entries: dict[str, dict[str, Any]]) -> None:
    """The run's chat stream carries its chapters' notes and steps, each marked with its chapter:
    for the minutes the chapters take, the run itself says nothing. A sentence keeps its words; a
    step keeps its label and gets an id of its chapter's own (`c2-t-4`), since every chapter
    numbers its steps from one. How far each chapter's stream was read is kept in its record."""
    out: list[str] = []
    for key in sorted(entries, key=int):
        entry = entries[key]
        if entry.get("owner") != ctx.job.id or not entry.get("job_id"):
            continue
        source = ctx.store.job_dir(entry["job_id"]) / "agent" / "journal.jsonl"
        seen = int(entry.get("relayed") or 0)
        try:
            with open(source, encoding="utf-8") as fh:
                raw = fh.read()
        except OSError:
            continue
        whole = raw.split("\n")[:-1]  # a line still being written has no newline yet
        for line in whole[seen:]:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("kind") == "assistant" and str(event.get("text") or "").strip():
                out.append(json.dumps({"at": event.get("at"), "kind": "assistant", "text": event["text"],
                                       "chapter": int(key)}))
            elif event.get("kind") == "activity" and event.get("id"):
                out.append(json.dumps({**event, "id": f"c{key}-{event['id']}", "chapter": int(key)}))
        entry["relayed"] = len(whole)
    if out:
        try:
            journal = ctx.job_dir / "agent" / "journal.jsonl"
            journal.parent.mkdir(parents=True, exist_ok=True)
            with open(journal, "a", encoding="utf-8") as fh:
                fh.write("\n".join(out) + "\n")
        except OSError as exc:
            log.warning("chapter notes could not be relayed: %s", exc)


def _set_child_budget(ctx: JobContext, job: Job, usd: float) -> None:
    """A chapter's job reads its budget from its own request, every few seconds."""
    usd = max(0.01, round(float(usd), 2))
    options = dict(job.request.get("options") or {})
    if options.get("max_budget_usd") != usd:
        options["max_budget_usd"] = usd
        job.request["options"] = options
        ctx.store.save(job, force=True)


def _reaim(run: _Run, slots: list[_Slot], budget: float) -> float:
    """The run's budget changed (POST /v1/jobs/{id}/budget). What is left of it after everything
    bought so far is shared among the chapters still to finish: a chapter being made is told its
    new budget (what it has spent plus its share, so with nothing left it stops buying and finishes
    with what it has), and the share is what a chapter not yet started will get. Returns it."""
    ctx = run.ctx
    spent = _generation([line for line in ctx.job.cost.lines if not _CHAPTER_LINE.match(line.item)])
    unfinished: list[Job | None] = []
    for slot in slots:
        mine = [ctx.store.get(item["job_id"]) for item in _jobs_of(slot.entry) if item.get("owner") == ctx.job.id]
        spent += sum(_generation(job.cost.lines) for job in mine if job is not None)
        job = ctx.store.get(slot.entry["job_id"]) if slot.entry.get("job_id") else None
        if job is None or job.status != JobStatus.COMPLETED:
            unfinished.append(job)
    share = max(0.0, float(budget) - spent) / len(unfinished) if unfinished else 0.0
    for job in unfinished:
        if job is not None and not job.is_terminal:
            _set_child_budget(ctx, job, _generation(job.cost.lines) + share)
    return share


async def _halt(run: _Run, slots: list[_Slot]) -> None:
    """The run was stopped or cancelled while its chapters were being made. Stopped (kept to
    resume): every chapter is stopped and kept too. Cancelled: every chapter is cancelled. Then the
    run waits a little for them to end, so that its bill and its chat stream hold everything they
    spent and said. A server shutdown is neither: every job is re-queued and comes back."""
    ctx, manager = run.ctx, run.manager
    if manager.shutting_down:
        return
    keep = manager.stop_requested(ctx.job.id)
    live: list[str] = []
    for slot in slots:
        job = ctx.store.get(slot.entry.get("job_id") or "")
        if job is not None and not job.is_terminal:
            with_suppress(lambda job=job: manager.stop_job(job.id) if keep else manager.cancel(job.id))
            live.append(job.id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + CHILD_END_SECONDS
    while live and loop.time() < deadline:
        if all((job := ctx.store.get(job_id)) is None or job.is_terminal for job_id in live):
            break
        await asyncio.sleep(0.2)
    entries = {str(slot.index): slot.entry for slot in slots}
    mirror_costs(ctx, entries)
    relay_notes(ctx, entries)
    run.save()


async def _drive(run: _Run, slots: list[_Slot], *, each: float, stage: str,
                 describe: Callable[[int, int, int], str], progress: tuple[int, int]) -> None:
    """Make every slot's chapter: start them (as many at once as the run allows), start one that
    failed once more, and meanwhile keep the run's bill, its chat stream and its chapters' budgets
    current. Returns once all are finished. Raises _Stuck when nothing is being made and not
    everything is made: a chapter failed twice, or the budget left cannot start the rest."""
    ctx, store = run.ctx, run.ctx.store
    entries = {str(slot.index): slot.entry for slot in slots}
    limit = run.limit(len(slots))
    applied = ctx.max_budget_usd
    try:
        while True:
            running: list[Job] = []
            waiting: list[_Slot] = []
            broken: list[tuple[int, str]] = []
            done = 0
            for slot in slots:
                entry = slot.entry
                if not entry.get("job_id"):
                    waiting.append(slot)
                    continue
                job = store.get(entry["job_id"])
                if job is None or job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
                    reason = job.error.message if job is not None and job.error else "it was cancelled or lost"
                    if entry.get("retried"):
                        broken.append((slot.index, str(reason)[:600]))
                        continue
                    ctx.warn(f"chapter {slot.index} failed once and was started again")
                    _shelve(entry)
                    entry.update(job_id=await slot.again(each), owner=ctx.job.id, retried=True, relayed=0)
                    run.save()
                    running.append(store.get(entry["job_id"]))
                elif job.status == JobStatus.COMPLETED:
                    done += 1
                else:
                    running.append(job)
            budget = ctx.max_budget_usd
            if abs(budget - applied) > 0.004:
                each, applied = _reaim(run, slots, budget), budget
            while waiting and len(running) < limit and each >= MIN_START_USD - 1e-9:
                slot = waiting.pop(0)
                slot.entry.update(job_id=await slot.first(each), owner=ctx.job.id, retried=False, relayed=0)
                run.save()
                running.append(store.get(slot.entry["job_id"]))
            mirror_costs(ctx, entries)
            relay_notes(ctx, entries)
            if done == len(slots):
                return
            if not running:
                raise _Stuck(broken, [slot.index for slot in waiting], done)
            partly = sum(min(99, int(job.progress or 0)) for job in running if job is not None) / 100.0
            ctx.set_stage(stage, describe(done, len(slots), len(running)),
                          progress=progress[0] + int(progress[1] * (done + partly) / len(slots)))
            await asyncio.sleep(CHAPTER_POLL_SECONDS)
    except asyncio.CancelledError:
        await _halt(run, slots)
        raise
    finally:
        run.save()


# -- stage 1: the plan ---------------------------------------------------------------------------
def plan_budget_usd(total_seconds: float, budget_usd: float) -> float:
    """The plan's share of the paid-generation budget: the portrait, the thumbnail's picture and
    the voice of every line. The voice grows with the length, so the $2.00 that covers a few
    minutes is not the ceiling of a long video."""
    ceiling = max(2.0, 1.0 + 0.08 * float(total_seconds) / 60.0)
    return round(min(ceiling, max(0.75, float(budget_usd) * 0.15)), 2)


def plan_claude_cap_usd(settings: Any, total_seconds: float) -> float | None:
    """The plan session's model allowance. A long video's plan writes, speaks and measures many
    minutes of script: more than the deployment's allowance for one session, which is sized for an
    ad or one chapter. None leaves the deployment's own."""
    base = getattr(settings, "agent_max_claude_usd", None)
    wanted = 1.5 + 0.15 * float(total_seconds) / 60.0
    return round(wanted, 2) if base and wanted > float(base) else None


def plan_wall_minutes(settings: Any, total_seconds: float) -> float | None:
    """The plan session's wall time. The deployment's allowance for one session fits an ad, a
    chapter, or the plan of a video of a quarter of an hour; a longer video's plan (every line
    written, spoken and measured) needs more. None leaves the deployment's own."""
    base = float(getattr(settings, "agent_wall_time_minutes", 45) or 45)
    wanted = 15.0 + 2.5 * float(total_seconds) / 60.0
    return round(wanted, 1) if wanted > base else None


async def _plan(run: _Run) -> None:
    from types import SimpleNamespace

    from engine.agent import runner as R

    ctx, state, project_dir = run.ctx, run.state, run.project_dir
    request = run.root.request
    refs_dir = project_dir / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    resolution = clean_resolution(run.options.get("resolution"))
    realism = str(run.options.get("realism") or "off").lower()
    realism = realism if realism_on(realism) else "off"
    count = chapter_count(run.total, float(run.options.get("chapter_seconds") or DEFAULT_CHAPTER_SECONDS))
    agent_dir = ctx.job_dir / "agent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    session_file = agent_dir / "session_id.txt"
    own_session = session_file.read_text(encoding="utf-8").strip() if session_file.is_file() else None
    # The run that last worked on the plan, when it was not this one: a stopped run being resumed.
    earlier = ctx.store.get(state.get("plan_job") or "") if state.get("plan_job") != ctx.job.id else None
    earlier_session = R._read_text(ctx.store.job_dir(earlier.id) / "agent" / "session_id.txt") if earlier else None
    baseline, fork = 0.0, False
    if own_session:  # this job again, after a server restart
        prompt, resume = R._RESTARTED_PROMPT, own_session
        baseline = float(state.get("plan_baseline") or 0.0) if state.get("plan_job") == ctx.job.id else 0.0
    elif earlier_session and earlier is not None:
        # The plan is never paid twice: the stopped run's own session goes on where it stopped.
        prompt, resume, fork = _PLAN_RESUME_PROMPT, earlier_session, True
        baseline = R._session_claude_total(ctx.store, earlier)
    else:
        ctx.set_stage("planning", "checking the voice account", progress=2)
        await asyncio.to_thread(voice_preflight, run.total)
        # The video's references are its first job's, whichever run plans it.
        holder = SimpleNamespace(job=SimpleNamespace(request=request), services=ctx.services)
        references = await R._resolve_references(holder, refs_dir)
        await R._check_video_references(references)
        state["references"] = reference_manifest(references)
        (project_dir / ".job.json").write_text(
            json.dumps({"profile": "youtube", "resolution": resolution, "realism": realism,
                        "quality": clean_quality(run.options.get("quality"))}),
            encoding="utf-8")
        state.setdefault("plan_budget", plan_budget_usd(run.total, ctx.max_budget_usd))
        brief = build_plan_brief(prompt=request.get("prompt", ""), references=references,
                                 project_dir=project_dir, budget_usd=float(state["plan_budget"]),
                                 duration_seconds=run.total, chapter_seconds=round(run.total / count, 1),
                                 chapters=count, language=run.language, music=run.music, realism=realism)
        (agent_dir / "brief.md").write_text(brief, encoding="utf-8")
        prompt, resume = brief, None
    state.setdefault("plan_budget", plan_budget_usd(run.total, ctx.max_budget_usd))
    # What the session had cost before this run took it over: this run bills only what it adds.
    state.update(plan_job=ctx.job.id, plan_baseline=baseline)
    run.save()
    ctx.set_stage("planning", "writing the script and casting the presenter", progress=4)
    async with ctx.resource("agent", "agent session"):
        plan = await R._run_agent_job(ctx, prompt=prompt, project_dir=project_dir, resume=resume, fork=fork,
                                      claude_cost_baseline=baseline, language=run.language,
                                      profile="youtube", expect_video=False,
                                      claude_cap_usd=plan_claude_cap_usd(ctx.settings, run.total),
                                      session_wall_minutes=plan_wall_minutes(ctx.settings, run.total))
    state.update(planned=True, plan_agent=plan.get("agent") or {}, session_id=plan.get("session_id"))
    run.save()


# -- stages 2 and 3: the chapters, the music beside them, the join --------------------------------
async def _produce(run: _Run) -> dict[str, Any]:
    ctx, state, project_dir, manager = run.ctx, run.state, run.project_dir, run.manager
    if not state.get("planned"):
        await _plan(run)

    chapters = await asyncio.to_thread(read_series, project_dir)
    await asyncio.to_thread(check_voice, project_dir)
    state["outline"] = [{"index": c["index"], "title": c["title"], "seconds": c["seconds"]} for c in chapters]

    music = run.music
    total = run.total
    kids: dict[str, dict[str, Any]] = state.setdefault("chapters", {})
    bed = project_dir / "assets" / "audio" / "music.mp3"
    music_record: dict[str, Any] = state.setdefault("music", {})
    music_reserve = MUSIC_PRICE_USD * music_tracks(total) if music else 0.0

    async def music_bed() -> bool:
        """True once the bed exists. Never raises: a video without music is still a video."""
        try:
            if bed.is_file():
                return True  # made before a restart or a stop, or by the director of an older plan
            prompt = read_music(project_dir)
            if not prompt:
                prompt = DEFAULT_MUSIC_PROMPT
                music_record["default_prompt"] = True
            errors = music_record.setdefault("errors", [])
            for call in range(1, MUSIC_CALLS + 1):
                outcome = await asyncio.to_thread(make_music_bed, project_dir, prompt, total)
                if outcome.get("ok"):
                    music_record.update(calls=call, request_ids=outcome.get("request_ids") or [],
                                        note=outcome.get("note"))
                    ctx.add_cost(_MUSIC_LINE, float(outcome.get("usd") or MUSIC_PRICE_USD), provider="fal.ai",
                                 estimated=True)
                    run.save()
                    return True
                errors.append(f"call {call}: {outcome.get('error')}")
                run.save()
                if call < MUSIC_CALLS:
                    await asyncio.sleep(MUSIC_PAUSE_SECONDS)
            return False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("the music bed could not be made")
            music_record.setdefault("errors", []).append(f"unexpected: {exc}")
            return False

    # A chapter's record: made by this run, or left by the run this one continues.
    slots: list[_Slot] = []
    for chapter in chapters:
        entry = kids.setdefault(str(chapter["index"]), {})

        async def start_fresh(budget: float, chapter: dict[str, Any] = chapter) -> str:
            # The manager is called here, on the event loop (it starts the job's task on the
            # running loop); only the copying of files goes to a thread.
            job, _created = manager.create_draft(JobKind.VIDEO, chapter_request(run.root.request, chapter, budget),
                                                 parent_job_id=ctx.job.id)
            await asyncio.to_thread(seed_chapter, project_dir, ctx.settings.projects_dir / job.id, chapter,
                                    state.get("references") or [])
            manager.start_draft(job.id)
            return job.id

        first = start_fresh
        if entry.get("job_id") and entry.get("owner") != ctx.job.id:
            job = ctx.store.get(entry["job_id"])
            if job is not None and job.status == JobStatus.COMPLETED:
                pass  # finished by an earlier run: kept as it is
            else:
                if job is not None and job.stopped and job.status == JobStatus.CANCELLED:
                    # Stopped with its run: its own session goes on where it stopped.
                    async def start_resume(budget: float, stopped: str = job.id) -> str:
                        resumed, _created = manager.submit(
                            JobKind.RESUME, {"parent_job_id": stopped, "options": {"max_budget_usd": round(budget, 2)}},
                            parent_job_id=stopped)
                        return resumed.id

                    first = start_resume
                _shelve(entry)
                entry["retried"] = False
        slots.append(_Slot(index=chapter["index"], chapter=chapter, entry=entry, first=first, again=start_fresh))

    unfinished = [slot for slot in slots
                  if not ((job := ctx.store.get(slot.entry.get("job_id") or "")) is not None
                          and job.status == JobStatus.COMPLETED)]
    if ctx.job.id == run.root.id:
        each = max(1.0, (ctx.max_budget_usd - float(state.get("plan_budget") or 0.0) - music_reserve) / len(chapters))
    else:
        # A resume's budget is its own, on top of what the stopped run spent: all of it is for
        # what is still to make (the music too, when the stopped run had not made it yet).
        still_music = music_reserve if not bed.is_file() else 0.0
        each = max(0.0, ctx.max_budget_usd - still_music) / max(1, len(unfinished))
    run.save()

    music_task = asyncio.create_task(music_bed(), name=f"music:{ctx.job.id}") if music else None
    have_bed = False
    try:
        try:
            await _drive(run, slots, each=each, stage="chapters",
                         describe=lambda done, count, running: f"{done} of {count} chapters finished, {running} being made",
                         progress=(15, 65))
        except _Stuck as stuck:
            raise _stopped_for(stuck, len(slots)) from None
        # The bed was started with the chapters and is almost always long done. A bed still
        # being made gets a short grace; after it the video is finished without music.
        if music_task is not None:
            if not music_task.done():
                ctx.set_stage("joining", "waiting for the music bed", progress=83)
            finished, _ = await asyncio.wait({music_task}, timeout=MUSIC_GRACE_SECONDS)
            if music_task in finished and not music_task.cancelled() and music_task.exception() is None:
                have_bed = bool(music_task.result())
            else:
                music_task.cancel()
                music_record.setdefault("errors", []).append(
                    f"still not made {MUSIC_GRACE_SECONDS:g} s after the chapters were finished")
    except BaseException:
        if music_task is not None:
            music_task.cancel()
        raise
    have_bed = have_bed and bed.is_file()
    if music and not have_bed:
        ctx.warn("the music bed could not be made; the video was finished without music")
    if have_bed:
        await _reconcile_music(ctx, music_record)
    run.save()
    return await _deliver(run, chapters, {key: entry["job_id"] for key, entry in kids.items()},
                          have_bed=have_bed, join=True)


def _stopped_for(stuck: _Stuck, count: int) -> JobStopped:
    """A production that cannot go on ends stopped, not failed: the plan and every finished
    chapter are kept, and a resume makes what is missing."""
    if stuck.broken:
        index, reason = stuck.broken[0]
        return JobStopped("chapter_failed",
                          f"Chapter {index} could not be made: {reason}. The plan and the {stuck.done} of {count} "
                          "chapters that were finished are kept: resume the video to make the rest.")
    return JobStopped("budget_reached",
                      f"The budget was used up with {len(stuck.unstarted)} of {count} chapters still to make. "
                      "Everything made so far is kept: resume the video with more budget to make the rest.")


# -- the join, and what a finished video is delivered with -----------------------------------------
async def _deliver(run: _Run, chapters: list[dict[str, Any]], current: dict[str, str], *, have_bed: bool,
                   join: bool, revision: dict[str, Any] | None = None) -> dict[str, Any]:
    """Join the chapters' videos (each chapter's current job) and collect what the video is
    delivered with into this run's files. `join=False` keeps the last joined video: a change that
    touched no chapter and no music."""
    from engine.agent import runner as R

    ctx, state, project_dir = run.ctx, run.state, run.project_dir
    music_record: dict[str, Any] = state.setdefault("music", {})
    bed = project_dir / "assets" / "audio" / "music.mp3"
    ctx.set_stage("joining", "joining the chapters", progress=84)
    videos, edits, child_jobs, child_projects = [], [], [], []
    for chapter in chapters:
        job = ctx.store.get(current.get(str(chapter["index"])) or "")
        if job is None or job.status != JobStatus.COMPLETED:
            raise JobFailed("join_failed", f"Chapter {chapter['index']} has no finished video to join.", retryable=True)
        name = ((job.result or {}).get("video") or {}).get("name") or "video.mp4"
        project = _project_of(ctx, job)
        videos.append(ctx.store.files_dir(job.id) / name)
        edits.append(project / "composition" / "edit.json")
        child_jobs.append(job)
        child_projects.append(project)
    mirror_costs(ctx, (state.get("chapters") or {}) if revision is None else (revision.get("kids") or {}))

    final = project_dir / "exports" / "video.mp4"
    if join or not final.is_file() or not state.get("joined"):
        joined = await asyncio.to_thread(join_chapters, videos, edits, bed if have_bed else None,
                                         project_dir / "work" / "join", final)
        state["joined"] = joined
        run.save()
    else:
        joined = state["joined"]

    ctx.set_stage("collecting", "collecting the joined video", progress=94)
    files: dict[str, dict[str, Any]] = {}
    await asyncio.to_thread(shutil.copy2, final, ctx.files_dir / "video.mp4")
    files["video"] = R._file_entry(ctx.files_dir / "video.mp4")
    cover_entry = None
    first_cover = ctx.store.files_dir(child_jobs[0].id) / "cover.jpg"
    if first_cover.is_file():
        await asyncio.to_thread(shutil.copy2, first_cover, ctx.files_dir / "cover.jpg")
        files["cover"] = R._file_entry(ctx.files_dir / "cover.jpg")
        first = (child_jobs[0].result or {}).get("cover") or {}
        cover_entry = {**files["cover"], "at_seconds": first.get("at_seconds")}
    seams, at = [], 0.0
    for seconds in joined["chapter_seconds"][:-1]:
        at += seconds
        seams.append(round(at, 2))
    if await asyncio.to_thread(seam_sheet, final, seams, ctx.files_dir / "seams.jpg"):
        files["seams"] = R._file_entry(ctx.files_dir / "seams.jpg")

    # What a video site needs with the video: the thumbnail the plan drew, the chapter list for
    # the player (the plan's sections, timed from the chapters' own word timings), and the
    # subtitles file. None of them can cost a finished video: a missing one is only reported.
    with_video: list[str] = []
    thumbnail_entry = None
    thumbnail = project_dir / "exports" / "thumbnail.jpg"
    if thumbnail.is_file() and thumbnail.stat().st_size > 1000:
        await asyncio.to_thread(shutil.copy2, thumbnail, ctx.files_dir / "thumbnail.jpg")
        thumbnail_entry = files["thumbnail"] = R._file_entry(ctx.files_dir / "thumbnail.jpg")
        with_video.append("Thumbnail: drawn with the plan.")
    else:
        with_video.append("Thumbnail: NONE (the plan did not draw one).")
    post = R.read_post(project_dir, "youtube")
    subtitles_entry = None
    video_chapter_list: list[dict[str, Any]] = []
    try:
        from lib.videokit import subs

        starts, words = await asyncio.to_thread(spoken_timeline, child_projects, joined["chapter_seconds"])
        sections = read_sections(project_dir) or [{"title": c["title"], "line": c["lines"][0]["id"]} for c in chapters]
        video_chapter_list = video_chapters(sections, starts, float(joined["seconds"]))
        if await asyncio.to_thread(subs.write_srt, ctx.files_dir / "subtitles.srt", words):
            subtitles_entry = files["subtitles"] = R._file_entry(ctx.files_dir / "subtitles.srt")
    except Exception as exc:  # noqa: BLE001
        log.exception("chapter times and subtitles could not be made")
        ctx.warn(f"chapter times or subtitles could not be made: {exc}")
    if post is not None and video_chapter_list:
        post["chapters"] = video_chapter_list
    with_video.append("Chapters for the player: " + (" | ".join(f"{c['time']} {c['title']}" for c in video_chapter_list)
                                                    if video_chapter_list else "none (fewer than three of ten seconds or more)."))
    with_video.append("Subtitles file: " + ("yes." if subtitles_entry else "NONE."))

    kids = state.get("chapters") or {}
    changing = (revision or {}).get("kids") or {}
    spend = {str(c["index"]): _chapter_spend(ctx.store, kids.get(str(c["index"])), changing.get(str(c["index"])))
             for c in chapters}
    report = [(_read(project_dir / "RUN_REPORT.md") or "## Summary\n").rstrip(), "",
              "## Chapters (operator)", "",
              f"Joined video: {joined['seconds']} s from {len(chapters)} chapters "
              f"({', '.join(str(s) for s in joined['chapter_seconds'])} s); seams at "
              f"{', '.join(str(s) for s in seams) or 'none'} s; {joined['music_stops']} music stops; "
              f"music bed: {'yes' if joined['music'] else 'no'}.", "",
              *_music_lines(run.music, bool(joined["music"]), music_record), "", *with_video, ""]
    for chapter, job in zip(chapters, child_jobs):
        report += [f"### Chapter {chapter['index']}: {chapter['title']} (job {job.id}, "
                   f"${spend[str(chapter['index'])]:.2f})", "",
                   (_read(ctx.store.files_dir(job.id) / "RUN_REPORT.md") or "(no report)").strip(), ""]
    (ctx.files_dir / "RUN_REPORT.md").write_text("\n".join(report), encoding="utf-8")
    files["RUN_REPORT"] = R._file_entry(ctx.files_dir / "RUN_REPORT.md")

    plan_agent = state.get("plan_agent") or {}
    agents = [plan_agent] + [((job.result or {}).get("agent") or {}) for job in child_jobs]
    result = {
        "video": files["video"],
        "cover": cover_entry,
        "thumbnail": thumbnail_entry,
        "subtitles": subtitles_entry,
        "post": post,
        "files": files,
        "session_id": state.get("session_id"),
        "project_dir": str(project_dir),
        "agent": {"model": plan_agent.get("model"), "effort": plan_agent.get("effort"),
                  "cost_usd": round(sum(float(a.get("cost_usd") or 0) for a in agents), 4),
                  "turns": sum(int(a.get("turns") or 0) for a in agents),
                  "duration_ms": int(plan_agent.get("duration_ms") or 0)
                  + max([int(a.get("duration_ms") or 0) for a in agents[1:]] or [0])},
        "series": {**joined, "seams": seams, "sections": video_chapter_list,
                   "chapters": [{"index": c["index"], "title": c["title"], "job_id": j.id,
                                 "cost_usd": spend[str(c["index"])]} for c, j in zip(chapters, child_jobs)]},
    }
    if revision is not None:
        plan = revision.get("plan") or {}
        result["revision"] = {"summary": plan.get("summary") or "", "chapters": [c["index"] for c in plan.get("chapters") or []],
                              "music": bool(plan.get("music")), "post": bool(plan.get("post")),
                              "thumbnail": bool(plan.get("thumbnail"))}
    return result


# -- the registered runners ------------------------------------------------------------------------
async def run_series(ctx: JobContext) -> dict[str, Any]:
    """JobKind.SERIES: plan a long video, make its chapters, join them."""
    return await _produce(_open_run(ctx))


async def resume_series(ctx: JobContext) -> dict[str, Any]:
    """JobKind.RESUME on a chaptered video's own run: continue a production or a change that was
    stopped (by the client, or by itself: a chapter that could not be made, a budget that could
    not start the remaining chapters). Billed only for what this run adds."""
    run = _open_run(ctx)
    stopped = ctx.store.get(ctx.job.request.get("parent_job_id") or "")
    if stopped is None or not stopped.stopped:
        raise JobFailed("parent_not_resumable", f"Job {ctx.job.request.get('parent_job_id')!r} is gone or was not stopped")
    continued = _continued(ctx.store, ctx.job)
    if continued is not None and continued.kind == JobKind.REVISE:
        return await _revise(run, continued)
    return await _produce(run)


async def revise_series(ctx: JobContext) -> dict[str, Any]:
    """JobKind.REVISE on a finished chaptered video: change it by the client's words."""
    run = _open_run(ctx)
    parent = ctx.store.get(ctx.job.request.get("parent_job_id") or "")
    if parent is None or parent.status != JobStatus.COMPLETED or not parent.result:
        raise JobFailed("parent_not_found", f"Parent job {ctx.job.request.get('parent_job_id')!r} is gone or has no result")
    return await _revise(run, ctx.job)


# -- a change to the finished video ------------------------------------------------------------------
def read_revision(project_dir: Path, count: int) -> dict[str, Any]:
    """The showrunner's answer to a change request, checked: which chapters change and what each
    one's director must do, a new description of the music or none, and whether the post text and
    the thumbnail were changed. Raises JobFailed when it cannot be used."""
    try:
        data = json.loads((project_dir / _REVISION).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JobFailed("revision_invalid", f"The change could not be planned (artifacts/revision.json is missing "
                                            f"or unreadable: {exc}).", retryable=True)
    if not isinstance(data, dict):
        raise JobFailed("revision_invalid", "The change could not be planned (the answer file is not an object).",
                        retryable=True)
    too_large = " ".join(str(data.get("too_large") or "").split())[:500]
    chapters, seen = [], set()
    for item in data.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        instruction = str(item.get("instruction") or "").strip()[:4000]
        if 1 <= index <= count and index not in seen and len(instruction) >= 3:
            seen.add(index)
            chapters.append({"index": index, "instruction": instruction})
    music = " ".join(str(data.get("music") or "").split())[:2000] or None
    return {"too_large": too_large or None, "summary": " ".join(str(data.get("summary") or "").split())[:500],
            "chapters": sorted(chapters, key=lambda c: c["index"]), "music": music,
            "post": bool(data.get("post")), "thumbnail": bool(data.get("thumbnail"))}


def _keep_for_revision(project_dir: Path, job_id: str) -> Path:
    """What the showrunner may change, copied aside before it does (once a revision)."""
    kept = project_dir / "work" / "revision" / job_id
    if not kept.is_dir():
        kept.mkdir(parents=True)
        for relative in _REVISION_KEEPS:
            source = project_dir / relative
            if source.is_file():
                target = kept / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    return kept


def _restore_from_revision(project_dir: Path, kept: Path) -> None:
    """A revision that failed changes nothing: put back what was copied aside."""
    for relative in _REVISION_KEEPS:
        source, target = kept / relative, project_dir / relative
        try:
            if source.is_file():
                shutil.copy2(source, target)
            elif target.is_file() and relative != Path("RUN_REPORT.md"):
                target.unlink()
        except OSError as exc:
            log.warning("could not restore %s after a failed revision: %s", relative, exc)


async def _revise(run: _Run, owner: Job) -> dict[str, Any]:
    """Change a finished chaptered video. `owner` is the REVISE job the change belongs to: this
    run's own job, or the stopped one this run resumes."""
    state, project_dir = run.state, run.project_dir
    if not state.get("planned") or not state.get("chapters"):
        raise JobFailed("parent_not_found", "The video this change is for was never finished.")
    kept = _keep_for_revision(project_dir, owner.id)
    try:
        return await _revise_kept(run, owner)
    except JobFailed:
        _restore_from_revision(project_dir, kept)
        state.pop("revision", None)
        run.save()
        raise


async def _revise_kept(run: _Run, owner: Job) -> dict[str, Any]:
    from engine.agent import runner as R

    ctx, state, project_dir, manager = run.ctx, run.state, run.project_dir, run.manager
    chapters = await asyncio.to_thread(read_series, project_dir)
    # A video made before its chapters were listed for clients gets its list now.
    state.setdefault("outline", [{"index": c["index"], "title": c["title"], "seconds": c["seconds"]} for c in chapters])
    kids: dict[str, dict[str, Any]] = state["chapters"]
    revision = state.get("revision")
    if not isinstance(revision, dict) or revision.get("job_id") != owner.id:
        revision = state["revision"] = {"job_id": owner.id}
    budget = ctx.max_budget_usd
    music_record: dict[str, Any] = state.setdefault("music", {})
    bed = project_dir / "assets" / "audio" / "music.mp3"

    # ---- 1. the showrunner decides what the change touches ---------------------------------------
    if not revision.get("triaged"):
        agent_dir = ctx.job_dir / "agent"
        agent_dir.mkdir(parents=True, exist_ok=True)
        session_file = agent_dir / "session_id.txt"
        own_session = session_file.read_text(encoding="utf-8").strip() if session_file.is_file() else None
        showrunner = state.get("showrunner") or {"session_id": state.get("session_id"),
                                                 "cost_usd": (state.get("plan_agent") or {}).get("cost_usd")}
        earlier = (ctx.store.get(revision.get("triage_job") or "")
                   if revision.get("triage_job") not in (None, ctx.job.id) else None)
        earlier_session = R._read_text(ctx.store.job_dir(earlier.id) / "agent" / "session_id.txt") if earlier else None
        if own_session:  # this job again, after a server restart
            prompt, resume, fork = R._RESTARTED_PROMPT, own_session, False
            baseline = float(revision.get("triage_baseline") or 0.0)
        elif earlier_session and earlier is not None:  # a stopped change being resumed: its own session goes on
            prompt, resume, fork = _PLAN_RESUME_PROMPT, earlier_session, True
            baseline = R._session_claude_total(ctx.store, earlier)
        else:
            if not showrunner.get("session_id"):
                raise JobFailed("parent_expired", "The video's planning session is gone; it can no longer be changed.")
            (project_dir / _REVISION).unlink(missing_ok=True)
            prompt = build_series_revise_prompt(
                feedback=owner.request.get("feedback", ""), project_dir=project_dir,
                budget_usd=round(min(1.0, max(0.25, budget * 0.15)), 2), chapters=chapters, music=run.music)
            resume, fork = str(showrunner["session_id"]), True
            baseline = float(showrunner.get("cost_usd") or 0.0)
            (agent_dir / "brief.md").write_text(prompt, encoding="utf-8")
        # What the session had cost before this run took it over: this run bills only what it adds.
        revision.update(triage_job=ctx.job.id, triage_baseline=baseline)
        run.save()
        ctx.set_stage("planning", "reading the change", progress=4)
        cost_log = R._cost_log_baseline(ctx, project_dir)
        async with ctx.resource("agent", "agent session"):
            triage = await R._run_agent_job(ctx, prompt=prompt, project_dir=project_dir, resume=resume, fork=fork,
                                            cost_log_baseline=cost_log, claude_cost_baseline=baseline,
                                            language=run.language, profile="youtube", expect_video=False)
        plan = read_revision(project_dir, len(chapters))
        if plan["too_large"]:
            raise JobFailed("revision_too_large", plan["too_large"])
        if not (plan["chapters"] or plan["music"] or plan["post"] or plan["thumbnail"]):
            raise JobFailed("revision_empty", "The request named nothing in the video, its music or what it is "
                                              "posted with that could be changed.")
        if plan["music"] and not run.music:
            plan["music"] = None
        revision.update(triaged=True, plan=plan, kids={},
                        showrunner={"session_id": triage.get("session_id"),
                                    "cost_usd": (triage.get("agent") or {}).get("cost_usd")})
        run.save()
    plan = revision["plan"]

    # ---- 2. each touched chapter is changed by its own director, in its own project -----------------
    by_index = {c["index"]: c for c in chapters}
    rev_kids: dict[str, dict[str, Any]] = revision.setdefault("kids", {})
    slots: list[_Slot] = []
    for item in plan.get("chapters") or []:
        key = str(item["index"])
        base = ctx.store.get((kids.get(key) or {}).get("job_id") or "")
        if base is None or base.status != JobStatus.COMPLETED:
            raise JobFailed("parent_expired", f"Chapter {key} of the video is gone; it can no longer be changed.")
        entry = rev_kids.setdefault(key, {"base": base.id})

        async def start_change(budget_usd: float, base_id: str = base.id, instruction: str = item["instruction"]) -> str:
            job, _created = manager.submit(
                JobKind.REVISE, {"parent_job_id": base_id, "feedback": instruction,
                                 "options": {"max_budget_usd": round(budget_usd, 2)}}, parent_job_id=base_id)
            return job.id

        first = start_change
        if entry.get("job_id") and entry.get("owner") != ctx.job.id:
            job = ctx.store.get(entry["job_id"])
            if not (job is not None and job.status == JobStatus.COMPLETED):
                if job is not None and job.stopped and job.status == JobStatus.CANCELLED:
                    async def start_resume(budget_usd: float, stopped: str = job.id) -> str:
                        resumed, _created = manager.submit(
                            JobKind.RESUME, {"parent_job_id": stopped, "options": {"max_budget_usd": round(budget_usd, 2)}},
                            parent_job_id=stopped)
                        return resumed.id

                    first = start_resume
                _shelve(entry)
                entry["retried"] = False
        slots.append(_Slot(index=item["index"], chapter=by_index[item["index"]], entry=entry, first=first,
                           again=start_change))

    new_music = bool(plan.get("music")) and not revision.get("music_done")
    if slots:
        own = round(min(1.0, max(0.25, budget * 0.15)), 2) if ctx.job.id == owner.id else 0.0
        reserve = own + (MUSIC_PRICE_USD * music_tracks(run.total) if new_music else 0.0)
        unfinished = [slot for slot in slots
                      if not ((job := ctx.store.get(slot.entry.get("job_id") or "")) is not None
                              and job.status == JobStatus.COMPLETED)]
        each = max(MIN_START_USD, (budget - reserve) / max(1, len(unfinished)))
        run.save()
        try:
            await _drive(run, slots, each=each, stage="revising",
                         describe=lambda done, count, running: f"{done} of {count} chapters changed, {running} being changed",
                         progress=(15, 65))
        except _Stuck as stuck:
            if stuck.broken:
                index, reason = stuck.broken[0]
                raise JobFailed("revision_failed", f"Chapter {index} could not be changed: {reason}", retryable=True) from None
            raise JobFailed("budget_exhausted", "The budget was used up before every chapter of the change could be "
                                                "started; the video is as it was.") from None

    # ---- 3. new music, when the client asked for it ---------------------------------------------------
    if new_music:
        ctx.set_stage("joining", "making the new music", progress=82)
        outcome = await asyncio.to_thread(make_music_bed, project_dir, str(plan["music"]), run.total)
        if outcome.get("ok"):
            ctx.add_cost(_MUSIC_LINE, float(outcome.get("usd") or MUSIC_PRICE_USD), provider="fal.ai", estimated=True)
            music_record.update(request_ids=outcome.get("request_ids") or [], note=outcome.get("note"), reconciled=False)
            await _reconcile_music(ctx, music_record)
        else:
            ctx.warn("the new music could not be made; the video keeps the music it had")
            music_record.setdefault("errors", []).append(f"revision: {outcome.get('error')}")
        revision["music_done"] = True
        run.save()

    # ---- 4. join again, then the change is the video -----------------------------------------------------
    current = {key: entry["job_id"] for key, entry in kids.items()}
    current.update({key: entry["job_id"] for key, entry in rev_kids.items()})
    have_bed = run.music and bed.is_file()
    result = await _deliver(run, chapters, current, have_bed=have_bed, join=bool(slots) or bool(plan.get("music")),
                            revision=revision)
    for key, entry in rev_kids.items():
        record = kids[key]
        _shelve(record)
        record.setdefault("past", []).extend(entry.get("past") or [])
        record.update(job_id=entry["job_id"], owner=entry.get("owner"), retried=False, relayed=entry.get("relayed", 0))
    state["showrunner"] = revision.get("showrunner") or state.get("showrunner")
    revision["done"] = True
    run.save()
    return result


# -- what a client sees of the chapters ------------------------------------------------------------------
def chapters_view(store: Any, settings: Any, job: Job) -> list[dict[str, Any]] | None:
    """Every chapter of a chaptered video for a client's progress page: title, length, state and
    progress, read from the video's state file. None for a job that is not one of a chaptered
    video's own runs; an empty list while the video is still being planned. While a change is
    being made, a chapter it touches shows the state of its change (`changing`)."""
    root = series_root(store, job)
    if root is None:
        return None
    state = _load_state(settings.projects_dir / root.id)
    kids = state.get("chapters") or {}
    revision = state.get("revision") or {}
    live = revision.get("kids") or {} if revision and not revision.get("done") else {}
    out = []
    for item in state.get("outline") or []:
        key = str(item.get("index"))
        entry = live.get(key) or kids.get(key) or {}
        child = store.get(entry.get("job_id") or "")
        if child is None:
            status = "waiting"
        elif child.status == JobStatus.CANCELLED and child.stopped:
            status = "stopped"
        else:
            status = child.status.value
        out.append({"index": item.get("index"), "title": item.get("title"), "seconds": item.get("seconds"),
                    "status": status, "stage": child.stage if child is not None else None,
                    "progress": int(child.progress or 0) if child is not None else 0,
                    "job_id": child.id if child is not None else None, "changing": key in live})
    return out


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def with_suppress(action) -> None:
    try:
        action()
    except Exception as exc:  # cancelling a chapter must never hide the parent's own error
        log.warning("could not cancel a chapter: %s", exc)
