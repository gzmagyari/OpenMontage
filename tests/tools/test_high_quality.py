"""A "high" quality job makes every take and every clip on the high-quality model; a normal one cannot.

The two tools the director calls switch by themselves (tools/avatar/fal_avatar.py,
tools/video/h3_max_video.py) and hand the call to tools/video/muse.py. fal is played by FakeQueue:
each request sent takes the next outcome it was given.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import requests
from PIL import Image

import tools.fal_media as fal_media
from tools.avatar.fal_avatar import FalAvatar
from tools.base_tool import ToolResult
from tools.job_options import high_quality, project_scope
from tools.video import muse
from tools.video.h3_max_video import H3MaxVideo

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")

TAKE = "meta/muse-video-2/reference-to-video"
SHOT = "meta/muse-video-2/image-to-video"
BUSY = (504, '{"detail":[{"msg":"Downstream service unavailable","type":"downstream_service_unavailable"}]}')
BLOCKED = (422, '{"detail":[{"loc":["body"],"msg":"The content could not be processed","type":"content_policy_violation"}]}')
INVALID = (422, '{"detail":[{"loc":["body","duration"],"msg":"Input should be a valid integer","type":"int_parsing"}]}')


class Answer:
    def __init__(self, code=200, body=None, text="", content=b""):
        self.status_code, self._body, self.content, self.headers = code, body, content, {}
        self.text = text or json.dumps(body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class FakeQueue:
    """fal's queue. An outcome is "ok", "stuck", "lost" (made, but its file cannot be fetched), or
    (code, text) for a request that ends in that answer."""

    def __init__(self):
        self.outcomes: list = ["ok"]
        self.sent: list[tuple[str, dict]] = []
        self.cancelled: list[str] = []
        self.uploads: list[str] = []
        self.clock = 0.0

    def post(self, url, headers=None, json=None, timeout=None):
        self.sent.append((url.removeprefix("https://queue.fal.run/"), json))
        base = f"https://queue.fal.run/x/requests/r{len(self.sent)}"
        return Answer(body={"request_id": f"r{len(self.sent)}", "status_url": f"{base}/status",
                            "response_url": base, "cancel_url": f"{base}/cancel"})

    def get(self, url, headers=None, timeout=None):
        number = int(url.split("/r")[-1].split("/")[0].split(".")[0])
        outcome = self.outcomes[min(number, len(self.outcomes)) - 1]
        if url.endswith("/status"):
            return Answer(body={"status": "IN_PROGRESS" if outcome == "stuck" else "COMPLETED"})
        if url.startswith("https://media.example/"):
            if outcome == "lost":
                raise requests.ConnectionError("gone")
            return Answer(content=b"mp4" * 900)
        if isinstance(outcome, tuple):
            return Answer(code=outcome[0], text=outcome[1])
        return Answer(body={"video": {"url": f"https://media.example/r{number}.mp4"}})

    def put(self, url, headers=None, timeout=None):
        self.cancelled.append(url)
        return Answer()

    def upload(self, path, key):
        self.uploads.append(Path(path).name)
        return f"https://up.example/{len(self.uploads)}{Path(path).suffix}"


@pytest.fixture()
def fal(monkeypatch):
    queue = FakeQueue()
    monkeypatch.setenv("FAL_KEY", "secret-key")
    for name in ("get", "post", "put"):
        monkeypatch.setattr(requests, name, getattr(queue, name))
    monkeypatch.setattr(FalAvatar, "_upload", staticmethod(queue.upload))

    def sleep(seconds):
        queue.clock += seconds

    monkeypatch.setattr(muse.time, "sleep", sleep)
    monkeypatch.setattr(muse.time, "monotonic", lambda: queue.clock)
    return queue


def _job(folder: Path, monkeypatch, **options) -> Path:
    (folder / ".job.json").write_text(json.dumps({"profile": "ugc-ad", "resolution": "768p", "realism": "off", **options}),
                                      encoding="utf-8")
    monkeypatch.setenv("OPENMONTAGE_PROJECT_DIR", str(folder))
    return folder


@pytest.fixture()
def high_job(tmp_path, monkeypatch):
    return _job(tmp_path, monkeypatch, quality="high")


@pytest.fixture()
def line(high_job, monkeypatch):
    """A prepared line of 4.93 s, its words in the kit's record, and the presenter's portrait."""
    audio = high_job / "assets" / "audio" / "voice_A1.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"wav")
    (high_job / "work" / "kit").mkdir(parents=True)
    (high_job / "work" / "kit" / "voice.json").write_text(json.dumps({"lines": [
        {"id": "A1", "text": '[warm] It\'s literally "three" steps.', "parts": [{"id": "A1", "audio": "assets/audio/voice_A1.wav", "words": []}]},
        {"id": "A2", "text": "One two. Three four.", "parts": [
            {"id": "A2_1", "audio": "assets/audio/voice_A2_1.wav", "words": [{"text": "One"}, {"text": "two."}]},
            {"id": "A2_2", "audio": "assets/audio/voice_A2_2.wav", "words": [{"text": "Three"}, {"text": "four."}]}]},
    ]}), encoding="utf-8")
    portrait = high_job / "portrait.png"
    Image.new("RGB", (1024, 1536), "tan").save(portrait)
    monkeypatch.setattr(FalAvatar, "_probe_duration", staticmethod(lambda path: 4.93))
    monkeypatch.setattr(FalAvatar, "_audio_peak", staticmethod(lambda path: 0.5))
    monkeypatch.setattr("tools.video._shared.probe_output", lambda path: {"duration_seconds": 4.93})
    muxed = []

    def mux(video, sound, dst, trim_seconds=None, speed=None, picture=None):
        muxed.append({"trim": trim_seconds, "speed": speed, "picture": picture, "audio": Path(sound).name})
        Path(dst).write_bytes(b"take")
        return Path(dst)

    monkeypatch.setattr(FalAvatar, "_mux_audio", staticmethod(mux))
    real_run = subprocess.run

    def run(command, *args, **kwargs):  # the silence put behind the line
        if command[0] == "ffmpeg" and str(command[-1]).endswith(".wav"):
            Path(command[-1]).write_bytes(b"padded")
            return subprocess.CompletedProcess(command, 0)
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(muse.subprocess, "run", run)
    return {"image_path": str(portrait), "audio_path": str(audio), "prompt": "She holds up three fingers.",
            "output_path": str(high_job / "assets" / "takes" / "A1.mp4"), "muxed": muxed}


def _take(line, **extra):
    return FalAvatar().execute({**{k: v for k, v in line.items() if k != "muxed"}, **extra})


# -- the job decides -----------------------------------------------------------------------
def test_only_a_job_that_asked_for_it_is_a_high_quality_one(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENMONTAGE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert not high_quality()  # no job at all
    for options, expected in (({}, False), ({"quality": "normal"}, False), ({"quality": "ultra"}, False), ({"quality": "high"}, True)):
        _job(tmp_path, monkeypatch, **options)
        assert high_quality() is expected


def test_a_normal_job_cannot_reach_the_model(tmp_path, monkeypatch):
    _job(tmp_path, monkeypatch, quality="normal")
    assert FalAvatar().estimate_cost({"audio_duration_seconds": 5}) == 0.2  # H3 Max Turbo
    assert H3MaxVideo().estimate_cost({"prompt": "pour", "image_path": "a.png", "duration": 5}) == 0.2
    for tool in (FalAvatar(), H3MaxVideo()):
        assert not [m for m in tool.input_schema["properties"]["model"]["enum"] if "muse" in m]
    with pytest.raises(ValueError):
        H3MaxVideo()._route({"prompt": "pour", "model": muse.MODEL})


def test_the_desk_quotes_the_job_it_is_pricing_for(tmp_path, monkeypatch):
    """The desk runs in the API process and serves many jobs: the price follows the job it names."""
    high, normal = tmp_path / "a", tmp_path / "b"
    for folder, quality in ((high, "high"), (normal, "normal")):
        folder.mkdir()
        _job(folder, monkeypatch, quality=quality)
    monkeypatch.delenv("OPENMONTAGE_PROJECT_DIR")
    for project, take, clip in ((high, 0.48, 0.32), (normal, 0.2, 0.08)):
        with project_scope(project):
            assert FalAvatar().estimate_cost({"audio_duration_seconds": 4.93}) == take
            assert H3MaxVideo().estimate_cost({"prompt": "pour", "image_path": "a.png", "duration": 2}) == clip


@pytest.mark.parametrize("seconds, clip, usd", [(0.8, 4, 0.32), (3.9, 4, 0.32), (3.95, 5, 0.40), (4.93, 6, 0.48), (14.5, 15, 1.20)])
def test_a_take_is_whole_seconds_with_room_after_the_last_word(seconds, clip, usd):
    assert muse.take_seconds(seconds) == clip
    assert muse.price(clip) == usd


# -- takes -------------------------------------------------------------------------------------
@pytest.mark.parametrize("model", [None, "h3max-turbo", "h3max", "h3max-acting", "kling-v2-pro"])
def test_every_take_is_made_on_the_model_whatever_the_call_names(line, fal, model):
    result = _take(line, **({"model": model} if model else {}))
    assert result.success, result.error
    assert [endpoint for endpoint, _ in fal.sent] == [TAKE]
    sent = fal.sent[0][1]
    assert {k: v for k, v in sent.items() if k != "prompt"} == {
        "reference_image_urls": ["https://up.example/1.jpg"], "reference_audio_urls": ["https://up.example/2.wav"],
        "duration": 6, "aspect_ratio": "9:16", "resolution": "720p"}
    said = sent["prompt"].splitlines()
    assert said[1] == "She holds up three fingers."
    assert said[2] == "0.0-4.9 s: the person from @Image1 says, \"It's literally 'three' steps.\""
    assert said[3].startswith("4.9-6.0 s: ")
    assert said[-1] == "Copy the audio from @Audio1 exactly without any changes."
    # The delivered take: cut to the line, the picture one frame later, the line's own recording.
    assert line["muxed"] == [{"trim": 4.93, "speed": None, "picture": muse.take_picture(), "audio": "voice_A1.wav"}]
    assert (result.data["model"], result.cost_usd, result.data["request_ids"]) == ("muse-video-2", 0.48, ["r1"])
    assert "operator_note" not in result.data and "abandoned_request_ids" not in result.data
    assert not list(Path(line["output_path"]).parent.glob(".*"))  # no working files left beside the take


def test_the_words_come_from_the_kits_record(line, high_job):
    audio = high_job / "assets" / "audio"
    assert muse.spoken_words(audio / "voice_A1.wav") == "It's literally \"three\" steps."
    assert muse.spoken_words(audio / "voice_A2_2.wav") == "Three four."  # a split line says only its part
    assert muse.spoken_words(audio / "voice_B9.wav") is None
    assert 'says every word of @Audio1' in muse.take_prompt("She talks.", None, 3.0, 4)


def test_the_lip_repair_is_refused_and_nothing_is_bought(line, fal):
    result = _take(line, video_path="take.mp4")
    assert not result.success and "make the take again" in result.error
    assert fal.sent == []


def test_a_request_that_fails_on_their_side_is_sent_again(line, fal):
    fal.outcomes = [BUSY, BUSY, "ok"]
    result = _take(line)
    assert result.success and len(fal.sent) == 3
    # Only the request that made the take has a bill; settlement needs one for every id it is given.
    assert result.data["request_ids"] == ["r3"] and result.data["abandoned_request_ids"] == ["r1", "r2"]
    assert result.cost_usd == 0.48
    assert "operator_note" not in result.data


def test_a_take_their_check_refuses_once_gets_a_second_chance_and_the_operator_hears_of_it(line, fal):
    fal.outcomes = [BLOCKED, "ok"]
    result = _take(line)
    assert result.success and result.data["request_ids"] == ["r2"]
    assert result.data["operator_note"] == "quality: A1.mp4 was refused by the model's content check and passed when sent again"


@pytest.mark.parametrize("outcomes, tries, why", [
    ([BLOCKED, BLOCKED], 2, "its content check refused it (422 The content could not be processed), 2 times"),
    ([INVALID], 1, "it was refused (422 Input should be a valid integer)"),
    ([BUSY, BLOCKED, BLOCKED], 3, "it failed on their side (504 Downstream service unavailable); its content check refused it")])
def test_a_take_it_will_not_make_is_made_on_the_full_h3_max(line, fal, monkeypatch, outcomes, tries, why):
    fal.outcomes, asked = outcomes, []

    def chain(self, inputs, api_key, resume=None):
        asked.append(inputs["model"])
        return ToolResult(success=True, data={"model": "h3max", "request_ids": ["h1"]}, cost_usd=0.4)

    monkeypatch.setattr(FalAvatar, "_run_chain", chain)
    result = _take(line)
    assert len(fal.sent) == tries and asked == ["h3max"]
    assert result.success and result.cost_usd == 0.4 and result.data["request_ids"] == ["h1"]
    assert result.data["abandoned_request_ids"] == [f"r{n + 1}" for n in range(tries)]
    note = result.data["operator_note"]
    assert note.startswith("quality: A1.mp4 was made on H3 Max instead: ") and why in note and "secret-key" not in note


def test_a_busy_model_is_asked_for_four_minutes_before_the_other_one_steps_in(line, fal, monkeypatch):
    """Their busy spells last a minute or two (two clips of the first real videos failed three times in a row
    and worked a minute later): three quick tries gave up on them, and the client paid for Quality and got less."""
    fal.outcomes, asked = [BUSY], []
    monkeypatch.setattr(FalAvatar, "_run_chain", lambda self, inputs, key, resume=None: asked.append(1) or ToolResult(success=True, data={}))
    result = _take(line)
    assert result.success and asked == [1] and len(fal.sent) >= 8
    assert 200 < fal.clock <= 260
    assert result.data["operator_note"] == ("quality: A1.mp4 was made on H3 Max instead: it failed on their side "
                                            f"(504 Downstream service unavailable), {len(fal.sent)} times")
    fal.outcomes, fal.sent, fal.clock = [BUSY] * 7 + ["ok"], [], 0.0
    assert _take(line).data["request_ids"] == ["r8"] and asked == [1], "a spell that ends in time costs nothing but the wait"


def test_a_take_that_never_comes_is_given_up_after_six_minutes(line, fal, monkeypatch):
    fal.outcomes = ["stuck"]
    monkeypatch.setattr(FalAvatar, "_run_chain", lambda self, inputs, key, resume=None: ToolResult(success=True, data={}))
    result = _take(line)
    assert result.success and "no clip within 6 minutes" in result.data["operator_note"]
    assert 360 <= fal.clock < 370 and len(fal.sent) == 1
    assert fal.cancelled == ["https://queue.fal.run/x/requests/r1/cancel"]


def test_a_take_that_was_made_and_lost_is_still_paid_for(line, fal):
    fal.outcomes = ["lost"]
    result = _take(line)
    assert not result.success and "could not be downloaded" in result.error
    assert result.cost_usd == 0.48 and result.data["request_ids"] == ["r1"] and len(fal.sent) == 1


# -- clips -------------------------------------------------------------------------------------
@pytest.fixture()
def still(high_job):
    path = high_job / "still.png"
    Image.new("RGB", (1024, 1536), "olive").save(path)
    return {"image_path": str(path), "prompt": "Steam rises from the cup.", "output_path": str(high_job / "clip.mp4")}


@pytest.mark.parametrize("extra, seconds", [({"duration": 6, "model": "h3-max-turbo"}, 6), ({"duration": 4.2, "model": "h3-max"}, 5),
                                            ({"provider_params": {"duration": 7, "prompt_expansion_mode": "disabled"}}, 7), ({}, 5)])
def test_a_clip_is_made_on_the_model_for_the_seconds_asked(still, fal, extra, seconds):
    inputs = {**still, **extra}
    result = H3MaxVideo().execute(inputs)
    assert result.success, result.error
    assert fal.sent == [(SHOT, {"prompt": "Steam rises from the cup. No speech.", "image_url": "https://up.example/1.jpg",
                                "duration": seconds, "aspect_ratio": "9:16", "resolution": "720p"})]
    assert result.cost_usd == H3MaxVideo().estimate_cost(inputs) == round(0.08 * seconds, 2)
    assert result.data["request_ids"] == ["r1"] and Path(result.data["output"]).is_file()
    assert ("note" in result.data) == (extra.get("duration") == 4.2)


def test_a_short_clip_is_four_seconds_and_says_so(still, fal):
    result = H3MaxVideo().execute({**still, "duration": 2})
    assert fal.sent[0][1]["duration"] == 4 and result.cost_usd == 0.32
    assert "asked for 2 s" in result.data["note"] and "runs 4 s" in result.data["note"]


def test_people_in_a_clip_stay_silent_unless_the_prompt_lets_them_talk(still, fal):
    H3MaxVideo().execute({**still, "prompt": 'The label reads "GLOW". A hand turns the jar.'})
    H3MaxVideo().execute({**still, "prompt": "A man in the crowd shouts hello."})
    assert fal.sent[0][1]["prompt"].endswith("turns the jar. No speech.")
    assert fal.sent[1][1]["prompt"] == "A man in the crowd shouts hello."


def test_a_clip_with_a_last_picture_names_both_frames(still, fal):
    result = H3MaxVideo().execute({**still, "end_image_url": "https://x.example/end.png"})
    assert result.success, result.error
    endpoint, sent = fal.sent[0]
    assert endpoint == TAKE and sent["reference_image_urls"] == ["https://up.example/1.jpg", "https://x.example/end.png"]
    assert sent["prompt"].startswith("The clip opens exactly on @Image1 as its very first frame and ends exactly on "
                                     "@Image2 as its very last frame.\nSteam rises")
    assert sent["aspect_ratio"] == "9:16"


def test_a_clip_from_words_alone_has_the_videos_shape(high_job, fal, monkeypatch):
    H3MaxVideo().execute({"prompt": "Rain on a window.", "output_path": str(high_job / "a.mp4")})
    _job(high_job, monkeypatch, quality="high", profile="youtube")
    H3MaxVideo().execute({"prompt": "Rain on a window.", "output_path": str(high_job / "b.mp4")})
    assert [(e, s["aspect_ratio"]) for e, s in fal.sent] == [("meta/muse-video-2/text-to-video", "9:16"), ("meta/muse-video-2/text-to-video", "16:9")]


def test_reference_pictures_are_called_the_way_this_model_calls_them(high_job, fal):
    result = H3MaxVideo().execute({"prompt": "Image 1 waves at Image 2.", "operation": "reference_to_video", "output_path": str(high_job / "a.mp4"),
                                   "reference_image_urls": ["https://x.example/a.png", "https://x.example/b.png"]})
    assert result.success, result.error
    assert fal.sent[0][0] == TAKE and fal.sent[0][1]["prompt"] == "@Image1 waves at @Image2. No speech."


@pytest.mark.parametrize("extra, outcomes, why, tries", [
    ({}, [BLOCKED, BLOCKED], "its content check refused it", 2),
    ({"operation": "reference_to_video", "reference_video_urls": ["https://x.example/a.mp4"]}, ["ok"], "a reference video, which this model does not take", 0)])
def test_a_clip_it_will_not_make_is_made_on_the_full_h3_max(still, fal, monkeypatch, extra, outcomes, why, tries):
    fal.outcomes, posted = outcomes, []

    def request_json(method, url, **kwargs):
        if method == "POST":
            posted.append(url)
            return {"request_id": "h1", "status_url": "https://queue.fal.run/s", "response_url": "https://queue.fal.run/r"}
        return {"video": {"url": "https://v3b.fal.media/clip.mp4"}}

    monkeypatch.setattr(fal_media, "request_json", request_json)
    monkeypatch.setattr(fal_media, "poll", lambda *args, **kwargs: None)
    monkeypatch.setattr(fal_media, "download", lambda url, path: str(path))
    result = H3MaxVideo().execute({**still, **extra, "model": "h3-max-turbo"} if not extra else {**still, **extra})
    assert result.success, result.error
    assert len(fal.sent) == tries and len(posted) == 1 and "/minimax/h3-max/" in posted[0]
    assert result.cost_usd == 0.4 and result.data["request_ids"] == ["h1"]  # 5 s at 768P: the same price a second
    assert result.data["operator_note"].startswith("quality: clip.mp4 was made on H3 Max instead: ") and why in result.data["operator_note"]


def test_a_wrong_request_costs_nothing(still, fal):
    result = H3MaxVideo().execute({**still, "duration": 99})
    assert not result.success and fal.sent == [] and not result.cost_usd


# -- pictures ----------------------------------------------------------------------------------
@pytest.mark.parametrize("size, shape", [((1024, 1536), "9:16"), ((1080, 1920), "9:16"), ((1200, 1600), "3:4"), ((1080, 1350), "3:4"),
                                         ((1024, 1024), "1:1"), ((1536, 1024), "4:3"), ((1920, 1080), "16:9")])
def test_the_shape_of_a_clip_in_an_upright_video(high_job, size, shape):
    assert muse.shape_for(*size) == shape


@pytest.mark.parametrize("size, shape", [((1536, 1024), "16:9"), ((1024, 1536), "3:4"), ((1024, 1024), "1:1")])
def test_the_shape_of_a_clip_in_a_wide_video(tmp_path, monkeypatch, size, shape):
    _job(tmp_path, monkeypatch, quality="high", profile="youtube")
    assert muse.shape_for(*size) == shape


def test_a_picture_is_cropped_around_its_middle(high_job):
    """What is cut away is what the finished 9:16 frame would not show either."""
    picture = Image.new("RGB", (1024, 1536), (200, 30, 30))
    picture.paste((30, 30, 200), (80, 0, 944, 1536))  # the 864 pixels in the middle are blue
    path = high_job / "p.png"
    picture.save(path)
    file, shape = muse.picture(path)
    with Image.open(file) as sent:
        assert (shape, sent.size, sent.format) == ("9:16", (1080, 1920), "JPEG")
        for x in (6, 540, 1073):
            red, _, blue = sent.getpixel((x, 900))
            assert blue > 150 and red < 80


def test_a_cut_out_is_put_on_white(high_job):
    path = high_job / "logo.png"
    Image.new("RGBA", (600, 600), (0, 0, 0, 0)).save(path)
    file, shape = muse.picture(path)
    with Image.open(file) as sent:
        assert shape == "1:1" and min(sent.getpixel((500, 500))) > 250


# -- the delivered file, with the real ffmpeg --------------------------------------------------------
def _frames(path: Path, size: int = 64) -> list[bytes]:
    """The brightness of every frame as it is stored, with no colour conversion on the way out."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    frame = size * size * 3 // 2
    return [raw[i:i + size * size] for i in range(0, len(raw), frame)]


def _colours(path: Path) -> list[str]:
    shown = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=color_range,color_space,color_transfer,color_primaries", "-of", "default=nw=1:nk=1", str(path)],
                           capture_output=True, text=True, check=True).stdout
    return shown.split()


@pytest.fixture()
def counted(tmp_path):
    """Two seconds at 24 frames a second, each frame a little brighter, labelled BT.601 as the model does."""
    path = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:r=24:d=2", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=2", "-vf", "geq=lum='20+N*4':cb=128:cr=128,setparams=range=tv:colorspace=smpte170m:"
                    "color_primaries=bt709:color_trc=bt709", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                   check=True)
    return path


@needs_ffmpeg
def test_a_takes_picture_is_held_back_one_frame_and_cut_to_its_line(counted, tmp_path):
    line = tmp_path / "line.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300:duration=1.5", str(line)], check=True)
    out = FalAvatar._mux_audio(counted, line, tmp_path / "take.mp4", trim_seconds=1.5, picture=muse.take_picture())
    before, after = _frames(counted), _frames(out)
    assert len(after) == 36
    level = lambda frame: sum(frame) / len(frame)  # noqa: E731
    assert abs(level(after[0]) - level(before[0])) < 1.5
    for n in (1, 10, 30):  # frame n of the take is frame n-1 of the clip
        assert abs(level(after[n]) - level(before[n - 1])) < 1.5
    assert _colours(out) == _colours(counted) == ["tv", "smpte170m", "bt709", "bt709"], "the colour label stays with the picture"
