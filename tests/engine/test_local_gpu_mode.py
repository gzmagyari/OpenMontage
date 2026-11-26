"""Local GPU mode in the engine: the one private address a tool call may name, the GPU line that
makes one thing at a time across every job, the drop of a stopped video's waiting calls, and the
director's limits. tools/fal_gateway.py is tested in tests/tools/test_fal_gateway.py."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.jobs.context import JobContext
from engine.jobs.limits import FifoLimiter, Limits
from engine.sandbox import desk as desk_module
from engine.sandbox import netcheck
from engine.sandbox.box import AgentBox
from lib import job_ledger
from tools import fal_gateway
from tools.base_tool import ToolRuntime

# An address literal, so that no test needs a name lookup: host.docker.internal is this from
# inside the engine's container.
GATEWAY = "http://192.168.65.254:8765"


@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    return GATEWAY


# -- the address rule -------------------------------------------------------------------------------
def test_the_gateway_is_the_one_private_address_a_tool_call_may_name(local):
    asyncio.run(netcheck.check_public_urls({"resume_job": {
        "status_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/r1/status",
        "response_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/r1"}}))
    for refused in ("http://192.168.65.254:8766/x", "https://192.168.65.254:8765/x", "http://192.168.65.254/x",
                    "http://127.0.0.1:8765/x", "http://127.0.0.1:8080/v1/jobs", "http://10.0.0.1/x.png"):
        with pytest.raises(netcheck.AddressRefused):
            asyncio.run(netcheck.check_public_urls({"image_url": refused}))


def test_unset_the_gateways_address_is_refused_like_any_private_one():
    with pytest.raises(netcheck.AddressRefused):
        asyncio.run(netcheck.check_public_urls({"video_url": f"{GATEWAY}/files/outputs/r1/clip.mp4"}))


# -- the GPU line -----------------------------------------------------------------------------------
class _GpuTake:
    name = "fake_take"
    provider = "fal.ai"
    runtime = ToolRuntime.API

    def estimate_cost(self, inputs):
        return 0.0

    def uses_local_gpu(self, inputs):
        return True


class _Picture:
    name = "fake_picture"
    provider = "openai"
    runtime = ToolRuntime.API

    def estimate_cost(self, inputs):
        return 0.04


def _desk(tmp_path, monkeypatch, name, line, log):
    """One video's desk. Its provider box only notes when a call starts and ends, and the limit it got."""
    tools = {"fake_take": _GpuTake(), "fake_picture": _Picture()}
    monkeypatch.setattr(desk_module, "_tool_registry", lambda: type("R", (), {"get": staticmethod(tools.get)})())
    folder = tmp_path / name
    folder.mkdir()
    desk = desk_module.ToolDesk(socket_path=folder / "desk.sock", ledger_dir=folder, project_dir=folder / "p",
                                shared_tmp=folder / "t", specs_dir=folder / "specs", provider_env={},
                                log_path=folder / "desk.log", gpu_place=(lambda: line.acquire()) if line else None)

    async def provider_box(tool, inputs, cwd, timeout=None):
        log.append(("start", inputs.get("output_path"), timeout))
        await asyncio.sleep(0.03)
        log.append(("end", inputs.get("output_path"), timeout))
        return {"success": True, "data": {}, "cost_usd": 0.0 if tool.name == "fake_take" else 0.04}

    monkeypatch.setattr(desk, "_in_provider_box", provider_box)
    job_ledger.write_budget(folder, 5.0)
    return desk


async def _one_after_another(*calls):
    """Start the calls in this order, a moment apart, and wait for them all."""
    tasks = []
    for desk, tool, output in calls:
        tasks.append(asyncio.ensure_future(desk._run({"tool": tool, "inputs": {"output_path": output}})))
        await asyncio.sleep(0.005)
    return await asyncio.gather(*tasks)


def test_the_engine_has_one_gpu_line_of_the_configured_size(monkeypatch):
    settings = SimpleNamespace(render_concurrency=1, max_active_jobs=20, agent_concurrency=10)
    assert Limits(settings).get("local_gpu").capacity == 1
    monkeypatch.setenv(fal_gateway.SLOTS_ENV, "2")
    assert Limits(settings).get("local_gpu").capacity == 2


def test_two_videos_calls_on_the_gpu_run_one_at_a_time_first_come_first_served(local, tmp_path, monkeypatch):
    line, log = FifoLimiter("local_gpu", 1), []
    first = _desk(tmp_path, monkeypatch, "a", line, log)
    second = _desk(tmp_path, monkeypatch, "b", line, log)
    answers = asyncio.run(_one_after_another((first, "fake_take", "a1.mp4"), (second, "fake_take", "b1.mp4"),
                                             (first, "fake_take", "a2.mp4")))
    assert all(answer["success"] for answer in answers)
    assert [(event, output) for event, output, _ in log] == [
        ("start", "a1.mp4"), ("end", "a1.mp4"), ("start", "b1.mp4"), ("end", "b1.mp4"),
        ("start", "a2.mp4"), ("end", "a2.mp4")]
    # From its place on, a call has one generation's wait and ten minutes; the wait in line is free.
    assert {limit for _, _, limit in log} == {fal_gateway.wait_seconds() + 600}


def test_a_call_that_does_not_reach_the_gpu_never_waits_for_it(local, tmp_path, monkeypatch):
    line, log = FifoLimiter("local_gpu", 1), []
    desk = _desk(tmp_path, monkeypatch, "a", line, log)
    asyncio.run(_one_after_another((desk, "fake_take", "t.mp4"), (desk, "fake_picture", "p.png")))
    events = [(event, output) for event, output, _ in log]
    assert events.index(("start", "p.png")) < events.index(("end", "t.mp4"))
    assert [limit for _, output, limit in log if output == "p.png"] == [None, None]  # the desk's own limit


def test_a_stopped_videos_calls_still_waiting_for_the_gpu_never_run(local, tmp_path, monkeypatch):
    line, log = FifoLimiter("local_gpu", 1), []
    other = _desk(tmp_path, monkeypatch, "other", line, log)
    stopped = _desk(tmp_path, monkeypatch, "stopped", line, log)

    async def scenario():
        running = asyncio.ensure_future(other._run({"tool": "fake_take", "inputs": {"output_path": "o.mp4"}}))
        await asyncio.sleep(0.005)
        waiting = asyncio.ensure_future(stopped._run({"tool": "fake_take", "inputs": {"output_path": "s.mp4"}}))
        await asyncio.sleep(0.005)
        await stopped.close()
        return await asyncio.gather(running, waiting)

    ran, dropped = asyncio.run(scenario())
    assert ran["success"] and not dropped["success"] and "was not run" in dropped["error"]
    assert [output for _, output, _ in log] == ["o.mp4", "o.mp4"]
    entries = job_ledger.read_entries(tmp_path / "stopped")
    assert [entry["event"] for entry in entries] == ["start", "finish"]
    assert entries[-1]["success"] is False and entries[-1]["cost_usd"] == 0.0
    assert line.stats() == {"capacity": 1, "active": 0, "waiting": 0}


def test_unset_a_desk_has_no_gpu_line_and_calls_run_as_before(tmp_path, monkeypatch):
    log = []
    desk = _desk(tmp_path, monkeypatch, "a", None, log)
    asyncio.run(_one_after_another((desk, "fake_take", "a.mp4"), (desk, "fake_take", "b.mp4")))
    events = [(event, output) for event, output, _ in log]
    assert events.index(("start", "b.mp4")) < events.index(("end", "a.mp4"))  # at the same time, as today
    assert {limit for _, _, limit in log} == {None}


def test_one_progress_note_covers_a_videos_calls_waiting_for_the_gpu():
    job = SimpleNamespace(stage_detail="making the takes")
    line = FifoLimiter("local_gpu", 1)
    ctx = JobContext(job, SimpleNamespace(save=lambda job, force=False: None), SimpleNamespace(get=lambda name: line),
                     settings=None)
    seen = []

    async def scenario():
        held, release = asyncio.Event(), asyncio.Event()

        async def another_video():
            async with line.acquire():
                held.set()
                await release.wait()

        holder = asyncio.ensure_future(another_video())
        await held.wait()

        async def call():
            async with ctx.place_in_line("local_gpu", "the local GPU"):
                seen.append(job.stage_detail)
                await asyncio.sleep(0.001)

        calls = [asyncio.ensure_future(call()) for _ in range(2)]
        await asyncio.sleep(0.01)
        waiting = job.stage_detail
        release.set()
        await asyncio.gather(holder, *calls)
        return waiting

    waiting = asyncio.run(scenario())
    assert waiting == "waiting for the local GPU slot (#1 in line, 2 calls of this video waiting)"
    assert seen[0] == "waiting for the local GPU slot (#1 in line)"  # the second still waits
    assert job.stage_detail == "making the takes"


def test_the_tool_api_puts_a_local_call_in_the_same_gpu_line(local, tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    from engine import runners
    from tools.base_tool import ToolResult
    from tools.tool_registry import registry

    class Take:
        name, provider = "fake_take", "fal.ai"

        def __init__(self, local_call):
            self.local_call = local_call

        def uses_local_gpu(self, inputs):
            return self.local_call

        def execute(self, inputs):
            return ToolResult(success=True, data={}, artifacts=[])

    taken = []

    @asynccontextmanager
    async def place(name, label):
        taken.append((name, label))
        yield

    ctx = SimpleNamespace(job=SimpleNamespace(request={"tool": "fake_take", "inputs": {}}), job_dir=tmp_path,
                          set_stage=lambda *a, **k: None, resource=place, place_in_line=place)
    monkeypatch.setattr(registry, "ensure_discovered", lambda: None)
    monkeypatch.setattr(runners, "_resolve_tool_inputs", lambda ctx, tool, inputs: inputs)
    for local_call, expected in ((True, [("tool", "tool fake_take"), ("local_gpu", "the local GPU")]),
                                 (False, [("tool", "tool fake_take")])):
        taken.clear()
        monkeypatch.setattr(registry, "get", lambda name, tool=Take(local_call): tool)
        assert asyncio.run(runners.run_tool(ctx))["tool"] == "fake_take"
        assert taken == expected


def test_the_directors_command_limit_is_todays_unless_the_deployment_sets_it(monkeypatch):
    from engine.agent.session import cli_switches

    assert (cli_switches()["BASH_DEFAULT_TIMEOUT_MS"], cli_switches()["BASH_MAX_TIMEOUT_MS"]) == (
        str(20 * 60 * 1000), str(30 * 60 * 1000))
    monkeypatch.setenv("AGENT_BASH_TIMEOUT_MINUTES", "240")
    assert (cli_switches()["BASH_DEFAULT_TIMEOUT_MS"], cli_switches()["BASH_MAX_TIMEOUT_MS"]) == (
        str(240 * 60 * 1000), str(240 * 60 * 1000))
    for nonsense in ("soon", "0", "-5"):
        monkeypatch.setenv("AGENT_BASH_TIMEOUT_MINUTES", nonsense)
        assert cli_switches()["BASH_MAX_TIMEOUT_MS"] == str(30 * 60 * 1000)


def test_the_box_waits_for_the_desk_as_long_as_the_directors_longest_command_and_five_minutes(monkeypatch):
    from engine.sandbox import client

    monkeypatch.delenv("BASH_MAX_TIMEOUT_MS", raising=False)
    assert client._timeout_seconds() == 35 * 60  # today's
    monkeypatch.setenv("BASH_MAX_TIMEOUT_MS", str(30 * 60 * 1000))
    assert client._timeout_seconds() == 35 * 60
    monkeypatch.setenv("BASH_MAX_TIMEOUT_MS", str(240 * 60 * 1000))
    assert client._timeout_seconds() == 245 * 60
    monkeypatch.setenv("BASH_MAX_TIMEOUT_MS", "nonsense")
    assert client._timeout_seconds() == 35 * 60


def test_a_jobs_desk_gets_a_gpu_place_only_in_local_mode(monkeypatch):
    from engine.agent import runner

    ctx = SimpleNamespace(place_in_line=lambda name, label: (name, label))
    assert runner._gpu_place(ctx) is None
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    assert runner._gpu_place(ctx)() == ("local_gpu", "the local GPU")


def test_a_directors_box_sees_local_modes_settings_but_never_its_key(tmp_path, monkeypatch):
    def box_env():
        return AgentBox(agent_dir=tmp_path / "agent", project_dir=tmp_path / "projects" / "job_1",
                        model="claude-haiku-5-5", claude_cap_usd=1.0, cli_switches={}, api_key="k")._box_env()

    assert not set(fal_gateway.SETTINGS) & set(box_env())
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    monkeypatch.setenv(fal_gateway.MODE_ENV, "turbo")
    monkeypatch.setenv(fal_gateway.KEY_ENV, "local-secret")
    env = box_env()
    assert env[fal_gateway.URL_ENV] == GATEWAY and env[fal_gateway.MODE_ENV] == "turbo"
    assert env[fal_gateway.KEY_ENV] == "held-by-the-desk" and "local-secret" not in env.values()
