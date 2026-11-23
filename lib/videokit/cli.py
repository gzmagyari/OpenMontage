"""`kit`: one command for a video job. Run it in the project directory.

  kit init [--look NAME]     stage composition/ (entry file, scene registry, edit skeleton, look)
  kit look NAME [--force]    copy another starter look into the job (before restyling it)
  kit voice [--model base]   after the lines are spoken: prepare audio, time the words, lay the spine
  kit lengths                how long each recording is in the video (pauses tightened), and the total
  kit check [--draft]        check the edit; --draft accepts files that are still generating
  kit sheet [--draft]        one sheet of the telling frames, with layout findings
  kit mix                    the soundtrack: voice on the spine, music under it, -14 LUFS
  kit render [--name NAME]   the final video into exports/, verified
  kit cover [--at SECONDS]   one frame of the finished video as exports/cover.jpg (the post's cover)
  kit thumbnail --image FILE --words "..." [--accent "..."] [--side left|right]
                             a 1280x720 thumbnail: the picture with big drawn words (exports/thumbnail.jpg)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from lib.videokit import KIT_DIR

NODE_COMMANDS = {"check", "sheet", "render", "resolve"}


def _option(args: list[str], name: str, default: str | None = None) -> str | None:
    flag = f"--{name}"
    if flag in args:
        index = args.index(flag)
        if index + 1 < len(args):
            return args[index + 1]
    return default


def _node(project: Path, command: str, rest: list[str]) -> int:
    return subprocess.call(["node", str(KIT_DIR / "cli" / "kit.mjs"), command, "--project", str(project), *rest])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"help", "-h", "--help"}:
        print((__doc__ or "").strip())
        return 0
    command, rest = args[0], args[1:]
    project = Path(_option(rest, "project", ".") or ".").resolve()
    if "--project" in rest:
        index = rest.index("--project")
        del rest[index:index + 2]

    known = NODE_COMMANDS | {"init", "look", "voice", "mix", "cover", "thumbnail"}
    if command in known and command != "init" and not (project / "composition").is_dir():
        print(f"kit: {project} is not a job's project directory (it has no composition/). "
              f"Run kit there, or pass --project DIR.", file=sys.stderr)
        return 2
    if command in NODE_COMMANDS:
        return _node(project, command, rest)

    if command == "init":
        from lib.videokit.stage import DEFAULT_LOOK, stage_workspace
        made = stage_workspace(project, look=_option(rest, "look", DEFAULT_LOOK) or DEFAULT_LOOK)
        print("Staged: " + (", ".join(made) if made else "nothing new (the workspace was already there)"))
        print("Write the edit in composition/edit.json, restyle composition/src/look/tokens.ts, then `kit check --draft`.")
        return 0

    if command == "look":
        from lib.videokit.stage import looks, set_look
        names = [a for a in rest if not a.startswith("--")]
        if not names:
            print("Starter looks: " + ", ".join(looks()))
            return 0
        try:
            set_look(project, names[0], force="--force" in rest)
        except ValueError as exc:
            print(f"kit: {exc}", file=sys.stderr)
            return 2
        print(f"composition/src/look is now the {names[0]!r} starter. Restyle tokens.ts for this video.")
        return 0

    if command == "voice":
        from lib.videokit import voice
        try:
            made = voice.prepare(project, model_size=_option(rest, "model", "base") or "base")
        except voice.VoiceError as exc:
            print(f"kit: {exc}", file=sys.stderr)
            return 2
        print(voice.summary(made))
        return 0

    if command == "mix":
        from lib.videokit import mix
        # The video's length comes from the resolved timeline, so sound and picture end together.
        total, sounds = None, []
        if _node(project, "resolve", ["--draft"]) == 0:
            try:
                resolved = json.loads((project / "work" / "kit" / "resolved.json").read_text(encoding="utf-8"))
                total = resolved["durationInFrames"] / resolved["fps"]
                sounds = list(resolved.get("sounds") or [])
            except (OSError, ValueError, KeyError):
                total, sounds = None, []
        try:
            made = mix.build(project, total_seconds=total, sounds=sounds)
        except mix.MixError as exc:
            print(f"kit: {exc}", file=sys.stderr)
            return 2
        length = f"{made['seconds']:.2f} s" if made["seconds"] else "the length of the voice"
        music = f" with {made['music']}" if made["music"] else ", no music"
        effects = f", {made['sounds']} sound effect(s)" if made.get("sounds") else ""
        print(f"Mixed {made['voice_parts']} voice part(s){music}{effects} into {made['file']} ({length}). The edit uses it automatically.")
        return 0

    if command == "thumbnail":
        from lib.videokit import thumb
        picture, words = _option(rest, "image"), _option(rest, "words")
        if not picture or not (words or _option(rest, "accent")):
            print('kit: thumbnail needs --image FILE and --words "..." (plus --accent "..." for the line in the '
                  "accent colour, and --side left|right: the side the words stand on).", file=sys.stderr)
            return 2
        try:
            made = thumb.make(project, image=picture, words=words or "", accent=_option(rest, "accent"),
                              side=_option(rest, "side", "right") or "right", colour=_option(rest, "colour"))
        except thumb.ThumbnailError as exc:
            print(f"kit: {exc}", file=sys.stderr)
            return 2
        print(f"Thumbnail: {made['file']} ({made['width']}x{made['height']}), words on the {made['side']}: "
              f"{' / '.join(made['words'] + made['accent'])}. Look at it once: the face clear, every word readable "
              "at the size of a stamp, nothing important under the words.")
        return 0

    if command == "cover":
        from lib.videokit import cover
        raw = _option(rest, "at")
        try:
            at = float(raw) if raw is not None else None
        except ValueError:
            print(f"kit: --at takes a second of the video, such as 1.5 (got {raw!r})", file=sys.stderr)
            return 2
        try:
            made = cover.make(project, at=at)
        except cover.CoverError as exc:
            print(f"kit: {exc}", file=sys.stderr)
            return 2
        print(f"Cover: the frame at {made['at']:.2f} s of {made['video']} is {made['file']} "
              f"({made['width']}x{made['height']}). Look at it once: the face clear, the words on it readable.")
        return 0

    if command == "lengths":
        from lib.videokit import voice
        try:
            rows = voice.lengths(project)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"kit: the recordings could not be measured: {exc}", file=sys.stderr)
            return 2
        if not rows:
            print("kit: no recordings in assets/audio yet.", file=sys.stderr)
            return 2
        by_id = {row["id"]: row for row in rows}
        groups: list[tuple[str, list[str]]] = []
        try:
            plan = json.loads((project / "artifacts" / "series.json").read_text(encoding="utf-8"))
            for number, chapter in enumerate(plan.get("chapters") or [], start=1):
                groups.append((f"chapter {number}", [str(line.get("id")) for line in chapter.get("lines") or []]))
        except (OSError, ValueError, AttributeError):
            groups = []
        for row in rows:
            print(f"{row['id']}: {row['seconds']:.2f} s in the video ({row['raw']:.2f} s recorded)")
        for name, ids in groups:
            missing = [i for i in ids if i not in by_id]
            total = sum(by_id[i]["seconds"] for i in ids if i in by_id)
            print(f"{name}: {total:.2f} s" + (f" (no recording yet for {', '.join(missing)})" if missing else ""))
        print(f"total: {sum(row['seconds'] for row in rows):.2f} s in the video "
              f"({sum(row['raw'] for row in rows):.2f} s recorded). Plan with the first figure: "
              f"pauses are tightened when the video is made.")
        return 0

    print(f"kit: unknown command {command!r}. Try `kit help`.", file=sys.stderr)
    return 2
