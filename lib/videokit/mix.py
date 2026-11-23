"""The soundtrack: every prepared voice part at its place on the spine, the music under it.

The spine in work/kit/voice.json is the one source of line offsets for both the picture and
the sound, so they cannot drift apart. A video without a voice gets its music alone. The bed
is cut to the video's length and faded out, so it never stops dead. Loudness lands on
-14 LUFS; `kit render` checks it again on the finished file.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from lib.videokit import KIT_DIR

TARGET_LUFS = -14.0
MIX_PATH = "assets/audio/mix.wav"
RECORD_PATH = "work/kit/mix.json"
SOUNDS_DIR = KIT_DIR / "sounds"


class MixError(Exception):
    pass


def music_filters(total_seconds: float | None, fade_out: float, dips: list, *, limit: int = 12) -> list[str]:
    """The ffmpeg audio filters that shape a music bed: the fade at the video's end, and the
    dips - moments the bed drops out (or down) for emphasis, the creator-video "music stops
    for the line that matters". A dip is {"from": s, "to": s, "level": 0..1 (default 0 =
    silent)}; a 60 ms ramp at each edge keeps it click-free while still reading as a stop.
    Used by `kit mix` for one video and by the join of a segmented one."""
    filters: list[str] = []
    if total_seconds:
        fade = min(float(fade_out), total_seconds / 3)
        filters.append(f"afade=t=out:st={max(0.0, total_seconds - fade):.3f}:d={fade:.3f}")
    for index, dip in enumerate(list(dips)[:limit]):
        try:
            start, end = float(dip["from"]), float(dip["to"])
            level = min(1.0, max(0.0, float(dip.get("level", 0.0))))
        except (KeyError, TypeError, ValueError):
            raise MixError(f'music.dips[{index}] needs numeric "from" and "to" (seconds)')
        if end <= start:
            raise MixError(f'music.dips[{index}]: "to" must be after "from"')
        ramp = 0.06
        expr = (f"if(lt(t,{start:.3f}),1,"
                f"if(lt(t,{start + ramp:.3f}),1-(1-{level:.3f})*(t-{start:.3f})/{ramp},"
                f"if(lt(t,{end:.3f}),{level:.3f},"
                f"if(lt(t,{end + ramp:.3f}),{level:.3f}+(1-{level:.3f})*(t-{end:.3f})/{ramp},1))))")
        filters.append(f"volume=volume='{expr}':eval=frame")
    return filters


def sound_names() -> list[str]:
    """The sound effects the kit ships."""
    return sorted(path.stem for path in SOUNDS_DIR.glob("*.mp3")) if SOUNDS_DIR.is_dir() else []


def lay_sounds(mix: Path, sounds: list[dict[str, Any]]) -> int:
    """Lay the kit's sound effects over a finished mix, each at its moment and at a fixed level.
    It runs after the mixer on purpose: the music ducker and the loudness pass never hear an
    effect, so neither reacts to one. A limiter keeps the sum under the peak ceiling."""
    inputs, filters, labels = ["-i", str(mix)], [], []
    for index, sound in enumerate(sounds, start=1):
        name = str(sound.get("name") or "")
        file = SOUNDS_DIR / f"{name}.mp3"
        if not file.is_file():
            raise MixError(f"there is no sound effect named {name!r} (the kit has: {', '.join(sound_names())})")
        try:
            at, volume = max(0.0, float(sound["at"])), min(1.0, max(0.0, float(sound.get("volume", 0.35))))
        except (KeyError, TypeError, ValueError):
            raise MixError(f"sound {index} needs a moment in seconds") from None
        inputs += ["-i", str(file)]
        filters.append(f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,volume={volume:.3f},"
                       f"adelay={int(round(at * 1000))}:all=1[s{index}]")
        labels.append(f"[s{index}]")
    if not labels:
        return 0
    graph = (";".join(filters) + f";[0:a]aformat=channel_layouts=stereo[m];[m]{''.join(labels)}"
             f"amix=inputs={len(labels) + 1}:normalize=0:duration=first,alimiter=limit=0.84:level=false[out]")
    part = mix.with_name(".mix.sounds.wav")
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[out]",
                        "-ar", "48000", "-ac", "2", str(part)], check=True, timeout=600, capture_output=True, text=True)
        part.replace(mix)
    except subprocess.CalledProcessError as exc:
        raise MixError(f"the sound effects could not be laid in: {(exc.stderr or '').strip()[-300:]}") from None
    finally:
        part.unlink(missing_ok=True)
    return len(labels)


def build(project: Path, *, total_seconds: float | None = None,
          sounds: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Mix voice and music into assets/audio/mix.wav. `total_seconds` is the video's length
    (the soundtrack is padded or trimmed to it); without it the mix ends with the voice.
    `sounds` are the edit's sound effects with their moments in seconds (the resolved
    timeline's `sounds`): they are laid over the finished mix."""
    work = project / "work" / "kit"
    edit = json.loads((project / "composition" / "edit.json").read_text(encoding="utf-8"))
    scripted = bool((edit.get("voice") or {}).get("lines"))
    voice: dict[str, Any] = {"lines": []}
    if scripted:
        try:
            voice = json.loads((work / "voice.json").read_text(encoding="utf-8"))
        except OSError:
            raise MixError("no voice timings: run `kit voice` first") from None
    tracks: list[dict[str, Any]] = []
    for line in voice["lines"]:
        for part in line["parts"]:
            path = project / part["audio"]
            if not path.is_file():
                raise MixError(f"{part['audio']} is missing: run `kit voice` again")
            tracks.append({"path": str(path), "role": "speech", "start_seconds": float(part["start"])})
    spoken = len(tracks)
    music = edit.get("music") or {}
    if music.get("file"):
        source = project / str(music["file"])
        if not source.is_file():
            raise MixError(f"the music file {music['file']} does not exist yet")
        filters = music_filters(total_seconds, float(music.get("fade_out", 1.2)), music.get("dips") or [])
        if filters:
            cut = work / "music_cut.wav"
            cut.parent.mkdir(parents=True, exist_ok=True)
            command = ["ffmpeg", "-y", "-v", "error", "-i", str(source)]
            if total_seconds:
                command += ["-t", f"{total_seconds:.3f}"]
            command += ["-af", ",".join(filters), "-ar", "48000", str(cut)]
            subprocess.run(command, check=True, timeout=180)
            source = cut
        # Under a voice the bed sits low; on its own it IS the soundtrack.
        tracks.append({"path": str(source), "role": "music", "volume": float(music.get("volume", 0.3 if spoken else 0.9))})
    if not tracks:
        raise MixError("nothing to mix: the edit has neither voice lines nor music")
    from tools.audio.audio_mixer import AudioMixer
    output = project / MIX_PATH
    output.parent.mkdir(parents=True, exist_ok=True)
    inputs: dict[str, Any] = {"operation": "full_mix", "tracks": tracks, "ducking": {"enabled": bool(spoken)},
                              "normalize": True, "loudnorm_target": TARGET_LUFS, "output_path": str(output)}
    if total_seconds:
        inputs["target_duration"] = float(total_seconds)
    result = AudioMixer().execute(inputs)
    if not result.success:
        raise MixError(f"the mix failed: {result.error}")
    laid = [{"name": str(s.get("name")), "at": float(s["at"]), "volume": float(s.get("volume", 0.35))}
            for s in (sounds or [])]
    lay_sounds(output, laid)
    # What this mix carries, so `kit check` can tell when the edit's sounds have changed since.
    record = project / RECORD_PATH
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"sounds": laid, "seconds": total_seconds}, indent=1), encoding="utf-8")
    return {"file": MIX_PATH, "voice_parts": spoken, "music": music.get("file"), "seconds": total_seconds,
            "sounds": len(laid)}
