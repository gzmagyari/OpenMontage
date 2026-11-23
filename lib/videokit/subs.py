"""Subtitles as a file: the spoken words with their times, as SubRip (.srt).

The kit times every word of the script (work/kit/voice.json). A subtitles file made from those
times costs nothing, is exact, and is what a video site shows as closed captions; it is also
the video's transcript. Cues end at the end of a sentence, at a pause, or when they are full.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

MAX_CHARS = 84  # two lines of 42
LINE_CHARS = 42
MAX_SECONDS = 6.0
PAUSE_SECONDS = 0.7
_SENTENCE_END = re.compile(r"[.!?…。！？][\"')\]]?$")
_SOFT_END = re.compile(r"[,;:、，][\"')\]]?$")
# A full cue is cut back to its last comma when that keeps at least this many words in it.
_MIN_WORDS_BEFORE_COMMA = 3


def spoken_words(voice: dict[str, Any], offset: float = 0.0) -> list[dict[str, Any]]:
    """Every word of a voice.json with its time in the video, shifted by `offset` seconds."""
    out: list[dict[str, Any]] = []
    for line in voice.get("lines") or []:
        for part in line.get("parts") or []:
            for word in part.get("words") or []:
                try:
                    start, end = float(word["start"]) + offset, float(word["end"]) + offset
                except (KeyError, TypeError, ValueError):
                    continue
                text = str(word.get("text") or "").strip()
                if text:
                    out.append({"text": text, "start": start, "end": max(end, start)})
    out.sort(key=lambda w: w["start"])
    return out


def cues(words: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group timed words into cues of at most two lines."""
    out: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def close(count: int | None = None) -> None:
        """End the cue after its first `count` words (all of them by default); the rest stay."""
        taken = current[:count] if count else list(current)
        if taken:
            out.append({"start": taken[0]["start"], "end": taken[-1]["end"],
                        "text": " ".join(w["text"] for w in taken)})
            del current[:len(taken)]

    for word in words:
        if current:
            text = " ".join(w["text"] for w in current)
            full = len(text) + 1 + len(word["text"]) > MAX_CHARS
            long = word["end"] - current[0]["start"] > MAX_SECONDS
            paused = word["start"] - current[-1]["end"] > PAUSE_SECONDS
            if paused or _SENTENCE_END.search(current[-1]["text"]):
                close()
            elif full or long:
                # Out of room in the middle of a sentence: end the cue at its last comma, so a
                # phrase is not cut in two ("...and your dog is / too busy licking").
                commas = [i + 1 for i, w in enumerate(current[:-1]) if _SOFT_END.search(w["text"])]
                close(commas[-1] if commas and commas[-1] >= _MIN_WORDS_BEFORE_COMMA else None)
        current.append(word)
    close()
    # A cue stays up a moment after its last word, never into the next cue, never under 0.7 s
    # where there is room.
    for index, cue in enumerate(out):
        limit = out[index + 1]["start"] - 0.04 if index + 1 < len(out) else cue["end"] + 0.6
        cue["end"] = max(cue["end"], min(max(cue["end"] + 0.25, cue["start"] + 0.7), limit))
    return out


def _two_lines(text: str) -> str:
    if len(text) <= LINE_CHARS:
        return text
    words = text.split(" ")
    best, best_gap = None, None
    for cut in range(1, len(words)):
        first, second = " ".join(words[:cut]), " ".join(words[cut:])
        gap = abs(len(first) - len(second))
        if best_gap is None or gap < best_gap:
            best, best_gap = f"{first}\n{second}", gap
    return best or text


def _stamp(seconds: float) -> str:
    total = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def srt(words: Iterable[dict[str, Any]]) -> str:
    """The SubRip text of timed words ("" when there are none)."""
    blocks = [f"{number}\n{_stamp(cue['start'])} --> {_stamp(cue['end'])}\n{_two_lines(cue['text'])}\n"
              for number, cue in enumerate(cues(words), start=1)]
    return "\n".join(blocks)


def write_srt(path: Path, words: Iterable[dict[str, Any]]) -> bool:
    """Write the subtitles file. False (and no file) when there are no spoken words."""
    text = srt(words)
    if not text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return True
