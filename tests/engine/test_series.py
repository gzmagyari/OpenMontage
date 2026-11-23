"""Segmented production (engine/agent/series.py): when it applies, the plan it accepts,
what a chapter is given, the voice pre-check, and the join."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.agent import series as S
from engine.jobs.context import JobFailed

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


def test_only_long_youtube_videos_are_segmented_by_default():
    from api.schemas import VideoOptions

    def wants(**kw):
        return S.wants_segments(VideoOptions(**kw).model_dump())

    assert wants(profile="youtube", duration_seconds=120) is True
    assert wants(profile="youtube", duration_seconds=90) is False  # above 90 s, not at it
    assert wants(profile="youtube", duration_seconds=60) is False
    assert wants(profile="youtube", duration_seconds=60, segmented="on") is True
    assert wants(profile="youtube", duration_seconds=240, segmented="off") is False
    # An ad is never segmented, and cannot ask to be.
    assert wants(duration_seconds=60) is False
    with pytest.raises(ValueError):
        VideoOptions(duration_seconds=60, segmented="on")
    # A chapter is never split again, whatever its options say.
    assert S.wants_segments({"profile": "youtube", "duration_seconds": 200, "segmented": "on", "chapter": {"index": 1}}) is False


def test_chapter_count():
    assert S.chapter_count(120, 60) == 2
    assert S.chapter_count(300, 60) == 5
    assert S.chapter_count(100, 60) == 2  # never fewer than two
    assert S.chapter_count(600, 60) == 10


def _plan(tmp_path: Path, monkeypatch, chapters, lengths=None):
    (tmp_path / "artifacts").mkdir(parents=True)
    (tmp_path / "assets" / "audio").mkdir(parents=True)
    for chapter in chapters:
        for line in chapter["lines"]:
            (tmp_path / "assets" / "audio" / f"{line['id']}.mp3").write_bytes(b"x")
    (tmp_path / "artifacts" / "series.json").write_text(json.dumps({"title": "t", "chapters": chapters}), encoding="utf-8")
    monkeypatch.setattr(S, "_media_seconds", lambda path: (lengths or {}).get(Path(path).stem, 5.0))


def test_the_plan_is_read_with_lengths_roles_and_neighbouring_lines(tmp_path, monkeypatch):
    _plan(tmp_path, monkeypatch, [
        {"id": 1, "title": "Hook", "note": "show the alarm", "lines": [{"id": "A1", "text": "First."}, {"id": "B1", "text": "Second."}]},
        {"id": 2, "title": "Middle", "note": "", "lines": [{"id": "A2", "text": "Third."}]},
        {"id": 3, "title": "End", "note": "", "lines": [{"id": "A3", "text": "Fourth."}]},
    ], lengths={"A1": 4.0, "B1": 6.5, "A2": 7.0, "A3": 3.0})
    chapters = S.read_series(tmp_path)
    assert [c["role"] for c in chapters] == ["opening", "middle", "closing"]
    assert [c["seconds"] for c in chapters] == [10.5, 7.0, 3.0]
    assert chapters[0]["next_first"] == "Third." and chapters[0]["prev_last"] == ""
    assert chapters[1]["prev_last"] == "Second." and chapters[1]["next_first"] == "Fourth."
    assert all(c["count"] == 3 for c in chapters)


def test_a_broken_plan_is_refused(tmp_path, monkeypatch):
    with pytest.raises(JobFailed) as missing:
        S.read_series(tmp_path)
    assert missing.value.code == "plan_invalid"
    _plan(tmp_path, monkeypatch, [{"id": 1, "lines": [{"id": "A1", "text": "x"}]}])
    with pytest.raises(JobFailed, match="fewer than two"):
        S.read_series(tmp_path)


def test_duplicate_line_ids_and_missing_recordings_are_refused(tmp_path, monkeypatch):
    _plan(tmp_path, monkeypatch, [{"id": 1, "lines": [{"id": "A1", "text": "x"}]},
                                  {"id": 2, "lines": [{"id": "A1", "text": "y"}]}])
    with pytest.raises(JobFailed, match="unique id"):
        S.read_series(tmp_path)
    shutil.rmtree(tmp_path / "artifacts")
    shutil.rmtree(tmp_path / "assets")
    _plan(tmp_path, monkeypatch, [{"id": 1, "lines": [{"id": "A1", "text": "x"}]},
                                  {"id": 2, "lines": [{"id": "A2", "text": "y"}]}])
    (tmp_path / "assets" / "audio" / "A2.mp3").unlink()
    with pytest.raises(JobFailed, match="no recording"):
        S.read_series(tmp_path)


def test_a_chaptered_video_is_never_made_on_a_stock_voice(tmp_path):
    (tmp_path / "artifacts").mkdir()
    with pytest.raises(JobFailed) as none:
        S.check_voice(tmp_path)
    assert none.value.code == "voice_unavailable"
    record = tmp_path / "artifacts" / "voice.json"
    record.write_text(json.dumps({"kind": "stock", "stock_voice": "Matilda"}), encoding="utf-8")
    with pytest.raises(JobFailed, match="stock"):
        S.check_voice(tmp_path)
    record.write_text(json.dumps({"kind": "saved", "voice_id": "v1"}), encoding="utf-8")
    assert S.check_voice(tmp_path)["voice_id"] == "v1"


def test_the_voice_account_is_checked_before_anything_is_spent(monkeypatch):
    from lib import eleven_voices as voices

    monkeypatch.setattr(voices, "api_key", lambda: None)
    with pytest.raises(JobFailed, match="no ElevenLabs key"):
        S.voice_preflight(120)

    monkeypatch.setattr(voices, "api_key", lambda: "k")
    monkeypatch.setattr(voices, "account", lambda key: {})
    room = {"slots": 1, "creations": 5, "characters": 100000}
    monkeypatch.setattr(voices, "room", lambda state: dict(room))
    ok = S.voice_preflight(120)
    assert ok["needed"] > 1000 and ok["characters"] == 100000

    room["characters"] = 200
    with pytest.raises(JobFailed, match="characters are left"):
        S.voice_preflight(120)
    room.update(characters=100000, creations=0)
    with pytest.raises(JobFailed, match="creations are used up"):
        S.voice_preflight(120)
    room.update(creations=3, slots=0)
    monkeypatch.setattr(voices, "ours", lambda key: [])
    with pytest.raises(JobFailed, match="no saved-voice slot"):
        S.voice_preflight(120)
    monkeypatch.setattr(voices, "ours", lambda key: [{"voice_id": "old"}])
    assert S.voice_preflight(120)["slots"] == 0  # one of ours can give way


def test_a_chapter_is_seeded_with_the_presenter_voice_recordings_and_look(tmp_path):
    parent, child = tmp_path / "parent", tmp_path / "child"
    for sub in ("assets/images", "assets/audio", "artifacts", "refs", "composition/src/look"):
        (parent / sub).mkdir(parents=True)
    (parent / "assets/images/portrait.png").write_bytes(b"p")
    (parent / "artifacts/voice.json").write_text('{"kind": "saved", "voice_id": "v1"}', encoding="utf-8")
    (parent / "refs/site.png").write_bytes(b"s")
    (parent / "composition/src/look/tokens.ts").write_text("tokens", encoding="utf-8")
    for line in ("A1", "A2"):
        (parent / f"assets/audio/{line}.mp3").write_bytes(b"a")
    S.seed_chapter(parent, child, {"lines": [{"id": "A2", "text": "x"}]})
    assert (child / "refs" / "01_presenter_portrait.png").read_bytes() == b"p"
    assert (child / "refs" / "site.png").is_file()
    assert json.loads((child / "artifacts/voice.json").read_text())["voice_id"] == "v1"
    assert (child / "assets/audio/A2.mp3").is_file() and not (child / "assets/audio/A1.mp3").exists()
    assert (child / "shared/tokens.ts").read_text() == "tokens"
    refs = S.seeded_references(child / "refs")
    assert [r["role"] for r in refs] == ["presenter", "reference"]


def test_a_chapter_request_carries_the_chapter_and_never_segments_again():
    parent = {"prompt": "the topic", "references": [{"url": "https://x"}],
              "options": {"profile": "youtube", "resolution": "480p", "duration_seconds": 120, "music": True,
                          "segmented": "auto", "max_parallel_chapters": 3, "language": "en"}}
    chapter = {"index": 2, "count": 2, "seconds": 57.3, "lines": [{"id": "A2", "text": "x"}]}
    request = S.chapter_request(parent, chapter, 2.75)
    options = request["options"]
    assert request["prompt"] == "the topic" and request["references"] == []
    assert options["music"] is False and options["segmented"] == "off" and options["chapter"] is chapter
    assert options["duration_seconds"] == 57.3 and options["max_budget_usd"] == 2.75
    assert options["resolution"] == "480p" and "max_parallel_chapters" not in options
    assert S.wants_segments(options) is False
    # A very short chapter still asks for a length the engine accepts.
    assert S.chapter_request(parent, {**chapter, "seconds": 12}, 1)["options"]["duration_seconds"] == 30.0


def test_music_stops_move_to_their_place_on_the_joined_timeline(tmp_path):
    edit = tmp_path / "edit.json"
    edit.write_text(json.dumps({"music": {"dips": [{"from": 3, "to": 4.5}, {"from": 10, "to": 9},
                                                   {"from": 20, "to": 21, "level": 0.2}, {"bad": 1}]}}), encoding="utf-8")
    assert S.chapter_dips(edit, 60.0) == [{"from": 63.0, "to": 64.5}, {"from": 80.0, "to": 81.0, "level": 0.2}]
    assert S.chapter_dips(tmp_path / "missing.json", 5) == []


def test_the_chapter_brief_overrides_voice_presenter_music_and_seams():
    from pathlib import PurePosixPath

    from engine.agent.brief import build_brief, build_plan_brief

    chapter = {"index": 2, "count": 3, "title": "The trap", "seconds": 58, "note": "show the phone in bed",
               "role": "middle", "prev_last": "Sound familiar?", "next_first": "Here is the fix.",
               "lines": [{"id": "A2", "text": "This is the trap."}]}
    brief = build_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/c"), budget_usd=2.5,
                        duration_seconds=58, profile="youtube", resolution="480p", music=False, captions=False,
                        chapter=chapter)
    assert "ONE CHAPTER of a longer video" in brief and "Chapter 2 of 3" in brief
    assert "`A2`: This is the trap." in brief and "Never design or record a voice" in brief
    assert "MIDDLE of the video" in brief and "Sound familiar?" in brief and "Here is the fix." in brief
    assert "NO MUSIC in a chapter" in brief and "show the phone in bed" in brief
    # Without a chapter the brief knows nothing of chapters (and the ad brief stays pinned elsewhere).
    assert "ONE CHAPTER" not in build_brief(prompt="x", references=[], project_dir=PurePosixPath("/p"), budget_usd=3)
    plan = build_plan_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/p"), budget_usd=1,
                            duration_seconds=120, chapter_seconds=60, chapters=2)
    assert "SHOWRUNNER" in plan and "artifacts/series.json" in plan and "STOCK voice" in plan
    assert "never call `fal_avatar`" in plan


@needs_ffmpeg
def test_two_chapters_join_into_one_video_with_one_soundtrack(tmp_path):
    def clip(name, colour, tone, seconds=2):
        path = tmp_path / name
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={colour}:s=320x180:r=30:d={seconds}",
                        "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)
        return path

    videos = [clip("c1.mp4", "red", 440), clip("c2.mp4", "blue", 660)]
    music = tmp_path / "music.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=1.5", str(music)], check=True)
    edits = [tmp_path / "e1.json", tmp_path / "e2.json"]
    edits[0].write_text(json.dumps({"music": {"dips": [{"from": 0.5, "to": 1.0}]}}), encoding="utf-8")
    edits[1].write_text("{}", encoding="utf-8")
    out = tmp_path / "exports" / "video.mp4"
    joined = S.join_chapters(videos, edits, music, tmp_path / "work", out)
    assert out.is_file() and 3.7 < joined["seconds"] < 4.4
    assert len(joined["chapter_seconds"]) == 2 and joined["music_stops"] == 1 and joined["music"] is True
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True).stdout.split()
    assert sorted(probe) == ["audio", "video"]
    # Without music the joined voice alone is the soundtrack.
    plain = S.join_chapters(videos, edits, None, tmp_path / "work2", tmp_path / "exports" / "plain.mp4")
    assert plain["music"] is False and (tmp_path / "exports" / "plain.mp4").is_file()


def _series_rig(tmp_path, monkeypatch, *, bed=True, plan_music="A warm lo-fi bed, 86 bpm.", music=True):
    """A planned two-chapter series on the real job manager. The plan is already on disk, so
    nothing is planned or bought; a stand-in plays each chapter, and the join is recorded."""
    import dataclasses
    import threading
    from types import SimpleNamespace

    from engine.config import load_settings
    from engine.jobs.limits import Limits
    from engine.jobs.manager import JobManager
    from engine.jobs.models import JobKind
    from engine.jobs.store import JobStore
    from engine.services import EngineServices

    monkeypatch.setenv("OPENMONTAGE_DATA_DIR", str(tmp_path / "data"))
    settings = dataclasses.replace(load_settings(), data_dir=tmp_path / "data", projects_dir=tmp_path / "projects",
                                   max_active_jobs=5, max_queued_jobs=5)
    settings.ensure_dirs()
    monkeypatch.setattr(S, "_media_seconds", lambda path: 30.0)
    monkeypatch.setattr(S, "_line_seconds", lambda audio, work: 30.0)
    monkeypatch.setattr(S, "CHAPTER_POLL_SECONDS", 0.02)
    rig = SimpleNamespace(seen={}, started=[], joined_with=[], both_started=threading.Event())

    async def chapter_runner(ctx):
        chapter = ctx.job.request["options"]["chapter"]
        rig.started.append(ctx.job.id)
        if len(rig.started) >= 2:
            rig.both_started.set()
        project = ctx.project_dir
        rig.seen[ctx.job.id] = {
            "index": chapter["index"], "parent": ctx.job.parent_job_id,
            "portrait": (project / "refs" / "01_presenter_portrait.png").is_file(),
            "voice": json.loads((project / "artifacts" / "voice.json").read_text(encoding="utf-8"))["voice_id"],
            "lines": sorted(p.stem for p in (project / "assets" / "audio").glob("*.mp3")),
        }
        while len(rig.started) < 2:  # both chapters are in flight at once
            await asyncio.sleep(0.01)
        (ctx.files_dir / "video.mp4").write_bytes(b"chapter")
        (ctx.files_dir / "RUN_REPORT.md").write_text(f"report {chapter['index']}", encoding="utf-8")
        ctx.add_cost("take", 1.0 + chapter["index"], provider="fal")
        return {"video": {"name": "video.mp4"}, "agent": {"cost_usd": 0.5, "turns": 3, "duration_ms": 1000}}

    def fake_join(videos, edits, music_bed, work, output):
        assert [Path(v).read_bytes() for v in videos] == [b"chapter", b"chapter"]
        rig.joined_with.append(music_bed)
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_bytes(b"joined")
        return {"seconds": 120.0, "chapter_seconds": [60.0, 60.0], "music_stops": 0, "music": music_bed is not None}

    monkeypatch.setattr(S, "join_chapters", fake_join)
    monkeypatch.setattr(S, "seam_sheet", lambda *a, **k: False)

    store, services = JobStore(settings.jobs_dir), EngineServices(settings)
    manager = JobManager(settings, store, Limits(settings),
                         {JobKind.SERIES: S.run_series, JobKind.VIDEO: chapter_runner}, services)
    services.manager = manager
    request = {"prompt": "a long video", "references": [],
               "options": {"profile": "youtube", "resolution": "480p", "duration_seconds": 120,
                           "chapter_seconds": 60, "music": music, "max_budget_usd": 7, "language": "en"}}
    parent, _ = manager.create_draft(JobKind.SERIES, request)
    project = settings.projects_dir / parent.id
    chapters = [{"id": "c1", "title": "One", "note": "n", "lines": [{"id": "A1", "text": "a"}, {"id": "A2", "text": "b"}]},
                {"id": "c2", "title": "Two", "note": "n", "lines": [{"id": "B1", "text": "c"}, {"id": "B2", "text": "d"}]}]
    for sub in ("artifacts", "assets/audio", "assets/images", "composition/src/look"):
        (project / sub).mkdir(parents=True)
    for line in ("A1", "A2", "B1", "B2") + (("music",) if bed else ()):
        (project / "assets" / "audio" / f"{line}.mp3").write_bytes(b"a")
    (project / "assets" / "images" / "portrait.png").write_bytes(b"p")
    (project / "composition" / "src" / "look" / "tokens.ts").write_text("tokens", encoding="utf-8")
    (project / "artifacts" / "voice.json").write_text('{"kind": "saved", "voice_id": "v1"}', encoding="utf-8")
    plan = {"title": "t", "chapters": chapters}
    if plan_music:
        plan["music"] = {"prompt": plan_music}
    (project / "artifacts" / "series.json").write_text(json.dumps(plan), encoding="utf-8")
    (project / S._STATE).write_text(json.dumps({"planned": True, "plan_budget": 1.0,
                                                "plan_agent": {"cost_usd": 0.4, "turns": 9, "duration_ms": 5000}}),
                                    encoding="utf-8")

    async def run():
        manager.start_draft(parent.id)
        for _ in range(1500):
            if store.get(parent.id).is_terminal:
                break
            await asyncio.sleep(0.02)
        return store.get(parent.id)

    rig.run, rig.store, rig.parent, rig.project = run, store, parent, project
    rig.bed = project / "assets" / "audio" / "music.mp3"
    rig.report = lambda: (store.files_dir(parent.id) / "RUN_REPORT.md").read_text(encoding="utf-8")
    return rig


@pytest.mark.asyncio
async def test_a_planned_series_starts_its_chapters_through_the_real_manager_and_joins_them(tmp_path, monkeypatch):
    """The parent job runs on the manager's own event loop and starts its chapters there."""
    from engine.jobs.models import JobStatus

    rig = _series_rig(tmp_path, monkeypatch, bed=True)
    job = await rig.run()
    assert job.status == JobStatus.COMPLETED, job.error

    assert sorted(v["index"] for v in rig.seen.values()) == [1, 2]
    assert all(v["parent"] == rig.parent.id and v["portrait"] and v["voice"] == "v1" for v in rig.seen.values())
    assert sorted(v["lines"] for v in rig.seen.values()) == [["A1", "A2"], ["B1", "B2"]]
    # The parent's bill is its chapters' bills, line for line, and the result names each chapter.
    assert sorted(line.item for line in job.cost.lines) == ["ch1 take", "ch2 take"]
    assert job.cost.spent_usd == pytest.approx(5.0)
    assert [c["index"] for c in job.result["series"]["chapters"]] == [1, 2]
    assert job.result["series"]["seams"] == [60.0]
    assert job.result["agent"]["cost_usd"] == pytest.approx(1.4) and job.result["agent"]["turns"] == 15
    assert (rig.store.files_dir(rig.parent.id) / "video.mp4").read_bytes() == b"joined"
    report = rig.report()
    assert "report 1" in report and "report 2" in report
    # A bed already there (an older plan made it, or a run before a restart) is used, not made again.
    assert rig.joined_with == [rig.bed]
    assert "Music: one bed under the whole video, made with the plan." in report


@pytest.mark.asyncio
async def test_the_music_bed_is_made_while_the_chapters_are_made(tmp_path, monkeypatch):
    """Only the join needs the bed, so it is made beside the chapters: a slow or stuck music call
    (one generated for 960 s on 2026-11-19 and held up every chapter) costs no time."""
    from engine.jobs.models import JobStatus
    from lib import fal_billing

    rig = _series_rig(tmp_path, monkeypatch, bed=False)
    calls = []

    def make_bed(project_dir, prompt, seconds):
        calls.append((prompt, seconds))
        # It finishes only once both chapters are being made: had they waited for the music,
        # this would never happen.
        assert rig.both_started.wait(10)
        (project_dir / "assets" / "audio" / "music.mp3").write_bytes(b"bed")
        return {"ok": True, "usd": 0.10, "request_ids": ["m1"], "note": None}

    monkeypatch.setattr(S, "make_music_bed", make_bed)
    monkeypatch.setattr(fal_billing, "admin_key", lambda: "k")
    monkeypatch.setattr(fal_billing, "fetch_events", lambda ids, since, key, **kw: {"m1": 0.1})
    job = await rig.run()

    assert job.status == JobStatus.COMPLETED, job.error
    assert calls == [("A warm lo-fi bed, 86 bpm.", 120.0)]
    assert rig.joined_with == [rig.bed]
    line = next(line for line in job.cost.lines if line.item == "music bed (fal_lyria_music)")
    assert line.usd == pytest.approx(0.1) and line.estimated is False  # checked against fal's billing
    assert job.cost.spent_usd == pytest.approx(5.1)
    assert "made alongside the chapters (1 call of the music tool)" in rig.report()
    assert not any("music" in warning for warning in job.warnings)


@pytest.mark.asyncio
async def test_a_video_whose_music_cannot_be_made_is_finished_without_music(tmp_path, monkeypatch):
    from engine.jobs.models import JobStatus

    rig = _series_rig(tmp_path, monkeypatch, bed=False, plan_music=None)
    calls = []

    def make_bed(project_dir, prompt, seconds):
        calls.append(prompt)
        return {"ok": False, "error": "request 1: still generating after 92 s; request 2: still generating after 92 s"}

    monkeypatch.setattr(S, "make_music_bed", make_bed)
    monkeypatch.setattr(S, "MUSIC_PAUSE_SECONDS", 0)
    job = await rig.run()

    assert job.status == JobStatus.COMPLETED, job.error
    # The plan described no music, so a default bed was asked for, three times.
    assert calls == [S.DEFAULT_MUSIC_PROMPT] * S.MUSIC_CALLS
    assert rig.joined_with == [None]
    assert not any("music" in line.item for line in job.cost.lines)
    assert "the music bed could not be made; the video was finished without music" in job.warnings
    report = rig.report()
    assert "Music: NONE. The music bed could not be made, so the video was finished without music." in report
    assert "Music problem: call 3: request 1: still generating after 92 s" in report
    assert "The plan described no music; a default bed was asked for." in report


@pytest.mark.asyncio
async def test_the_join_waits_only_briefly_for_a_bed_still_being_made(tmp_path, monkeypatch):
    import threading

    from engine.jobs.models import JobStatus

    rig = _series_rig(tmp_path, monkeypatch, bed=False)
    release = threading.Event()

    def make_bed(project_dir, prompt, seconds):
        release.wait(3)
        return {"ok": False, "error": "late"}

    monkeypatch.setattr(S, "make_music_bed", make_bed)
    monkeypatch.setattr(S, "MUSIC_GRACE_SECONDS", 0.2)
    try:
        job = await rig.run()
    finally:
        release.set()

    assert job.status == JobStatus.COMPLETED, job.error
    assert rig.joined_with == [None]
    assert "Music problem: still not made 0.2 s after the chapters were finished" in rig.report()


@pytest.mark.asyncio
async def test_no_music_is_made_when_the_client_turned_it_off(tmp_path, monkeypatch):
    from engine.jobs.models import JobStatus

    rig = _series_rig(tmp_path, monkeypatch, bed=False, plan_music=None, music=False)
    monkeypatch.setattr(S, "make_music_bed", lambda *a: pytest.fail("no music was asked for"))
    job = await rig.run()

    assert job.status == JobStatus.COMPLETED, job.error
    assert rig.joined_with == [None] and job.warnings == []
    assert "Music: none (the client turned music off)." in rig.report()


def test_the_bed_lands_in_place_only_when_it_is_whole(tmp_path, monkeypatch):
    from tools.audio.fal_lyria_music import FalLyriaMusic
    from tools.base_tool import ToolResult

    asked = []

    def made(self, inputs):
        asked.append(inputs)
        Path(inputs["output_path"]).write_bytes(b"track")
        return ToolResult(success=True, data={"request_ids": ["m1"], "operator_note": "fal_lyria_music: resent"},
                          cost_usd=0.1)

    monkeypatch.setattr(FalLyriaMusic, "execute", made)
    assert S.make_music_bed(tmp_path, "Lo-fi bed", 300) == {"ok": True, "usd": 0.1, "request_ids": ["m1"],
                                                            "note": "fal_lyria_music: resent"}
    assert (tmp_path / "assets" / "audio" / "music.mp3").read_bytes() == b"track"
    assert not (tmp_path / "work" / "music" / "bed.mp3").exists()
    # The tool asks for at most 170 s; the join loops the bed under a longer video.
    assert asked[0]["duration_seconds"] == 170.0 and asked[0]["force_instrumental"] is True

    def lost(self, inputs):
        Path(inputs["output_path"]).write_bytes(b"half")
        return ToolResult(success=False, error="fal.ai Lyria music generation failed: request 1: stuck")

    monkeypatch.setattr(FalLyriaMusic, "execute", lost)
    other = tmp_path / "other"
    outcome = S.make_music_bed(other, "Lo-fi bed", 120)
    assert outcome["ok"] is False and "request 1: stuck" in outcome["error"]
    assert not (other / "assets" / "audio" / "music.mp3").exists()


def test_the_plan_describes_the_music_and_the_engine_makes_it(tmp_path):
    from pathlib import PurePosixPath

    from engine.agent.brief import build_plan_brief

    def brief(music):
        return " ".join(build_plan_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/p"),
                                         budget_usd=1.0, duration_seconds=120, chapter_seconds=60, chapters=2,
                                         language="en", music=music).split())

    on, off = brief(True), brief(False)
    assert "Call NO music tool: the engine makes the track while the chapters are being made" in on
    assert '"music": {"prompt": "..."}, "sections"' in on and "fal_lyria_music" not in on
    assert "Keep the music out of the client's Summary" in on
    assert "(the portrait, the thumbnail's picture and the voice)" in on
    assert "No music (the client turned it off)" in off and '"music": {' not in off

    (tmp_path / "artifacts").mkdir()
    plan = tmp_path / "artifacts" / "series.json"
    plan.write_text(json.dumps({"music": {"prompt": "  Warm   lo-fi, 86 bpm. "}}), encoding="utf-8")
    assert S.read_music(tmp_path) == "Warm lo-fi, 86 bpm."
    plan.write_text(json.dumps({"music": "Driving synth-pop"}), encoding="utf-8")
    assert S.read_music(tmp_path) == "Driving synth-pop"
    plan.write_text(json.dumps({"chapters": []}), encoding="utf-8")
    assert S.read_music(tmp_path) is None


@needs_ffmpeg
def test_a_plan_is_measured_as_the_video_will_be_with_its_pauses_tightened(tmp_path, capsys):
    """The proof run of 2026-11-19 planned 124 s from the recordings' own lengths and came out at
    100 s: the video tightens every pause. The plan and its reader now measure the tightened line."""
    from lib.videokit import cli, voice

    audio = tmp_path / "assets" / "audio"
    audio.mkdir(parents=True)
    (tmp_path / "artifacts").mkdir()
    spoken = "sine=frequency=300:duration=1"
    for name in ("A1", "B1", "music"):
        # One second of sound, one and a half of silence, one of sound: 3.5 s recorded.
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", spoken, "-f", "lavfi", "-i",
                        "anullsrc=r=44100:cl=mono", "-f", "lavfi", "-i", spoken, "-filter_complex",
                        "[1:a]atrim=duration=1.5[s];[0:a][s][2:a]concat=n=3:v=0:a=1[a]", "-map", "[a]",
                        str(audio / f"{name}.mp3")], check=True)
    rows = voice.lengths(tmp_path)
    assert [row["id"] for row in rows] == ["A1", "B1"]  # the music bed is not a line
    assert all(3.3 < row["raw"] < 3.7 and 2.0 < row["seconds"] < 2.8 for row in rows)

    plan = {"title": "t", "chapters": [{"id": 1, "title": "One", "lines": [{"id": "A1", "text": "a"}]},
                                       {"id": 2, "title": "Two", "lines": [{"id": "B1", "text": "b"}]}]}
    (tmp_path / "artifacts" / "series.json").write_text(json.dumps(plan), encoding="utf-8")
    assert cli.main(["lengths", "--project", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "A1: " in out and "chapter 1: " in out and "chapter 2: " in out and "total: " in out
    # The chapters are told the same lengths.
    chapters = S.read_series(tmp_path)
    assert [c["seconds"] for c in chapters] == [rows[0]["seconds"], rows[1]["seconds"]]


def test_the_plan_brief_measures_with_the_kit_and_runs_no_other_kit_command():
    from pathlib import PurePosixPath

    from engine.agent.brief import build_plan_brief

    brief = " ".join(build_plan_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/p"),
                                      budget_usd=1.0, duration_seconds=120, chapter_seconds=60, chapters=2,
                                      language="en", music=True).split())
    assert "run no `kit` command except `kit lengths`" in brief
    assert "MEASURE with `kit lengths --project /data/projects/p`" in brief
    assert "never plan with the length of the mp3 files" in brief
    assert "About 336 words in all" in brief  # 2.8 words a second, pauses tightened

def test_the_plan_asks_for_lines_a_person_would_say():
    """2026-11-19: "Today: why smart people stall, and three tiny tricks" was written as a heading
    and came out as "Today. Why smart people stall."; "Honest close:" spoke the request's own
    word for the ending."""
    from pathlib import PurePosixPath

    from engine.agent.brief import build_plan_brief

    brief = " ".join(build_plan_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/p"),
                                      budget_usd=1.0, duration_seconds=120, chapter_seconds=60, chapters=2,
                                      language="en", music=True).split())
    script_step = brief.split("2. THE WHOLE SCRIPT", 1)[1].split("3. THE PRESENTER", 1)[0]
    assert "the hook, then the promise, said as the presenter would say it" in script_step
    assert "EVERY LINE IS SPOKEN, NOT WRITTEN: complete sentences" in script_step
    assert "the voice reads a colon as a full stop" in script_step
    assert "never spoken, not even as a label opening a line" in script_step
    assert "Before any line is spoken, read the whole script once as the presenter would say it" in script_step
    # The script is read aloud before the one voice call of step 4.
    assert brief.index("read the whole script once") < brief.index("speak EVERY line of the whole video")
    assert "numbered agenda when the video is a list" not in brief
