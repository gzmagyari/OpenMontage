"""The jobs API serves a chaptered video through the same calls as any video: stop, resume,
revise, budget, and a job answer that lists its chapters. What those calls do is tested on the
runner (tests/engine/test_series_runs.py); here only that the API takes them."""

from __future__ import annotations

import asyncio
import json

import pytest
import pytest_asyncio

from engine.agent import series as S
from engine.jobs import Job, JobKind, JobStatus
from engine.jobs.models import JobError

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture()
async def series_client(settings):
    """The API with runners that wait until they are let go: a job stays as the test put it."""
    import httpx

    from api.main import create_app

    let_go = asyncio.Event()

    async def waits(ctx):
        await let_go.wait()
        return {"files": {}}

    runners = {kind: waits for kind in (JobKind.VIDEO, JobKind.SERIES, JobKind.REVISE, JobKind.RESUME)}
    app = create_app(settings=settings, runners=runners)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test",
                                     headers={"Authorization": "Bearer test-token"}) as http:
            http.app = app  # type: ignore[attr-defined]
            yield http
        let_go.set()


def _job(store, kind, status, *, parent=None, stopped=False, **more) -> Job:
    job = Job(id=f"job_{len(store.all()) + 1:016x}", kind=kind, status=status, parent_job_id=parent, stopped=stopped,
              request={"prompt": "a long video", "options": {"profile": "youtube", "duration_seconds": 180}}, **more)
    if status == JobStatus.COMPLETED:
        job.result = {"video": {"name": "video.mp4"}}
    store.add(job)
    return job


async def test_a_finished_chaptered_video_can_be_revised_and_so_can_the_resume_that_finished_it(series_client):
    store = series_client.app.state.store
    video = _job(store, JobKind.SERIES, JobStatus.COMPLETED)
    answer = await series_client.post(f"/v1/jobs/{video.id}/revise", json={"feedback": "Make step two shorter."})
    assert answer.status_code == 202 and answer.json()["kind"] == "revise" and answer.json()["parent_job_id"] == video.id

    stopped = _job(store, JobKind.SERIES, JobStatus.CANCELLED, stopped=True,
                   error=JobError(code="chapter_failed", message="Chapter 2 could not be made.", retryable=True))
    finished = _job(store, JobKind.RESUME, JobStatus.COMPLETED, parent=stopped.id)
    assert (await series_client.post(f"/v1/jobs/{finished.id}/revise", json={"feedback": "Brighter."})).status_code == 202
    # A resume of an ordinary video job is as it was: not revisable.
    plain = _job(store, JobKind.VIDEO, JobStatus.CANCELLED, stopped=True)
    plain_resume = _job(store, JobKind.RESUME, JobStatus.COMPLETED, parent=plain.id)
    refused = await series_client.post(f"/v1/jobs/{plain_resume.id}/revise", json={"feedback": "Brighter."})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_revisable"
    # And an unfinished one is not, whatever it is.
    assert (await series_client.post(f"/v1/jobs/{stopped.id}/revise", json={"feedback": "Brighter."})).status_code == 409


async def test_a_chaptered_video_that_stopped_itself_can_be_resumed(series_client):
    store = series_client.app.state.store
    stopped = _job(store, JobKind.SERIES, JobStatus.CANCELLED, stopped=True,
                   error=JobError(code="budget_reached", message="The budget was used up.", retryable=True))
    answer = await series_client.post(f"/v1/jobs/{stopped.id}/resume", json={"options": {"max_budget_usd": 250}})
    assert answer.status_code == 202 and answer.json()["kind"] == "resume"
    failed = _job(store, JobKind.SERIES, JobStatus.FAILED)
    assert (await series_client.post(f"/v1/jobs/{failed.id}/resume", json={})).status_code == 409


async def test_a_running_chaptered_video_can_be_stopped_and_its_budget_changed(series_client):
    created = await series_client.post("/v1/videos", json={
        "prompt": "a long video", "options": {"profile": "youtube", "duration_seconds": 1800, "max_budget_usd": 300}})
    assert created.status_code == 202 and created.json()["kind"] == "series"
    job_id = created.json()["id"]
    raised = await series_client.post(f"/v1/jobs/{job_id}/budget", json={"max_budget_usd": 450})
    assert raised.status_code == 200
    assert (await series_client.post(f"/v1/jobs/{job_id}/budget", json={"max_budget_usd": 501})).status_code == 422
    stopped = await series_client.post(f"/v1/jobs/{job_id}/stop")
    assert stopped.status_code == 200
    for _ in range(200):
        data = (await series_client.get(f"/v1/jobs/{job_id}")).json()
        if data["status"] == "cancelled":
            break
        await asyncio.sleep(0.01)
    assert data["status"] == "cancelled" and data["stopped"] is True


async def test_a_video_longer_than_half_an_hour_is_refused(series_client):
    refused = await series_client.post("/v1/videos", json={
        "prompt": "a long video", "options": {"profile": "youtube", "duration_seconds": 1801}})
    assert refused.status_code == 422


async def test_a_chaptered_videos_job_lists_its_chapters(series_client):
    app = series_client.app
    store, settings = app.state.store, app.state.settings
    video = _job(store, JobKind.SERIES, JobStatus.RUNNING)
    made = _job(store, JobKind.VIDEO, JobStatus.COMPLETED, parent=video.id, progress=100, stage="done")
    being_made = _job(store, JobKind.VIDEO, JobStatus.RUNNING, parent=video.id, progress=40, stage="talking shots")
    state = settings.projects_dir / video.id / S._STATE
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({
        "outline": [{"index": 1, "title": "The hook", "seconds": 61.2}, {"index": 2, "title": "Step one", "seconds": 58.0},
                    {"index": 3, "title": "The close", "seconds": 55.5}],
        "chapters": {"1": {"job_id": made.id, "owner": video.id}, "2": {"job_id": being_made.id, "owner": video.id}}}),
        encoding="utf-8")
    data = (await series_client.get(f"/v1/jobs/{video.id}")).json()
    assert [(c["index"], c["title"], c["status"], c["stage"], c["progress"]) for c in data["chapters"]] == [
        (1, "The hook", "completed", "done", 100), (2, "Step one", "running", "talking shots", 40),
        (3, "The close", "waiting", None, 0)]
    # An ordinary video job has no such list (a chapter's own job is one).
    assert "chapters" not in (await series_client.get(f"/v1/jobs/{made.id}")).json()
