"""A chaptered video's own runs (engine/agent/series.py): what a run shows while its chapters are
made (their costs, their notes, a budget change), stopping and resuming it, a chapter that cannot
be made, and changing the finished video by the client's words.

Everything runs on the real job manager. A stand-in plays each chapter's director, the showrunner's
session and the join, so nothing is planned, bought or rendered."""

import asyncio
import dataclasses
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agent import runner as R
from engine.agent import series as S
from engine.jobs.context import JobFailed
from engine.jobs.models import JobKind, JobStatus
from engine.runners import by_video

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
LINE_IDS = "ABCDEFGH"


def _chapter_index(store, job) -> int:
    """The chapter a job belongs to: its own, or the one it resumes or changes."""
    for _ in range(20):
        chapter = ((job.request or {}).get("options") or {}).get("chapter")
        if isinstance(chapter, dict):
            return int(chapter["index"])
        job = store.get(job.parent_job_id)
    raise AssertionError("not a chapter's job")


def _rig(tmp_path, monkeypatch, *, chapters=2, budget=7.0, parallel=None, planned=True, music=False):
    from engine.config import load_settings
    from engine.jobs.limits import Limits
    from engine.jobs.manager import JobManager
    from engine.jobs.store import JobStore
    from engine.services import EngineServices

    monkeypatch.setenv("OPENMONTAGE_DATA_DIR", str(tmp_path / "data"))
    settings = dataclasses.replace(load_settings(), data_dir=tmp_path / "data", projects_dir=tmp_path / "projects",
                                   max_active_jobs=12, max_queued_jobs=30)
    settings.ensure_dirs()
    monkeypatch.setattr(S, "_media_seconds", lambda path: 30.0)
    monkeypatch.setattr(S, "_line_seconds", lambda audio, work: 30.0)
    monkeypatch.setattr(S, "CHAPTER_POLL_SECONDS", 0.02)
    monkeypatch.setattr(S, "CHILD_END_SECONDS", 5.0)
    monkeypatch.setattr(S, "voice_preflight", lambda total: {})
    monkeypatch.setattr(S, "seam_sheet", lambda *a, **k: False)
    rig = SimpleNamespace(started=[], resumed=[], changed=[], joins=[], sessions=[], gates={}, fail={},
                          fail_change={}, take_usd={}, triage=None, plan_gate=None, music_calls=[])

    def gate(index):
        return rig.gates.setdefault(index, asyncio.Event())

    def finish(ctx, name, body, project=None):
        (ctx.files_dir / name).write_bytes(body)
        (ctx.files_dir / "cover.jpg").write_bytes(b"cover")
        (ctx.files_dir / "RUN_REPORT.md").write_text(f"report of {body.decode()}", encoding="utf-8")
        return {"video": {"name": name}, "cover": {"name": "cover.jpg", "at_seconds": 1.0},
                "session_id": f"sess-{ctx.job.id}", "project_dir": str(project or ctx.project_dir),
                "agent": {"cost_usd": 0.2, "turns": 3, "duration_ms": 1000}}

    def session_files(ctx, project):
        agent = ctx.job_dir / "agent"
        agent.mkdir(parents=True, exist_ok=True)
        (agent / "project_dir.txt").write_text(str(project), encoding="utf-8")
        (agent / "session_id.txt").write_text(f"sess-{ctx.job.id}", encoding="utf-8")
        return agent

    async def chapter_runner(ctx):  # a chapter's director
        index = int(ctx.job.request["options"]["chapter"]["index"])
        rig.started.append((index, ctx.job.id))
        agent = session_files(ctx, ctx.project_dir)
        with open(agent / "journal.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": "t1", "kind": "assistant", "text": f"Filming chapter {index}."}) + "\n")
            fh.write(json.dumps({"at": "t2", "kind": "activity", "id": "t-1", "state": "started", "code": "take",
                                 "label": "Filming take A"}) + "\n")
            fh.write(json.dumps({"at": "t3", "kind": "session", "session_id": "internal"}) + "\n")
        ctx.add_cost("take", rig.take_usd.get(index, 1.0), provider="fal.ai")
        ctx.add_cost("claude agent", 0.2, provider="anthropic")
        if rig.fail.get(index, 0) > 0:
            rig.fail[index] -= 1
            raise JobFailed("agent_failed", f"chapter {index} broke")
        await gate(index).wait()
        return finish(ctx, "video.mp4", f"chapter{index}".encode())

    async def chapter_resume(ctx):  # a stopped chapter, continued in its own session
        stopped = ctx.store.get(ctx.job.request["parent_job_id"])
        index = _chapter_index(ctx.store, stopped)
        project = Path((ctx.store.job_dir(stopped.id) / "agent" / "project_dir.txt").read_text(encoding="utf-8"))
        rig.resumed.append((index, stopped.id, ctx.job.request["options"]["max_budget_usd"]))
        session_files(ctx, project)
        ctx.add_cost("take", 0.5, provider="fal.ai")
        return finish(ctx, "video.mp4", f"chapter{index}-resumed".encode(), project=project)

    async def chapter_change(ctx):  # a chapter changed by its own director
        base = ctx.store.get(ctx.job.request["parent_job_id"])
        index = _chapter_index(ctx.store, base)
        rig.changed.append((index, base.id, ctx.job.request["feedback"]))
        project = Path(base.result["project_dir"])
        session_files(ctx, project)
        ctx.add_cost("take", 0.7, provider="fal.ai")
        if rig.fail_change.get(index, 0) > 0:
            rig.fail_change[index] -= 1
            raise JobFailed("agent_failed", f"the change to chapter {index} broke")
        await gate(f"change-{index}").wait()
        return finish(ctx, f"video_v{len(rig.changed) + 1}.mp4", f"chapter{index}-changed".encode(), project=project)

    def fake_join(videos, edits, music_bed, work, output):
        rig.joins.append({"videos": [Path(v).read_bytes().decode() for v in videos], "music": music_bed})
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_bytes(b"joined-" + str(len(rig.joins)).encode())
        return {"seconds": 60.0 * len(videos), "chapter_seconds": [60.0] * len(videos), "music_stops": 0,
                "music": music_bed is not None}

    async def fake_session(ctx, *, prompt, project_dir, resume, fork=False, claude_cost_baseline=0.0,
                           expect_video=True, **more):  # the showrunner: the plan, or a change read
        assert expect_video is False
        number = len(rig.sessions) + 1
        rig.sessions.append({"job": ctx.job.id, "prompt": prompt, "resume": resume, "fork": fork,
                             "baseline": claude_cost_baseline, "cap": more.get("claude_cap_usd")})
        agent = ctx.job_dir / "agent"
        agent.mkdir(parents=True, exist_ok=True)
        (agent / "session_id.txt").write_text(f"show-{number}", encoding="utf-8")
        ctx.add_cost("claude agent", 0.3, provider="anthropic")
        if not (project_dir / "artifacts" / "series.json").is_file() or rig.plan_gate is not None:
            if rig.plan_gate is not None:
                await rig.plan_gate.wait()
            write_plan(project_dir)
        elif rig.triage is not None:
            answer = rig.triage(project_dir) if callable(rig.triage) else rig.triage
            (project_dir / "artifacts" / "revision.json").write_text(json.dumps(answer), encoding="utf-8")
        return {"session_id": f"show-{number}", "project_dir": str(project_dir),
                "agent": {"model": "m", "cost_usd": 0.3 * number, "turns": 4, "duration_ms": 10}}

    def make_bed(project_dir, prompt, seconds):
        rig.music_calls.append(prompt)
        (project_dir / "assets" / "audio" / "music.mp3").write_bytes(f"bed:{prompt}".encode())
        return {"ok": True, "usd": 0.10, "request_ids": [], "note": None}

    monkeypatch.setattr(S, "join_chapters", fake_join)
    monkeypatch.setattr(S, "make_music_bed", make_bed)
    monkeypatch.setattr(R, "_run_agent_job", fake_session)

    store, services = JobStore(settings.jobs_dir), EngineServices(settings)
    services.store = store
    manager = JobManager(settings, store, Limits(settings), {
        JobKind.SERIES: S.run_series, JobKind.VIDEO: chapter_runner,
        JobKind.RESUME: by_video(S.resume_series, chapter_resume),
        JobKind.REVISE: by_video(S.revise_series, chapter_change)}, services)
    services.manager = manager
    options = {"profile": "youtube", "resolution": "480p", "duration_seconds": 60 * chapters, "chapter_seconds": 60,
               "music": music, "max_budget_usd": budget, "language": "en"}
    if parallel:
        options["max_parallel_chapters"] = parallel
    parent, _ = manager.create_draft(JobKind.SERIES, {"prompt": "a long video", "references": [], "options": options})
    project = settings.projects_dir / parent.id

    def write_plan(project_dir):
        plan = [{"id": n, "title": f"Part {n}", "note": "n",
                 "lines": [{"id": f"{LINE_IDS[0]}{n}", "text": "a"}, {"id": f"{LINE_IDS[1]}{n}", "text": "b"}]}
                for n in range(1, chapters + 1)]
        for sub in ("artifacts", "assets/audio", "assets/images", "composition/src/look", "exports"):
            (project_dir / sub).mkdir(parents=True, exist_ok=True)
        for chapter in plan:
            for line in chapter["lines"]:
                (project_dir / "assets" / "audio" / f"{line['id']}.mp3").write_bytes(b"a")
        (project_dir / "assets" / "images" / "portrait.png").write_bytes(b"p")
        (project_dir / "composition" / "src" / "look" / "tokens.ts").write_text("tokens", encoding="utf-8")
        (project_dir / "artifacts" / "voice.json").write_text('{"kind": "saved", "voice_id": "v1"}', encoding="utf-8")
        (project_dir / "artifacts" / "series.json").write_text(json.dumps({"title": "t", "chapters": plan}), encoding="utf-8")
        (project_dir / "artifacts" / "post.json").write_text(
            json.dumps({"title": "The first title", "description": "d", "hashtags": ["a"]}), encoding="utf-8")
        (project_dir / "RUN_REPORT.md").write_text("## Summary\n\n- The plan.\n", encoding="utf-8")

    if planned:
        write_plan(project)
        (project / S._STATE).write_text(json.dumps({
            "planned": True, "plan_budget": 1.0, "session_id": "show-0",
            "plan_agent": {"model": "m", "cost_usd": 0.4, "turns": 9, "duration_ms": 5000}}), encoding="utf-8")

    async def until(condition, seconds=10.0):
        for _ in range(int(seconds / 0.01)):
            if condition():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("it never happened")

    async def ended(job_id, seconds=10.0):
        await until(lambda: store.get(job_id).is_terminal, seconds)
        return store.get(job_id)

    def release(*indexes):
        for index in indexes:
            gate(index).set()

    def lines(job_id):
        return {line.item: line.usd for line in store.get(job_id).cost.lines}

    rig.manager, rig.store, rig.parent, rig.project, rig.settings = manager, store, parent, project, settings
    rig.until, rig.ended, rig.release, rig.lines, rig.gate = until, ended, release, lines, gate
    rig.state = lambda: json.loads((project / S._STATE).read_text(encoding="utf-8"))
    rig.start = lambda: manager.start_draft(parent.id)
    rig.resume = lambda job_id, usd=6.0: manager.submit(
        JobKind.RESUME, {"parent_job_id": job_id, "options": {"max_budget_usd": usd}}, parent_job_id=job_id)[0]
    rig.revise = lambda job_id, words, usd=4.0: manager.submit(
        JobKind.REVISE, {"parent_job_id": job_id, "feedback": words, "options": {"max_budget_usd": usd}},
        parent_job_id=job_id)[0]
    return rig


async def _made(rig):
    """A finished video: every chapter made, joined once."""
    rig.start()
    rig.release(*range(1, 9))
    job = await rig.ended(rig.parent.id)
    assert job.status == JobStatus.COMPLETED, job.error
    return job


# -- while the chapters are made ----------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_run_shows_its_chapters_costs_while_they_are_made(tmp_path, monkeypatch):
    """A client's meter and its "the balance is used up" check read the run's own job: they must
    not see only the plan's cost until the join."""
    rig = _rig(tmp_path, monkeypatch)
    rig.start()
    await rig.until(lambda: {"ch1 take", "ch2 take"} <= set(rig.lines(rig.parent.id)))
    during = rig.store.get(rig.parent.id)
    assert during.status == JobStatus.RUNNING
    assert rig.lines(rig.parent.id) == {"ch1 take": 1.0, "ch1 claude agent": 0.2, "ch2 take": 1.0, "ch2 claude agent": 0.2}
    assert during.cost.spent_usd == pytest.approx(2.4)
    rig.release(1, 2)
    job = await rig.ended(rig.parent.id)
    assert job.status == JobStatus.COMPLETED, job.error
    # Counted once, however often it was looked at.
    assert job.cost.spent_usd == pytest.approx(2.4) and len(job.cost.lines) == 4
    assert [line.provider for line in job.cost.lines] == ["fal.ai", "anthropic", "fal.ai", "anthropic"]


@pytest.mark.asyncio
async def test_a_chapters_notes_and_steps_reach_the_runs_chat_stream(tmp_path, monkeypatch):
    """For the minutes the chapters take, the run itself says nothing: its stream carries theirs."""
    rig = _rig(tmp_path, monkeypatch)
    rig.start()
    journal = rig.store.job_dir(rig.parent.id) / "agent" / "journal.jsonl"
    await rig.until(lambda: journal.is_file() and journal.read_text(encoding="utf-8").count("\n") >= 4)
    events = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    said = sorted((e["chapter"], e["text"]) for e in events if e["kind"] == "assistant")
    assert said == [(1, "Filming chapter 1."), (2, "Filming chapter 2.")]
    # A step keeps its label and gets an id of its chapter's own: every chapter counts from one.
    steps = sorted((e["chapter"], e["id"], e["label"], e["state"]) for e in events if e["kind"] == "activity")
    assert steps == [(1, "c1-t-1", "Filming take A", "started"), (2, "c2-t-1", "Filming take A", "started")]
    assert not [e for e in events if e["kind"] == "session"]  # nothing internal is passed on
    rig.release(1, 2)
    await rig.ended(rig.parent.id)
    # Read once: a later look does not say it all again.
    assert journal.read_text(encoding="utf-8").count("Filming chapter") == 2


@pytest.mark.asyncio
async def test_a_lowered_budget_reaches_the_chapters_being_made(tmp_path, monkeypatch):
    """Lowered to what is spent, every chapter stops buying and finishes with what it has."""
    rig = _rig(tmp_path, monkeypatch, budget=7.0)
    rig.start()
    await rig.until(lambda: len(rig.started) == 2 and len(rig.lines(rig.parent.id)) == 4)
    kids = [rig.store.get(job_id) for _, job_id in rig.started]
    assert [k.request["options"]["max_budget_usd"] for k in kids] == [3.0, 3.0]  # (7 - 1 plan) / 2
    parent = rig.store.get(rig.parent.id)
    parent.request["options"]["max_budget_usd"] = 2.0  # POST /v1/jobs/{id}/budget, at the paid spend
    rig.store.save(parent, force=True)
    await rig.until(lambda: all(rig.store.get(k.id).request["options"]["max_budget_usd"] == 1.0 for k in kids))
    # Raised again (the client topped up): what is left is shared among the chapters still to finish.
    parent.request["options"]["max_budget_usd"] = 6.0
    rig.store.save(parent, force=True)
    await rig.until(lambda: all(rig.store.get(k.id).request["options"]["max_budget_usd"] == 3.0 for k in kids))
    rig.release(1, 2)
    assert (await rig.ended(rig.parent.id)).status == JobStatus.COMPLETED


@pytest.mark.asyncio
async def test_chapters_not_started_wait_for_budget_and_a_resume_makes_them(tmp_path, monkeypatch):
    """With nothing left, a chapter that has not started is not started. The run ends stopped, not
    failed: what was made is kept, and a resume with budget makes the rest."""
    rig = _rig(tmp_path, monkeypatch, chapters=3, parallel=1, budget=10.0)
    rig.start()
    await rig.until(lambda: len(rig.started) == 1 and "ch1 take" in rig.lines(rig.parent.id))
    parent = rig.store.get(rig.parent.id)
    parent.request["options"]["max_budget_usd"] = 1.0  # what is spent on generation
    rig.store.save(parent, force=True)
    await rig.until(lambda: rig.store.get(rig.started[0][1]).request["options"]["max_budget_usd"] == 1.0)
    rig.release(1)
    job = await rig.ended(rig.parent.id)
    assert (job.status, job.stopped, job.error.code) == (JobStatus.CANCELLED, True, "budget_reached")
    assert "2 of 3 chapters still to make" in job.error.message
    assert [index for index, _ in rig.started] == [1] and rig.joins == []
    assert job.cost.spent_usd == pytest.approx(1.2)

    resumed = rig.resume(job.id, usd=6.0)
    rig.release(2, 3)
    done = await rig.ended(resumed.id)
    assert done.status == JobStatus.COMPLETED, done.error
    assert [index for index, _ in rig.started] == [1, 2, 3]  # chapter 1 was not made again
    assert rig.joins[-1]["videos"] == ["chapter1", "chapter2", "chapter3"]
    # The resume bills what it added: chapters 2 and 3.
    assert sorted(rig.lines(resumed.id)) == ["ch2 claude agent", "ch2 take", "ch3 claude agent", "ch3 take"]
    assert done.cost.spent_usd == pytest.approx(2.4)
    assert [c["cost_usd"] for c in done.result["series"]["chapters"]] == [1.2, 1.2, 1.2]


# -- stop and resume -------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_stop_keeps_every_chapter_and_a_resume_makes_only_what_is_missing(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, chapters=3, parallel=2, budget=10.0)
    rig.start()
    await rig.until(lambda: len(rig.started) == 2)
    rig.release(1)
    first = rig.started[0][1]
    await rig.until(lambda: rig.store.get(first).status == JobStatus.COMPLETED)
    await rig.until(lambda: len(rig.started) == 3)  # the third starts as the first finishes
    second, third = rig.started[1][1], rig.started[2][1]
    await rig.until(lambda: "ch3 take" in rig.lines(rig.parent.id))

    rig.manager.stop_job(rig.parent.id)  # POST /v1/jobs/{id}/stop
    job = await rig.ended(rig.parent.id)
    assert (job.status, job.stopped, job.error.code) == (JobStatus.CANCELLED, True, "stopped")
    # Every chapter being made is stopped and kept, not cancelled.
    assert [(rig.store.get(j).status, rig.store.get(j).stopped) for j in (second, third)] == [
        (JobStatus.CANCELLED, True), (JobStatus.CANCELLED, True)]
    assert job.cost.spent_usd == pytest.approx(3.6)  # what all three had spent stays on its bill

    resumed = rig.resume(job.id, usd=5.0)
    done = await rig.ended(resumed.id)
    assert done.status == JobStatus.COMPLETED, done.error
    # Chapter 1 is kept as it is; 2 and 3 go on in their own sessions, on the resume's budget.
    assert len(rig.started) == 3 and rig.sessions == []
    assert sorted(rig.resumed) == [(2, second, 2.5), (3, third, 2.5)]
    assert rig.joins[-1]["videos"] == ["chapter1", "chapter2-resumed", "chapter3-resumed"]
    assert rig.lines(resumed.id) == {"ch2 take": 0.5, "ch3 take": 0.5}
    assert done.result["series"]["chapters"][1]["cost_usd"] == pytest.approx(1.7)  # both of its jobs
    assert (rig.store.files_dir(resumed.id) / "video.mp4").is_file()
    state = rig.state()
    assert state["chapters"]["2"]["past"] == [{"job_id": second, "owner": rig.parent.id}]
    assert state["chapters"]["2"]["owner"] == resumed.id and state["chapters"]["1"]["owner"] == rig.parent.id


@pytest.mark.asyncio
async def test_a_chapter_that_fails_twice_stops_the_run_and_a_resume_makes_it_again(tmp_path, monkeypatch):
    """One chapter that cannot be made must not cost the video: the others finish, the run ends
    stopped, and a resume makes that chapter again."""
    rig = _rig(tmp_path, monkeypatch, chapters=3, budget=10.0)
    rig.fail[2] = 2
    rig.start()
    await rig.until(lambda: len([i for i, _ in rig.started if i == 2]) == 2)
    assert rig.store.get(rig.parent.id).status == JobStatus.RUNNING  # the others are still being made
    rig.release(1, 3)
    job = await rig.ended(rig.parent.id)
    assert (job.status, job.stopped, job.error.code) == (JobStatus.CANCELLED, True, "chapter_failed")
    assert "Chapter 2 could not be made: chapter 2 broke" in job.error.message
    assert "the 2 of 3 chapters that were finished are kept" in job.error.message
    assert "chapter 2 failed once and was started again" in job.warnings
    # Both tries of the chapter are on the bill.
    assert rig.lines(job.id)["ch2 (try 1) take"] == 1.0 and rig.lines(job.id)["ch2 take"] == 1.0
    assert job.cost.spent_usd == pytest.approx(4.8)

    resumed = rig.resume(job.id, usd=4.0)
    rig.release(2)
    done = await rig.ended(resumed.id)
    assert done.status == JobStatus.COMPLETED, done.error
    assert [i for i, _ in rig.started] == [1, 2, 3, 2, 2] or sorted(i for i, _ in rig.started) == [1, 2, 2, 2, 3]
    assert rig.joins[-1]["videos"] == ["chapter1", "chapter2", "chapter3"]
    assert sorted(rig.lines(resumed.id)) == ["ch2 claude agent", "ch2 take"]


@pytest.mark.asyncio
async def test_a_cancelled_run_cancels_its_chapters(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch)
    rig.start()
    await rig.until(lambda: len(rig.started) == 2)
    rig.manager.cancel(rig.parent.id)  # DELETE /v1/jobs/{id}
    job = await rig.ended(rig.parent.id)
    assert (job.status, job.stopped) == (JobStatus.CANCELLED, False)
    assert [(rig.store.get(j).status, rig.store.get(j).stopped) for _, j in rig.started] == [
        (JobStatus.CANCELLED, False)] * 2


@pytest.mark.asyncio
async def test_a_stopped_plan_goes_on_in_its_own_session_and_is_never_paid_twice(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, planned=False)
    rig.plan_gate = asyncio.Event()
    rig.start()
    await rig.until(lambda: len(rig.sessions) == 1)
    assert rig.sessions[0]["resume"] is None and "You are the SHOWRUNNER" in rig.sessions[0]["prompt"]
    rig.manager.stop_job(rig.parent.id)
    job = await rig.ended(rig.parent.id)
    assert (job.status, job.stopped) == (JobStatus.CANCELLED, True) and rig.started == []

    rig.plan_gate.set()
    resumed = rig.resume(job.id)
    rig.release(1, 2)
    done = await rig.ended(resumed.id)
    assert done.status == JobStatus.COMPLETED, done.error
    again = rig.sessions[1]
    # The stopped run's own session, continued: not a new plan, and billed from where it stood.
    assert (again["resume"], again["fork"], again["prompt"]) == ("show-1", True, S._PLAN_RESUME_PROMPT)
    assert again["baseline"] == pytest.approx(0.3)
    assert len(rig.sessions) == 2 and rig.joins[-1]["videos"] == ["chapter1", "chapter2"]


# -- a change to the finished video ------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_change_opens_only_the_chapters_it_touches(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, chapters=3)
    video = await _made(rig)
    made = {index: job_id for index, job_id in rig.started}
    rig.triage = {"summary": "The second step is shorter.", "post": False, "thumbnail": False, "music": None,
                  "chapters": [{"index": 2, "instruction": 'Line B2 now reads: "Shorter." Speak it again.'}]}
    rig.release("change-2")
    change = rig.revise(video.id, "Make the second step shorter.", usd=4.0)
    done = await rig.ended(change.id)
    assert done.status == JobStatus.COMPLETED, done.error

    # The showrunner's own session read the request, and only chapter 2's director was asked.
    asked = rig.sessions[-1]
    assert (asked["resume"], asked["fork"]) == ("show-0", True) and asked["baseline"] == pytest.approx(0.4)
    assert "Make the second step shorter." in asked["prompt"] and '2. "Part 2" (about 60 s, lines A2 to B2)' in asked["prompt"]
    assert rig.changed == [(2, made[2], 'Line B2 now reads: "Shorter." Speak it again.')]
    assert len(rig.started) == 3
    assert rig.joins[-1]["videos"] == ["chapter1", "chapter2-changed", "chapter3"]
    # It bills what it added: the showrunner's reading and chapter 2's change.
    assert rig.lines(done.id) == {"claude agent": 0.3, "ch2 take": 0.7}
    assert done.result["revision"] == {"summary": "The second step is shorter.", "chapters": [2], "music": False,
                                       "post": False, "thumbnail": False}
    assert (rig.store.files_dir(done.id) / "video.mp4").read_bytes() == b"joined-2"
    state = rig.state()
    assert state["chapters"]["2"]["owner"] == done.id and state["chapters"]["2"]["past"][0]["job_id"] == made[2]
    assert state["chapters"]["1"]["job_id"] == made[1] and state["revision"]["done"] is True

    # A second change builds on the first: chapter 2's base is its changed version.
    changed_job = state["chapters"]["2"]["job_id"]
    rig.triage = {"summary": "s", "chapters": [{"index": 2, "instruction": "Brighter."}, {"index": 3, "instruction": "Calmer."}]}
    rig.release("change-3")
    second = await rig.ended(rig.revise(done.id, "Brighter and calmer.").id)
    assert second.status == JobStatus.COMPLETED, second.error
    assert sorted(rig.changed[1:]) == [(2, changed_job, "Brighter."), (3, made[3], "Calmer.")]
    assert rig.sessions[-1]["resume"] == "show-1" and rig.sessions[-1]["baseline"] == pytest.approx(0.3)


@pytest.mark.asyncio
async def test_a_change_to_what_is_posted_touches_no_chapter_and_keeps_the_joined_video(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch)
    video = await _made(rig)

    def retitle(project_dir):
        (project_dir / "artifacts" / "post.json").write_text(
            json.dumps({"title": "A better title", "description": "d", "hashtags": ["a"]}), encoding="utf-8")
        return {"summary": "A new title.", "chapters": [], "music": None, "post": True, "thumbnail": False}

    rig.triage = retitle
    done = await rig.ended(rig.revise(video.id, "Call it something better.").id)
    assert done.status == JobStatus.COMPLETED, done.error
    assert rig.changed == [] and len(rig.joins) == 1  # nothing was opened, nothing joined again
    assert (rig.store.files_dir(done.id) / "video.mp4").read_bytes() == b"joined-1"
    assert done.result["post"]["title"] == "A better title" and done.result["revision"]["post"] is True
    assert rig.lines(done.id) == {"claude agent": 0.3}


@pytest.mark.asyncio
async def test_a_request_for_another_video_is_refused_and_nothing_changes(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch)
    video = await _made(rig)

    def another(project_dir):
        (project_dir / "artifacts" / "post.json").write_text('{"title": "Something else"}', encoding="utf-8")
        return {"too_large": "A different presenter needs a new video."}

    rig.triage = another
    done = await rig.ended(rig.revise(video.id, "Use a man instead.").id)
    assert (done.status, done.error.code) == (JobStatus.FAILED, "revision_too_large")
    assert done.error.message == "A different presenter needs a new video."
    # What the showrunner touched is put back, and the next change starts from the delivered video.
    assert json.loads((rig.project / "artifacts" / "post.json").read_text(encoding="utf-8"))["title"] == "The first title"
    assert "revision" not in rig.state() and rig.changed == []
    rig.triage = {"summary": "s", "chapters": [{"index": 1, "instruction": "Warmer."}]}
    rig.release("change-1")
    assert (await rig.ended(rig.revise(video.id, "Warmer.").id)).status == JobStatus.COMPLETED
    assert rig.sessions[-1]["resume"] == "show-0"  # the refused request is not in the showrunner's history


@pytest.mark.asyncio
async def test_a_change_that_names_nothing_is_refused(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch)
    video = await _made(rig)
    rig.triage = {"summary": "Nothing.", "chapters": [{"index": 9, "instruction": "No such chapter."}]}
    done = await rig.ended(rig.revise(video.id, "Hmm.").id)
    assert (done.status, done.error.code) == (JobStatus.FAILED, "revision_empty")


@pytest.mark.asyncio
async def test_a_change_whose_chapter_cannot_be_changed_leaves_the_video_as_it_was(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, chapters=3)
    video = await _made(rig)
    before = rig.state()["chapters"]
    rig.fail_change[2] = 2

    def retitle_and_change(project_dir):
        (project_dir / "artifacts" / "post.json").write_text('{"title": "Changed too early"}', encoding="utf-8")
        return {"summary": "s", "post": True, "chapters": [{"index": 1, "instruction": "One."}, {"index": 2, "instruction": "Two."}]}

    rig.triage = retitle_and_change
    rig.release("change-1")
    done = await rig.ended(rig.revise(video.id, "Change one and two.").id)
    assert (done.status, done.error.code) == (JobStatus.FAILED, "revision_failed")
    assert "Chapter 2 could not be changed" in done.error.message
    state = rig.state()
    assert {k: v["job_id"] for k, v in state["chapters"].items()} == {k: v["job_id"] for k, v in before.items()}
    assert json.loads((rig.project / "artifacts" / "post.json").read_text(encoding="utf-8"))["title"] == "The first title"
    assert len(rig.joins) == 1


@pytest.mark.asyncio
async def test_new_music_is_made_and_laid_under_the_whole_video(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, music=True)
    video = await _made(rig)
    assert rig.music_calls == [S.DEFAULT_MUSIC_PROMPT] and rig.joins[0]["music"] is not None
    rig.triage = {"summary": "Calmer music.", "chapters": [], "music": "A calm piano bed, 70 bpm."}
    done = await rig.ended(rig.revise(video.id, "Calmer music please.").id)
    assert done.status == JobStatus.COMPLETED, done.error
    assert rig.music_calls[-1] == "A calm piano bed, 70 bpm." and rig.changed == []
    assert len(rig.joins) == 2 and rig.joins[-1]["videos"] == ["chapter1", "chapter2"]
    assert (rig.project / "assets" / "audio" / "music.mp3").read_bytes() == b"bed:A calm piano bed, 70 bpm."
    assert rig.lines(done.id) == {"claude agent": 0.3, "music bed (fal_lyria_music)": 0.1}
    assert done.result["revision"]["music"] is True


@pytest.mark.asyncio
async def test_a_stopped_change_is_resumed_where_it_stopped(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, chapters=3)
    video = await _made(rig)
    rig.triage = {"summary": "s", "chapters": [{"index": 1, "instruction": "One."}, {"index": 3, "instruction": "Three."}]}
    change = rig.revise(video.id, "Change one and three.")
    await rig.until(lambda: len(rig.changed) == 2)
    rig.release("change-1")
    first_change = next(j.id for j in rig.store.all() if j.kind == JobKind.REVISE and j.parent_job_id != video.id
                        and _chapter_index(rig.store, j) == 1)
    await rig.until(lambda: rig.store.get(first_change).status == JobStatus.COMPLETED)
    rig.manager.stop_job(change.id)
    stopped = await rig.ended(change.id)
    assert (stopped.status, stopped.stopped) == (JobStatus.CANCELLED, True)
    assert rig.state()["chapters"]["1"]["job_id"] != first_change  # nothing is the video's until it is delivered

    sessions = len(rig.sessions)
    resumed = rig.resume(stopped.id, usd=3.0)
    done = await rig.ended(resumed.id)
    assert done.status == JobStatus.COMPLETED, done.error
    assert len(rig.sessions) == sessions  # the request is not read a second time
    assert [index for index, _, _ in rig.resumed] == [3]  # chapter 3's change goes on; chapter 1's is kept
    assert rig.joins[-1]["videos"] == ["chapter1-changed", "chapter2", "chapter3-resumed"]
    assert rig.state()["chapters"]["1"]["job_id"] == first_change
    assert rig.lines(resumed.id) == {"ch3 take": 0.5}


# -- what a client sees of the chapters ----------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_runs_job_lists_its_chapters(tmp_path, monkeypatch):
    rig = _rig(tmp_path, monkeypatch, chapters=3, parallel=2)
    assert S.chapters_view(rig.store, rig.settings, rig.parent) == []  # nothing is known before the plan is read
    rig.start()
    await rig.until(lambda: len(rig.started) == 2)
    rig.release(1)
    await rig.until(lambda: len(rig.started) == 3)
    view = S.chapters_view(rig.store, rig.settings, rig.store.get(rig.parent.id))
    assert [(c["index"], c["title"], c["seconds"], c["status"], c["changing"]) for c in view] == [
        (1, "Part 1", 60.0, "completed", False), (2, "Part 2", 60.0, "running", False),
        (3, "Part 3", 60.0, "running", False)]
    assert view[0]["job_id"] == rig.started[0][1]
    # A chapter's own job is an ordinary video job: it lists nothing.
    assert S.chapters_view(rig.store, rig.settings, rig.store.get(rig.started[0][1])) is None
    rig.release(2, 3)
    await rig.ended(rig.parent.id)


# -- a long video ----------------------------------------------------------------------------------------
def test_a_long_videos_plan_gets_the_budget_and_the_model_allowance_its_length_needs():
    # The lengths made so far keep their plan budget; half an hour of voice needs more than $2.
    assert S.plan_budget_usd(180, 15) == 2.0 and S.plan_budget_usd(120, 4) == 0.75
    assert S.plan_budget_usd(1800, 120) == 3.4
    settings = SimpleNamespace(agent_max_claude_usd=3.0)
    assert S.plan_claude_cap_usd(settings, 180) is None and S.plan_claude_cap_usd(settings, 600) is None
    assert S.plan_claude_cap_usd(settings, 1800) == 6.0
    assert S.plan_claude_cap_usd(SimpleNamespace(agent_max_claude_usd=None), 1800) is None
    clock = SimpleNamespace(agent_wall_time_minutes=45.0)
    assert S.plan_wall_minutes(clock, 180) is None and S.plan_wall_minutes(clock, 600) is None
    assert S.plan_wall_minutes(clock, 1800) == 90.0


def test_a_long_video_gets_several_music_tracks(tmp_path, monkeypatch):
    from tools.audio.fal_lyria_music import FalLyriaMusic
    from tools.base_tool import ToolResult

    assert [S.music_tracks(s) for s in (60, 300, 301, 600, 1800)] == [1, 1, 2, 4, 4]
    asked, joined = [], []

    def made(self, inputs):
        asked.append(inputs["prompt"])
        Path(inputs["output_path"]).write_bytes(f"track{len(asked)}".encode())
        return ToolResult(success=True, data={"request_ids": [f"m{len(asked)}"]}, cost_usd=0.1)

    def crossfade(tracks, output):
        joined.append([t.read_bytes().decode() for t in tracks])
        Path(output).write_bytes(b"whole")

    monkeypatch.setattr(FalLyriaMusic, "execute", made)
    monkeypatch.setattr(S, "crossfade_tracks", crossfade)
    outcome = S.make_music_bed(tmp_path, "Lo-fi bed.", 400)
    assert outcome == {"ok": True, "usd": pytest.approx(0.3), "request_ids": ["m1", "m2", "m3"], "note": None, "tracks": 3}
    assert asked[0] == "Lo-fi bed." and "Part 2 of one longer score" in asked[1]
    assert joined == [["track1", "track2", "track3"]]
    assert (tmp_path / "assets" / "audio" / "music.mp3").read_bytes() == b"whole"


@needs_ffmpeg
def test_tracks_are_crossfaded_into_one_bed(tmp_path):
    tracks = []
    for number, tone in enumerate((220, 330, 440), start=1):
        path = tmp_path / f"t{number}.mp3"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={tone}:duration=8", str(path)],
                       check=True)
        tracks.append(path)
    S.crossfade_tracks(tracks, tmp_path / "bed.mp3")
    seconds = S._media_seconds(tmp_path / "bed.mp3")
    assert 17.0 < seconds < 19.0  # 3 x 8 s less two 3 s crossfades


def test_the_join_makes_a_long_video_lighter(tmp_path, monkeypatch):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        raise RuntimeError("stop here")

    for seconds, crf in ((100.0, "17"), (200.0, "20")):
        commands.clear()
        monkeypatch.setattr(S, "_media_seconds", lambda path, seconds=seconds: seconds)
        monkeypatch.setattr(S.subprocess, "run", run)
        with pytest.raises(RuntimeError):
            S.join_chapters([tmp_path / "a.mp4", tmp_path / "b.mp4"], [], None, tmp_path / "work", tmp_path / "out.mp4")
        assert commands[0][commands[0].index("-crf") + 1] == crf  # 200 s, 400 s in all


# -- the manager -----------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_chaptered_videos_jobs_are_kept_as_long_as_the_video(tmp_path, monkeypatch):
    """A change made on the third day still joins the chapters made on the first."""
    from datetime import timedelta

    from engine.jobs.models import utcnow

    rig = _rig(tmp_path, monkeypatch)
    video = await _made(rig)
    rig.triage = {"summary": "s", "chapters": [{"index": 1, "instruction": "One."}]}
    rig.release("change-1")
    change = await rig.ended(rig.revise(video.id, "Change one.").id)
    old = utcnow() - timedelta(hours=rig.settings.job_ttl_hours + 1)
    for job in rig.store.all():
        if job.id != change.id:
            job.finished_at = old  # everything but the change is past its time
    assert rig.manager.cleanup_expired() == 0
    assert all(rig.store.get(job_id) is not None for _, job_id in rig.started)
    change.finished_at = old
    assert rig.manager.cleanup_expired() == len(rig.started) + 3  # the chapters, the video, the change and its chapter
    assert rig.store.all() == []
