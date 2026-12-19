"""Request bodies for the public API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ReferenceRole = Literal[
    "presenter", "person", "product", "logo", "style", "screenshot",
    "before", "after", "background", "voice", "music", "footage", "screen_recording", "other",
]


class ReferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(default=None, description="Public http(s) URL to download")
    asset_id: str | None = Field(default=None, description="ID returned by POST /v1/assets")
    role: ReferenceRole | None = Field(default=None, description="How the reference should be used (auto-detected if omitted)")
    label: str | None = Field(default=None, max_length=300, description="Short hint, e.g. 'our app logo' or 'photo before editing'")

    @model_validator(mode="after")
    def _one_source(self) -> "ReferenceIn":
        if bool(self.url) == bool(self.asset_id):
            raise ValueError("each reference needs exactly one of 'url' or 'asset_id'")
        return self


VideoStyle = Literal["promote", "mention"]


VideoProfile = Literal["ugc-ad", "tiktok", "youtube"]
VideoResolution = Literal["480p", "768p"]

# Per-profile duration windows, seconds. "youtube" runs to 30 minutes: above 90 seconds it is made
# in chapters (engine/agent/series.py), one chapter a minute, so its length is a matter of how many
# chapters there are (the window was 5 minutes until that pipeline was proven, 2026-11-23). The general
# "tiktok" recipe runs to 90 seconds since 2026-11-23: host videos that break out on TikTok run
# just past a minute, and its creator payouts count only videos of a minute or more.
PROFILE_DURATIONS: dict[str, tuple[float, float]] = {
    "ugc-ad": (10, 60),
    "tiktok": (10, 90),
    "youtube": (30, 1800),
}
# The largest paid-generation budget a job may be given, USD. A 30-minute video's generation runs to
# about $100; an ad's to a few dollars (the caller sets each job's own budget well inside this).
MAX_BUDGET_USD = 500


class VideoOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_seconds: float = Field(default=30, ge=10, le=1800)
    language: str = Field(default="en", min_length=2, max_length=8)
    max_budget_usd: float | None = Field(default=None, gt=0, le=MAX_BUDGET_USD)
    # Unset means the profile's default: burned word captions ON for the TikTok-format
    # profiles, OFF for youtube (YouTube has its own CC; the youtube profile renders any
    # requested captions as subtitles, not word pops).
    captions: bool | None = None
    music: bool = True
    style: VideoStyle = Field(
        default="promote",
        description="How the video speaks about the product. 'promote' is a direct ad that ends on a call "
                    "to action. 'mention' presents and praises the product just as fully, with no call to "
                    "action and no offer wording, spoken or on screen. A revision or a resume keeps the "
                    "style of the video it continues. Ad profiles only; 'tiktok' and 'youtube' ignore it.")
    profile: VideoProfile = Field(
        default="ugc-ad",
        description="What kind of video this is. 'ugc-ad' is the TikTok ad recipe (the default, 10-60 "
                    "seconds). 'tiktok' is a 9:16 video driven by the prompt's content, with no ad framing "
                    "(10-90 seconds). 'youtube' is a wide 16:9 video (30-1800 seconds; above 90 "
                    "seconds it is made in chapters).")
    segmented: Literal["auto", "on", "off"] = Field(
        default="auto",
        description="Whether the video is made as chapters in parallel and then joined. 'auto' does "
                    "so only for the youtube profile above 90 seconds; 'on' and 'off' force it.")
    chapter_seconds: float = Field(default=60, ge=30, le=120,
                                   description="About how long each chapter of a segmented video is.")
    max_parallel_chapters: int | None = Field(
        default=None, ge=1, le=50,
        description="At most this many chapters at once. Unset: as many as the server runs agent "
                    "sessions at once; the rest follow as chapters finish.")
    resolution: VideoResolution = Field(
        default="768p",
        description="The generation tier for takes and clips, and the canvas that goes with it. "
                    "'768p' is the standard quality; '480p' is the cheap tier for tests.")
    realism: Literal["off", "basic", "high", "extreme"] = Field(
        default="off",
        description="Enhanced realism: every photo made for the video (the presenter first) gets "
                    "PhotoRealify's realism pass, an image edit and then a 2x generative upscale, "
                    "before any take or clip is made from it. About a minute per image, five at a "
                    "time. 'off' (the default) skips it; 'extreme' is the strongest. It adds about "
                    "$0.15 per picture, about $1 per minute of video: raise max_budget_usd by that "
                    "much (a 2-minute video: about $2), or the video can run out of budget before "
                    "its last pictures and clips.")
    quality: Literal["normal", "high"] = Field(
        default="normal",
        description="What the moving footage is made with. 'high' makes every presenter take and every "
                    "clip on the most lifelike model (people move and gesture naturally, 720p footage). "
                    "It costs about twice as much per second of footage and adds one or two minutes: "
                    "raise max_budget_usd by about $0.50 plus $0.05 per second of video. 'normal' (the "
                    "default) is the fast model. A revision or a resume keeps the quality of the video it "
                    "continues. Pictures, voice, music and captions are the same in both.")

    @model_validator(mode="after")
    def _duration_fits_profile(self) -> "VideoOptions":
        low, high = PROFILE_DURATIONS[self.profile]
        if not (low <= self.duration_seconds <= high):
            raise ValueError(
                f"duration_seconds must be between {low:g} and {high:g} for the {self.profile!r} profile")
        if self.captions is None:
            self.captions = self.profile != "youtube"
        if self.segmented == "on" and self.profile != "youtube":
            raise ValueError("segmented production is for the youtube profile only")
        return self


# The longest prompt a job takes: room for a whole script of a 30-minute YouTube video (about 4,500 spoken
# words), not only a short brief. Each app keeps its own, usually smaller, limit in front of this one.
PROMPT_MAX = 30000


class VideoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str | None = Field(default=None, min_length=3, max_length=PROMPT_MAX,
                               description="What the video should be. Required unless draft=true")
    references: list[ReferenceIn] = Field(default_factory=list, max_length=12)
    options: VideoOptions = Field(default_factory=lambda: VideoOptions())
    draft: bool = Field(default=False, description="true creates the job without starting it: "
                        "edit with PATCH /v1/jobs/{id}, upload with POST /v1/jobs/{id}/files, "
                        "then POST /v1/jobs/{id}/start")
    idempotency_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _prompt_required_unless_draft(self) -> "VideoRequest":
        if not self.draft and not self.prompt:
            raise ValueError("'prompt' is required (only draft jobs may omit it until start)")
        return self


class VideoPatch(BaseModel):
    """Partial update of a draft job. Omitted fields keep their current value;
    ``references`` replaces the whole list."""

    model_config = ConfigDict(extra="forbid")

    prompt: str | None = Field(default=None, min_length=3, max_length=PROMPT_MAX)
    references: list[ReferenceIn] | None = Field(default=None, max_length=12)
    options: VideoOptions | None = None


class ReviseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback: str = Field(..., min_length=3, max_length=2000)
    options: VideoOptions | None = None
    idempotency_key: str | None = Field(default=None, max_length=200)


class ResumeRequest(BaseModel):
    """POST /v1/jobs/{id}/resume: continue a stopped job. ``options.max_budget_usd`` is this run's
    own paid-generation budget (on top of what the stopped run already spent)."""

    model_config = ConfigDict(extra="forbid")

    options: VideoOptions | None = None
    idempotency_key: str | None = Field(default=None, max_length=200)


class BudgetUpdate(BaseModel):
    """POST /v1/jobs/{id}/budget: re-aim a queued or running job's paid-generation
    budget. Lowering it to the current spend makes the enforcement hook deny every
    further paid call, so the run wraps up and exports what already exists."""

    model_config = ConfigDict(extra="forbid")

    max_budget_usd: float = Field(..., gt=0, le=MAX_BUDGET_USD)


class ToolRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=200)
