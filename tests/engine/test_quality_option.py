"""The job's ``quality`` option on its way from the API to the tools and the director.

A normal job's texts are pinned elsewhere (test_brief_pins.py). What the tools do with the option is in
tests/tools/test_high_quality.py.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from api.schemas import VideoOptions
from engine.agent import runner
from engine.agent.brief import (build_brief, build_chapter_revise_prompt, build_revise_prompt, clean_quality)
from engine.agent.series import chapter_request
from tools.job_options import high_quality, project_scope

PROJECT = PurePosixPath("/data/projects/job_x")
OTHER_MODELS = ("h3max", "h3-max", "H3 Max", "lip-fix", "fal-avatar/", "minimax-h3", "$0.04", "Muse", "muse-video-2")


def _brief(**overrides):
    return build_brief(**{"prompt": "An ad for the mug.", "references": [], "project_dir": PROJECT, "budget_usd": 6.0, **overrides})


def test_the_option_is_normal_unless_the_client_says_high():
    assert VideoOptions().quality == "normal"
    assert VideoOptions(quality="high").quality == "high"
    with pytest.raises(ValidationError):
        VideoOptions(quality="ultra")
    assert [clean_quality(v) for v in (None, "", "ultra", "normal", "High")] == ["normal", "normal", "normal", "normal", "high"]


@pytest.mark.parametrize("profile", ["ugc-ad", "tiktok", "youtube"])
def test_a_high_quality_brief_leaves_the_model_to_the_tools(profile):
    normal, high = _brief(profile=profile), _brief(profile=profile, quality="high")
    assert normal == _brief(profile=profile, quality="normal") and high != normal
    assert not [word for word in OTHER_MODELS if word in high]
    assert high.count("$0.08 a second") == 2 and "no lip repair" in high and high.isascii()
    skill = ".agents/skills/muse-video/"
    assert skill in high and skill not in normal
    assert (Path(__file__).resolve().parents[2] / skill / "SKILL.md").is_file()
    assert "People move more in this job's takes" in high
    # Everything around the footage is the same brief.
    for part in ("openai_image", "voiceover_tts", "kit voice", "## Plan first, then produce", "## Budget, limits, reporting"):
        assert high.count(part) == normal.count(part)


def test_a_revision_makes_footage_the_way_the_video_was_made():
    revision = {"feedback": "Make the logo bigger.", "project_dir": PROJECT, "budget_usd": 2.0}
    chapter = {"instruction": "Change the hook.", "project_dir": PROJECT, "budget_usd": 2.0, "chapter": {"index": 1, "count": 2}}
    for build, inputs in ((build_revise_prompt, revision), (build_chapter_revise_prompt, chapter)):
        assert "h3max-turbo" in build(**inputs)
        high = build(**inputs, quality="high")
        assert not [word for word in OTHER_MODELS if word in high] and "high-quality" in high


def test_every_chapter_of_a_long_video_is_made_like_the_whole():
    request = {"prompt": "x", "options": {"profile": "youtube", "quality": "high"}}
    assert chapter_request(request, {"seconds": 60}, 3.0)["options"]["quality"] == "high"


def _run(coroutine_function, *, folder: Path, request: dict, parents: dict | None = None, monkeypatch):
    """One runner with the agent left out: what its session would have been asked."""
    asked = {}

    async def agent(ctx, *, prompt, project_dir, **kwargs):
        asked.update(prompt=prompt, project_dir=project_dir)
        return {}

    async def no_references(*args):
        return []

    monkeypatch.setattr(runner, "_run_agent_job", agent)
    monkeypatch.setattr(runner, "_resolve_references", no_references)
    monkeypatch.setattr(runner, "_check_video_references", no_references)

    @asynccontextmanager
    async def resource(*args):
        yield

    job_dir = folder / "job"
    job_dir.mkdir(exist_ok=True)
    store = SimpleNamespace(get=lambda job_id: (parents or {}).get(job_id), job_dir=lambda job_id: job_dir)
    ctx = SimpleNamespace(
        job=SimpleNamespace(id="job_x", kind="video", request=request, parent_job_id=None), job_dir=job_dir, store=store,
        project_dir=folder / "project", max_budget_usd=6.0, settings=SimpleNamespace(projects_dir=folder),
        services=SimpleNamespace(store=store), set_stage=lambda *a, **k: None, warn=lambda *a: None, resource=resource)
    asyncio.run(coroutine_function(ctx))
    return asked


@pytest.mark.parametrize("options, high", [({}, False), ({"quality": "normal"}, False), ({"quality": "high"}, True)])
def test_the_tools_and_the_director_are_told(tmp_path, monkeypatch, options, high):
    asked = _run(runner.run_video, folder=tmp_path, request={"prompt": "An ad for the mug.", "options": options}, monkeypatch=monkeypatch)
    written = json.loads((tmp_path / "project" / ".job.json").read_text(encoding="utf-8"))
    assert written == {"profile": "ugc-ad", "resolution": "768p", "realism": "off", "quality": "high" if high else "normal"}
    with project_scope(tmp_path / "project"):
        assert high_quality() is high
    assert ("HIGH QUALITY" in asked["prompt"]) is high


@pytest.mark.parametrize("quality, high", [(None, False), ("high", True)])
def test_a_revision_of_a_revision_keeps_the_quality_of_the_video(tmp_path, monkeypatch, quality, high):
    (tmp_path / "project").mkdir()
    result = {"session_id": "s1", "project_dir": str(tmp_path / "project")}
    video = SimpleNamespace(id="v", kind="video", parent_job_id=None, result=result,
                            request={"options": {"quality": quality} if quality else {}})
    first = SimpleNamespace(id="r1", kind="revise", parent_job_id="v", result=result, request={"feedback": "x"})
    asked = _run(runner.run_revise, folder=tmp_path, request={"parent_job_id": "r1", "feedback": "Bigger logo."},
                 parents={"v": video, "r1": first}, monkeypatch=monkeypatch)
    assert ("high-quality model" in asked["prompt"]) is high and ("h3max-turbo" in asked["prompt"]) is not high
