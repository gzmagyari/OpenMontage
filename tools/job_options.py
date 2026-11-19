"""The job's own options, where a paid tool finds them.

The runner writes ``<project>/.job.json`` (profile, resolution) before the agent
session starts, and a tool runs inside that job's box with
``OPENMONTAGE_PROJECT_DIR`` set - so a take or clip call that does not name a
resolution uses the job's own tier instead of silently billing the 768P default
on a 480p job. Advisory: an explicit ``resolution`` input always wins.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

_TIERS = {"480p": "480P", "768p": "768P"}


def job_resolution(default: str | None = None) -> str | None:
    """The job's generation tier as the fal tools spell it ("480P"/"768P"), or ``default``."""
    for base in (os.environ.get("OPENMONTAGE_PROJECT_DIR"), os.getcwd()):
        if not base:
            continue
        path = Path(base) / ".job.json"
        try:
            if path.is_file():
                value = str(json.loads(path.read_text(encoding="utf-8")).get("resolution") or "").lower()
                if value in _TIERS:
                    return _TIERS[value]
        except Exception:
            continue
    return default


def with_job_tier(inputs: dict) -> dict:
    """``inputs`` with the job's tier as the resolution default (a copy when it changes)."""
    if (inputs or {}).get("resolution"):
        return inputs
    tier = job_resolution()
    return {**(inputs or {}), "resolution": tier} if tier else (inputs or {})
