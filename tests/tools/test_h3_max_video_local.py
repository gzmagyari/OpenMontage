"""Clips in local GPU mode: made on the gateway (FalClone), free, followed there for as long as a
generation takes; every other fal route unchanged. tests/tools/test_h3_max_video_pricing.py keeps
the fal behaviour."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import tools.fal_media as fal_media
from tools import fal_gateway
from tools.provider_jobs import download
from tools.video.h3_max_video import H3MaxVideo
from tools.video.wan_fal_video import WanFalVideo

GATEWAY = "http://host.docker.internal:8765"
ROUTE = "minimax/h3/image-to-video"


def _response(json_data=None, content=b"", status_code=200):
    response = MagicMock()
    response.json.return_value = json_data
    response.content = content
    response.status_code = status_code
    response.text = ""
    response.headers = {}
    response.raise_for_status.return_value = None
    return response


@pytest.fixture()
def local(monkeypatch):
    monkeypatch.setenv("FAL_KEY", "fal-test-key")
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    monkeypatch.setattr("tools.analysis.audio_probe.probe_duration", lambda path: 5.17)
    return GATEWAY


def test_a_clip_is_made_on_the_gateway_and_is_free(local, tmp_path):
    still = tmp_path / "still.png"
    still.write_bytes(b"\x89PNG-still")
    gets = iter([_response({"status": "IN_PROGRESS"}), _response({"status": "COMPLETED"}),
                 _response({"video": {"url": "http://127.0.0.1:8765/files/outputs/c1/clip.mp4"}}),
                 _response(content=b"local-clip")])
    with patch("requests.post", return_value=_response({"request_id": "c1"})) as post, \
            patch("requests.get", side_effect=lambda *a, **k: next(gets)) as get:
        result = H3MaxVideo().execute({"prompt": "steam rises from the cup", "image_path": str(still),
                                       "duration": 3, "resolution": "480P", "poll_timeout": 1, "poll_interval": 0.01,
                                       "output_path": str(tmp_path / "cup.mp4")})

    assert result.success, result.error
    assert post.call_args.args == (f"{GATEWAY}/{ROUTE}",)
    body = post.call_args.kwargs["json"]
    assert body["image_url"].startswith("data:image/png;base64,")
    assert (body["duration"], body["resolution"], body["performance_mode"]) == (5, "480P", "turbo")
    assert body["enable_prompt_expansion"] is True  # fal's default "balanced"
    assert "fal-test-key" not in str(post.call_args.kwargs["headers"])
    assert [c.args[0] for c in get.call_args_list][-1] == f"{GATEWAY}/files/outputs/c1/clip.mp4"
    assert (tmp_path / "cup.mp4").read_bytes() == b"local-clip"
    assert result.cost_usd == 0.0 and result.data["cost_status"] == "free"
    assert result.data["provider"] == "local GPU" and result.data["request_ids"] == []
    assert result.data["local_request_ids"] == ["c1"]
    assert result.data["provider_result"]["video"]["url"] == f"{GATEWAY}/files/outputs/c1/clip.mp4"
    job = result.data["resume_job"]
    assert job["gateway"] == "local" and job["status_url"] == f"{GATEWAY}/{ROUTE}/requests/c1/status"


def test_a_local_clip_is_quoted_free_and_waits_for_the_gpu(local):
    tool = H3MaxVideo()
    clip = {"prompt": "pour", "image_path": "still.png"}
    assert tool.estimate_cost(clip) == 0.0 and tool.estimate_cost({**clip, "model": "h3-max"}) == 0.0
    assert tool.uses_local_gpu(clip) and tool.uses_local_gpu({"prompt": "a kettle boils"})
    assert tool.uses_local_gpu({"resume_job": {"gateway": "local"}})
    assert not tool.uses_local_gpu({"resume_job": {"request_id": "r1"}})
    assert tool.get_info()["model_catalog"]["h3-max-turbo"]["usd_per_output_second"] == {
        "text_to_video": 0.0, "image_to_video": 0.0}


def test_a_route_the_gateway_lacks_is_refused_before_anything_is_sent(local):
    with patch("requests.post") as post:
        result = H3MaxVideo().execute({"prompt": "pour", "operation": "reference_to_video",
                                       "image_url": "https://x/first.png"})
    assert result.success is False and "image_url" in result.error and post.call_count == 0


def test_every_other_fal_route_is_untouched_in_local_mode(local, monkeypatch):
    tool = WanFalVideo()
    assert not tool.uses_local_gpu({"prompt": "Clouds"})
    requests = []

    def request_json(method, url, **kwargs):
        requests.append((method, url))
        return {"request_id": "w1", "status_url": "https://queue.fal.run/s", "response_url": "https://queue.fal.run/r",
                "video": {"url": "https://v3b.fal.media/w.mp4"}}

    monkeypatch.setattr(fal_media, "request_json", request_json)
    monkeypatch.setattr(fal_media, "poll", lambda *a, **k: None)
    monkeypatch.setattr(fal_media, "download", lambda url, path: str(path))
    result = tool.execute({"prompt": "Clouds", "output_path": "w.mp4"})
    assert result.success, result.error
    assert requests[0][1].startswith("https://queue.fal.run/") and result.data["request_ids"] == ["w1"]


def test_unset_an_h3_clip_still_goes_to_fal(monkeypatch):
    monkeypatch.setenv("FAL_KEY", "fal-test-key")
    tool = H3MaxVideo()
    assert not tool.uses_local_gpu({"prompt": "pour", "image_path": "still.png"})
    assert tool.estimate_cost({"prompt": "pour", "image_path": "still.png"}) == pytest.approx(0.04 * 5)


def test_plain_http_files_are_taken_only_from_the_gateway(local, tmp_path):
    with patch("requests.get", return_value=_response(content=b"ok")):
        assert download(f"{GATEWAY}/files/outputs/a.mp4", tmp_path / "a.mp4") == str(tmp_path / "a.mp4")
        for refused in ("http://127.0.0.1:8765/files/a.mp4", "http://host.docker.internal:8080/a.mp4",
                        "http://media.example/a.mp4"):
            with pytest.raises(ValueError, match="HTTPS"):
                download(refused, tmp_path / "b.mp4")
        assert download("https://v3.fal.media/a.mp4", tmp_path / "c.mp4") == str(tmp_path / "c.mp4")


def test_unset_plain_http_is_refused_as_before(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="HTTPS"):
        download(f"{GATEWAY}/files/outputs/a.mp4", tmp_path / "a.mp4")
