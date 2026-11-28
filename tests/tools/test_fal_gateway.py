"""Local GPU mode: the fal-compatible gateway on our own GPU (FalClone), and that with its setting
unset nothing changes."""

from __future__ import annotations

import base64
import json
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from tools import fal_gateway as gw

GATEWAY = "http://host.docker.internal:8765"
TURBO_I2V = "minimax/h3-max-turbo/image-to-video"


def _response(json_data=None, status_code=200, text="", content=b"", content_type=None):
    response = MagicMock()
    response.json.return_value = json_data
    response.status_code = status_code
    response.text = text
    response.content = content
    response.headers = {"content-type": content_type} if content_type else {}
    response.raise_for_status.return_value = None
    return response


@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv(gw.URL_ENV, GATEWAY)
    return GATEWAY


# -- off: today's behaviour ---------------------------------------------------------------------------
def test_unset_there_is_no_local_route_and_every_check_answers_as_before():
    assert not gw.enabled()
    assert all(gw.local_route(endpoint) is None for endpoint in gw.ROUTES)
    assert not gw.is_gateway_link("http://host.docker.internal:8765/files/a.mp4")
    assert gw.localize_link("http://127.0.0.1:8765/files/a.mp4") == "http://127.0.0.1:8765/files/a.mp4"
    assert gw.job_link_ok("https://queue.fal.run/x/requests/1/status", local=False)
    assert not gw.job_link_ok("https://evil.example/x", local=False)
    assert not gw.job_link_ok("http://queue.fal.run/x", local=False)
    assert not gw.uses_local_gpu(type("T", (), {"uses_local_gpu": lambda self, i: True})(), {})
    assert gw.box_settings() == {} and gw.startup_report() == []


# -- routes -------------------------------------------------------------------------------------------
def test_h3_max_routes_go_to_the_gateways_h3_and_nothing_else_does(local):
    assert gw.local_route(TURBO_I2V) == "minimax/h3/image-to-video"
    assert gw.local_route("minimax/h3-max/image-to-video") == "minimax/h3/image-to-video"
    assert gw.local_route("minimax/h3-max-turbo/text-to-video") == "minimax/h3/text-to-video"
    assert gw.local_route("minimax/h3-max/text-to-video") == "minimax/h3/text-to-video"
    assert gw.local_route("minimax/h3-max/reference-to-video") == "minimax/h3/reference-to-video"
    for endpoint in ("minimax/h3-max/lip-sync/video-to-video", "fal-ai/lyria2", "fal-ai/kling-video/ai-avatar/v2/pro",
                     "topaz/upscale/image/generative", "", None):
        assert gw.local_route(endpoint) is None


@pytest.mark.parametrize("value", ["host.docker.internal:8765", "ftp://host:8765", "http://host:8765/api",
                                   "http://host:8765?x=1", "http://:8765", "http://host:port"])
def test_a_gateway_address_that_is_not_plain_http_is_refused(monkeypatch, value):
    monkeypatch.setenv(gw.URL_ENV, value)
    with pytest.raises(gw.GatewayError):
        gw.base_url()
    assert not gw.is_gateway_link(value)


def test_the_address_may_end_with_a_slash(monkeypatch):
    monkeypatch.setenv(gw.URL_ENV, GATEWAY + "/")
    assert gw.base_url() == GATEWAY and gw.submit_url(TURBO_I2V) == f"{GATEWAY}/minimax/h3/image-to-video"


# -- links --------------------------------------------------------------------------------------------
def test_only_the_exact_gateway_address_is_the_gateways(local):
    assert gw.is_gateway_link(f"{GATEWAY}/files/outputs/a.mp4")
    assert gw.is_gateway_link("HTTP://Host.Docker.Internal:8765/x")
    for other in ("https://host.docker.internal:8765/x", "http://host.docker.internal:8766/x",
                  "http://host.docker.internal/x", "http://127.0.0.1:8765/x", "http://evil.example:8765/x"):
        assert not gw.is_gateway_link(other)


def test_the_gateways_own_name_for_itself_is_read_through_our_address(local):
    assert gw.localize_link("http://127.0.0.1:8765/files/outputs/a.mp4?x=1") == f"{GATEWAY}/files/outputs/a.mp4?x=1"
    assert gw.localize_link("http://localhost:8765/files/a.mp4") == f"{GATEWAY}/files/a.mp4"
    # Another port on this machine, or anyone else's link, stays what it is.
    assert gw.localize_link("http://127.0.0.1:8080/v1/jobs") == "http://127.0.0.1:8080/v1/jobs"
    assert gw.localize_link("https://v3.fal.media/a.mp4") == "https://v3.fal.media/a.mp4"
    nested = gw.localize({"video": {"url": "http://127.0.0.1:8765/files/v.mp4"}, "seed": 4,
                          "images": [{"url": "http://127.0.0.1:8765/files/i.png"}]})
    assert nested == {"video": {"url": f"{GATEWAY}/files/v.mp4"}, "seed": 4,
                      "images": [{"url": f"{GATEWAY}/files/i.png"}]}


def test_a_local_jobs_links_must_be_the_gateways_and_a_fal_jobs_fals(local):
    assert gw.job_link_ok(f"{GATEWAY}/minimax/h3/image-to-video/requests/r1/status", local=True)
    assert not gw.job_link_ok("https://queue.fal.run/x/requests/r1/status", local=True)
    assert not gw.job_link_ok(f"{GATEWAY}/x", local=False)
    assert gw.job_link_ok("https://queue.fal.run/x/requests/r1/status", local=False)


def test_request_links_are_built_from_our_address_and_a_clean_request_id(local):
    assert gw.status_url(TURBO_I2V, "ab-12") == f"{GATEWAY}/minimax/h3/image-to-video/requests/ab-12/status"
    assert gw.result_url(TURBO_I2V, "ab-12") == f"{GATEWAY}/minimax/h3/image-to-video/requests/ab-12"
    for bad in ("", "../x", "a/b", "a b", None):
        with pytest.raises(gw.GatewayError):
            gw.status_url(TURBO_I2V, bad)
    with pytest.raises(gw.GatewayError):
        gw.submit_url("fal-ai/lyria2")


# -- settings -----------------------------------------------------------------------------------------
def test_the_settings_and_their_defaults(local, monkeypatch):
    assert (gw.mode(), gw.slots(), gw.wait_seconds()) == ("turbo", 1, 90 * 60)
    monkeypatch.setenv(gw.MODE_ENV, "FAST")
    monkeypatch.setenv(gw.SLOTS_ENV, "2")
    monkeypatch.setenv(gw.WAIT_ENV, "30")
    assert (gw.mode(), gw.slots(), gw.wait_seconds()) == ("fast", 2, 30 * 60)
    monkeypatch.setenv(gw.SLOTS_ENV, "none")
    monkeypatch.setenv(gw.WAIT_ENV, "soon")
    assert (gw.slots(), gw.wait_seconds()) == (1, 90 * 60)
    monkeypatch.setenv(gw.MODE_ENV, "ludicrous")
    with pytest.raises(gw.GatewayError):
        gw.mode()


def test_the_gateway_gets_its_own_key_and_never_the_fal_key(local, monkeypatch):
    monkeypatch.setenv("FAL_KEY", "fal-secret")
    assert gw.headers() == {"Content-Type": "application/json"}
    monkeypatch.setenv(gw.KEY_ENV, "local-secret")
    assert gw.headers()["Authorization"] == "Key local-secret"
    assert "fal-secret" not in str(gw.headers())


def test_a_directors_box_gets_the_settings_but_not_the_key(local, monkeypatch):
    monkeypatch.setenv(gw.KEY_ENV, "local-secret")
    monkeypatch.setenv(gw.MODE_ENV, "turbo")
    assert gw.box_settings() == {gw.URL_ENV: GATEWAY, gw.MODE_ENV: "turbo"}


# -- lengths ------------------------------------------------------------------------------------------
def test_the_gateways_clip_lengths():
    """FalClone's table: the same clips as fal's for every whole second but 6, none under 5 s."""
    assert gw.clip_frames(6) == 141 and gw.clip_frames(7) == 175 and gw.clip_frames(15) == 362
    for asked, seconds in [(0.92, 5), (2, 5), (4, 5), (5, 5), (5.01, 6), (5.5, 6), (6, 6), (14.2, 15), (30, 15), (None, 5)]:
        assert gw.seconds_for(asked) == seconds
    assert gw.clip_frames(3) == 124  # asked for under 5 s: the 5 s clip


# -- requests -----------------------------------------------------------------------------------------
def test_a_take_request_in_the_gateways_fields(local):
    body = gw.translate(TURBO_I2V, {
        "prompt": "talks into the camera", "image_url": "data:image/png;base64,AAA",
        "target_audio_url": "data:audio/x-wav;base64,BBB", "duration": 4, "resolution": "480P",
        "prompt_expansion_mode": "disabled", "sync_mode": False, "seed": None})
    assert body == {"prompt": "talks into the camera", "image_url": "data:image/png;base64,AAA",
                    "reference_audio_urls": ["data:audio/x-wav;base64,BBB"], "duration": 5,
                    "resolution": "480P", "enable_prompt_expansion": False, "performance_mode": "turbo"}


def test_a_clip_request_in_the_gateways_fields(local, monkeypatch):
    monkeypatch.setenv(gw.MODE_ENV, "fast")
    body = gw.translate("minimax/h3-max/text-to-video", {
        "prompt": "a city at night", "aspect_ratio": "9:16", "duration": 3.4, "prompt_expansion_mode": "balanced",
        "enable_safety_checker": True, "seed": 7})
    assert body == {"prompt": "a city at night", "aspect_ratio": "9:16", "duration": 5,
                    "enable_prompt_expansion": True, "enable_safety_checker": True, "seed": 7,
                    "resolution": "768P", "performance_mode": "fast"}
    # fal's 1080P is the gateway's largest real size; the reference route has no 8-step mode there.
    assert gw.translate(TURBO_I2V, {"prompt": "x", "resolution": "1080P"})["resolution"] == "768P"
    ref = gw.translate("minimax/h3-max/reference-to-video",
                       {"prompt": "x", "reference_image_urls": ["https://a.example/1.png"], "aspect_ratio": "16:9"})
    assert ref["performance_mode"] == "turbo" and ref["reference_image_urls"] == ["https://a.example/1.png"]


@pytest.mark.parametrize("endpoint,payload,field", [
    ("minimax/h3-max/reference-to-video", {"prompt": "x", "middle_image_url": "https://a/1.png"}, "middle_image_url"),
    ("minimax/h3-max/reference-to-video", {"prompt": "x", "image_url": "https://a/1.png"}, "image_url"),
    ("minimax/h3-max-turbo/text-to-video", {"prompt": "x", "target_audio_url": "https://a/1.wav"}, "target_audio_url"),
    (TURBO_I2V, {"prompt": "x", "aspect_ratio": "16:9"}, "aspect_ratio"),
    (TURBO_I2V, {"prompt": "x", "num_images": 2}, "num_images"),
])
def test_a_field_the_gateway_lacks_is_refused_before_anything_is_sent(local, endpoint, payload, field):
    with pytest.raises(gw.GatewayError, match=field):
        gw.translate(endpoint, payload)


def test_a_link_to_the_gateways_own_files_is_sent_inline(local):
    clip = _response(content=b"\x00mp4", content_type="video/mp4")
    with patch("requests.get", return_value=clip) as get:
        body = gw.translate(TURBO_I2V, {"prompt": "x", "image_url": f"{GATEWAY}/files/outputs/a.png",
                                        "end_image_url": "https://a.example/b.png"})
    assert get.call_args.args == (f"{GATEWAY}/files/outputs/a.png",)
    assert body["image_url"] == "data:video/mp4;base64,AG1wNA=="
    assert body["end_image_url"] == "https://a.example/b.png"  # a public link stays a link


# -- the job's frame ----------------------------------------------------------------------------------
GREEN = (0, 160, 0)


def _picture(width, height, *, first=0, last=0, wide_bands=True, fmt="PNG"):
    """An inline picture, green, with a red band of ``first`` rows (or columns) at its start and a
    blue one of ``last`` at its end: exactly what a cut to the frame should take away."""
    image = Image.new("RGB", (width, height), GREEN)
    if wide_bands:  # along the top and the bottom
        image.paste((255, 0, 0), (0, 0, width, first))
        image.paste((0, 0, 255), (0, height - last, width, height))
    else:  # along the sides
        image.paste((255, 0, 0), (0, 0, first, height))
        image.paste((0, 0, 255), (width - last, 0, width, height))
    out = BytesIO()
    image.save(out, format=fmt)
    return f"data:image/{fmt.lower()};base64,{base64.b64encode(out.getvalue()).decode('ascii')}"


def _opened(uri):
    header, _, encoded = uri.partition(",")
    image = Image.open(BytesIO(base64.b64decode(encoded)))
    image.load()
    return header, image


@pytest.fixture()
def job(tmp_path, monkeypatch):
    """A job of the given recipe, as a take or clip call in its box sees it."""
    def make(profile):
        (tmp_path / ".job.json").write_text(json.dumps({"profile": profile, "resolution": "768p"}),
                                            encoding="utf-8")
        monkeypatch.setenv("OPENMONTAGE_PROJECT_DIR", str(tmp_path))
    return make


def test_a_wide_jobs_picture_is_cut_to_its_16_9_frame_before_it_is_sent(local, job):
    """A 3:2 picture came back 4:3 and lost a quarter of its height in the edit. Cut to the frame
    first, keeping its middle, the gateway makes the clip in the frame's own shape."""
    job("youtube")
    body = gw.translate(TURBO_I2V, {"prompt": "x", "image_url": _picture(300, 200, first=15, last=16),
                                    "end_image_url": _picture(300, 200, first=15, last=16, fmt="JPEG")})
    header, image = _opened(body["image_url"])
    assert header == "data:image/png;base64" and image.size == (300, 169)
    assert image.getcolors() == [(300 * 169, GREEN)]  # exactly the bands went
    header, image = _opened(body["end_image_url"])
    assert header == "data:image/jpeg;base64" and image.size == (300, 169)


def test_a_vertical_jobs_picture_is_cut_to_its_9_16_frame(local, job):
    job("tiktok")
    body = gw.translate(TURBO_I2V, {"prompt": "x", "image_url": _picture(200, 300, first=15, last=16,
                                                                         wide_bands=False)})
    header, image = _opened(body["image_url"])
    assert image.size == (169, 300) and image.getcolors() == [(169 * 300, GREEN)]


@pytest.mark.parametrize("profile,value", [
    ("youtube", _picture(200, 200)),                        # square
    ("youtube", _picture(200, 300)),                        # lies the other way
    ("youtube", _picture(320, 180)),                        # already the frame's shape
    ("ugc-ad", _picture(300, 200)),                         # lies the other way for a vertical frame
    ("youtube", "https://a.example/b.png"),                 # not inline: the gateway reads it as before
    ("youtube", "data:image/png;base64,AAA"),               # cannot be read
    (None, _picture(300, 200)),                             # no job: today's behaviour
])
def test_a_picture_that_is_not_cut_goes_exactly_as_it_was(local, job, monkeypatch, tmp_path, profile, value):
    if profile:
        job(profile)
    else:
        monkeypatch.delenv("OPENMONTAGE_PROJECT_DIR", raising=False)
        monkeypatch.chdir(tmp_path)
    assert gw.translate(TURBO_I2V, {"prompt": "x", "image_url": value})["image_url"] == value


def test_a_clip_without_a_picture_is_asked_for_the_jobs_frame(local, job):
    job("youtube")
    t2v = "minimax/h3-max-turbo/text-to-video"
    assert gw.translate(t2v, {"prompt": "x"})["aspect_ratio"] == "16:9"
    assert gw.translate(t2v, {"prompt": "x", "aspect_ratio": "1:1"})["aspect_ratio"] == "1:1"  # asked: kept
    ref = gw.translate("minimax/h3-max/reference-to-video", {"prompt": "x", "reference_image_urls": []})
    assert ref["aspect_ratio"] == "16:9"
    assert "aspect_ratio" not in gw.translate(TURBO_I2V, {"prompt": "x"})  # its picture gives the shape
    job("ugc-ad")
    assert gw.translate(t2v, {"prompt": "x"})["aspect_ratio"] == "9:16"


def test_submit_sends_the_translated_request_and_keeps_links_built_from_our_address(local):
    answer = _response({"request_id": "rid-1", "status_url": "http://127.0.0.1:8765/elsewhere"})
    with patch("requests.post", return_value=answer) as post:
        job = gw.submit(TURBO_I2V, {"prompt": "x", "duration": 6, "prompt_expansion_mode": "disabled"})
    assert post.call_args.args == (f"{GATEWAY}/minimax/h3/image-to-video",)
    assert post.call_args.kwargs["json"] == {"prompt": "x", "duration": 6, "enable_prompt_expansion": False,
                                             "resolution": "768P", "performance_mode": "turbo"}
    assert job == {"request_id": "rid-1", "gateway": "local", "gateway_route": "minimax/h3/image-to-video",
                   "status_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/rid-1/status",
                   "response_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/rid-1"}


def test_a_gateway_that_does_not_answer_says_so_by_name(local):
    import requests

    with patch("requests.post", side_effect=requests.ConnectionError("refused")):
        with pytest.raises(gw.GatewayUnreachable, match="Start FalClone"):
            gw.submit(TURBO_I2V, {"prompt": "x"})
    with patch("requests.post", return_value=_response(status_code=422, text='{"detail":"duration"}')):
        with pytest.raises(RuntimeError, match="refused the request \\(422\\)"):
            gw.submit(TURBO_I2V, {"prompt": "x"})


def _job():
    return {"status_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/r1/status",
            "response_url": f"{GATEWAY}/minimax/h3/image-to-video/requests/r1"}


def test_wait_for_follows_the_job_and_reads_its_result_through_our_address(local):
    replies = iter([_response({"status": "IN_QUEUE", "queue_position": 2}), _response({"status": "IN_PROGRESS"}),
                    _response({"status": "COMPLETED"}),
                    _response({"video": {"url": "http://127.0.0.1:8765/files/outputs/r1/clip.mp4"}})])
    with patch("requests.get", side_effect=lambda *a, **k: next(replies)) as get:
        result = gw.wait_for(_job(), interval=0)
    assert result == {"video": {"url": f"{GATEWAY}/files/outputs/r1/clip.mp4"}}
    assert get.call_count == 4


def test_a_failed_job_says_why_and_a_slow_one_is_resumed_not_remade(local, monkeypatch):
    failed = iter([_response({"status": "COMPLETED", "error": "out of memory"}),
                   _response(status_code=422, text='{"detail":"CUDA out of memory"}')])
    with patch("requests.get", side_effect=lambda *a, **k: next(failed)):
        with pytest.raises(RuntimeError, match="CUDA out of memory"):
            gw.wait_for(_job(), interval=0)
    monkeypatch.setenv(gw.WAIT_ENV, "1")
    clock = iter([0.0, 30.0, 61.0])
    monkeypatch.setattr(gw.time, "monotonic", lambda: next(clock))
    with patch("requests.get", return_value=_response({"status": "IN_PROGRESS"})):
        with pytest.raises(TimeoutError, match="resume the existing job"):
            gw.wait_for(_job(), interval=0)


def test_a_slow_answer_is_asked_again_and_only_a_silent_gateway_is_down(local, monkeypatch):
    import requests

    monkeypatch.setattr(gw.time, "sleep", lambda seconds: None)
    replies = iter([requests.Timeout("slow"), requests.ConnectionError("busy"), _response({"status": "IN_PROGRESS"}),
                    requests.Timeout("slow"), _response({"status": "COMPLETED"}),
                    requests.Timeout("slow"), _response({"video": {"url": "http://127.0.0.1:8765/files/outputs/r1/c.mp4"}})])

    def answer(*args, **kwargs):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    with patch("requests.get", side_effect=answer) as get:
        result = gw.wait_for(_job(), interval=0)
    assert result == {"video": {"url": f"{GATEWAY}/files/outputs/r1/c.mp4"}}
    assert get.call_count == 7
    with patch("requests.get", side_effect=requests.ConnectionError("refused")) as get:
        with pytest.raises(gw.GatewayUnreachable, match="resume the existing job"):
            gw.wait_for(_job(), interval=0)
    assert get.call_count == gw.POLL_MISSES + 1


def test_a_local_job_is_followed_only_at_the_gateway(local, monkeypatch):
    with pytest.raises(ValueError, match="Invalid local gateway job URL"):
        gw.wait_for({"status_url": "https://queue.fal.run/x/requests/r1/status",
                     "response_url": f"{GATEWAY}/x/requests/r1"}, interval=0)
    monkeypatch.delenv(gw.URL_ENV)
    with pytest.raises(gw.GatewayError, match="not set up now"):
        gw.wait_for(_job(), interval=0)


# -- start-up -----------------------------------------------------------------------------------------
def test_start_up_says_what_it_found_and_what_is_too_short(local, monkeypatch):
    settings = type("S", (), {"agent_concurrency": 10, "agent_wall_time_minutes": 45})()
    with patch("requests.get", side_effect=OSError("down")):
        report = dict((message.split(":")[0], level) for level, message in gw.startup_report(settings))
    assert report["local GPU mode"] == "info"
    assert any(level == "warning" for level in report.values())
    messages = " ".join(message for _, message in gw.startup_report(settings))
    assert "AGENT_CONCURRENCY is 10" in messages and "AGENT_BASH_TIMEOUT_MINUTES" in messages
    assert "AGENT_WALL_TIME_MINUTES is 45" in messages
    monkeypatch.setenv("AGENT_BASH_TIMEOUT_MINUTES", "240")
    settings = type("S", (), {"agent_concurrency": 1, "agent_wall_time_minutes": 240})()
    with patch("requests.get", return_value=_response({"ready": True})):
        report = gw.startup_report(settings)
    assert [level for level, _ in report] == ["info", "info"]
    monkeypatch.setenv(gw.URL_ENV, "nonsense")
    assert gw.startup_report(settings)[0][0] == "error"
