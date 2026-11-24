"""The brief's profiles and generation tiers - and the pin that keeps the live
recipe (profile "ugc-ad", 768p) byte-identical to what shipped before profiles
existed (tests/engine/fixtures/brief_ugc_default.md, captured 2026-11-19)."""

from pathlib import Path, PurePosixPath

import pytest

from engine.agent.brief import build_brief, canvas_size, clean_profile, clean_resolution

FIXTURE = Path(__file__).parent / "fixtures" / "brief_ugc_default.md"


def _build(**overrides):
    kwargs = dict(
        prompt="FIXTURE PROMPT",
        references=[{"path": "/proj/refs/01_product_x.png", "role": "product", "label": "the product"}],
        # PurePosixPath so the brief (and the pinned fixture) render the same on every platform.
        project_dir=PurePosixPath("/data/projects/job_fixture"),
        budget_usd=4.5,
        duration_seconds=30,
        language="en",
        captions=True,
        music=True,
        style="promote",
    )
    kwargs.update(overrides)
    return build_brief(**kwargs)


def test_default_brief_is_byte_identical_to_the_pre_profile_fixture():
    assert _build() == FIXTURE.read_text(encoding="utf-8")


def test_defaults_are_explicit_defaults():
    assert _build() == _build(profile="ugc-ad", resolution="768p")
    assert clean_profile("nonsense") == "ugc-ad" and clean_profile(None) == "ugc-ad"
    assert clean_resolution("768P") == "768p" and clean_resolution(None) == "768p"


def test_youtube_profile_is_wide_with_its_own_post_rules():
    brief = _build(profile="youtube", duration_seconds=60)
    assert "Target: wide 16:9, 1920x1080, about 60 seconds" in brief
    assert '"size": "1920x1080", "fps": 30, "safe": "none"' in brief
    assert "H.264, 1920x1080, verified" in brief
    assert "`1536x1024`" in brief and "`1024x1536`" not in brief
    assert "The opening earns the watch" in brief
    assert "at most 100 characters" in brief  # YouTube title rule
    assert "scroller decides" not in brief
    # The YouTube register: the grammar section, the broadcast look, subtitle captions.
    assert "How this video is edited" in brief and "creator register" in brief
    assert "creator look staged into the job" in brief
    assert '"type": "pip"' in brief and '"dips"' in brief and "Sticker" in brief
    assert "SUBTITLES" in brief  # captions=True renders as subtitles, never word pops
    # Lines are written to be said: a heading read aloud falls apart (2026-11-19).
    flat = " ".join(brief.split())
    assert "EVERY LINE IS SPOKEN, NOT WRITTEN" in flat
    assert "write \"Today I'll show you what fast learners do differently" in flat
    assert "read the whole script once as the presenter would say it" in flat
    assert "EVERY LINE IS SPOKEN" not in _build()
    no_caps = _build(profile="youtube", duration_seconds=60, captions=False)
    assert "No burned captions" in no_caps
    # Ad-only machinery stays out, whatever style is passed.
    mention = _build(profile="youtube", duration_seconds=60, style="mention")
    assert "## The style of this video" not in mention
    # The ugc brief knows nothing of the YouTube register.
    assert "creator register" not in _build()


def test_tiktok_profile_keeps_the_format_but_drops_the_ad_framing():
    # The general recipe has a text of its own (tests/engine/test_brief_general.py).
    brief = _build(profile="tiktok")
    assert "Target: vertical 9:16, 1080x1920" in brief
    assert "A promotional or product video has an on-camera presenter" not in brief
    assert "## What this video is: the request decides" in brief
    assert "## The style of this video" not in _build(profile="tiktok", style="mention")


def test_480p_tier_changes_canvas_prices_and_tool_default_note():
    brief = _build(resolution="480p")
    assert "Target: vertical 9:16, 720x1280" in brief
    assert "Generated at 480P" in brief
    assert "$0.025/s at 480P" in brief and "$0.04/s at 768P" not in brief
    assert '"size": "720x1280", "fps": 30, "safe": "tiktok"' in brief
    wide = _build(profile="youtube", resolution="480p", duration_seconds=60)
    assert "Target: wide 16:9, 1280x720" in wide


def test_canvas_map():
    assert canvas_size("ugc-ad", "768p") == "1080x1920"
    assert canvas_size("ugc-ad", "480p") == "720x1280"
    assert canvas_size("youtube", "768p") == "1920x1080"
    assert canvas_size("youtube", "480p") == "1280x720"


def test_supplied_footage_gets_its_usage_rules():
    refs = [{"path": "/proj/refs/01_screen_recording_app.mp4", "role": "screen_recording", "label": "the app"}]
    brief = _build(references=refs)
    assert "supplied FOOTAGE: free production material" in brief
    assert "supplied FOOTAGE" not in _build()


def test_video_options_validate_duration_per_profile():
    from api.schemas import VideoOptions

    assert VideoOptions(profile="youtube", duration_seconds=300).duration_seconds == 300
    # A YouTube video runs to 30 minutes (it is made in chapters above 90 seconds).
    assert VideoOptions(profile="youtube", duration_seconds=1800).duration_seconds == 1800
    with pytest.raises(ValueError):
        VideoOptions(profile="youtube", duration_seconds=1801)
    assert VideoOptions(profile="youtube", duration_seconds=1800, max_budget_usd=400).max_budget_usd == 400
    with pytest.raises(ValueError):
        VideoOptions(profile="youtube", duration_seconds=1800, max_budget_usd=501)
    assert VideoOptions(profile="youtube", duration_seconds=30, resolution="480p").resolution == "480p"
    with pytest.raises(ValueError):
        VideoOptions(profile="youtube", duration_seconds=20)
    with pytest.raises(ValueError):
        VideoOptions(profile="ugc-ad", duration_seconds=90)
    with pytest.raises(ValueError):
        VideoOptions(duration_seconds=301)
    # The general recipe runs to 90 seconds; the ad recipe stays at 60.
    assert VideoOptions(profile="tiktok", duration_seconds=90).duration_seconds == 90
    assert VideoOptions(profile="ugc-ad", duration_seconds=60).duration_seconds == 60
    with pytest.raises(ValueError):
        VideoOptions(profile="tiktok", duration_seconds=91)
    with pytest.raises(ValueError):
        VideoOptions(profile="ugc-ad", duration_seconds=61)
    assert VideoOptions().profile == "ugc-ad" and VideoOptions().resolution == "768p"
    # Captions default per profile: on for the TikTok formats, off for youtube.
    assert VideoOptions().captions is True
    assert VideoOptions(profile="youtube", duration_seconds=60).captions is False
    assert VideoOptions(profile="youtube", duration_seconds=60, captions=True).captions is True


def test_a_prompt_holds_a_whole_long_script():
    """A YouTube video runs to 30 minutes, so a prompt may be its whole script (about 4,500 spoken words): up to
    30,000 characters, on a new job and on a draft's edit alike."""
    from api.schemas import PROMPT_MAX, VideoPatch, VideoRequest

    assert PROMPT_MAX == 30000
    script = "word " * 6000
    assert len(VideoRequest(prompt=script).prompt) == 30000
    assert len(VideoPatch(prompt=script).prompt) == 30000
    with pytest.raises(ValueError):
        VideoRequest(prompt=script + "x")
    with pytest.raises(ValueError):
        VideoPatch(prompt=script + "x")


def test_reference_roles_accept_footage():
    from api.schemas import ReferenceIn

    ref = ReferenceIn(url="https://example.com/rec.mp4", role="screen_recording")
    assert ref.role == "screen_recording"


def test_job_tier_default_reaches_the_tools(tmp_path, monkeypatch):
    from tools.job_options import job_resolution, with_job_tier

    (tmp_path / ".job.json").write_text('{"profile": "youtube", "resolution": "480p"}', encoding="utf-8")
    monkeypatch.setenv("OPENMONTAGE_PROJECT_DIR", str(tmp_path))
    assert job_resolution() == "480P"
    assert with_job_tier({})["resolution"] == "480P"
    assert with_job_tier({"resolution": "768P"})["resolution"] == "768P"
    monkeypatch.delenv("OPENMONTAGE_PROJECT_DIR")
    monkeypatch.chdir(tmp_path)
    assert job_resolution() == "480P"
