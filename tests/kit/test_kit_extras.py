"""The kit's additions for long-form video: sound effects in the mix, the drawn thumbnail,
the subtitles file."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from lib.videokit import KIT_DIR, cli, mix, subs, thumb

FFMPEG = shutil.which("ffmpeg") is not None


# -- sound effects -------------------------------------------------------------------------
def test_the_shipped_sounds_are_the_ones_the_checker_knows():
    listed = re.search(r"BUILTIN_SOUNDS = \[([^\]]*)\]", (KIT_DIR / "engine" / "types.ts").read_text(encoding="utf-8"))
    assert listed
    assert sorted(n.strip(" '") for n in listed.group(1).split(",")) == mix.sound_names()
    assert len(mix.sound_names()) >= 12


def _peak(path: Path, start: float, seconds: float) -> float:
    """The loudest sample (0..1) of a stretch of a sound file."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start}", "-t", f"{seconds}", "-i", str(path), "-ac", "1",
                          "-ar", "8000", "-f", "s16le", "-"], capture_output=True, check=True, timeout=60).stdout
    samples = [abs(int.from_bytes(raw[i:i + 2], "little", signed=True)) for i in range(0, len(raw) - 1, 2)]
    return max(samples or [0]) / 32768.0


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg is not installed")
def test_sound_effects_are_laid_over_the_finished_mix_at_their_moments(tmp_path: Path):
    (tmp_path / "composition").mkdir()
    (tmp_path / "assets").mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=12",
                    "-af", "volume=0.05", str(tmp_path / "assets" / "bed.wav")], check=True, timeout=60)
    (tmp_path / "composition" / "edit.json").write_text(json.dumps(
        {"music": {"file": "assets/bed.wav"}, "main": [{"color": "#000", "for": 6}]}), encoding="utf-8")
    quiet = mix.build(tmp_path, total_seconds=6.0)
    assert quiet["sounds"] == 0
    before = _peak(tmp_path / mix.MIX_PATH, 3.0, 0.4)
    record = json.loads((tmp_path / mix.RECORD_PATH).read_text(encoding="utf-8"))
    assert record == {"sounds": [], "seconds": 6.0}

    made = mix.build(tmp_path, total_seconds=6.0, sounds=[{"name": "pop", "at": 3.0, "volume": 0.9},
                                                         {"name": "ding", "at": 1.0}])
    assert made["sounds"] == 2
    out = tmp_path / mix.MIX_PATH
    length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                                  capture_output=True, text=True, check=True).stdout.strip())
    assert abs(length - 6.0) < 0.1  # the effects never make the soundtrack longer
    assert _peak(out, 3.0, 0.4) > before + 0.2   # the pop is there
    assert _peak(out, 4.5, 0.4) < before + 0.1   # and gone again
    assert _peak(out, 0.0, 6.0) <= 0.86          # under the peak ceiling
    record = json.loads((tmp_path / mix.RECORD_PATH).read_text(encoding="utf-8"))
    assert [s["name"] for s in record["sounds"]] == ["pop", "ding"] and record["sounds"][1]["volume"] == 0.35

    with pytest.raises(mix.MixError, match="no sound effect named 'kaboom'"):
        mix.build(tmp_path, total_seconds=6.0, sounds=[{"name": "kaboom", "at": 1.0}])


# -- the thumbnail ------------------------------------------------------------------------------
def _picture(path: Path, size=(1536, 1024)) -> Path:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 180, 160)).save(path)
    return path


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    look = tmp_path / "composition" / "src" / "look"
    look.mkdir(parents=True)
    (look / "tokens.ts").write_text("export const tokens = {color: {ink: '#0E0F13', accent: '#3DDC84'}};", encoding="utf-8")
    _picture(tmp_path / "assets" / "images" / "thumb.png")
    return tmp_path


def test_the_thumbnail_is_1280_by_720_with_the_words_drawn_in_the_looks_colour(project: Path):
    from PIL import Image

    made = thumb.make(project, image="assets/images/thumb.png", words="stop scrolling", accent="start doing")
    assert (made["width"], made["height"]) == (1280, 720)
    assert made["words"] == ["stop scrolling"] and made["accent"] == ["start doing"] and made["side"] == "right"
    picture = Image.open(project / thumb.THUMBNAIL_PATH).convert("RGB")
    assert picture.size == (1280, 720)
    right, left = picture.crop((640, 0, 1280, 720)), picture.crop((0, 0, 640, 720))
    colours = lambda img: {c for _, c in img.getcolors(maxcolors=1_000_000)}  # noqa: E731
    near = lambda rgb, target: all(abs(a - b) < 40 for a, b in zip(rgb, target))  # noqa: E731
    # White words and the look's green on the right half; neither on the untouched left half.
    assert any(near(c, (255, 255, 255)) for c in colours(right)) and any(near(c, (0x3D, 0xDC, 0x84)) for c in colours(right))
    assert not any(near(c, (255, 255, 255)) for c in colours(left)) and not any(near(c, (0x3D, 0xDC, 0x84)) for c in colours(left))
    assert thumb.look_accent(project) == "#3DDC84"
    record = json.loads((project / thumb.RECORD_PATH).read_text(encoding="utf-8"))
    assert record["file"] == "exports/thumbnail.jpg" and record["bytes"] > 5000
    assert (project / thumb.THUMBNAIL_PATH).stat().st_size < 2_000_000  # the size a video site accepts

    left_side = thumb.make(project, image="assets/images/thumb.png", words="one|two", side="left", colour="#FF0000")
    assert left_side["words"] == ["one", "two"] and left_side["side"] == "left"
    flipped = Image.open(project / thumb.THUMBNAIL_PATH).convert("RGB")
    assert any(near(c, (255, 255, 255)) for c in colours(flipped.crop((0, 0, 640, 720))))


def test_a_thumbnail_refuses_what_cannot_be_read_at_the_size_of_a_stamp(project: Path, capsys):
    with pytest.raises(thumb.ThumbnailError, match="at most 6 words"):
        thumb.make(project, image="assets/images/thumb.png", words="one two three four", accent="five six seven")
    with pytest.raises(thumb.ThumbnailError, match="does not exist"):
        thumb.make(project, image="assets/images/nope.png", words="hello")
    with pytest.raises(thumb.ThumbnailError, match="left"):
        thumb.make(project, image="assets/images/thumb.png", words="hello", side="top")
    assert cli.main(["thumbnail", "--project", str(project), "--words", "hello"]) == 2
    assert "needs --image" in capsys.readouterr().err
    assert cli.main(["thumbnail", "--project", str(project), "--image", "assets/images/thumb.png", "--words", "big idea",
                     "--accent", "today"]) == 0
    assert "exports/thumbnail.jpg (1280x720)" in capsys.readouterr().out


# -- subtitles ----------------------------------------------------------------------------------
def _voice() -> dict:
    words, t = [], 0.0
    for text in ("This is the first sentence of the video and it is a fairly long one, said in one breath. "
                 "Short one. Then a pause comes").split():
        words.append({"text": text, "start": round(t, 2), "end": round(t + 0.3, 2)})
        t += 0.35
    words.append({"text": "afterwards.", "start": round(t + 2.0, 2), "end": round(t + 2.4, 2)})
    return {"lines": [{"id": "A", "parts": [{"id": "A", "start": 0.0, "dur": t + 2.4, "words": words}]}]}


def test_subtitles_break_at_sentences_pauses_and_full_cues():
    cues = subs.cues(subs.spoken_words(_voice()))
    texts = [cue["text"] for cue in cues]
    assert texts[-3:] == ["Short one.", "Then a pause comes", "afterwards."]  # a sentence end, then a pause
    assert all(len(text) <= subs.MAX_CHARS for text in texts)
    assert " ".join(texts) == " ".join(w["text"] for w in _voice()["lines"][0]["parts"][0]["words"])
    for earlier, later in zip(cues, cues[1:]):
        assert earlier["end"] <= later["start"]  # never two cues at once
    assert all(cue["end"] > cue["start"] for cue in cues)


def test_a_full_cue_ends_at_its_last_comma_and_not_in_the_middle_of_a_phrase():
    text = ("Spread peanut butter on the Calmpaw mat, stick it to the tub wall, and your dog is too busy "
            "licking to notice the bath.")
    words = [{"text": t, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, t in enumerate(text.split())]
    texts = [cue["text"] for cue in subs.cues(words)]
    assert texts == ["Spread peanut butter on the Calmpaw mat, stick it to the tub wall,",
                     "and your dog is too busy licking to notice the bath."]
    # No comma to fall back on: the cue is simply cut when it is full.
    plain = [{"text": "word", "start": i * 0.2, "end": i * 0.2 + 0.15} for i in range(40)]
    assert all(len(cue["text"]) <= subs.MAX_CHARS for cue in subs.cues(plain)) and len(subs.cues(plain)) >= 2
    # A comma right at the start is no place to end a cue.
    early = [{"text": t, "start": i * 0.2, "end": i * 0.2 + 0.15}
             for i, t in enumerate(("Well, " + "word " * 30).split())]
    assert subs.cues(early)[0]["text"].startswith("Well, word word")


def test_the_srt_file_is_numbered_timed_and_two_lines_at_most(tmp_path: Path):
    words = subs.spoken_words(_voice(), offset=60.0)
    assert words[0]["start"] == 60.0
    target = tmp_path / "out" / "subtitles.srt"
    assert subs.write_srt(target, words) is True
    blocks = target.read_text(encoding="utf-8").strip().split("\n\n")
    assert blocks[0].splitlines()[0] == "1" and blocks[0].splitlines()[1].startswith("00:01:00,000 --> 00:01:0")
    assert all(len(block.splitlines()) <= 4 for block in blocks)
    assert all(len(line) <= 60 for block in blocks for line in block.splitlines()[2:])
    assert subs.write_srt(tmp_path / "none.srt", []) is False and not (tmp_path / "none.srt").exists()
    assert subs._stamp(3661.5) == "01:01:01,500"
