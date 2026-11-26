"""Local GPU mode end to end, free: one take and one clip made on the local gateway (FalClone).

Run it inside an engine container whose OPENMONTAGE_LOCAL_FAL_URL names the gateway, with a portrait
and a short spoken line (a few seconds):

    docker exec -w /app openmontage-api-local python scripts/local_fal_smoke.py \
        --image /tmp/smoke/face.png --audio /tmp/smoke/line.wav

The take (h3max-turbo) and the clip (h3-max-turbo, image to video) are made at 480P unless
--resolution says otherwise. It checks that each was made on the gateway and booked at $0 with no
fal ids, that each file is as long as the gateway makes it, and that the take needed no speed fit
(its clip is as long as the voice it was sent). Nothing goes to fal: the inputs travel inline.
The tools run in this process, so the engine's GPU line is not part of it. Exit 0 when every check
passes, 1 when one fails, 2 when local mode is off.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--image", required=True, help="a portrait (png or jpg)")
    parser.add_argument("--audio", required=True, help="a spoken line of a few seconds (wav or mp3)")
    parser.add_argument("--out", default="/tmp/local_fal_smoke", help="where the files go")
    parser.add_argument("--resolution", default="480P", choices=["480P", "768P"])
    parser.add_argument("--clip-seconds", type=float, default=3.0, help="the clip asked for (made at 5 s or more)")
    parser.add_argument("--skip-clip", action="store_true", help="make the take only")
    args = parser.parse_args(argv)

    from tools import fal_gateway
    from tools.analysis.audio_probe import probe_duration
    from tools.avatar.fal_avatar import FalAvatar
    from tools.video.h3_max_video import H3MaxVideo

    if not fal_gateway.enabled():
        print(f"STOP: {fal_gateway.URL_ENV} is not set, so local GPU mode is off")
        return 2
    print(f"{fal_gateway.describe()}, mode {fal_gateway.mode()}, {args.resolution}")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []

    def check(ok: bool, what: str) -> None:
        print(("PASS  " if ok else "FAIL  ") + what)
        if not ok:
            failures.append(what)

    # -- the take -----------------------------------------------------------------------------------
    started = time.monotonic()
    take = FalAvatar().execute({"image_path": args.image, "audio_path": args.audio, "model": "h3max-turbo",
                                "resolution": args.resolution, "output_path": str(out / "take.mp4")})
    took = time.monotonic() - started
    check(take.success, f"the take was made in {took:.0f} s" + ("" if take.success else f": {take.error}"))
    if take.success:
        data, job = take.data, take.data.get("resume_job") or {}
        check(str(data.get("gateway") or "").startswith("the local GPU gateway"), "it was made on the gateway")
        check(take.cost_usd == 0.0 and not data.get("request_ids"), "it is free and carries no fal ids")
        check(bool(data.get("local_request_ids")), f"it kept the gateway's request id {data.get('local_request_ids')}")
        check("plate_fit" not in job, f"its clip ({job.get('plate_clip_seconds')} s) is as long as the voice it "
                                      f"was sent ({job.get('plate_audio_seconds')} s), so no speed fit")
        length, line = data.get("duration_seconds"), job.get("audio_seconds")
        check(length is not None and line is not None and abs(float(length) - float(line)) < 0.2,
              f"the delivered take runs {length} s for a line of {line} s")

    # -- the clip -----------------------------------------------------------------------------------
    if not args.skip_clip:
        started = time.monotonic()
        clip = H3MaxVideo().execute({
            "prompt": "The person in the picture smiles and nods slowly, the camera pushes in a little.",
            "image_path": args.image, "duration": args.clip_seconds, "resolution": args.resolution,
            "output_path": str(out / "clip.mp4")})
        took = time.monotonic() - started
        check(clip.success, f"the clip was made in {took:.0f} s" + ("" if clip.success else f": {clip.error}"))
        if clip.success:
            data = clip.data
            check(data.get("provider") == fal_gateway.PROVIDER, "it was made on the gateway")
            check(clip.cost_usd == 0.0 and not data.get("request_ids"), "it is free and carries no fal ids")
            expected = fal_gateway.clip_frames(args.clip_seconds) / fal_gateway.FPS
            length = probe_duration(str(out / "clip.mp4"))
            check(length is not None and abs(float(length) - expected) < 0.25,
                  f"it runs {length} s, the gateway's clip for {args.clip_seconds:g} s being {expected:.2f} s")

    print(f"{'OK' if not failures else 'FAILED'}: {len(failures)} check(s) failed; files in {out}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
