"""VIDEO and REVISE job runners: one unattended agent session per job.

The session works in the repo (cwd = repo root, stock CLAUDE.md/AGENT_GUIDE
routing) and writes all project output under ``projects/<job_id>/``. Every
agent message lands in the job's journal (the chat stream the polling API
returns) as it happens; exports and the run report become job files.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import mimetypes
import os
import re
import shutil
import signal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agent.activity import ActivityFeed
from engine.agent.brief import (build_brief, build_chapter_revise_prompt, build_post_prompt, build_revise_prompt,
                                clean_profile, clean_quality,
                                clean_resolution, clean_style, realism_on)
from engine.agent.budget import BudgetMeter
from engine.agent.session import (AgentAuthError, AgentSession, AgentUnavailable, RunOutcome,
                                  anthropic_credential, cli_switches)
from engine.jobs.context import JobContext, JobFailed
from engine.jobs.models import CostLine
from lib import fal_billing, job_ledger

log = logging.getLogger(__name__)

if TYPE_CHECKING:  # imported where it is used: engine.sandbox imports engine.agent
    from engine.sandbox.box import AgentBox

_MAX_REFERENCE_MB = 100

# How often a running job refreshes the budget file and the live ledger.
_WATCH_SECONDS = 5.0
# How often, between those, the live view looks for a generation call that started or ended.
_ACTIVITY_SECONDS = 1.0
# The text a video is posted with (artifacts/post.json), as far as a client is given it.
_POST_TITLE_MAX = 100
_POST_DESCRIPTION_MAX = 500
_POST_HASHTAGS_MAX = 8
_POST_HASHTAG_MAX = 40
# The YouTube recipe asks for a longer description and more tags (engine/agent/brief.py).
_POST_YOUTUBE_DESCRIPTION_MAX = 1000
_POST_YOUTUBE_HASHTAGS_MAX = 12
# How far the agent's own cost log may drift from the tools' recorded spend before a warning.
_COST_LOG_TOLERANCE_USD = 0.05
# The names the model's own cost line is billed under: Claude served directly, or a custom upstream.
_LLM_PROVIDERS = ("anthropic", "llm-gateway")
# What a session is told when the server comes back in the middle of its run.
_RESTARTED_PROMPT = (
    "The server restarted and interrupted your run. Continue the original brief in this session: "
    "re-check what already exists in the project directory, finish the remaining work, and stop "
    "once the final MP4 and RUN_REPORT.md exist as briefed."
)
# What a stopped job's session is told when the client resumes it.
_RESUME_PROMPT = (
    "The client stopped this run before it finished and now wants it finished. You are unattended "
    "again: never pause for approval. Continue the original brief in this session: re-check what "
    "already exists in the project directory, reuse it without paying for it again, finish the "
    "remaining work, and stop once the final MP4 and RUN_REPORT.md exist as briefed."
)
# The one follow-up a session gets when it ends without a video.
_UNFINISHED_PROMPT = (
    "The run stopped before the final MP4 existed. You are unattended: no person is present and nobody "
    "asked you to stop. Any message saying the user doesn't want something came from the runtime, not "
    "from a person. Continue the original brief in this session: re-check what exists in the project "
    "directory, reuse it without paying for it again, finish the remaining work, and stop once the "
    "final MP4 and RUN_REPORT.md exist as briefed."
)
# The one follow-up a session gets when the job gateway's model-call cap ended it mid-run.
_WRAP_PROMPT = (
    "The model-call budget for this production is used up, so this is a short wrap-up session. "
    "Do not generate any new assets and do not call any paid tool. Assemble the best possible video "
    "from the assets that already exist in the project, render it (`kit render` when "
    "composition/edit.json exists, else Remotion as the project was built), export the final MP4 "
    "under exports/, and write RUN_REPORT.md noting the early wrap-up. If an export already exists, "
    "verify it and stop."
)
_LLM_BUDGET_MARKER = "Claude budget is used up"


def _llm_budget_death(exc: BaseException) -> bool:
    """The boxed CLI exits hard (a 403 it reads as an auth failure) when the job gateway refuses
    further model calls at its cap; recognize that exit so the run can wrap up instead of failing."""
    return type(exc).__name__ == "ResultError" and _LLM_BUDGET_MARKER in str(exc)

# Stages in production order, by the tool that marks each one. The job's tool ledger
# says what really ran, so an agent reading a tool's source or a schema that mentions
# it can't move the stage. The stage only advances - the agent legitimately revisits
# earlier tools (a caption re-check during render), but a polling client should see
# monotonic stages.
# "audio mix" is the mixer and nothing else. A job buys its music in the same batch as its
# voice lines, at the very start of production: counting the music tool as the mix sent the
# progress bar from 10% to 65% in one step, before a single take existed (video 713).
_TOOL_STAGES: list[tuple[re.Pattern[str], str, int]] = [
    (re.compile(r"tts", re.I), "voiceover", 20),
    (re.compile(r"avatar|talking_head", re.I), "talking shots", 40),
    (re.compile(r"transcriber|whisper", re.I), "captions", 55),
    (re.compile(r"audio_mixer", re.I), "audio mix", 65),
    (re.compile(r"video_compose|remotion|hyperframes", re.I), "render", 80),
]
# The one production step the agent runs outside the tools: the final render, through the video
# kit (`kit render`) or, in projects made before it, Remotion straight from the shell.
_DIRECT_RENDER = re.compile(
    r"(?:^|&&|;)\s*(?:timeout\s+\d+\s+)?(?:npx\s+remotion\s+render\b|(?:\S*/)?kit\s+render\b"
    r"|(?:env\s+\S+\s+)?python3?\s+-m\s+lib\.videokit\s+render\b)")
_TAKES_INDEX = 1


class StageTracker:
    """Maps the tools that really ran to a monotonic production stage."""

    def __init__(self) -> None:
        self._index = -1
        self.tools_seen = 0

    def update(self, tool: str) -> tuple[str, int] | None:
        for index, (pattern, stage, progress) in enumerate(_TOOL_STAGES):
            if index > self._index and pattern.search(tool):
                # `kit voice` times the words right after the lines are spoken, before any take
                # exists. That is not the captions stage: skipping ahead would show the takes
                # as done while they are still being filmed.
                if stage == "captions" and self._index < _TAKES_INDEX:
                    return None
                self._index = index
                return stage, progress
        return None


def _file_entry(path: Path) -> dict[str, Any]:
    return {"name": path.name, "size_bytes": path.stat().st_size,
            "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream"}


def _repo_root() -> Path:
    from lib.paths import REPO_ROOT

    return Path(REPO_ROOT)


# -- what is posted with the video ---------------------------------------------------
def _plain(value: Any, limit: int) -> str:
    """One line of text: no control characters, single spaces, cut at a word within the limit."""
    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(value) if isinstance(value, str) else "")).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit + 1]
    return (cut[:cut.rfind(" ")] if " " in cut[limit // 2:] else text[:limit]).rstrip(" ,;:")


def clean_post(data: Any, profile: str = "ugc-ad") -> dict[str, Any] | None:
    """The post text as a client gets it: a title, a description and hashtags without the `#`.
    None when there is nothing to post with. A YouTube video keeps the longer description and
    the dozen tags its recipe asks for."""
    if not isinstance(data, dict):
        return None
    wide = profile == "youtube"
    raw_tags = data.get("hashtags")
    if isinstance(raw_tags, str):
        raw_tags = re.split(r"[\s,]+", raw_tags)
    hashtags: list[str] = []
    for tag in raw_tags if isinstance(raw_tags, list) else []:
        word = re.sub(r"[^\w]", "", str(tag) if isinstance(tag, str) else "", flags=re.UNICODE)[:_POST_HASHTAG_MAX]
        if word and word.lower() not in {known.lower() for known in hashtags}:
            hashtags.append(word)
    post = {"title": _plain(data.get("title"), _POST_TITLE_MAX),
            "description": _plain(data.get("description"), _POST_YOUTUBE_DESCRIPTION_MAX if wide else _POST_DESCRIPTION_MAX),
            "hashtags": hashtags[:_POST_YOUTUBE_HASHTAGS_MAX if wide else _POST_HASHTAGS_MAX]}
    return post if post["title"] or post["description"] else None


def read_post(project_dir: Path, profile: str = "ugc-ad") -> dict[str, Any] | None:
    try:
        return clean_post(json.loads((project_dir / "artifacts" / "post.json").read_text(encoding="utf-8")), profile)
    except (OSError, ValueError):
        return None


async def _youtube_extras(ctx: JobContext, project_dir: Path, files: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What a YouTube video is posted with beside its cover and text: the thumbnail the director
    drew (`kit thumbnail`) and a subtitles file made from the video's own word timings. Neither
    can cost a finished video: a missing one is only a warning."""
    out: dict[str, Any] = {"thumbnail": None, "subtitles": None}
    try:
        thumbnail = project_dir / "exports" / "thumbnail.jpg"
        if thumbnail.is_file() and thumbnail.stat().st_size > 1000:
            await asyncio.to_thread(shutil.copy2, thumbnail, ctx.files_dir / "thumbnail.jpg")
            out["thumbnail"] = files["thumbnail"] = _file_entry(ctx.files_dir / "thumbnail.jpg")
        else:
            ctx.warn("no thumbnail: the director drew none")
    except OSError as exc:
        ctx.warn(f"the thumbnail could not be collected: {exc}")
    timings = project_dir / "work" / "kit" / "voice.json"
    if timings.is_file():  # a video with no voice has no subtitles
        try:
            from lib.videokit import subs

            voice = json.loads(timings.read_text(encoding="utf-8"))
            if await asyncio.to_thread(subs.write_srt, ctx.files_dir / "subtitles.srt", subs.spoken_words(voice)):
                out["subtitles"] = files["subtitles"] = _file_entry(ctx.files_dir / "subtitles.srt")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            ctx.warn(f"the subtitles file could not be made: {exc}")
    return out


async def _ensure_cover(ctx: JobContext, project_dir: Path, video: Path) -> Path | None:
    """The cover picture of the video that is returned. The director makes it with `kit cover`;
    when there is none, or a later render made it out of date, the frame is taken here (at the
    second the last cover used, else one second in), so every video has its cover."""
    from lib.videokit import cover

    target = project_dir / cover.COVER_PATH
    if cover.is_current(project_dir, video):
        return target
    try:
        await asyncio.wait_for(asyncio.to_thread(cover.make, project_dir, video=video), timeout=150)
        return target
    except Exception as exc:  # a missing cover never costs a finished video
        ctx.warn(f"no cover picture: {exc}")
        return None


def _cover_second(project_dir: Path, video: Path) -> float | None:
    """The second of the returned video that its cover frame was taken at, from the kit's own record
    (`kit cover` writes it beside the cover). None when there is no record or it is of another
    export: a second is only named when it is known to be this video's."""
    from lib.videokit import cover

    try:
        record = json.loads((project_dir / cover.RECORD_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("video") != video.name:
        return None
    at = record.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or at < 0:
        return None
    return round(float(at), 3)


# -- references --------------------------------------------------------------------
async def _download_reference(url: str, dest: Path) -> None:
    import httpx

    limit = _MAX_REFERENCE_MB * 1024 * 1024
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=120) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                size = 0
                with open(dest, "wb") as fh:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        size += len(chunk)
                        if size > limit:
                            raise JobFailed("reference_too_large",
                                            f"Reference {url!r} exceeds {_MAX_REFERENCE_MB} MB")
                        fh.write(chunk)
    except JobFailed:
        raise
    except Exception as exc:
        raise JobFailed("reference_download_failed", f"Could not download reference {url!r}: {exc}") from exc


_VIDEO_REFERENCE_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
_MAX_VIDEO_REFERENCES = 3
_MAX_VIDEO_REFERENCE_SECONDS = 180.0


def _media_duration_seconds(path: str) -> float | None:
    import subprocess

    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=60)
        return float(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None
    except Exception:
        return None


async def _check_video_references(references: list[dict[str, Any]]) -> None:
    """Supplied footage must be real, readable video within the caps (plans:
    openmontage_profiles_resolution.md): at most 3 video references, each at most 3 minutes."""
    videos = [ref for ref in references
              if Path(ref["path"]).suffix.lower() in _VIDEO_REFERENCE_SUFFIXES
              or ref.get("role") in ("footage", "screen_recording")]
    if len(videos) > _MAX_VIDEO_REFERENCES:
        raise JobFailed("too_many_video_references",
                        f"At most {_MAX_VIDEO_REFERENCES} video references per job")
    for ref in videos:
        seconds = await asyncio.to_thread(_media_duration_seconds, ref["path"])
        if seconds is None:
            raise JobFailed("bad_reference",
                            f"Video reference {Path(ref['path']).name!r} cannot be read as video")
        if seconds > _MAX_VIDEO_REFERENCE_SECONDS:
            raise JobFailed("bad_reference",
                            f"Video reference {Path(ref['path']).name!r} runs {seconds:.0f}s; "
                            f"the limit is {_MAX_VIDEO_REFERENCE_SECONDS:.0f}s")


async def _resolve_references(ctx: JobContext, refs_dir: Path) -> list[dict[str, Any]]:
    from engine.assets import safe_filename

    resolved: list[dict[str, Any]] = []
    for index, ref in enumerate(ctx.job.request.get("references") or [], start=1):
        role = ref.get("role") or "reference"
        if ref.get("asset_id"):
            asset = ctx.services.assets.get(ref["asset_id"]) if ctx.services else None
            if asset is None:
                raise JobFailed("unknown_asset", f"Unknown asset {ref['asset_id']!r}")
            source = ctx.services.assets.path(ref["asset_id"])
            dest = refs_dir / safe_filename(f"{index:02d}_{role}_{asset.filename}", f"ref_{index}")
            await asyncio.to_thread(shutil.copy2, source, dest)
        else:
            url = ref["url"]
            name = Path(url.split("?", 1)[0]).name or f"ref_{index}"
            dest = refs_dir / safe_filename(f"{index:02d}_{role}_{name}", f"ref_{index}")
            await _download_reference(url, dest)
        resolved.append({"path": str(dest), "role": role, "label": ref.get("label")})
    return resolved


# -- the shared agent-run core ---------------------------------------------------------
def _read_cost_log(ctx: JobContext, project_dir: Path) -> list[tuple[str, float]]:
    """Best-effort read of the agent's own cost log: (item, usd) entries."""
    entries_out: list[tuple[str, float]] = []
    for candidate in (project_dir / "artifacts" / "cost_log.json", project_dir / "cost_log.json"):
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ctx.warn(f"could not parse {candidate.name}")
            continue
        entries = data if isinstance(data, list) else data.get("entries") or data.get("calls") or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            usd = next((entry[k] for k in ("usd", "cost", "cost_usd", "actual") if isinstance(entry.get(k), (int, float))), None)
            if usd is None or usd <= 0:
                continue
            item = str(entry.get("item") or entry.get("tool") or entry.get("model") or "generation")[:200]
            entries_out.append((item, float(usd)))
        break
    return entries_out


def _beyond_baseline(entries: list[tuple[str, float]], baseline: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """The cost-log entries a run added on top of `baseline` (compared as a multiset, so an agent
    that rewrites the file in a different order still matches)."""
    from collections import Counter

    remaining = Counter(baseline)
    added = []
    for entry in entries:
        if remaining[entry] > 0:
            remaining[entry] -= 1
        else:
            added.append(entry)
    return added


def _cost_log_baseline(ctx: JobContext, project_dir: Path) -> list[tuple[str, float]]:
    """What the project's cost log already held when this job first started.

    A revision works in the FIRST job's project and keeps logging to the same file, so without
    this baseline its ledger would re-count everything the earlier runs bought. Persisted per
    job, so a revision resumed after a restart keeps the entries it logged before the restart."""
    path = ctx.job_dir / "agent" / "cost_log_baseline.json"
    if path.is_file():
        try:
            return [(str(item), float(usd)) for item, usd in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            ctx.warn("could not read the cost-log baseline; counting the whole project log")
            return []
    baseline = _read_cost_log(ctx, project_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline), encoding="utf-8")
    return baseline


def _exports_baseline(ctx: JobContext, project_dir: Path) -> dict[str, int]:
    """The MP4s the project already held when this job first started (name to mtime).

    A revision works in the FIRST job's project, so the earlier exports are still in the folder.
    Persisted per job, so a revision resumed after a restart still counts what it exported itself."""
    path = ctx.job_dir / "agent" / "exports_baseline.json"
    if path.is_file():
        try:
            return {str(name): int(mtime) for name, mtime in json.loads(path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            ctx.warn("could not read the exports baseline; counting only new file names")
    baseline = {p.name: p.stat().st_mtime_ns for p in (project_dir / "exports").glob("*.mp4") if p.is_file()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline), encoding="utf-8")
    return baseline


def _set_line(ctx: JobContext, item: str, usd: float, provider: str, estimated: bool) -> None:
    """Create or update one cost line in place, keeping spent_usd consistent."""
    if usd <= 0:
        return
    for line in ctx.job.cost.lines:
        if line.item == item and line.provider == provider:
            delta = round(usd - line.usd, 4)
            line.usd = round(usd, 4)
            line.estimated = estimated
            ctx.job.cost.spent_usd = round(ctx.job.cost.spent_usd + delta, 4)
            ctx.store.save(ctx.job)
            return
    ctx.add_cost(item, usd, provider=provider, estimated=estimated)


def _stop_leftovers(agent_dir: Path) -> int:
    """Stop what a finished session left running. The agent can detach a command with nohup, and
    then a render keeps its CPUs and a provider call keeps spending after the job has ended. All of
    a session's processes carry its ledger folder in their environment. Needs /proc (Linux)."""
    marker = f"{job_ledger.LEDGER_DIR_ENV}={agent_dir}".encode()
    stopped = 0
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if marker in (proc / "environ").read_bytes().split(b"\0"):
                os.kill(int(proc.name), signal.SIGTERM)
                stopped += 1
        except (OSError, ValueError):
            continue
    return stopped


def _set_generation_lines(ctx: JobContext, items: list[job_ledger.CostItem]) -> None:
    """Replace the job's paid-generation lines with what the tool ledger says now. Rebuilt whole
    each time, so a restart resuming the run can't count a call twice. The model's own line
    stays, under either name it is billed by: dropping it behind a custom upstream took the
    model's spend off the job until its meter next moved."""
    lines = [line for line in ctx.job.cost.lines if line.provider in _LLM_PROVIDERS]
    lines += [CostLine(item=item.item, usd=item.usd, provider=item.provider, estimated=item.estimated)
              for item in items]
    ctx.job.cost.lines = lines
    ctx.job.cost.spent_usd = round(sum(line.usd for line in lines), 4)
    ctx.store.save(ctx.job)


async def _write_provider_menu(project_dir: Path, warn: Any) -> None:
    """Preflight digest for the director: the provider-menu rollup, written once at job start so
    the session reads a file instead of spending turns re-deriving it (AGENT_GUIDE sends the agent
    to work/provider_menu.json first). Best-effort: the guide has the agent re-derive when the
    file is missing or a tool call contradicts it, so a failure here never blocks the job."""
    def build() -> str:
        from tools.tool_registry import registry  # heavy import; runs in a worker thread
        registry.discover()
        summary = registry.provider_menu_summary()
        summary["_generated"] = ("engine, at job start; re-derive via provider_menu_summary() "
                                 "if a tool call contradicts this file")
        return json.dumps(summary, indent=1)
    try:
        text = await asyncio.wait_for(asyncio.to_thread(build), timeout=45)
        work = project_dir / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "provider_menu.json").write_text(text, encoding="utf-8")
    except Exception as exc:
        warn(f"provider-menu preflight file skipped: {exc}")


def _stage_composition_workspace(project_dir: Path, warn: Any, profile: str = "ugc-ad") -> None:
    """The video kit's workspace (lib.videokit.stage): the entry file, an empty scene
    registry, an edit skeleton and a copy of the default starter look, which the director
    restyles for the video. Structure and a starting point, never a finished video. Skipped
    when composition/ already exists (resume, revision, a project made before the kit), and
    a failure only warns - the agent runs `kit init` itself when the workspace is missing."""
    comp = project_dir / "composition"
    if comp.exists():
        return
    try:
        from lib.videokit import REPO_ROOT
        from lib.videokit.stage import DEFAULT_LOOK, stage_workspace

        # The youtube profile starts from the creator look (the high-energy YouTube
        # register, owner 2026-11-19; "broadcast" remains the calm option a brief can
        # restage); everything else keeps the default starter.
        stage_workspace(project_dir, look="creator" if profile == "youtube" else DEFAULT_LOOK)
        # Only worth a warning when there was something to link (no symlink rights).
        if (REPO_ROOT / "remotion-composer" / "node_modules").exists() and not (comp / "node_modules").exists():
            warn("composition workspace: node_modules link skipped")
    except Exception as exc:
        warn(f"composition workspace pre-stage skipped: {exc}")


async def _run_agent_job(ctx: JobContext, *, prompt: str, project_dir: Path,
                         resume: str | None, fork: bool = False, exports_baseline: dict[str, int] | None = None,
                         cost_log_baseline: list[tuple[str, float]] | None = None,
                         claude_cost_baseline: float = 0.0,
                         language: str = "en", style: str = "promote",
                         profile: str = "ugc-ad", expect_video: bool = True,
                         need_post: bool = True, claude_cap_usd: float | None = None,
                         session_wall_minutes: float | None = None) -> dict[str, Any]:
    settings = ctx.settings
    agent_dir = (ctx.job_dir / "agent").resolve()
    agent_dir.mkdir(parents=True, exist_ok=True)
    session_file = agent_dir / "session_id.txt"
    # The live view: every step in plain words, in the same journal as the director's sentences.
    # A restarted job's earlier generation calls are already in it.
    feed = ActivityFeed(agent_dir / "journal.jsonl")
    feed.skip_ledger(len(job_ledger.read_entries(agent_dir)))
    # A resume of this job (POST /v1/jobs/{id}/resume) continues here, whatever kind of job it was.
    (agent_dir / "project_dir.txt").write_text(str(project_dir), encoding="utf-8")
    if not resume:
        await _write_provider_menu(project_dir, ctx.warn)
        _stage_composition_workspace(project_dir, ctx.warn, profile=profile)
    stages = StageTracker()
    model = getattr(settings, "agent_model", "claude-haiku-5-5")
    effort = getattr(settings, "agent_effort", None)
    # The deployment's wall time for one session, unless the caller sets this session's own.
    wall_minutes = session_wall_minutes or getattr(settings, "agent_wall_time_minutes", 45)

    # Live money state. Every tool call in the session checks the budget file and appends to the
    # job's tool ledger; the runner keeps the file current and mirrors the ledger into the job.
    meter = BudgetMeter(lambda: ctx.max_budget_usd)
    written_budget: float | None = None
    ledger_items: list[job_ledger.CostItem] = []
    denials_seen = 0
    notes_seen = 0

    def sync_budget() -> None:
        # POST /v1/jobs/{id}/budget changes the job's options; the tools read this file.
        nonlocal written_budget
        budget = ctx.max_budget_usd
        if budget != written_budget:
            job_ledger.write_budget(agent_dir, budget)
            written_budget = budget

    def sync_ledger() -> job_ledger.LedgerState:
        nonlocal ledger_items, denials_seen, notes_seen
        entries = job_ledger.read_entries(agent_dir)
        feed.ledger(entries)
        state = job_ledger.summarize(entries)
        # What a tool left for the operator (a voice that fell back to a stock one, say).
        for note in state.notes[notes_seen:]:
            ctx.warn(note)
        notes_seen = len(state.notes)
        meter.actuals_total = state.spent_usd
        if state.items != ledger_items:
            ledger_items = state.items
            _set_generation_lines(ctx, state.items)
        for tool in state.tools_started[stages.tools_seen:]:
            mapped = stages.update(tool)
            if mapped:
                ctx.set_stage(mapped[0], ctx.job.stage_detail, progress=mapped[1])
        stages.tools_seen = len(state.tools_started)
        for denial in state.denials[denials_seen:]:
            if denial.get("reason") == "unpriced":
                ctx.warn(f"refused a {denial.get('tool')} call: the tool can't quote a price, "
                         "so it can't run in a paid job")
                continue
            ctx.set_detail("paid-generation budget reached; finishing with what exists")
            ctx.warn(f"budget enforcement denied a {denial.get('tool')} call at "
                     f"${float(denial.get('spent_usd') or 0):.2f} spent of the "
                     f"${float(denial.get('budget_usd') or 0):.2f} budget")
        denials_seen = len(state.denials)
        return state

    llm_written = 0.0

    def show_llm(metered: float = 0.0, *, step: float = 0.0) -> None:
        """Put the live model spend on the job's line. It only ever moves up: the session's
        messages and the gateway's meter used to write the line in turn, and the lower figure
        overwrote the higher one (BudgetMeter.live_llm). ``step`` spares the job file a save for
        a change too small to matter."""
        nonlocal llm_written
        live = meter.live_llm(metered)
        if live > llm_written + step:
            llm_written = live
            _set_line(ctx, "claude agent", live, llm_provider, estimated=True)

    def on_message(message: Any) -> None:
        from claude_agent_sdk import AssistantMessage, UserMessage
        if isinstance(message, AssistantMessage):
            meter.add_usage(getattr(message, "usage", None), getattr(message, "message_id", None))
            show_llm()
        elif isinstance(message, UserMessage):
            sync_ledger()

    def on_event(entry: dict[str, Any]) -> None:
        kind = entry.get("kind")
        if kind == "session" and entry.get("session_id"):
            session_file.write_text(str(entry["session_id"]), encoding="utf-8")
        elif kind == "assistant":
            text = str(entry.get("text", "")).strip().splitlines()[0][:160]
            if text:
                ctx.set_detail(text)
        elif kind == "ratelimit":
            ctx.set_detail("waiting out a provider rate limit")

    def on_tool(name: str, tool_input: dict[str, Any]) -> None:
        if name == "Bash" and _DIRECT_RENDER.search(str(tool_input.get("command") or "")):
            mapped = stages.update("remotion")
            if mapped:
                ctx.set_stage(mapped[0], ctx.job.stage_detail, progress=mapped[1])

    async def watch(box=None) -> None:
        """Keeps the money state current during a long tool call; returns if spend passes the ceiling."""
        due = loop.time() + _WATCH_SECONDS
        while True:
            await asyncio.sleep(min(_ACTIVITY_SECONDS, _WATCH_SECONDS))
            if loop.time() < due:
                # Between the money checks only the live view moves: a generation call that started
                # or ended at the tool desk shows within about a second.
                feed.ledger(job_ledger.read_entries(agent_dir))
                continue
            due = loop.time() + _WATCH_SECONDS
            try:
                sync_budget()
            except OSError as exc:
                ctx.warn(f"could not refresh the budget file: {exc}")
            sync_ledger()
            gateway = getattr(box, "gateway", None)
            if gateway is not None:
                # The gateway prices every finished model call, output tokens included; the
                # session's own messages run behind it (and through a non-Anthropic upstream
                # carry no usage at all). Show the gateway's figure as it grows, on top of
                # what earlier boxes of this job metered.
                show_llm(gateway_spend + gateway.spend_usd, step=0.005)
            if meter.generation_spend() > meter.budget() * 1.5 + 0.50:
                return

    loop = asyncio.get_running_loop()
    deadline = loop.time() + wall_minutes * 60
    # The CLI keeps a session's history under its config folder, by default in the container's
    # home. Here it lives in the project on the data volume: a revision resumes it, a restart
    # resumes it, a redeploy can't lose it, and it expires with the project.
    session_home = (project_dir / ".agent_session").resolve()
    session_home.mkdir(parents=True, exist_ok=True)
    # Each session runs in its own box (engine/sandbox/): no provider key, no other job and no
    # network inside; Claude, paid tools and public websites only through the job's sockets.
    boxed = getattr(settings, "agent_sandbox", "off") == "required"
    # The session's model allowance: the deployment's, unless the caller sets one for this session
    # (the plan of a long chaptered video writes and checks many minutes of script).
    session_claude_cap = claude_cap_usd or getattr(settings, "agent_max_claude_usd", None)
    claude_cap = float(session_claude_cap or 3.0)
    llm_upstream = getattr(settings, "agent_llm_upstream", None)
    if llm_upstream and not boxed:
        raise JobFailed("agent_unavailable",
                        "A custom LLM upstream needs the boxed agent runtime; set "
                        "OPENMONTAGE_AGENT_SANDBOX=required or unset the upstream.")
    llm_provider = "llm-gateway" if llm_upstream else "anthropic"
    gateway_spend = 0.0

    async def run_session(session_prompt: str, session_resume: str | None, session_fork: bool = False,
                          claude_cap_override: float | None = None) -> RunOutcome:
        from engine.sandbox.box import AgentBox, SandboxUnavailable  # engine.sandbox imports engine.agent

        async with contextlib.AsyncExitStack() as stack:
            box: AgentBox | None = None
            if boxed:
                # The SDK's version probe would start a box of its own; the CLI version is pinned.
                os.environ.setdefault("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
                try:
                    switches = cli_switches()
                    if llm_upstream:
                        # The CLI's side calls use a small Claude model; pin the name so the
                        # upstream gateway can route it explicitly.
                        switches.setdefault("ANTHROPIC_SMALL_FAST_MODEL", "claude-haiku-5-5")
                        switches.setdefault("ANTHROPIC_DEFAULT_HAIKU_MODEL", "claude-haiku-5-5")
                    box = await stack.enter_async_context(AgentBox(
                        agent_dir=agent_dir, project_dir=project_dir, model=model,
                        # The SDK caps the CLI's own loop; the gateway backstops anything else.
                        # Behind a custom upstream the CLI cannot price the model, so the
                        # gateway cap IS the enforcement and gets no slack.
                        claude_cap_usd=claude_cap_override or claude_cap * (1.0 if llm_upstream else 1.5),
                        cli_switches=switches, llm_upstream=llm_upstream,
                        api_key=(getattr(settings, "agent_llm_upstream_key", None)
                                 if llm_upstream else anthropic_credential(_repo_root())[1]),
                        warn=ctx.warn))
                except SandboxUnavailable as exc:
                    raise JobFailed("agent_unavailable", f"The agent's box could not start: {exc}")
                except AgentUnavailable as exc:
                    raise JobFailed("agent_unavailable", str(exc))
            return await run_boxed_session(session_prompt, session_resume, session_fork, box)

    async def run_boxed_session(session_prompt: str, session_resume: str | None, session_fork: bool,
                                box: AgentBox | None) -> RunOutcome:
        nonlocal gateway_spend
        session = AgentSession(
            repo_root=_repo_root(),
            journal_path=agent_dir / "journal.jsonl",
            transcript_path=agent_dir / "transcript.jsonl",
            model=model,
            effort=effort,
            max_turns=getattr(settings, "agent_max_turns", 500),
            max_claude_usd=session_claude_cap,
            composer_model=getattr(settings, "composer_model", None),
            resume=session_resume,
            fork=session_fork,
            env_extra=None if box else {job_ledger.LEDGER_DIR_ENV: str(agent_dir), "CLAUDE_CONFIG_DIR": str(session_home)},
            on_event=on_event,
            on_message=on_message,
            on_tool=on_tool,
            cli_path=box.cli_path if box else None,
            box_env=box.session_env() if box else None,
            settings_json=box.settings_json if box else None,
            activity=feed,
        )
        run_task = asyncio.create_task(session.run(session_prompt))
        watch_task = asyncio.create_task(watch(box))
        try:
            done, _ = await asyncio.wait({run_task, watch_task}, return_when=asyncio.FIRST_COMPLETED,
                                         timeout=max(0.0, deadline - loop.time()))
            if run_task in done:
                return run_task.result()
            if watch_task in done:
                # The tool layer denies paid calls past the budget, so crossing this
                # means the enforcement was bypassed (say, parallel calls racing it).
                raise JobFailed("budget_exhausted",
                                f"Paid generation reached ${meter.generation_spend():.2f}, past 1.5x the "
                                f"${meter.budget():.2f} budget; the run was stopped.",
                                retryable=False)
            raise JobFailed("agent_timeout",
                            f"The agent run exceeded {wall_minutes} minutes "
                            "and was stopped; the session can be resumed.", retryable=True)
        except AgentUnavailable as exc:
            raise JobFailed("agent_unavailable", str(exc))
        except AgentAuthError as exc:
            raise JobFailed("agent_auth", f"Auth self-check failed: {exc}")
        finally:
            # Whatever ended this, a cancelled job included: the agent stops spending with it,
            # and the job keeps a record of everything spent so far.
            run_task.cancel()
            watch_task.cancel()
            await asyncio.gather(run_task, watch_task, return_exceptions=True)
            if box is not None:
                # The box's processes end with it; the gateway's meter covers all its Claude traffic.
                gateway_spend += box.gateway.spend_usd if box.gateway else 0.0
            elif stopped := _stop_leftovers(agent_dir):
                ctx.log(f"stopped {stopped} processes the session left running")
            sync_ledger()
            # Nothing of an ended session stays "running" in the live view.
            feed.close()

    def exported() -> list[Path]:
        exports_dir = project_dir / "exports"
        videos = sorted((p for p in exports_dir.glob("*.mp4") if p.is_file()),
                        key=lambda p: p.stat().st_mtime) if exports_dir.is_dir() else []
        if exports_baseline is not None:
            videos = [p for p in videos if exports_baseline.get(p.name) != p.stat().st_mtime_ns]
        return videos

    sync_budget()
    ctx.set_stage("agent", "the agent is reading the brief", progress=10)
    try:
        outcome = await run_session(prompt, resume, fork)
    except Exception as exc:
        if not _llm_budget_death(exc):
            raise
        # The gateway refused further model calls at its cap and the CLI died on the 403. The
        # paid assets are on disk: resume the same session once, on a small wrap-up allowance,
        # to assemble and export what exists instead of failing the job.
        wrap_resume = session_file.read_text(encoding="utf-8").strip() if session_file.exists() else None
        if not wrap_resume:
            raise
        ctx.warn("the model-call budget ran out mid-production; wrapping up with what exists")
        outcome = await run_session(_WRAP_PROMPT, wrap_resume,
                                    claude_cap_override=max(1.0, claude_cap * 0.25))
    if expect_video and outcome.succeeded and not exported():
        # Assets it already paid for are still there: the job's deadline and ledger carry on.
        ctx.warn("the agent stopped before exporting a video; its session was resumed once")
        outcome = await run_session(_UNFINISHED_PROMPT, outcome.session_id)
    if expect_video and need_post and outcome.succeeded and exported() and read_post(project_dir, profile) is None:
        # The video is there; only the text it is posted with is missing or unreadable. The same
        # session writes it in one short follow-up. Whatever becomes of that, the video stands.
        try:
            follow = await run_session(
                build_post_prompt(project_dir=project_dir, language=language, style=style,
                                  profile=profile), outcome.session_id)
            # A resumed session reports its cost since it began: the later figure is the whole of it.
            outcome = dataclasses.replace(
                outcome, total_cost_usd=max(outcome.total_cost_usd, follow.total_cost_usd),
                num_turns=max(outcome.num_turns, follow.num_turns),
                session_id=follow.session_id or outcome.session_id)
        except Exception as exc:
            log.warning("the post-text follow-up of job %s did not finish: %s", ctx.job.id, exc)
        if read_post(project_dir, profile) is None:
            ctx.warn("the video has no post text: the director did not write a usable artifacts/post.json")

    if outcome.total_cost_usd:
        # A resumed session reports Claude's cost since the session began, so a revision
        # subtracts what its parent had paid for when it finished.
        meter.llm_exact = max(0.0, float(outcome.total_cost_usd) - claude_cost_baseline)
        _set_line(ctx, "claude agent", round(meter.llm_exact, 4), llm_provider, estimated=False)
    if boxed and gateway_spend > (meter.llm_exact or 0.0) * 1.25 + 0.10:
        # Claude traffic outside the agent loop's own accounting reached the gateway: bill what
        # the gateway metered rather than the loop's lower figure.
        ctx.warn(f"the Claude gateway metered ${gateway_spend:.2f} against the agent loop's "
                 f"${meter.llm_exact or 0.0:.2f}; billing the metered figure")
        _set_line(ctx, "claude agent", round(gateway_spend, 4), llm_provider, estimated=True)
    # What the tools recorded is the bill. The agent's own cost log is a cross-check, and the
    # fallback if the ledger stayed empty, so a broken ledger can't bill $0. A revision counts
    # only what it added to the shared project log.
    log_entries = _read_cost_log(ctx, project_dir)
    if cost_log_baseline:
        log_entries = _beyond_baseline(log_entries, cost_log_baseline)
    log_total = round(sum(usd for _, usd in log_entries), 4)
    ledger = sync_ledger()
    if not ledger.recorded:
        if log_entries:
            ctx.warn("the tool ledger recorded nothing; billing the agent's own cost log")
            for item, usd in log_entries:
                ctx.add_cost(item, usd, provider="fal.ai", estimated=True)
    elif log_entries and abs(log_total - ledger.spent_usd) > _COST_LOG_TOLERANCE_USD:
        ctx.warn(f"the agent's cost log (${log_total:.2f}) differs from the tools' recorded spend "
                 f"(${ledger.spent_usd:.2f}); billing the recorded spend")

    # Fal actuals: before the job settles, replace estimates with what fal REALLY billed, so
    # the customer's margin applies to real costs (the 2026-11-09 audit found estimates 2.4x
    # under). Strictly by our request ids - the fal account is shared with live products.
    # Best-effort: any failure keeps the estimates and says so, never fails the job.
    fal_key = fal_billing.admin_key()
    reconcilable = [item for item in ledger.items if item.request_ids]
    # A fal charge that reached the ledger without its request id cannot be checked. Where the
    # billing key is set, say so: video 713 settled with every line an estimate and no word
    # about it, because the desk dropped the ids on the way to the ledger.
    blind = fal_billing.unchecked(ledger.items) if fal_key else []
    if blind:
        named = ", ".join(item.item for item in blind[:4]) + (" and more" if len(blind) > 4 else "")
        ctx.warn(f"fal charges without a request id: {len(blind)} ({named}). They could not be "
                 "checked against fal's billing and are billed at their estimates")
    if fal_key and reconcilable:
        try:
            ids = [rid for item in reconcilable for rid in item.request_ids]
            since = ctx.job.created_at.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
            events = await asyncio.wait_for(
                asyncio.to_thread(fal_billing.fetch_events, ids, since, fal_key), timeout=45)
            items, stats = fal_billing.reconcile(ledger.items, events)
            if stats["matched"]:
                _set_generation_lines(ctx, items)
                log.info("fal actuals reconciled: %d/%d items, estimated $%.4f -> billed $%.4f "
                         "(drift $%+.4f); %d without ids stay estimates",
                         stats["matched"], stats["matched"] + stats["unmatched"],
                         stats["estimated_usd"], stats["actual_usd"], stats["drift_usd"],
                         stats["no_ids"])
            if stats["unmatched"]:
                ctx.warn(f"{stats['unmatched']} paid items had no fal billing event yet; "
                         "they are billed at their estimates")
        except Exception:
            log.exception("fal billing-events reconciliation failed")
            ctx.warn("fal actuals unavailable; billing estimated provider costs")
    elif reconcilable and not fal_key:
        ctx.warn("OPENMONTAGE_FAL_ADMIN_KEY is not set; provider costs stay estimates")

    if not outcome.succeeded:
        detail = outcome.result_text or outcome.final_text or outcome.subtype or "unknown agent error"
        raise JobFailed("agent_failed", f"The agent run ended without success "
                                        f"({outcome.subtype}): {str(detail)[:1500]}", retryable=True)

    if not expect_video:
        # A session that only prepares (a segmented video's plan stage): its costs are on the
        # job's ledger; there is no video to collect.
        return {"session_id": outcome.session_id, "project_dir": str(project_dir),
                "agent": {"model": model, "effort": effort, "llm_upstream": llm_upstream,
                          "cost_usd": round(outcome.total_cost_usd, 4),
                          "turns": outcome.num_turns, "duration_ms": outcome.duration_ms}}

    videos = exported()
    if not videos:
        raise JobFailed("no_video", "The agent finished without an MP4 under exports/ "
                                    f"(looked in {project_dir / 'exports'})", retryable=True)
    ctx.set_stage("collecting", "collecting exports", progress=92)

    files: dict[str, dict[str, Any]] = {}
    for path in videos:
        await asyncio.to_thread(shutil.copy2, path, ctx.files_dir / path.name)
        files[path.stem] = _file_entry(ctx.files_dir / path.name)
    main_video = files[videos[-1].stem]
    # What the video is posted with: its cover picture (a frame of the video) and its post text.
    cover_entry = None
    cover_path = await _ensure_cover(ctx, project_dir, videos[-1])
    if cover_path is not None:
        await asyncio.to_thread(shutil.copy2, cover_path, ctx.files_dir / "cover.jpg")
        files["cover"] = _file_entry(ctx.files_dir / "cover.jpg")
        # With the second of the video the frame is from: a network that takes a cover by its
        # timestamp (not as a picture) can then show the same frame.
        cover_entry = {**files["cover"], "at_seconds": _cover_second(project_dir, videos[-1])}
    post = read_post(project_dir, profile)
    for extra in (project_dir / "RUN_REPORT.md", agent_dir / "journal.jsonl", agent_dir / "transcript.jsonl"):
        if extra.is_file():
            await asyncio.to_thread(shutil.copy2, extra, ctx.files_dir / extra.name)
            files[extra.stem] = _file_entry(ctx.files_dir / extra.name)
    # A whole YouTube video (not one chapter of one) also returns its thumbnail and subtitles.
    extras = await _youtube_extras(ctx, project_dir, files) if profile == "youtube" and need_post else {}

    return {
        "video": main_video,
        "cover": cover_entry,
        **extras,
        "post": post,
        "files": files,
        "session_id": outcome.session_id,
        "project_dir": str(project_dir),
        "agent": {"model": model, "effort": effort, "llm_upstream": llm_upstream,
                  "composer_model": getattr(settings, "composer_model", None),
                  "cost_usd": round(outcome.total_cost_usd, 4),
                  "turns": outcome.num_turns, "duration_ms": outcome.duration_ms},
    }


# -- the registered runners ---------------------------------------------------------
async def run_video(ctx: JobContext) -> dict[str, Any]:
    options = ctx.job.request.get("options") or {}
    project_dir = ctx.project_dir
    refs_dir = project_dir / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)

    # A chapter of a segmented video (engine/agent/series.py): its presenter, voice, recordings
    # and look were copied into the project before it started.
    chapter = options.get("chapter") if isinstance(options.get("chapter"), dict) else None
    ctx.set_stage("preparing", "resolving references", progress=3)
    if chapter:
        from engine.agent.series import seeded_references

        references = seeded_references(refs_dir)
    else:
        references = await _resolve_references(ctx, refs_dir)
        await _check_video_references(references)

    # The job's profile and generation tier, where the paid tools find them (they run in the
    # job's own box with OPENMONTAGE_PROJECT_DIR set): a take or clip call that does not name a
    # resolution uses the job's tier instead of silently billing the 768P default on a 480p job.
    profile = clean_profile(options.get("profile"))
    resolution = clean_resolution(options.get("resolution"))
    # Enhanced realism (options.realism): openai_image reads it here and runs PhotoRealify's
    # pass on every photo it makes (tools/graphics/realism.py).
    realism = str(options.get("realism") or "off").lower()
    realism = realism if realism_on(realism) else "off"
    # High quality (options.quality): the take and clip tools read it here and make everything on
    # the high-quality model. The file stays with the project, so revisions and resumes keep it.
    quality = clean_quality(options.get("quality"))
    (project_dir / ".job.json").write_text(
        json.dumps({"profile": profile, "resolution": resolution, "realism": realism, "quality": quality}),
        encoding="utf-8")

    brief = build_brief(
        prompt=ctx.job.request.get("prompt", ""),
        references=references,
        project_dir=project_dir,
        budget_usd=ctx.max_budget_usd,
        duration_seconds=float(options.get("duration_seconds") or 30),
        language=str(options.get("language") or "en"),
        captions=bool(options.get("captions", True)),
        music=bool(options.get("music", True)),
        style=clean_style(options.get("style")),
        profile=profile,
        resolution=resolution,
        chapter=chapter,
        realism=realism,
        quality=quality,
    )
    if chapter:
        # The whole video's look: staged now so the plan's tokens replace the starter's.
        _stage_composition_workspace(project_dir, ctx.warn, profile=profile)
        shared_tokens = project_dir / "shared" / "tokens.ts"
        look_tokens = project_dir / "composition" / "src" / "look" / "tokens.ts"
        if shared_tokens.is_file() and look_tokens.parent.is_dir():
            shutil.copy2(shared_tokens, look_tokens)
    agent_dir = ctx.job_dir / "agent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "brief.md").write_text(brief, encoding="utf-8")

    # A restart mid-run resumes the same session instead of re-briefing (and re-spending).
    session_file = agent_dir / "session_id.txt"
    resume = session_file.read_text(encoding="utf-8").strip() if session_file.is_file() else None
    prompt = brief if not resume else _RESTARTED_PROMPT

    async with ctx.resource("agent", "agent session"):
        return await _run_agent_job(ctx, prompt=prompt, project_dir=project_dir, resume=resume,
                                    language=str(options.get("language") or "en"),
                                    style=clean_style(options.get("style")), profile=profile,
                                    need_post=not chapter)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _root_options(store: Any, job: Any) -> dict[str, Any]:
    """The options of the video job a chain of revisions and resumes began with: its language and
    its style are the chain's."""
    for _ in range(50):
        if job is None:
            return {}
        if job.kind == "video" or not job.parent_job_id:
            return dict((job.request or {}).get("options") or {})
        job = store.get(job.parent_job_id) if store is not None else None
    return {}


def _session_claude_total(store: Any, job: Any) -> float:
    """What the CLI has reported for the session up to the end of ``job``. A resumed or forked
    session's total includes everything before it, so a run built on ``job`` subtracts this. A
    finished job reported it; a stopped one did not, so its own Claude line is added to what the
    session had cost before it."""
    agent = (job.result or {}).get("agent") or {}
    if isinstance(agent.get("cost_usd"), (int, float)):
        return float(agent["cost_usd"])
    own = sum(line.usd for line in job.cost.lines if line.provider == "anthropic")
    parent = store.get(job.parent_job_id) if job.parent_job_id and job.kind != "video" else None
    return own + (_session_claude_total(store, parent) if parent is not None else 0.0)


async def run_resume(ctx: JobContext) -> dict[str, Any]:
    """Continue a stopped job: the same project, the same agent session (forked, like a revision),
    reusing everything it already made. Billed only for what this run adds."""
    store = ctx.services.store if (ctx.services and ctx.services.store) else None
    parent_id = ctx.job.request.get("parent_job_id")
    parent = store.get(parent_id) if store else None
    if parent is None or not parent.stopped:
        raise JobFailed("parent_not_resumable", f"Job {parent_id!r} is gone or was not stopped")
    parent_agent = ctx.store.job_dir(str(parent_id)) / "agent"
    project_dir = Path(_read_text(parent_agent / "project_dir.txt") or (ctx.settings.projects_dir / str(parent_id)))
    if not project_dir.is_dir():
        raise JobFailed("parent_expired", "The stopped job's project directory is gone; submit a new video job instead")
    own_session = _read_text(ctx.job_dir / "agent" / "session_id.txt")
    parent_session = _read_text(parent_agent / "session_id.txt")
    claude_baseline = 0.0
    if own_session:  # the server restarted in the middle of this resume
        prompt, resume, fork = _RESTARTED_PROMPT, own_session, False
        claude_baseline = _session_claude_total(store, parent) if parent_session else 0.0
    elif parent_session:
        prompt, resume, fork = _RESUME_PROMPT, parent_session, True
        claude_baseline = _session_claude_total(store, parent)
    else:  # stopped before its session began: start the session it never had
        prompt = _read_text(parent_agent / "brief.md")
        if not prompt:
            raise JobFailed("parent_not_resumable", "The stopped job never started its agent session; submit it again")
        resume, fork = None, False
    baseline = _cost_log_baseline(ctx, project_dir)
    async with ctx.resource("agent", "agent session"):
        # No exports baseline: a video the stopped run already exported is this video, and the
        # newest export is the one returned.
        root = _root_options(store, parent)
        return await _run_agent_job(ctx, prompt=prompt, project_dir=project_dir, resume=resume, fork=fork,
                                    cost_log_baseline=baseline, claude_cost_baseline=claude_baseline,
                                    language=str(root.get("language") or "en"), style=clean_style(root.get("style")),
                                    profile=clean_profile(root.get("profile")),
                                    need_post=not isinstance(root.get("chapter"), dict))


async def run_revise(ctx: JobContext) -> dict[str, Any]:
    parent_id = ctx.job.request.get("parent_job_id")
    parent = ctx.services.store.get(parent_id) if (ctx.services and ctx.services.store) else None
    if parent is None or not parent.result:
        raise JobFailed("parent_not_found", f"Parent job {parent_id!r} is gone or has no result")
    session_id = parent.result.get("session_id")
    project_dir = Path(parent.result.get("project_dir") or (ctx.settings.projects_dir / str(parent_id)))
    if not project_dir.is_dir():
        raise JobFailed("parent_expired", "The parent job's project directory was cleaned up; "
                                          "submit a new video job instead")
    # A revision forks the parent's session, so an earlier revision that failed is neither billed
    # to this one nor in its history. A restart mid-run picks up its own fork.
    agent_dir = ctx.job_dir / "agent"
    session_file = agent_dir / "session_id.txt"
    own_session = session_file.read_text(encoding="utf-8").strip() if session_file.is_file() else None
    # A revision keeps the language, the style and the quality of the video it revises.
    root = _root_options(ctx.services.store, parent)
    style = clean_style(root.get("style"))
    # A chapter of a chaptered video (engine/agent/series.py, revise_series): its director gets the
    # showrunner's instruction for it, and the result is still only that chapter.
    chapter = root.get("chapter") if isinstance(root.get("chapter"), dict) else None
    if own_session:
        prompt = _RESTARTED_PROMPT
    elif chapter:
        prompt = build_chapter_revise_prompt(
            instruction=ctx.job.request.get("feedback", ""), project_dir=project_dir,
            budget_usd=ctx.max_budget_usd, chapter=chapter, quality=clean_quality(root.get("quality")))
    else:
        prompt = build_revise_prompt(
            feedback=ctx.job.request.get("feedback", ""), project_dir=project_dir, budget_usd=ctx.max_budget_usd,
            style=style, quality=clean_quality(root.get("quality")))
    baseline = _cost_log_baseline(ctx, project_dir)
    exports = _exports_baseline(ctx, project_dir)
    parent_claude = float((parent.result.get("agent") or {}).get("cost_usd") or 0.0)
    async with ctx.resource("agent", "agent session"):
        return await _run_agent_job(ctx, prompt=prompt, project_dir=project_dir, resume=own_session or session_id,
                                    fork=not own_session, exports_baseline=exports, cost_log_baseline=baseline,
                                    claude_cost_baseline=parent_claude,
                                    language=str(root.get("language") or "en"), style=style,
                                    profile=clean_profile(root.get("profile")), need_post=not chapter)
