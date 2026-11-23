"""What a YouTube video gets beyond the video itself, and what a chapter is told about uploads:
roles of uploaded pictures in chapters, the player's chapter list, the post text's lengths, the
picture of a take's start, and the words the recipe uses for them. The ad recipe gets none of it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest

from engine.agent import series as S
from engine.agent.brief import build_brief, build_plan_brief
from engine.agent.runner import clean_post

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
PROJECT = PurePosixPath("/data/projects/p")


# -- uploads in a chapter ------------------------------------------------------------------
def _parent(tmp_path: Path) -> Path:
    parent = tmp_path / "parent"
    for sub in ("assets/images", "assets/audio", "artifacts", "refs"):
        (parent / sub).mkdir(parents=True)
    (parent / "assets/images/portrait.png").write_bytes(b"p")
    (parent / "assets/audio/A1.mp3").write_bytes(b"a")
    for name in ("01_presenter_me.jpg", "02_product_mug.png", "site_screenshot.png"):
        (parent / "refs" / name).write_bytes(b"x")
    return parent


def test_a_chapter_is_told_what_each_uploaded_picture_is(tmp_path):
    parent, child = _parent(tmp_path), tmp_path / "child"
    uploads = S.reference_manifest([
        {"path": str(parent / "refs" / "01_presenter_me.jpg"), "role": "presenter", "label": "that's me"},
        {"path": str(parent / "refs" / "02_product_mug.png"), "role": "product", "label": "our mug, the blue one"},
    ])
    assert uploads == [{"name": "01_presenter_me.jpg", "role": "presenter", "label": "that's me"},
                       {"name": "02_product_mug.png", "role": "product", "label": "our mug, the blue one"}]
    S.seed_chapter(parent, child, {"lines": [{"id": "A1", "text": "x"}]}, uploads)
    refs = {Path(r["path"]).name: r for r in S.seeded_references(child / "refs")}
    assert refs["01_presenter_portrait.png"]["role"] == "presenter"
    # The product keeps its role and the client's own note in every chapter.
    assert refs["02_product_mug.png"]["role"] == "product"
    assert refs["02_product_mug.png"]["label"] == "our mug, the blue one"
    # The client's own photo is named as such: the portrait made from it is what is filmed.
    assert refs["01_presenter_me.jpg"]["role"] == "presenter (the client's photo)"
    assert "that's me" in refs["01_presenter_me.jpg"]["label"]
    assert "film from the portrait" in refs["01_presenter_me.jpg"]["label"]
    # What the plan's research saved is still just that.
    assert refs["site_screenshot.png"] == {"path": str(child / "refs" / "site_screenshot.png"), "role": "reference",
                                           "label": "from the plan's research"}


def test_a_chapter_seeded_without_uploads_lists_everything_as_research(tmp_path):
    parent, child = _parent(tmp_path), tmp_path / "child"
    S.seed_chapter(parent, child, {"lines": [{"id": "A1", "text": "x"}]})
    roles = sorted(r["role"] for r in S.seeded_references(child / "refs"))
    assert roles == ["presenter", "reference", "reference", "reference"]


# -- the chapter list for the player ---------------------------------------------------------
def test_the_player_chapters_follow_the_sites_rules():
    starts = {"A1": 0.4, "C1": 24.9, "A2": 61.0, "D2": 66.0, "B3": 130.2, "Z9": 176.0}
    sections = [{"title": "Why it matters", "line": "A1"}, {"title": "Step one", "line": "C1"},
                {"title": "Step two", "line": "A2"}, {"title": "Too soon", "line": "D2"},
                {"title": "Not in the video", "line": "Q7"}, {"title": "Step three", "line": "B3"},
                {"title": "Too late", "line": "Z9"}]
    chapters = S.video_chapters(sections, starts, total=180.0)
    # The first is at 0:00, the one 5 s after another is dropped, an unknown line is skipped,
    # and one that would leave under ten seconds to the end is dropped.
    assert chapters == [{"seconds": 0, "time": "0:00", "title": "Why it matters"},
                        {"seconds": 24, "time": "0:24", "title": "Step one"},
                        {"seconds": 61, "time": "1:01", "title": "Step two"},
                        {"seconds": 130, "time": "2:10", "title": "Step three"}]


def test_fewer_than_three_chapters_means_no_list_and_a_late_start_gets_an_intro():
    assert S.video_chapters([{"title": "One", "line": "A1"}, {"title": "Two", "line": "B1"}],
                            {"A1": 0.0, "B1": 40.0}, total=90.0) == []
    late = S.video_chapters([{"title": "One", "line": "A1"}, {"title": "Two", "line": "B1"}],
                            {"A1": 20.0, "B1": 50.0}, total=90.0)
    assert [c["title"] for c in late] == ["Intro", "One", "Two"] and late[0]["seconds"] == 0
    assert S.video_chapters([], {"A1": 0.0}, total=90.0) == []


def test_sections_are_read_from_the_plan_and_lines_are_timed_from_the_chapters(tmp_path):
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "series.json").write_text(json.dumps({
        "sections": [{"title": "  The   hook ", "line": "A1"}, {"title": "", "line": "B1"}, {"line": "C1"}, "junk",
                     {"title": "Step one", "line": "A2"}]}), encoding="utf-8")
    assert S.read_sections(tmp_path) == [{"title": "The hook", "line": "A1"}, {"title": "Step one", "line": "A2"}]
    assert S.read_sections(tmp_path / "nowhere") == []

    def chapter(name: str, lines: list[tuple[str, float, list[tuple[str, float, float]]]]) -> Path:
        project = tmp_path / name
        (project / "work" / "kit").mkdir(parents=True)
        voice = {"lines": [{"id": line_id, "parts": [{"id": line_id, "start": start, "dur": 2.0,
                                                    "words": [{"text": t, "start": a, "end": b} for t, a, b in words]}]}
                           for line_id, start, words in lines]}
        (project / "work" / "kit" / "voice.json").write_text(json.dumps(voice), encoding="utf-8")
        return project

    one = chapter("one", [("A1", 0.0, [("Hello", 0.0, 0.4), ("there.", 0.5, 0.9)]), ("B1", 2.0, [("Next.", 2.0, 2.5)])])
    two = chapter("two", [("A2", 0.0, [("Second", 0.0, 0.5), ("chapter.", 0.6, 1.1)])])
    starts, words = S.spoken_timeline([one, two, tmp_path / "missing"], [60.0, 58.5, 10.0])
    assert starts == {"A1": 0.0, "B1": 2.0, "A2": 60.0}
    assert [(w["text"], w["start"]) for w in words] == [("Hello", 0.0), ("there.", 0.5), ("Next.", 2.0),
                                                       ("Second", 60.0), ("chapter.", 60.6)]


# -- the post text ---------------------------------------------------------------------------
def test_a_youtube_post_keeps_its_longer_description_and_its_dozen_tags():
    data = {"title": "T", "description": "word " * 400, "hashtags": [f"tag{i}" for i in range(14)]}
    ad, wide = clean_post(data), clean_post(data, "youtube")
    assert len(ad["description"]) <= 500 and len(ad["hashtags"]) == 8
    assert 900 <= len(wide["description"]) <= 1000 and len(wide["hashtags"]) == 12


# -- the picture of a take's start ---------------------------------------------------------------
@needs_ffmpeg
def test_a_youtube_take_comes_with_a_picture_of_its_start_and_an_ad_take_does_not(tmp_path, monkeypatch):
    from tools.avatar.fal_avatar import FalAvatar

    take = tmp_path / "assets" / "video" / "take_A.mp4"
    take.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=448x256:rate=24:duration=3",
                    "-pix_fmt", "yuv420p", str(take)], check=True, timeout=120)
    monkeypatch.setenv("OPENMONTAGE_PROJECT_DIR", str(tmp_path))
    (tmp_path / ".job.json").write_text(json.dumps({"profile": "ugc-ad", "resolution": "768p"}), encoding="utf-8")
    assert FalAvatar._start_check(take, 3.0) is None
    assert not list(take.parent.glob("*.jpg"))

    (tmp_path / ".job.json").write_text(json.dumps({"profile": "youtube", "resolution": "768p"}), encoding="utf-8")
    check = FalAvatar._start_check(take, 3.0)
    assert check["frames_at_seconds"] == [0.1, 0.35, 0.6, 1.5]
    assert "lips" in check["look_for"]
    picture = Path(check["picture"])
    assert picture.name == "take_A.start.jpg" and picture.stat().st_size > 1000
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(picture)], capture_output=True, text=True, check=True).stdout.strip()
    assert size == "1536,876"  # two frames a row, each 768 wide
    # A take too short to have a second of speech gets none, and a broken file never raises.
    assert FalAvatar._start_check(take, 0.6) is None
    assert FalAvatar._start_check(tmp_path / "missing.mp4", 3.0) is None


# -- the words of the recipe ------------------------------------------------------------------
def _flat(text: str) -> str:
    return " ".join(text.split())


def _plan(**kw) -> str:
    base = dict(prompt="x", references=[], project_dir=PROJECT, budget_usd=1.0, duration_seconds=180,
                chapter_seconds=60, chapters=3, language="en", music=True)
    return _flat(build_plan_brief(**{**base, **kw}))


def test_an_uploaded_presenter_photo_is_the_presenter_and_nobody_is_cast():
    photo = {"path": "/data/projects/p/refs/01_presenter_me.jpg", "role": "presenter", "label": None}
    cast, uploaded = _plan(), _plan(references=[photo])
    assert "3. THE PRESENTER, once: a " in cast and "unless the request or the subject plainly needs" in cast
    step = uploaded.split("3. THE PRESENTER", 1)[1].split("4. THE VOICE", 1)[0]
    assert "is the person in the client's own photo, `/data/projects/p/refs/01_presenter_me.jpg`" in step
    assert "never cast or invent anyone else" in step
    assert '`generation_mode: "edit"` and `image_path` set to the photo' in step
    assert "unless the request or the subject" not in uploaded
    assert "gender and background as the photo shows them" in uploaded
    # A product photo alone casts a presenter as before.
    product = {"path": "/data/projects/p/refs/02_product.png", "role": "product", "label": None}
    assert "3. THE PRESENTER, once: a " in _plan(references=[product])


def test_the_plan_checks_facts_draws_the_thumbnail_and_names_the_viewers_chapters():
    plan = _plan()
    assert "FACTS." in plan and "Never invent a study, a statistic, a quote" in plan
    assert "6. THE THUMBNAIL, once" in plan
    assert "kit thumbnail --project /data/projects/p --image assets/images/thumbnail_picture.png" in plan
    assert "run no `kit` command except `kit lengths` (step 4) and `kit thumbnail` (step 6)" in plan
    assert '"sections": [{"title": "...", "line": "A1"}]' in plan
    assert "none is shorter than ten seconds" in plan
    assert "WHERE the presenter is in it" in plan
    assert "shows them with the `NumberedStep` scene" in plan
    assert "In the plan file of step 8 put" in plan and "8. THE PLAN FILE" in plan


def test_a_whole_youtube_video_gets_numbers_sounds_settings_a_thumbnail_and_the_take_picture():
    brief = _flat(build_brief(prompt="x", references=[], project_dir=PROJECT, budget_usd=5, duration_seconds=60,
                              profile="youtube", captions=False))
    assert 'A NUMBERED METHOD SHOWS ITS NUMBERS' in brief and '{"scene": "NumberedStep", "props": {"number": 2' in brief
    assert 'SOUND EFFECTS mark what happens on screen' in brief and '"sounds": [{"name": "whoosh"' in brief
    assert "THE PRESENTER MOVES THROUGH THE VIDEO'S WORLD" in brief
    assert "make the three things the client posts with it" in brief and "`kit thumbnail --image" in brief
    assert "names it in its answer (`start_check`)" in brief
    assert "check what it states before the script is written" in brief


def test_a_chapter_draws_no_thumbnail_and_researches_nothing_but_keeps_the_register():
    chapter = {"index": 2, "count": 3, "title": "Two", "seconds": 60, "lines": [{"id": "A2", "text": "Hi."}], "note": "n"}
    brief = _flat(build_brief(prompt="x", references=[], project_dir=PROJECT, budget_usd=5, duration_seconds=60,
                              profile="youtube", captions=False, chapter=chapter))
    assert "NO POST TEXT, no thumbnail and no summary of the whole video" in brief
    assert "make the two things the client posts with it" in brief and "kit thumbnail" not in brief
    assert "check what it states before the script is written" not in brief
    assert "with the edit's sound effects on it" in brief
    assert "A NUMBERED METHOD SHOWS ITS NUMBERS" in brief


def test_the_ad_recipe_hears_nothing_of_any_of_it():
    for style in ("promote", "mention"):
        ad = build_brief(prompt="x", references=[], project_dir=PROJECT, budget_usd=5, duration_seconds=30, style=style)
        for word in ('"sounds"', "NumberedStep", "thumbnail", "start_check", "FACTS", "WebSearch every figure"):
            assert word not in ad, word
        assert "make the two things the client posts with it" in ad
