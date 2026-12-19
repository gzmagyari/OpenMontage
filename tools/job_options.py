"""The job's own options, where a paid tool finds them.

The runner writes ``<project>/.job.json`` (profile, resolution, realism, quality) before the
agent session starts, and a tool runs inside that job's box with
``OPENMONTAGE_PROJECT_DIR`` set - so a take or clip call that does not name a
resolution uses the job's own tier instead of silently billing the 768P default
on a 480p job, and ``openai_image`` knows whether the job asked for the realism
pass. Advisory: an explicit ``resolution`` input always wins.

``quality`` is not advisory: in a "high" job ``fal_avatar`` and ``h3_max_video`` make everything
with tools/video/muse.py, whatever model the call names, and in a "normal" job nothing can.

The job's desk runs in the API process, which serves many jobs at once, so it
names the job with ``project_scope`` (a context variable) while it prices a call.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator

_TIERS = {"480p": "480P", "768p": "768P"}
# PhotoRealify's levels (tools/graphics/realism.py); "off" or anything else means no pass.
_REALISM_LEVELS = ("basic", "high", "extreme")
_PROJECT: ContextVar[str | None] = ContextVar("openmontage_job_project", default=None)


@contextmanager
def project_scope(project_dir: str | Path | None) -> Iterator[None]:
    """Read the options of the job in ``project_dir`` inside this block (the desk's quotes)."""
    token = _PROJECT.set(str(project_dir) if project_dir else None)
    try:
        yield
    finally:
        _PROJECT.reset(token)


def _job_value(key: str, accept: Any) -> Any:
    """The first acceptable ``key`` in a ``.job.json``: the scoped job's, the box's, the cwd's."""
    for base in (_PROJECT.get(), os.environ.get("OPENMONTAGE_PROJECT_DIR"), os.getcwd()):
        if not base:
            continue
        path = Path(base) / ".job.json"
        try:
            if path.is_file():
                value = str(json.loads(path.read_text(encoding="utf-8")).get(key) or "").lower()
                if accept(value):
                    return value
        except Exception:
            continue
    return None


def job_resolution(default: str | None = None) -> str | None:
    """The job's generation tier as the fal tools spell it ("480P"/"768P"), or ``default``."""
    value = _job_value("resolution", lambda v: v in _TIERS)
    return _TIERS[value] if value else default


def job_profile() -> str | None:
    """The job's recipe ("ugc-ad", "tiktok" or "youtube"), or None when it is not known."""
    return _job_value("profile", lambda v: v in ("ugc-ad", "tiktok", "youtube"))


def job_realism() -> str | None:
    """The job's realism level ("basic", "high" or "extreme"), or None when the pass is off."""
    return _job_value("realism", lambda v: v in _REALISM_LEVELS)


def high_quality() -> bool:
    """Whether the job makes its footage in "high" quality. A job written before the option
    existed has no ``quality`` and is a normal one."""
    return _job_value("quality", lambda v: v in ("normal", "high")) == "high"


def with_job_tier(inputs: dict) -> dict:
    """``inputs`` with the job's tier as the resolution default (a copy when it changes)."""
    if (inputs or {}).get("resolution"):
        return inputs
    tier = job_resolution()
    return {**(inputs or {}), "resolution": tier} if tier else (inputs or {})
