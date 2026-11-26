"""Takes in local GPU mode: made on the gateway (FalClone), sent inline, free, at its own clip lengths;
the composite and the lip fix refused. tests/tools/test_fal_avatar.py keeps the fal behaviour."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from tools import fal_gateway
from tools.avatar.fal_avatar import FalAvatar

GATEWAY = "http://host.docker.internal:8765"
ROUTE = "minimax/h3/image-to-video"


def _response(*, json_data=None, content=b"", status_code=200, text=""):
    response = MagicMock()
    response.json.return_value = json_data
    response.content = content
    response.status_code = status_code
    response.text = text
    response.headers = {}
    response.raise_for_status.return_value = None
    return response


@pytest.fixture()
def take(monkeypatch, tmp_path):
    """A FalAvatar in local GPU mode with the local media steps stubbed (no ffmpeg needed). Its
    ``set`` changes the line's length and the length of the clip the gateway is taken to return."""
    monkeypatch.setenv("FAL_KEY", "fal-test-key")
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    tool = FalAvatar()
    tool._POLL_INTERVAL_SECONDS = 0
    state = {"audio": 4.133, "clip": 124 / 24}
    monkeypatch.setattr(FalAvatar, "_audio_peak", staticmethod(lambda path: 0.8))
    monkeypatch.setattr(FalAvatar, "_probe_duration", staticmethod(lambda path: state["audio"]))
    monkeypatch.setattr(FalAvatar, "_clip_seconds", staticmethod(lambda path: state["clip"]))
    tool.mux, tool.pads = [], []
    monkeypatch.setattr(FalAvatar, "_mux_audio", staticmethod(
        lambda video, audio, dst, trim_seconds=None, speed=None:
        tool.mux.append((trim_seconds, speed)) or dst.write_bytes(video.read_bytes()) or dst))
    monkeypatch.setattr(FalAvatar, "_pad_audio", staticmethod(
        lambda src, dst, seconds: (tool.pads.append(round(seconds, 3)), dst.write_bytes(b"RIFF-padded"), dst)[-1]))

    def no_upload(path, key):
        raise AssertionError(f"a local take uploaded {path}")

    monkeypatch.setattr(FalAvatar, "_upload", staticmethod(no_upload))
    tool.set = state.update
    tool.audio = tmp_path / "line.wav"
    tool.audio.write_bytes(b"RIFF-line")
    tool.face = tmp_path / "face.png"
    tool.face.write_bytes(b"\x89PNG-face")
    tool.out = tmp_path / "take_A.mp4"
    return tool


def _gateway_replies(request_id="rid-local"):
    post = _response(json_data={"request_id": request_id, "status_url": "http://127.0.0.1:8765/ignored"})
    gets = iter([
        _response(json_data={"status": "IN_QUEUE", "queue_position": 1}),
        _response(json_data={"status": "COMPLETED"}),
        _response(json_data={"video": {"url": f"http://127.0.0.1:8765/files/outputs/{request_id}/plate.mp4"}}),
        _response(content=b"local-plate-mp4"),
    ])
    return post, gets


def test_a_native_take_is_made_on_the_gateway_inline_and_free(take):
    post, gets = _gateway_replies()
    with patch("requests.post", return_value=post) as mock_post, \
            patch("requests.get", side_effect=lambda *a, **k: next(gets)) as mock_get:
        result = take.execute({"image_path": str(take.face), "audio_path": str(take.audio),
                               "output_path": str(take.out), "resolution": "480P"})

    assert result.success is True, result.error
    assert mock_post.call_args.args == (f"{GATEWAY}/{ROUTE}",)
    body = mock_post.call_args.kwargs["json"]
    assert body["image_url"].startswith("data:image/png;base64,")
    assert len(body["reference_audio_urls"]) == 1 and body["reference_audio_urls"][0].startswith("data:audio/")
    assert "target_audio_url" not in body
    # A 4.13 s line: fal would be asked for 4 s, the gateway makes nothing under 5.
    assert (body["duration"], body["resolution"], body["performance_mode"]) == (5, "480P", "turbo")
    assert body["enable_prompt_expansion"] is False
    assert take.pads == [round(124 / 24, 3)]  # the voice padded to the gateway's own 5 s clip
    assert "fal-test-key" not in json.dumps(mock_post.call_args.kwargs["headers"])
    # It is followed at the gateway, and its file is read through our address for it.
    urls = [call.args[0] for call in mock_get.call_args_list]
    assert urls == [f"{GATEWAY}/{ROUTE}/requests/rid-local/status"] * 2 + [
        f"{GATEWAY}/{ROUTE}/requests/rid-local", f"{GATEWAY}/files/outputs/rid-local/plate.mp4"]
    assert take.out.read_bytes() == b"local-plate-mp4"
    assert take.mux == [(4.133, None)]  # trimmed to the line, at its own pace
    assert result.cost_usd == 0.0
    assert result.data["provider"] == "local GPU" and result.data["cost_status"] == "free"
    assert result.data["request_ids"] == [] and result.data["local_request_ids"] == ["rid-local"]
    job = result.data["resume_job"]
    assert job["gateway"] == "local" and job["audio_url"] is None and "plate_audio_url" not in job
    assert "base64" not in json.dumps(job)  # the director's record holds no inline media


def test_a_six_second_take_uses_the_gateways_six_second_clip(take):
    """FalClone's 6 s clip is 141 frames (5.875 s); fal's is 158 (6.58 s). Padded to fal's, the voice
    would be acted slower than it sounds."""
    take.set(audio=5.6, clip=141 / 24)
    post, gets = _gateway_replies()
    with patch("requests.post", return_value=post) as mock_post, \
            patch("requests.get", side_effect=lambda *a, **k: next(gets)):
        result = take.execute({"image_path": str(take.face), "audio_path": str(take.audio),
                               "output_path": str(take.out)})

    assert result.success is True, result.error
    assert mock_post.call_args.kwargs["json"]["duration"] == 6
    assert take.pads == [5.875] and take.mux == [(5.6, None)]
    assert "plate_fit" not in result.data["resume_job"]


def test_a_take_that_is_still_on_the_gpu_is_resumed_there_not_made_again(take, monkeypatch):
    monkeypatch.setattr(fal_gateway, "wait_for", lambda job, interval: (_ for _ in ()).throw(
        TimeoutError("the local GPU has not finished this yet; resume the existing job, do not make it again")))
    post, _ = _gateway_replies()
    with patch("requests.post", return_value=post):
        first = take.execute({"image_path": str(take.face), "audio_path": str(take.audio),
                              "output_path": str(take.out)})
    assert first.success is False and first.error.startswith("local GPU take failed")
    assert "resume the existing job" in first.error
    job = first.data["resume_job"]
    assert job["stage"] == "plate" and job["gateway"] == "local"
    assert job["status_url"] == f"{GATEWAY}/{ROUTE}/requests/rid-local/status"
    assert take.uses_local_gpu({"resume_job": job})

    monkeypatch.undo()
    monkeypatch.setenv("FAL_KEY", "fal-test-key")
    monkeypatch.setenv(fal_gateway.URL_ENV, GATEWAY)
    gets = iter([_response(json_data={"status": "COMPLETED"}),
                 _response(json_data={"video": {"url": "http://127.0.0.1:8765/files/outputs/rid-local/plate.mp4"}}),
                 _response(content=b"local-plate-mp4")])
    monkeypatch.setattr(FalAvatar, "_mux_audio", staticmethod(
        lambda video, audio, dst, trim_seconds=None, speed=None: dst.write_bytes(video.read_bytes()) or dst))
    monkeypatch.setattr(FalAvatar, "_clip_seconds", staticmethod(lambda path: 124 / 24))
    monkeypatch.setattr(FalAvatar, "_audio_peak", staticmethod(lambda path: 0.8))
    with patch("requests.post") as mock_post, patch("requests.get", side_effect=lambda *a, **k: next(gets)):
        again = take.execute({"resume_job": job, "output_path": str(take.out)})
    assert again.success is True, again.error
    assert mock_post.call_count == 0 and again.cost_usd == 0.0


def test_a_gateway_that_does_not_answer_is_named_and_no_other_tool_is_suggested(take):
    import requests

    with patch("requests.post", side_effect=requests.ConnectionError("refused")):
        result = take.execute({"image_path": str(take.face), "audio_path": str(take.audio),
                               "output_path": str(take.out)})
    assert result.success is False
    assert "Start FalClone" in result.error and "do not switch to another tool" in result.error


@pytest.mark.parametrize("inputs", [
    {"model": "h3max-acting"},
    {"video_url": "https://media.example/take.mp4"},
    {"video_path": "take.mp4"},
])
def test_the_composite_and_the_lip_fix_are_refused_before_anything_is_spent(take, inputs):
    with patch("requests.post") as mock_post, patch("requests.get") as mock_get:
        result = take.execute({"image_path": str(take.face), "audio_path": str(take.audio),
                               "output_path": str(take.out), **inputs})
    assert result.success is False and "not available on the local GPU" in result.error
    assert "h3max-turbo" in result.error
    assert mock_post.call_count == 0 and mock_get.call_count == 0


def test_which_calls_wait_for_the_gpu_and_what_they_cost(take, monkeypatch):
    assert take.uses_local_gpu({"audio_path": "a.wav", "image_path": "f.png"})
    assert take.uses_local_gpu({"audio_path": "a.wav", "image_path": "f.png", "model": "h3max"})
    for other in ({"model": "h3max-acting"}, {"model": "kling-v2-standard"}, {"video_url": "https://x/v.mp4"},
                  {"resume_job": {"tool": "fal_avatar", "mode": "native", "stage": "plate"}}):
        assert not take.uses_local_gpu({"audio_path": "a.wav", **other})
    # Free, and no audio length is needed to say so.
    assert take.estimate_cost({"image_path": "f.png", "audio_path": "missing.wav"}) == 0.0
    # The single-pass avatars still go to fal at fal's price.
    assert take.estimate_cost({"model": "kling-v2-standard", "audio_duration_seconds": 4}) == round(0.0562 * 4, 4)
    monkeypatch.delenv(fal_gateway.URL_ENV)
    assert not take.uses_local_gpu({"audio_path": "a.wav", "image_path": "f.png"})
    assert take.estimate_cost({"audio_duration_seconds": 4}) == round(0.04 * 4, 4)


def test_the_gateways_lengths_for_a_line():
    for line, asked in [(1.0, 5), (4.133, 5), (5.0, 5), (5.1, 6), (5.6, 6), (5.8, 7), (7.1, 7), (14.5, 15)]:
        assert FalAvatar._plate_seconds(line, local=True) == asked
        assert FalAvatar._clip_frames(asked, local=True) / 24 >= line + FalAvatar._PLATE_TAIL_SECONDS - 1e-6
    # fal's own lengths are untouched.
    assert FalAvatar._plate_seconds(4.133) == 4 and FalAvatar._clip_frames(6) == 158
