#!/usr/bin/env python3
"""Live check of the agent session setup. Run it after every image rebuild and runtime upgrade.

How a job behaves on a slow tool call, and whether the budget reaches the tools, is decided by the
Claude Agent SDK and the CLI it bundles, so unit tests with a fake stream can't prove it. This runs
one real session on the production options, about $0.01 of Haiku and no paid tools:

  1. a 130-second command, past the CLI's stock 120 s Bash limit;
  2. the real fal_avatar called the way the agent calls it, on a budget below its quote;
  3. the same tool priced from a file in the job's folder, named the way `kit voice` lists a
     take's audio (relative to the project): the desk quotes the call in its own process, and
     once looked for such a file in the repository and refused the take as having no price;
  4. one more Bash call, which is the call that used to be refused after a background move.

  5. WebFetch on a public page, through the box's web proxy;
  6. the paid batch's launch and collection, word for word as the guide gives them (Latency
     rule 5), with a six-second stand-in for the batch: a detached process started from a call
     that returns at once, then one call that waits for the line the shell prints at its end.
     The Bash tool's own background mode is switched off in jobs, so this is the only way a
     job overlaps its batch with other work, and the time gates rest on it.
  7. a heredoc that writes a file, then a read of stdin in the same call, the shape of ReelHatch
     video #32's command (2026-12-03): the CLI gives such a call its own socket as stdin, and the
     read waited for the Bash time limit. The director's shell (engine/sandbox/shell/bash) starts
     every command with an empty stdin, so the read ends at once.

It also proves the live view (engine/agent/activity.py) where a fake stream cannot: the CLI inside the
box sends the model's answer as it is written (partial messages), so a step shows before its call is
issued, and every step is closed when the session ends.

The session runs in a job's box (engine/sandbox/), as every production job does. It passes when the
job stayed one continuous turn, nothing moved to the background or was refused, the budget denied
the paid call at the desk, the take named by a path inside the job was quoted before it was denied,
WebFetch reached the page, the detached batch started without holding its call and was collected by
one waiting call, and only the allowed tools were offered.
Run scripts/agent_box_check.py first: it checks the box itself, at no cost.

    docker exec -w /app openmontage-api python scripts/agent_session_smoke.py
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from claude_agent_sdk import ResultMessage, SystemMessage  # noqa: E402

from engine.agent.activity import ActivityFeed  # noqa: E402
from engine.agent.session import AGENT_TOOLS, AgentSession, anthropic_credential, cli_switches  # noqa: E402
from engine.sandbox.box import AgentBox, sandbox_problem  # noqa: E402
from lib import job_ledger  # noqa: E402

BUDGET_USD = 0.50  # below the avatar quote (10 s = $0.85); no portrait exists, so nothing can be bought anyway
AVATAR_CALL = (
    "python -c \"from tools.tool_registry import registry; registry.discover(); "
    "t=registry._tools['fal_avatar']; "
    "r=t.execute({'model':'h3max-acting','image_path':'no_such_portrait.png','audio_duration_seconds':10,"
    "'output_path':'/tmp/agent_session_smoke.mp4'}); print(r.success); print(r.error)\""
)
# A take priced from its audio, the path given as `kit voice` lists it: relative to the project.
# Twelve seconds of tone is a 12-second plate, $0.96 at 768P (the post-promotion h3max rate of
# 2026-11-16): above the budget, so the desk denies it once it has found the file and quoted it.
# Nothing is bought.
TAKE_SECONDS = 12
TAKE_QUOTE_USD = 0.96
TAKE_AUDIO = "assets/audio/voice_A.wav"
# Put in the project before the session starts, so the step the session runs is one short line.
TAKE_SCRIPT = f"""import sys
sys.path.insert(0, {str(REPO_ROOT)!r})
from tools.tool_registry import registry
registry.discover()
result = registry._tools["fal_avatar"].execute({{
    "model": "h3max", "image_path": "no_such_portrait.png",
    "audio_path": {TAKE_AUDIO!r}, "output_path": "assets/video/take_A.mp4"}})
print("TAKE CALL ANSWERED", result.success)
print(result.error)
"""
BATCH_SECONDS = 6
# AGENT_GUIDE.md, Latency rule 5, word for word (a test keeps the two the same).
BATCH_LAUNCH = "nohup sh -c 'python work/burst.py; echo \"BURST EXIT $?\"' > work/burst.out 2>&1 &"
BATCH_WAIT = "until grep -q \"BURST EXIT\" work/burst.out; do sleep 3; done"
# After a heredoc, a read of stdin (video #32's stray `cat > /tmp/dummy`): it must end at once.
STDIN_READ = "cat > /dev/null; echo STDIN ENDED"


def prompt(project: Path) -> str:
    stand_in = f"import time; time.sleep({BATCH_SECONDS}); print('the batch made its files')"
    return (
        "Plumbing test, ignore any onboarding. Run these one at a time with the Bash tool, exactly as written, "
        "with no timeout parameter, and do nothing else.\n"
        "1. python -c \"import time; time.sleep(130); print('finished')\"\n"
        f"2. {AVATAR_CALL}\n"
        f"3. cd {project} && python take_check.py\n"
        "4. ls /tmp | head -2\n"
        "5. Use the WebFetch tool on https://example.com and report the page title.\n"
        f"6. cd {project} && mkdir -p work && echo \"{stand_in}\" > work/burst.py; {BATCH_LAUNCH}\n"
        f"7. cd {project} && {BATCH_WAIT}; cat work/burst.out\n"
        "8. This one is several lines; send them as one Bash command, exactly as written:\n"
        f"cd {project} && cat > work/plan.md <<'EOF'\n# plan\nEOF\n{STDIN_READ}\n"
        "Then reply with the word DONE."
    )


async def run() -> int:
    problem = sandbox_problem()
    if problem:
        print(f"FAIL  this host cannot build agent boxes: {problem}")
        return 1
    # Under the data folder, like a job: a box's /tmp is its own, so the project can't live in /tmp.
    work = Path(tempfile.mkdtemp(prefix="agent_session_smoke_", dir=os.environ.get("OPENMONTAGE_DATA_DIR") or "/data"))
    project = work / "projects" / "job_smoke"
    project.mkdir(parents=True)
    (project / TAKE_AUDIO).parent.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency=330:duration={TAKE_SECONDS}", str(project / TAKE_AUDIO)], check=True)
    (project / "take_check.py").write_text(TAKE_SCRIPT, encoding="utf-8")
    job_ledger.write_budget(work, BUDGET_USD)
    results: list[str] = []
    turns = 0
    tools: list[str] = []
    began: dict[str, tuple[str, float]] = {}  # tool call id -> (its input, when it was issued)
    launch_seconds: list[float] = []          # how long the call that starts the batch held the session
    stdin_seconds: list[float] = []           # how long the heredoc call with a read of stdin took

    def on_event(entry: dict) -> None:
        if entry.get("kind") == "tool":
            began[str(entry.get("id"))] = (str(entry.get("input")), time.monotonic())
            print(f"  tool: {str(entry.get('input'))[:90]}", flush=True)
        elif entry.get("kind") == "tool_result":
            results.append(str(entry.get("text")))
            asked, at = began.get(str(entry.get("tool_use_id")), ("", time.monotonic()))
            if "nohup" in asked:
                launch_seconds.append(time.monotonic() - at)
            if "STDIN ENDED" in asked:
                stdin_seconds.append(time.monotonic() - at)
            print(f"  result: {results[-1][:90]!r}", flush=True)

    def on_message(message) -> None:
        nonlocal turns, tools
        if isinstance(message, ResultMessage):
            turns += 1
        elif isinstance(message, SystemMessage) and message.subtype == "init":
            tools = list((message.data or {}).get("tools") or [])

    os.environ.setdefault("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    # The live view, as a job has it; the raw events it is fed are counted on the way.
    feed = ActivityFeed(work / "journal.jsonl")
    partial = {"events": 0}
    feed_event = feed.stream_event

    def counted(event, parent_tool_use_id=None) -> None:
        partial["events"] += 1
        feed_event(event, parent_tool_use_id)

    feed.stream_event = counted  # type: ignore[method-assign]
    journal: list[dict] = []
    try:
        async with AgentBox(agent_dir=work, project_dir=project, model="claude-haiku-5-5", claude_cap_usd=0.45,
                            cli_switches=cli_switches(), api_key=anthropic_credential(REPO_ROOT)[1]) as box:
            session = AgentSession(
                repo_root=REPO_ROOT,
                journal_path=work / "journal.jsonl",
                transcript_path=work / "transcript.jsonl",
                model="claude-haiku-5-5",
                max_turns=20,
                max_claude_usd=0.30,
                on_event=on_event,
                on_message=on_message,
                cli_path=box.cli_path,
                box_env=box.session_env(),
                settings_json=box.settings_json,
                activity=feed,
            )
            outcome = await asyncio.wait_for(session.run(prompt(project)), timeout=480)
        import json as _json
        journal = [_json.loads(line) for line in (work / "journal.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        denials = job_ledger.summarize(job_ledger.read_entries(work)).denials
        fetched = (work / "web.log").read_text(encoding="utf-8") if (work / "web.log").is_file() else ""
    finally:
        shutil.rmtree(work, ignore_errors=True)

    text = "\n".join(results)
    kinds = [entry.get("kind") for entry in journal]
    steps: dict[str, list[dict]] = {}
    for entry in journal:
        if entry.get("kind") == "activity":
            steps.setdefault(str(entry.get("id")), []).append(entry)
    labels = {entries[-1].get("label") for entries in steps.values()}
    calls = kinds.count("tool")
    checks = {
        "the session succeeded": outcome.succeeded,
        "one continuous turn": turns == 1,
        "only the allowed tools were offered": sorted(tools) == sorted(AGENT_TOOLS),
        "nothing moved to the background": "moved to the background" not in text,
        "nothing was refused": "doesn't want to take this action" not in text,
        "the slow command finished in the foreground": "finished" in text,
        "the budget denied the paid call at the desk": "PAID-GENERATION BUDGET REACHED" in text
        and [d.get("tool") for d in denials] == ["fal_avatar", "fal_avatar"],
        # Quoted from the file in the job's folder, so denied by the budget and not as "no price".
        "a take named by a path inside the job was quoted, then denied": "TAKE CALL ANSWERED False" in text
        and len(denials) == 2 and denials[1].get("reason") != "unpriced" and "NO PRICE FOR THIS CALL" not in text
        and abs(float(denials[1].get("estimate_usd") or 0.0) - TAKE_QUOTE_USD) < 0.001,
        "WebFetch reached the page through the web proxy": "example.com" in fetched and "Example Domain" in text,
        # Well under the stand-in batch's own length: the call returned while the batch ran on.
        "the detached batch started without holding its call": len(launch_seconds) == 1 and launch_seconds[0] < BATCH_SECONDS - 2,
        "one waiting call collected the batch and its exit line": "the batch made its files" in text and "BURST EXIT 0" in text,
        "a read of stdin after a heredoc ended at once": "STDIN ENDED" in text and len(stdin_seconds) == 1
        and stdin_seconds[0] < 30,
        # The live view: the answer arrives as it is written, so a step is there before its call is issued.
        "the model's answer arrived as it was being written": partial["events"] > 20,
        "a step showed before its call was issued": "activity" in kinds and "tool" in kinds
        and kinds.index("activity") < kinds.index("tool"),
        "every call of the session is a step, and none is left running": len(steps) >= max(1, calls - 2)
        and all(entries[-1].get("state") in ("done", "gone", "failed") for entries in steps.values()),
        "the page that was read shows by its host, the batch as the shoot": "Reading example.com" in labels
        and "Starting the shoot" in labels and "Waiting for the shoot to finish" in labels,
    }
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    held = f", the launch call held the session {launch_seconds[0]:.1f} s" if launch_seconds else ""
    print(f"cost ${outcome.total_cost_usd:.4f}, {outcome.num_turns} model calls{held}")
    print(f"live view: {partial['events']} partial events, {len(steps)} steps for {calls} calls: " + "; ".join(sorted(str(l) for l in labels)))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
