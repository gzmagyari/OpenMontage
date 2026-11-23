"""A long video made as chapters in parallel, then joined (JobKind.SERIES).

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

Plan: MultiSaaS-batch/tikvid/plans/dev_plans/openmontage_segmented_production.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

from engine.agent.brief import build_plan_brief, clean_resolution, realism_on
from engine.jobs.context import JobContext, JobFailed
from engine.jobs.models import JobKind, JobStatus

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
    command = ["ffmpeg", "-y", "-v", "error"]
    for video in videos:
        command += ["-i", str(video)]
    graph = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(len(videos))) + f"concat=n={len(videos)}:v=1:a=1[v][a]"
    command += ["-filter_complex", graph,
                "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
                "-r", "30", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-color_range", "tv", "-an", str(picture),
                "-map", "[a]", "-ar", "48000", "-ac", "2", str(voice)]
    subprocess.run(command, check=True, timeout=1800)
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


def make_music_bed(project_dir: Path, prompt: str, seconds: float) -> dict[str, Any]:
    """One call of the music tool for the whole video (the tool resends a stuck request once by
    itself). The track lands in assets/audio/music.mp3 only when it is whole."""
    from tools.audio.fal_lyria_music import FalLyriaMusic

    work = project_dir / "work" / "music"
    work.mkdir(parents=True, exist_ok=True)
    partial = work / "bed.mp3"
    partial.unlink(missing_ok=True)
    # The tool asks for at most 170 s; the join loops a shorter bed under a longer video.
    result = FalLyriaMusic().execute({"prompt": prompt, "duration_seconds": min(170.0, max(3.0, float(seconds))),
                                      "force_instrumental": True, "output_path": str(partial)})
    data = result.data if isinstance(result.data, dict) else {}
    if not result.success or not partial.is_file():
        return {"ok": False, "error": str(result.error or "no track came back")[:600]}
    bed = project_dir / "assets" / "audio" / "music.mp3"
    bed.parent.mkdir(parents=True, exist_ok=True)
    partial.replace(bed)
    return {"ok": True, "usd": float(result.cost_usd or MUSIC_PRICE_USD),
            "request_ids": [str(r) for r in data.get("request_ids") or [] if r], "note": data.get("operator_note")}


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


# -- the runner -------------------------------------------------------------------------
def _load_state(project_dir: Path) -> dict[str, Any]:
    try:
        return json.loads((project_dir / _STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(project_dir: Path, state: dict[str, Any]) -> None:
    path = project_dir / _STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1), encoding="utf-8")


async def run_series(ctx: JobContext) -> dict[str, Any]:
    from engine.agent import runner as R

    manager = getattr(ctx.services, "manager", None) if ctx.services else None
    if manager is None:
        raise JobFailed("internal_error", "The job manager is not available to the series runner.")
    request = ctx.job.request
    options = request.get("options") or {}
    total = float(options.get("duration_seconds") or 120)
    chapter_seconds = float(options.get("chapter_seconds") or DEFAULT_CHAPTER_SECONDS)
    count = chapter_count(total, chapter_seconds)
    language = str(options.get("language") or "en")
    music = bool(options.get("music", True))
    resolution = clean_resolution(options.get("resolution"))
    realism = str(options.get("realism") or "off").lower()
    realism = realism if realism_on(realism) else "off"
    project_dir = ctx.project_dir
    refs_dir = project_dir / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    state = _load_state(project_dir)

    # ---- stage 1: the plan ------------------------------------------------------------
    if not state.get("planned"):
        ctx.set_stage("planning", "checking the voice account", progress=2)
        await asyncio.to_thread(voice_preflight, total)
        references = await R._resolve_references(ctx, refs_dir)
        await R._check_video_references(references)
        state["references"] = reference_manifest(references)
        (project_dir / ".job.json").write_text(
            json.dumps({"profile": "youtube", "resolution": resolution, "realism": realism}),
            encoding="utf-8")
        plan_budget = round(min(2.0, max(0.75, ctx.max_budget_usd * 0.15)), 2)
        brief = build_plan_brief(prompt=request.get("prompt", ""), references=references,
                                 project_dir=project_dir, budget_usd=plan_budget, duration_seconds=total,
                                 chapter_seconds=round(total / count, 1), chapters=count,
                                 language=language, music=music, realism=realism)
        agent_dir = ctx.job_dir / "agent"
        agent_dir.mkdir(parents=True, exist_ok=True)
        (agent_dir / "brief.md").write_text(brief, encoding="utf-8")
        session_file = agent_dir / "session_id.txt"
        resume = session_file.read_text(encoding="utf-8").strip() if session_file.is_file() else None
        ctx.set_stage("planning", "writing the script and casting the presenter", progress=4)
        async with ctx.resource("agent", "agent session"):
            plan = await R._run_agent_job(ctx, prompt=brief if not resume else R._RESTARTED_PROMPT,
                                          project_dir=project_dir, resume=resume, language=language,
                                          profile="youtube", expect_video=False)
        state.update(planned=True, plan_agent=plan.get("agent") or {}, session_id=plan.get("session_id"),
                     plan_budget=plan_budget)
        _save_state(project_dir, state)

    chapters = await asyncio.to_thread(read_series, project_dir)
    await asyncio.to_thread(check_voice, project_dir)

    # ---- stage 2: the chapters, all at once, and the music bed beside them --------------
    budget_each = max(1.0, (ctx.max_budget_usd - float(state.get("plan_budget") or 0.0)
                            - (MUSIC_PRICE_USD if music else 0.0)) / len(chapters))
    limit = options.get("max_parallel_chapters")
    limit = int(limit) if limit else len(chapters)
    kids: dict[str, dict[str, Any]] = state.setdefault("chapters", {})
    bed = project_dir / "assets" / "audio" / "music.mp3"
    music_record: dict[str, Any] = state.setdefault("music", {})

    async def music_bed() -> bool:
        """True once the bed exists. Never raises: a video without music is still a video."""
        try:
            if bed.is_file():
                return True  # made before a restart, or by the director of an older plan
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
                    _save_state(project_dir, state)
                    return True
                errors.append(f"call {call}: {outcome.get('error')}")
                _save_state(project_dir, state)
                if call < MUSIC_CALLS:
                    await asyncio.sleep(MUSIC_PAUSE_SECONDS)
            return False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("the music bed could not be made")
            music_record.setdefault("errors", []).append(f"unexpected: {exc}")
            return False

    music_task = asyncio.create_task(music_bed(), name=f"music:{ctx.job.id}") if music else None

    async def start(chapter: dict[str, Any]) -> str:
        # The manager is called here, on the event loop (it starts the job's task on the running
        # loop); only the copying of files goes to a thread.
        job, _created = manager.create_draft(JobKind.VIDEO, chapter_request(request, chapter, budget_each),
                                             parent_job_id=ctx.job.id)
        await asyncio.to_thread(seed_chapter, project_dir, ctx.settings.projects_dir / job.id, chapter,
                                state.get("references") or [])
        manager.start_draft(job.id)
        return job.id

    def cancel_children() -> None:
        if getattr(manager, "_stopping", False):
            return  # a shutdown re-queues every job; the chapters come back with their parent
        for entry in kids.values():
            job = ctx.store.get(entry.get("job_id") or "")
            if job is not None and not job.is_terminal:
                with_suppress(lambda: manager.cancel(job.id))

    try:
        waiting = [c for c in chapters if str(c["index"]) not in kids]
        while True:
            running, done = 0, 0
            for chapter in chapters:
                entry = kids.get(str(chapter["index"]))
                if not entry:
                    continue
                job = ctx.store.get(entry["job_id"])
                if job is None or job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
                    if entry.get("retried") or job is None:
                        reason = (job.error.message if job is not None and job.error else "it was cancelled or lost")
                        raise JobFailed("chapter_failed", f"Chapter {chapter['index']} could not be made: "
                                        f"{str(reason)[:600]}", retryable=True)
                    ctx.warn(f"chapter {chapter['index']} failed once and was started again")
                    entry.update(job_id=await start(chapter), retried=True)
                    _save_state(project_dir, state)
                    running += 1
                elif job.status == JobStatus.COMPLETED:
                    done += 1
                else:
                    running += 1
            while waiting and running < limit:
                chapter = waiting.pop(0)
                kids[str(chapter["index"])] = {"job_id": await start(chapter), "retried": False}
                _save_state(project_dir, state)
                running += 1
            if done == len(chapters):
                break
            ctx.set_stage("chapters", f"{done} of {len(chapters)} chapters finished, {running} being made",
                          progress=15 + int(65 * done / len(chapters)))
            await asyncio.sleep(CHAPTER_POLL_SECONDS)

        # The bed was started with the chapters and is almost always long done. A bed still
        # being made gets a short grace; after it the video is finished without music.
        have_bed = False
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
        cancel_children()
        if music_task is not None:
            music_task.cancel()
        raise
    have_bed = have_bed and bed.is_file()
    if music and not have_bed:
        ctx.warn("the music bed could not be made; the video was finished without music")
    if have_bed:
        await _reconcile_music(ctx, music_record)
    _save_state(project_dir, state)

    # ---- stage 3: the join ------------------------------------------------------------
    ctx.set_stage("joining", "joining the chapters", progress=84)
    videos, edits, child_jobs = [], [], []
    for chapter in chapters:
        job = ctx.store.get(kids[str(chapter["index"])]["job_id"])
        name = ((job.result or {}).get("video") or {}).get("name") or "video.mp4"
        videos.append(ctx.store.files_dir(job.id) / name)
        edits.append(ctx.settings.projects_dir / job.id / "composition" / "edit.json")
        child_jobs.append(job)
        if not state.get("rolled_up"):
            for line in job.cost.lines:
                ctx.add_cost(f"ch{chapter['index']} {line.item}", line.usd, provider=line.provider,
                             estimated=line.estimated)
    state["rolled_up"] = True
    _save_state(project_dir, state)

    final = project_dir / "exports" / "video.mp4"
    joined = await asyncio.to_thread(join_chapters, videos, edits, bed if have_bed else None,
                                     project_dir / "work" / "join", final)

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

        child_projects = [ctx.settings.projects_dir / job.id for job in child_jobs]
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

    report = [(_read(project_dir / "RUN_REPORT.md") or "## Summary\n").rstrip(), "",
              "## Chapters (operator)", "",
              f"Joined video: {joined['seconds']} s from {len(chapters)} chapters "
              f"({', '.join(str(s) for s in joined['chapter_seconds'])} s); seams at "
              f"{', '.join(str(s) for s in seams) or 'none'} s; {joined['music_stops']} music stops; "
              f"music bed: {'yes' if joined['music'] else 'no'}.", "",
              *_music_lines(music, bool(joined["music"]), music_record), "", *with_video, ""]
    for chapter, job in zip(chapters, child_jobs):
        report += [f"### Chapter {chapter['index']}: {chapter['title']} (job {job.id}, "
                   f"${job.cost.spent_usd:.2f})", "",
                   (_read(ctx.store.files_dir(job.id) / "RUN_REPORT.md") or "(no report)").strip(), ""]
    (ctx.files_dir / "RUN_REPORT.md").write_text("\n".join(report), encoding="utf-8")
    files["RUN_REPORT"] = R._file_entry(ctx.files_dir / "RUN_REPORT.md")

    plan_agent = state.get("plan_agent") or {}
    agents = [plan_agent] + [((job.result or {}).get("agent") or {}) for job in child_jobs]
    return {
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
                                 "cost_usd": round(j.cost.spent_usd, 4)} for c, j in zip(chapters, child_jobs)]},
    }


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
