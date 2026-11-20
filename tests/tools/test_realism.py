"""Enhanced realism (options.realism): PhotoRealify's pass on every photo openai_image makes.

The pass is the same two calls PhotoRealify makes (MultiSaaS apps/upscale/backend/handler.py):
an OpenAI image edit with the level's prompt, then fal's Topaz generative upscale (Wonder 3.5,
2x). These tests pin the recipe, the rounds and fallbacks, the billing, the job option, the
desk's five-at-a-time gate, and the reduced copies the video models are sent.
"""

from __future__ import annotations

import base64
import json
import sys
import types
from pathlib import Path

import pytest

from tools.graphics import realism as R

INF = float("inf")


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(float(seconds), 0.001)


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr(R, "_clock", fake)
    return fake


def _png(path: Path, size=(1536, 1024), alpha=False) -> Path:
    from PIL import Image

    Image.new("RGBA" if alpha else "RGB", size, (120, 90, 60, 255) if alpha else (120, 90, 60)).save(path)
    return path


def _job(tmp_path: Path, realism: str) -> Path:
    (tmp_path / ".job.json").write_text(json.dumps({"profile": "youtube", "resolution": "480p", "realism": realism}),
                                        encoding="utf-8")
    return tmp_path


# -- the recipe is PhotoRealify's ----------------------------------------------------------
def test_the_recipe_is_photorealifys_own():
    assert R.REALISM_MODEL == "gpt-image-2.5-sunburst"  # the owner's choice, 2026-11-20
    assert (R.REALISM_QUALITY, R.REALISM_SIZE) == ("high", "auto")
    assert R.REALISM_PROMPTS == {
        "basic": "make the image realistic",
        "high": "make this image ultra realistic",
        "extreme": "make this image hyper realistic, with ultra-detailed natural textures, realistic lighting "
                   "and shadows, 4k photo quality",
    }
    assert (R.UPSCALE_ENDPOINT, R.UPSCALE_MODEL, R.UPSCALE_FACTOR) == ("topaz/upscale/image/generative",
                                                                       "Wonder 3.5", 2.0)
    assert R.UPSCALE_SETTINGS == {"crop_to_fill": False, "face_enhancement": True, "face_enhancement_strength": 0.8}
    assert R.PASS_QUOTE_USD == pytest.approx(0.15)


def test_the_edit_call_sends_photorealifys_settings(tmp_path, monkeypatch):
    seen = {}

    class _Images:
        def edit(self, **kwargs):
            seen.update(kwargs, image=kwargs["image"].read())
            return types.SimpleNamespace(
                data=[types.SimpleNamespace(b64_json=base64.b64encode(b"REAL").decode())],
                usage=types.SimpleNamespace(model_dump=lambda: {"input_tokens": 1000, "output_tokens": 1400,
                                                               "input_tokens_details": {"image_tokens": 900,
                                                                                        "text_tokens": 100}}))

    class _Client:
        def __init__(self, *a, **k):
            seen["client"] = k
            self.images = _Images()

    fake = types.ModuleType("openai")
    fake.OpenAI = _Client
    monkeypatch.setitem(sys.modules, "openai", fake)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    picture = _png(tmp_path / "portrait.png")
    data, usage = R._edit_once(picture, "extreme", "png", 300)

    assert data == b"REAL" and usage["output_tokens"] == 1400
    assert seen["model"] == "gpt-image-2.5-sunburst" and seen["prompt"] == R.REALISM_PROMPTS["extreme"]
    assert (seen["quality"], seen["size"], seen["output_format"]) == ("high", "auto", "png")
    assert seen["image"] == picture.read_bytes() and seen["client"]["max_retries"] == 0


class _FakeFal:
    """fal's queue for the upscaler: one script per request sent (statuses by age, then the result)."""

    def __init__(self, clock, scripts, size=(3072, 2048)):
        self.clock, self.scripts, self.size = clock, list(scripts), size
        self.sent, self.payloads, self.cancelled, self.sent_at = [], [], [], {}

    def post(self, url, json=None, headers=None, timeout=None):
        assert url == "https://queue.fal.run/topaz/upscale/image/generative"
        request_id = f"up{len(self.sent) + 1}"
        self.sent.append(request_id)
        self.payloads.append(json)
        self.sent_at[request_id] = self.clock.now
        base = f"https://queue.fal.run/topaz/upscale/requests/{request_id}"
        return types.SimpleNamespace(status_code=200, json=lambda: {
            "request_id": request_id, "status_url": base + "/status", "response_url": base,
            "cancel_url": base + "/cancel"})

    def get(self, url, headers=None, timeout=None):
        if url.startswith("https://cdn.example/"):
            return types.SimpleNamespace(status_code=200, content=b"BIG", raise_for_status=lambda: None)
        request_id = url.split("/requests/")[1].split("/")[0]
        timeline = self.scripts[int(request_id[2:]) - 1]
        if url.endswith("/status"):
            age = self.clock.now - self.sent_at[request_id]
            status = next(s for until, s in timeline if age < until)
            return types.SimpleNamespace(status_code=200, json=lambda: {"status": status})
        width, height = self.size
        return types.SimpleNamespace(status_code=200, text="", json=lambda: {
            "image": {"url": f"https://cdn.example/{request_id}.png", "width": width, "height": height}})

    def put(self, url, headers=None, timeout=None):
        self.cancelled.append(url)
        return types.SimpleNamespace(status_code=202)


def _with_fal(monkeypatch, fal):
    fake = types.ModuleType("requests")
    fake.post, fake.get, fake.put = fal.post, fal.get, fal.put
    monkeypatch.setitem(sys.modules, "requests", fake)
    monkeypatch.setenv("FAL_KEY", "test-fal")


def test_the_upscale_call_sends_photorealifys_payload(tmp_path, monkeypatch, clock):
    fal = _FakeFal(clock, [[(1, "IN_QUEUE"), (12, "IN_PROGRESS"), (INF, "COMPLETED")]])
    _with_fal(monkeypatch, fal)
    picture = _png(tmp_path / "scene.png")
    data, request_id, megapixels = R._upscale_once(picture, "png", 300, [])

    assert (data, request_id) == (b"BIG", "up1") and megapixels == pytest.approx(6.29, abs=0.01)
    payload = fal.payloads[0]
    assert payload["image_url"].startswith("data:image/png;base64,")
    assert base64.b64decode(payload["image_url"].split(",", 1)[1]) == picture.read_bytes()
    assert {k: v for k, v in payload.items() if k != "image_url"} == {
        "model": "Wonder 3.5", "upscale_factor": 2.0, "output_format": "png", "crop_to_fill": False,
        "face_enhancement": True, "face_enhancement_strength": 0.8}


def test_a_stuck_upscale_is_cancelled_and_sent_again(tmp_path, monkeypatch, clock):
    """The music hang of 2026-11-19 taught it: a request still running far past its normal time is
    given up, cancelled, and sent again."""
    stuck = [(1, "IN_QUEUE"), (INF, "IN_PROGRESS")]
    normal = [(1, "IN_QUEUE"), (15, "IN_PROGRESS"), (INF, "COMPLETED")]
    fal = _FakeFal(clock, [stuck, normal])
    _with_fal(monkeypatch, fal)
    monkeypatch.setattr(R, "_edit_once", lambda path, level, fmt, left: (path.read_bytes(), None))
    picture = _png(tmp_path / "scene.png")
    outcome = R.realify(picture, "extreme")

    assert outcome.applied and outcome.upscaled and outcome.note is None
    assert outcome.fal_request_ids == ["up2"] and outcome.abandoned_request_ids == ["up1"]
    assert fal.cancelled == ["https://queue.fal.run/topaz/upscale/requests/up1/cancel"]
    assert picture.read_bytes() == b"BIG"


# -- the pass: both steps, rounds, and what is kept when a step fails -------------------------
def test_the_pass_replaces_the_picture_and_keeps_the_original_for_the_operator(tmp_path, monkeypatch, clock):
    picture = _png(tmp_path / "portrait.png")
    original = picture.read_bytes()
    monkeypatch.setattr(R, "_edit_once", lambda path, level, fmt, left: (
        b"REALISTIC", {"input_tokens": 1000, "output_tokens": 1400,
                       "input_tokens_details": {"image_tokens": 900, "text_tokens": 100}}))
    monkeypatch.setattr(R, "_upscale_once", lambda path, fmt, left, abandoned: (b"ENLARGED", "up1", 6.29))
    outcome = R.realify(picture, "extreme")

    assert picture.read_bytes() == b"ENLARGED"
    assert (tmp_path / ".realism_raw" / "portrait.png").read_bytes() == original
    assert outcome.applied and outcome.upscaled and outcome.level == "extreme"
    # The edit at the usage OpenAI reported, the upscale at one started 8 MP block.
    assert outcome.edit_usd == pytest.approx((100 * 5 + 900 * 8 + 1400 * 30) / 1_000_000)
    assert outcome.upscale_usd == pytest.approx(0.08)
    assert outcome.cost_usd == pytest.approx(outcome.edit_usd + 0.08)
    assert outcome.fal_request_ids == ["up1"] and outcome.note is None


def test_a_refused_edit_is_tried_three_times_then_the_picture_is_kept(tmp_path, monkeypatch, clock):
    picture = _png(tmp_path / "scene.png")
    original = picture.read_bytes()
    calls = []

    def refused(path, level, fmt, left):
        calls.append(left)
        raise R._Again("refused by the safety system")

    monkeypatch.setattr(R, "_edit_once", refused)
    outcome = R.realify(picture, "extreme")

    assert len(calls) == 3 and not outcome.applied and outcome.cost_usd == 0
    assert picture.read_bytes() == original
    assert "kept as generated" in outcome.note and "round 3: refused by the safety system" in outcome.note


def test_a_wrong_key_is_not_tried_again(tmp_path, monkeypatch, clock):
    calls = []

    def wrong(path, level, fmt, left):
        calls.append(1)
        raise R._Final("HTTP 401: invalid key")

    monkeypatch.setattr(R, "_edit_once", wrong)
    outcome = R.realify(_png(tmp_path / "scene.png"), "high")
    assert calls == [1] and not outcome.applied and "HTTP 401" in outcome.note


def test_a_failed_upscale_keeps_the_realistic_picture(tmp_path, monkeypatch, clock):
    picture = _png(tmp_path / "scene.png")
    monkeypatch.setattr(R, "_edit_once", lambda path, level, fmt, left: (b"REALISTIC", None))

    def down(path, fmt, left, abandoned):
        raise R._Again("fal answered 503 when it was sent")

    monkeypatch.setattr(R, "_upscale_once", down)
    outcome = R.realify(picture, "extreme")

    assert outcome.applied and not outcome.upscaled
    assert picture.read_bytes() == b"REALISTIC"
    assert outcome.cost_usd == pytest.approx(R.EDIT_QUOTE_USD)  # no usage reported: PhotoRealify's allowance
    assert "made realistic but not enlarged" in outcome.note


def test_the_whole_pass_ends_inside_its_deadline(tmp_path, monkeypatch, clock):
    """An image call must return inside an agent's 10-minute command."""
    def slow(path, level, fmt, left):
        clock.now += min(R.EDIT_TIMEOUT_SECONDS, left)  # the client times out at the time left
        raise R._Again("no answer (APITimeoutError)")

    monkeypatch.setattr(R, "_edit_once", slow)
    start = clock.now
    outcome = R.realify(_png(tmp_path / "scene.png"), "extreme")
    assert not outcome.applied and clock.now - start <= R.DEADLINE_SECONDS


def test_openai_errors_are_sorted_into_retry_and_stop():
    class _Err(Exception):
        def __init__(self, status, text=""):
            super().__init__(text)
            self.status_code = status

    assert isinstance(R._openai_verdict(TimeoutError()), R._Again)
    assert isinstance(R._openai_verdict(_Err(429)), R._Again)
    assert isinstance(R._openai_verdict(_Err(500)), R._Again)
    assert isinstance(R._openai_verdict(_Err(400, "Your request was rejected by the safety system")), R._Again)
    assert isinstance(R._openai_verdict(_Err(400, "moderation_blocked")), R._Again)
    assert isinstance(R._openai_verdict(_Err(400, "Invalid image file")), R._Final)
    assert isinstance(R._openai_verdict(_Err(401, "Incorrect API key")), R._Final)


# -- who gets it: the job's option, per call -------------------------------------------------
def test_the_job_option_decides_and_a_call_can_opt_out(tmp_path, monkeypatch):
    from tools.job_options import job_realism, project_scope

    monkeypatch.delenv("OPENMONTAGE_PROJECT_DIR", raising=False)
    off, on = tmp_path / "off", tmp_path / "on"
    off.mkdir(), on.mkdir()
    _job(off, "off"), _job(on, "extreme")
    with project_scope(on):
        assert job_realism() == "extreme"
        assert R.wants_realism({"prompt": "a kitchen"}) == "extreme"
        assert R.wants_realism({"prompt": "an app screen", "realism": False}) is None
        assert R.wants_realism({"prompt": "a cut-out", "background": "transparent"}) is None
    with project_scope(off):
        assert job_realism() is None and R.wants_realism({"prompt": "a kitchen"}) is None
    monkeypatch.setenv("OPENMONTAGE_PROJECT_DIR", str(on))  # inside the job's box
    assert R.wants_realism({"prompt": "a kitchen"}) == "extreme"


# -- the image tool runs it and bills it ----------------------------------------------------
@pytest.fixture
def image_tool(tmp_path, monkeypatch):
    class _Images:
        def generate(self, **kwargs):
            return types.SimpleNamespace(
                data=[types.SimpleNamespace(b64_json=base64.b64encode(b"GENERATED").decode())],
                usage=types.SimpleNamespace(model_dump=lambda: {"input_tokens": 97, "output_tokens": 1372,
                                                               "input_tokens_details": {"image_tokens": 0,
                                                                                        "text_tokens": 97}}))

    fake = types.ModuleType("openai")
    fake.OpenAI = lambda *a, **k: types.SimpleNamespace(images=_Images())
    monkeypatch.setitem(sys.modules, "openai", fake)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENMONTAGE_PROJECT_DIR", str(tmp_path))
    from tools.graphics.openai_image import OpenAIImage

    return OpenAIImage()


def _call(tool, tmp_path, **extra):
    return tool.execute({"prompt": "a woman talking to camera", "model": "gpt-image-2.6-flare", "quality": "high",
                         "size": "1536x1024", "output_path": str(tmp_path / "portrait.png"), **extra})


def test_the_image_tool_runs_the_pass_and_bills_it(tmp_path, monkeypatch, image_tool):
    _job(tmp_path, "extreme")
    passed = []

    def fake_pass(paths, level):
        passed.append(([str(p) for p in paths], level))
        return [R.PassOutcome(path=str(paths[0]), level=level, applied=True, upscaled=True, cost_usd=0.13,
                              edit_usd=0.05, upscale_usd=0.08, fal_request_ids=["up1"])]

    monkeypatch.setattr(R, "realify_all", fake_pass)
    plain = (97 * 5 + 1372 * 30) / 1_000_000
    result = _call(image_tool, tmp_path)

    assert result.success and passed == [([str(tmp_path / "portrait.png")], "extreme")]
    assert result.cost_usd == pytest.approx(plain + 0.13)
    assert result.data["realism"]["level"] == "extreme"
    assert result.data["realism"]["model"] == "gpt-image-2.5-sunburst"
    assert result.data["realism"]["images"][0]["fal_request_ids"] == ["up1"]
    # The fal id is not the call's billing id: the line is OpenAI's, the upscale has a fixed price.
    assert "request_ids" not in result.data and "operator_note" not in result.data
    # The budget check sees the pass coming.
    quote = {"prompt": "x", "model": "gpt-image-2.6-flare", "quality": "high"}
    assert image_tool.estimate_cost(quote) == pytest.approx(0.06 + R.PASS_QUOTE_USD)
    assert image_tool.estimate_cost({**quote, "realism": False}) == pytest.approx(0.06)


def test_a_picture_kept_without_the_pass_is_named_for_the_operator(tmp_path, monkeypatch, image_tool):
    _job(tmp_path, "extreme")
    monkeypatch.setattr(R, "realify_all", lambda paths, level: [R.PassOutcome(
        path=str(paths[0]), level=level, note="portrait.png kept as generated, the realism step failed (x)")])
    result = _call(image_tool, tmp_path)
    assert result.success
    assert result.data["operator_note"] == ("openai_image realism pass: portrait.png kept as generated, the "
                                            "realism step failed (x)")


def test_without_the_option_nothing_changes(tmp_path, monkeypatch, image_tool):
    _job(tmp_path, "off")
    monkeypatch.setattr(R, "realify_all", lambda *a: pytest.fail("no pass was asked for"))
    result = _call(image_tool, tmp_path)
    assert result.success and "realism" not in result.data
    assert (tmp_path / "portrait.png").read_bytes() == b"GENERATED"
    _job(tmp_path, "extreme")
    graphic = _call(image_tool, tmp_path, realism=False)  # an app screen keeps its letters
    assert graphic.success and "realism" not in graphic.data


# -- the desk runs five at once per job -------------------------------------------------------
def test_the_desk_lets_five_realism_image_calls_run_at_once(tmp_path):
    from engine.sandbox.desk import REALISM_IMAGE_CALLS_AT_ONCE, ToolDesk

    _job(tmp_path, "extreme")
    desk = ToolDesk(socket_path=tmp_path / "d.sock", ledger_dir=tmp_path / "ledger", project_dir=tmp_path,
                    shared_tmp=tmp_path / "tmp", specs_dir=tmp_path / "specs", provider_env={},
                    log_path=tmp_path / "desk.log")
    assert REALISM_IMAGE_CALLS_AT_ONCE == 5 and desk._realism_gate._value == 5
    assert desk.realism_gated("openai_image", {"prompt": "a kitchen"})
    assert not desk.realism_gated("openai_image", {"prompt": "an app screen", "realism": False})
    assert not desk.realism_gated("fal_avatar", {"image_path": "x.png"})
    _job(tmp_path, "off")
    assert not desk.realism_gated("openai_image", {"prompt": "a kitchen"})


# -- the video models get a reduced copy of an enlarged picture --------------------------------
def test_an_enlarged_picture_goes_to_a_model_reduced(tmp_path):
    from PIL import Image

    from tools.media_inputs import model_ready_image

    big = _png(tmp_path / "portrait.png", size=(3072, 2048))
    ready = model_ready_image(big)
    assert ready != big and ready.suffix == ".jpg"
    with Image.open(ready) as image:
        assert image.size == (2048, 1365)
    cutout = model_ready_image(_png(tmp_path / "cutout.png", size=(3000, 3000), alpha=True))
    assert cutout.suffix == ".png"
    with Image.open(cutout) as image:
        assert image.mode == "RGBA" and image.size == (2048, 2048)
    small = _png(tmp_path / "small.png", size=(1536, 1024))
    assert model_ready_image(small) == small  # nothing changes for a picture without the pass
    assert model_ready_image(tmp_path / "missing.png") == tmp_path / "missing.png"


# -- the option on a video request ------------------------------------------------------------
def test_the_option_is_off_by_default_and_reaches_every_chapter():
    from api.schemas import VideoOptions
    from engine.agent.series import chapter_request

    assert VideoOptions().realism == "off"
    assert VideoOptions(profile="youtube", duration_seconds=120, realism="extreme").realism == "extreme"
    with pytest.raises(ValueError):
        VideoOptions(realism="max")
    parent = {"prompt": "p", "options": {"profile": "youtube", "duration_seconds": 120, "realism": "extreme"}}
    chapter = {"index": 1, "seconds": 60.0, "lines": []}
    assert chapter_request(parent, chapter, 3.0)["options"]["realism"] == "extreme"


def test_the_briefs_say_so_only_when_it_is_on():
    from pathlib import PurePosixPath

    from engine.agent.brief import build_brief, build_plan_brief

    def brief(**kw):
        return " ".join(build_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/p"),
                                    budget_usd=2.5, **kw).split())

    on = brief(profile="youtube", duration_seconds=60, realism="extreme")
    assert "ENHANCED REALISM is on for this video" in on
    assert "ask for all the pictures you need at once, before anything else" in on
    assert '`"realism": false`' in on
    assert "ENHANCED REALISM" not in brief(profile="youtube", duration_seconds=60)
    assert "ENHANCED REALISM" not in brief()  # the ad brief, byte for byte as before (fixture test)
    plan = " ".join(build_plan_brief(prompt="x", references=[], project_dir=PurePosixPath("/data/projects/p"),
                                     budget_usd=1.0, duration_seconds=120, chapter_seconds=60, chapters=2,
                                     realism="extreme").split())
    assert "the portrait comes back after PhotoRealify's realism pass (about a minute), so call it at the " \
           "same time as the voice of step 4" in plan
