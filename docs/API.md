# OpenMontage Video API

A thin, async, job-based HTTP layer on top of OpenMontage. A SaaS submits a prompt (plus optional
reference files), polls the job, and downloads the finished files. Videos are produced by
OpenMontage's standard agent-driven pipelines (`AGENT_GUIDE.md`, `pipeline_defs/`, `skills/`,
`tools/`) - the API deliberately adds no production logic of its own.

> **Status:** implemented and tested end to end. Each video job runs one unattended agent session
> (Claude Agent SDK, `engine/agent/`) that follows the stock `AGENT_GUIDE.md` routing inside the
> repo, works in `projects/<job_id>/`, and is journaled message by message - the poll response
> returns that chat stream. Requires `ANTHROPIC_API_KEY`, `FAL_KEY`, and Node >= 18 on the host,
> and Linux with bubblewrap for the agent boxes (the Docker image has it; see "Agent boxes").

## Running

```bash
make api-install          # pip install -r requirements-api.txt
make api                  # uvicorn api.main:app --port 8710 --workers 1
make api-test             # pytest tests/api tests/engine (no network)
```

The default port is **8710** (deliberately uncommon; 8080 collides with too much local tooling).
Override it with `make api API_PORT=9000` / `make docker-run API_PORT=9000`.

One uvicorn worker per container on purpose: jobs run as asyncio tasks in-process and limits are
process-local. Scale out with more containers; the service answers `429 queue_full` when saturated.

Interactive API docs are served at **`http://localhost:8710/docs`** (Swagger UI, with an
Authorize button for the bearer token), plus `/redoc` and the raw schema at `/openapi.json`.

Configuration is env-driven (see `.env.example`): `FAL_KEY`, `ANTHROPIC_API_KEY`,
`OPENMONTAGE_API_TOKEN` (bearer auth), `MAX_ACTIVE_JOBS`, `MAX_QUEUED_JOBS`,
`DEFAULT_MAX_BUDGET_USD`, `JOB_TTL_HOURS`, `OPENMONTAGE_ENABLE_TOOL_API`.

## Endpoints

| Endpoint | Purpose |
|---|---|
| `POST /v1/videos` | Prompt + references + options -> `202` with a job. JSON, or multipart with `files` (+ `file_roles`). `"draft": true` creates without starting. |
| `PATCH /v1/jobs/{id}` | Edit a **draft**: `prompt`, `options`, `references` (list replaced wholesale). 409 once started. |
| `POST /v1/jobs/{id}/files` | Upload reference files straight onto a **draft** (multipart `files` + `file_roles`); appended to its references. |
| `POST /v1/jobs/{id}/start` | Validate the assembled draft and queue it (`draft -> queued`). Idempotent once started. |
| `GET /v1/jobs` | List jobs (filter by `status`, `kind`). |
| `GET /v1/jobs/{id}` | Poll: status, stage, progress, cost, warnings, error, result, and the agent chat stream (`transcript.events`; page with `?transcript_offset=<next_offset>`, `transcript_limit=0` omits it). |
| `GET /v1/jobs/{id}/files` / `/files/{name}` | List / download deliverables (the MP4s, `RUN_REPORT.md`, `journal.jsonl`, raw `transcript.jsonl`). |
| `POST /v1/jobs/{id}/budget` | Re-aim a queued or RUNNING job's paid-generation budget (`{"max_budget_usd": N}`). The server holds the agent to it: every tool call checks it within seconds, and paid calls the remaining budget cannot cover are denied, so lowering it to the current spend makes the run stop buying and export the best cut. 409 `not_adjustable` on drafts (PATCH options instead) and terminal jobs. |
| `DELETE /v1/jobs/{id}` | Cancel (queued or running). With `?purge=true`: delete a finished job now, with its project and the finished jobs built on it (409 `still_active` while one runs). |
| `POST /v1/jobs/{id}/stop` | Stop a running video job and keep it: it ends `cancelled` with `stopped: true` and error code `stopped`, with its project, agent session and cost so far kept until it is resumed or purged (never expired). A job not started yet is just cancelled. |
| `POST /v1/jobs/{id}/resume` | Continue a stopped job in a new job of kind `resume`: the same project and (forked) agent session, reusing everything it made. `options.max_budget_usd` is this run's own budget; its ledger holds only what it adds. 409 `not_resumable` unless the job was stopped; an active resume is returned instead of a second one. |
| `POST /v1/jobs/{id}/revise` | Feedback on a completed video -> revision job: the agent session is *resumed* with the feedback, in the same project, reusing every asset that still fits. A chaptered video is changed chapter by chapter (see "Chaptered videos"). |
| `POST /v1/assets` / `GET /v1/assets/{id}[/content]` | Upload once, reference by `asset_id` (de-duplicated by content). |
| `GET /healthz`, `GET /readyz`, `GET /v1/capabilities`, `GET /v1/stats` | Health and introspection. |
| `GET /v1/tools`, `POST /v1/tools/{name}/runs` | Internal: run one registry tool as a job (`OPENMONTAGE_ENABLE_TOOL_API=1`; code-executing tools are deny-listed; file inputs are `asset:<id>` strings). |

Job lifecycle: `[draft ->] queued -> running -> completed | failed | cancelled`, with `stage`, `stage_detail`,
`progress`, a cost ledger (`cost.lines`, `cost.spent_usd`) and a structured `error`
(`code`, `message`, `retryable`). The cost ledger is LIVE: while the job runs it carries the
Claude-loop estimate (the higher of the session's own per-message token usage and the box
gateway's meter; it only moves up while the job runs, and the exact SDK figure replaces it at
the end) plus what every paid tool call recorded in the job's tool ledger (a call still running
counts at its estimate, replaced by its real cost when it finishes; a successful call that reports
no cost counts at its quote) - so a poll shows real spend as it happens, and a failed, cancelled or
timed-out job keeps everything spent up to that moment. A paid tool that has no price for a call
(`PriceQuoteRequired`, e.g. a fal route nobody has priced yet) is refused inside a job, since its
spend could be neither billed nor budgeted; the agent is told to use a priced tool, and the job gets
a warning.
A revision's ledger holds only what that revision spent, Claude included: it forks the parent's
session, so a revision that failed is neither billed to the next one nor in its history. `options.max_budget_usd`
is enforced, not advisory: every tool's `execute()` checks it, so paid calls past it are denied
however the agent invokes the tool (the agent is told to export what exists), with a watchdog failing the job
(`budget_exhausted`, not retryable) if spend somehow passes 1.5x the budget. A session that ends without a
video is resumed once before the job fails with `no_video`, and a revision must export a new file. `Idempotency-Key` (header or body) makes submits safe to retry.
Interrupted jobs resume after a restart. Finished jobs expire after `JOB_TTL_HOURS`; drafts that
are never started expire `DRAFT_TTL_HOURS` (default 24) after their last edit. A stopped job never
expires until it is resumed or purged, and a job is kept while a revision or resume built on it is
kept, so the project the newest run works in stays.

## Integrating (what a SaaS backend calls)

**1. Submit** - JSON for prompt-only, multipart when sending reference images:

```bash
curl -X POST "$API/v1/videos" -H "Authorization: Bearer $TOKEN" \
  -F 'prompt=UGC-style TikTok ad for example.com - a friendly presenter shows the before/after and ends with: your first one is free.' \
  -F 'options={"duration_seconds": 15, "max_budget_usd": 5}' \
  -F 'file_roles=["presenter","before","after"]' \
  -F files=@mia.jpg -F files=@before.jpg -F files=@after.jpg
# -> 202 {"id": "job_...", "status": "running", ...}
```

`options.style` chooses how the video speaks about the product. `"promote"` (the default) is a
direct ad: it ends on a call to action. `"mention"` presents and praises the product just as
fully, and never pushes the viewer to act: no "click", "buy", "go to" or "link in bio", no web
address shown as a place to go, no discount or deadline, and no end card, spoken or on screen.
A revision or a resume keeps the style of the video it continues.

**1b. Or build the job up as a draft** - create empty, attach and edit at your own pace, then
start. Nothing runs (and nothing is spent) until the start call:

```bash
JOB_ID=$(curl -s -X POST "$API/v1/videos" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"draft": true}' | python -c "import sys,json; print(json.load(sys.stdin)['id'])")

# upload reference files straight onto the job (repeatable; appended to its references)
curl -X POST "$API/v1/jobs/$JOB_ID/files" -H "Authorization: Bearer $TOKEN" \
  -F 'file_roles=["presenter"]' -F files=@mia.jpg

# set / change the prompt and options any number of times
curl -X PATCH "$API/v1/jobs/$JOB_ID" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "UGC-style TikTok ad ...", "options": {"duration_seconds": 15, "max_budget_usd": 5}}'

# GET /v1/jobs/{id} shows a draft's current request (prompt, options, references) for review

curl -X POST "$API/v1/jobs/$JOB_ID/start" -H "Authorization: Bearer $TOKEN"   # -> 202, queued
```

A draft start is validated like a direct submit (missing prompt -> 422 `invalid_request`), and
retrying the start call on an already-started job is a harmless 200.

**2. Poll** - one call returns status, stage, spend, and the agent's chat stream. Pass the last
`next_offset` back to receive only new events (`transcript_limit=0` to skip the stream):

```python
import httpx, time

offset = 0
while True:
    job = httpx.get(f"{API}/v1/jobs/{job_id}", headers=auth,
                    params={"transcript_offset": offset}).json()
    for event in job.get("transcript", {}).get("events", []):
        print(event["kind"], event.get("text") or event.get("input") or "")   # live agent feed
    offset = job.get("transcript", {}).get("next_offset", offset)
    if job["status"] in ("completed", "failed", "cancelled"):
        break
    time.sleep(5)
```

The stream holds the raw session (`tool` and `tool_result` events carry commands, paths and
tool names: they are for you) and two kinds of event made for your customer's screen:

- `assistant`: the director's own sentences. The brief asks it to keep file, tool and model
  names, commands and costs out of them; filter them once more before you show them.
- `activity`: every step in plain words, from a fixed list of labels (never a tool, model or
  provider name, a file, a command or money):

  ```json
  {"kind": "activity", "id": "t-12", "state": "started", "code": "plan", "label": "Writing the plan"}
  {"kind": "activity", "id": "d-15", "state": "started", "code": "take", "label": "Filming take B", "age": 2}
  {"kind": "activity", "id": "d-15", "state": "done", "code": "take", "label": "Filming take B", "seconds": 21}
  ```

  One step keeps one `id`: replace what you show for it when a new event with that id arrives.
  `state` is `started` (it may come again with a more exact `label`), `done` or `failed` (with
  `seconds`, how long the step took), or `gone` (drop it: it was nothing worth showing, such as
  a second of thinking). A `started` step that began earlier says how many seconds ago in
  `age`, so a running timer can start from the right place. `code` names the kind of step, for
  an icon. A step that does two things names both, in the order it does them ("Writing the
  shot list, checking the edit"). Steps come from the session's own work (from the moment the director starts writing
  a call) and from the generation calls of its background batch, each with its real start and
  end. Poll every second or two for a view that moves.

**3. Download** - `job["result"]["video"]["name"]` is the deliverable; `GET /v1/jobs/{id}/files`
lists it alongside `RUN_REPORT.md` (the agent's own production report) and the transcripts. The
report opens with a `## Summary` section written for your customer: a few plain sentences about
the video, with no file, tool, model or provider name and no cost. Everything after it is for
you, the operator (every paid call with its cost, timings, problems), so show a customer the
summary, not the whole file:

```bash
NAME=$(curl -s -H "Authorization: Bearer $TOKEN" "$API/v1/jobs/$JOB_ID?transcript_limit=0" \
       | python -c "import sys, json; print(json.load(sys.stdin)['result']['video']['name'])")
curl -H "Authorization: Bearer $TOKEN" -o final.mp4 "$API/v1/jobs/$JOB_ID/files/$NAME"
```

A finished job also carries what the video is posted with:

- `result["cover"]`: the cover picture, a file entry like the video's (`cover.jpg`, a full-size
  frame of the video that the director chose with `kit cover`; when it chose none, the frame one
  second in). `null` only when no frame could be read. It also carries `at_seconds`: the second
  of the returned video the frame was taken at, for publishing to a network that takes a cover
  by its timestamp and not as a picture (`null` when the second is not known to be this
  video's; the picture itself is still there).
- `result["post"]`: `{"title", "description", "hashtags"}` in the video's language, written by
  the director from the script and the product's real facts and following the video's style (a
  `"mention"` video's post text has no call to action either). The title is at most 100
  characters, the description at most 500, and there are at most 8 hashtags, each without its
  `#`. `null` when the director wrote none even after the one follow-up it is given (the job
  then has a warning saying so). A `"youtube"` video keeps a description of up to 1000
  characters and up to 12 tags.

A whole `"youtube"` video (not an ad, and not the general recipe) carries three more things a
video site asks for. Each is `null` or absent when it could not be made, which never costs a
finished video:

- `result["thumbnail"]`: a file entry (`thumbnail.jpg`, 1280x720): one picture made for it and
  two to five big words, drawn by the kit so they are never misspelt.
- `result["subtitles"]`: a file entry (`subtitles.srt`): the spoken words with their times,
  from the video's own word timings. It is also the video's transcript.
- `result["post"]["chapters"]` (chaptered videos): the chapter list for the player,
  `[{"seconds": 0, "time": "0:00", "title": "..."}]`, timed from the lines the plan's sections
  start on. It follows the site's own rules (the first at 0:00, at least three, each at least
  ten seconds) and is left out when they cannot be met.

**4. Revise** - feedback resumes the SAME agent session in the same project (assets are reused,
only what the feedback touches is regenerated):

```bash
curl -X POST "$API/v1/jobs/$JOB_ID/revise" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"feedback": "Make the hook text bigger and the music quieter."}'
# -> 202 with a new job id; poll it the same way
```

Costs land in `job["cost"]`: `spent_usd` plus per-item `lines` (the Claude agent spend is exact;
generation lines come from the agent's own cost log). A 15 s presenter video measures about
$1.50 all-in and ~9 minutes wall time on Haiku 5.5. A revision job's ledger holds only what that
revision spent: it works in the first job's project and keeps logging to the same cost log, so
the entries the log already held when the revision started are not counted again (the baseline
is kept per job, so a revision resumed after a restart keeps its own earlier entries).

## Chaptered videos (a long YouTube video)

A `"youtube"` video runs from 30 seconds to 30 minutes (`duration_seconds` up to 1800). Above 90
seconds it is made in chapters of about a minute (`segmented`, `chapter_seconds`): the job is of
kind `series`. One director plans the whole video (script, presenter, voice, look, thumbnail, post
text), the chapters are made at the same time by a director each, and code joins them under one
music bed. `max_parallel_chapters` caps how many are made at once (unset: as many as the server
runs agent sessions at once; the rest follow as chapters finish). `max_budget_usd` may be up to
500: a half-hour video's paid generation runs to about 100. A video above five minutes gets its
music as several tracks crossfaded into one bed, and a lighter picture setting at the join.

Everything a client does with a video job it does with this one, through the same calls:

- **Poll** `GET /v1/jobs/{id}`. `cost` shows the chapters' spend while they are made, line for
  line (`ch2 <item>`; a chapter's try that failed stays on it as `ch2 (try 1) <item>`), so a live
  meter moves and `cost.spent_usd` is the whole video's. `transcript.events` carries the chapters'
  sentences and steps too, each with `"chapter": <number>` (a step's id is `c<number>-<its id>`).
  `chapters` lists every chapter: `index`, `title`, `seconds`, `status` (`waiting`, `queued`,
  `running`, `completed`, `failed`, `cancelled`, `stopped`), `stage`, `progress`, and `changing`
  while a change to it is being made. It is an empty list while the video is still being planned.
- **Budget** `POST /v1/jobs/{id}/budget`. What is left of the new budget after everything bought
  so far is shared among the chapters still to finish. Lowered to the paid spend, the chapters being
  made stop buying and finish with what they have, and a chapter not yet started is not started.
- **Stop** `POST /v1/jobs/{id}/stop` stops every chapter being made and keeps all of it: the plan,
  the finished chapters and the ones in progress.
- **Resume** `POST /v1/jobs/{id}/resume` makes only what is missing, in a new job of kind `resume`
  that bills only what it adds: the plan is never paid twice, a finished chapter is kept, a chapter
  that was being made goes on in its own session. A video also stops ITSELF, with everything kept,
  when it cannot go on: `error.code` is `chapter_failed` (a chapter failed twice; the others were
  still finished first) or `budget_reached` (the budget cannot start the remaining chapters). It
  ends `cancelled` with `stopped: true`, exactly like a stop by the client, and a resume continues it.
- **Revise** `POST /v1/jobs/{id}/revise` on the finished video (the `series` job, the resume that
  finished it, or an earlier revision). The showrunner's own session reads the request and decides
  which chapters it touches; each of those is changed by its own director in its own project, the
  others are not opened, and the video is joined again. A change to the music alone makes a new bed
  and joins; a change to the post text or the thumbnail alone touches no chapter and keeps the joined
  video. The result has `revision`: `{"summary", "chapters": [2], "music", "post", "thumbnail"}`.
  A request that needs another video (another presenter, voice, topic, or changes to most chapters)
  fails with `revision_too_large` and the reason in plain words; one that names nothing fails with
  `revision_empty`. A revision that fails changes nothing: the video, its post text and its
  thumbnail stay as they were. A revision can be stopped and resumed like any job.

A chaptered video's jobs (its chapters, its resumes, its revisions) are kept as long as any one
of them is: a change made on the third day still joins the chapters made on the first.

## Docker

```bash
make docker-build
make docker-run           # --init --shm-size=2g, /data volume, and the three box options below
```

Every video job's agent runs in its own box (see "Agent boxes" below), which needs three options on
the container:

- `--security-opt seccomp=docker/seccomp-openmontage.json`: Docker's default profile refuses the
  namespace calls bubblewrap needs; this one allows them and still refuses the kernel
  administration calls nothing here uses.
- `--security-opt systempaths=unconfined`: lets a box forbid nested boxes.
- `--security-opt apparmor=unconfined`: on hosts that run AppArmor (Ubuntu), Docker's
  `docker-default` profile forbids `mount` and `pivot_root`, which bubblewrap needs to build a box.
  Hosts without AppArmor (Docker Desktop) ignore it.

The container runs as an ordinary user (uid 10001) with no capabilities, and each box still applies
on top. Without these options, video jobs fail with `agent_unavailable` instead of running unboxed,
and `GET /readyz` answers 503 with `agent_box: false` and the reason under `problems`, so a deploy
can check the box without running anything in the container. After a rebuild, run
`python scripts/agent_box_check.py` in the container (no cost), `python scripts/kit_box_check.py`
(no cost: a small video made with the video kit inside a box), then `scripts/agent_session_smoke.py`
(about $0.01). After a change to the job brief, the guide or the kit, `scripts/kit_authoring_probe.py`
rehearses the director's planning step on real prompts, in a throwaway container: model calls only,
nothing can be bought, and without `--spend` it calls no model at all (see the script).

## Deploying from the pipeline

`.github/workflows/docker-publish.yml` can put every build of `main` in place on a Docker host:
tests, image, then one SSH request to the host. The deploy job is off until a repository sets it up
(below), so a copy of this repository never tries to deploy anywhere.

What happens on the host (`docker/deploy/`):

1. The pipeline's key may run one command there, `server-entry.sh`. It accepts
   `deploy sha256:<digest>` and nothing else, pulls that build of the repository named in the host's
   `deploy.json`, takes `deploy.py` out of the image and runs it. So the deploy logic arrives with
   every build and nothing on the host has to be edited when it changes.
2. `deploy.py` takes a lock and the build's security profile (out of the image, so the two always
   match). When the running container already has the same contents and the same settings it stops
   there: a push that changes nothing in the image restarts nothing.
3. Otherwise it waits up to `quiet_wait` seconds for a moment with no job running, stops the
   container (a running job is parked and continues after the start, see "Endpoints"), keeps it
   aside, starts the new build and waits for `GET /readyz`.
4. A build that does not get ready is removed and the previous container is started again, and the
   run fails. What that build logged stays on the host (`releases/<time>/failed.log`), never in the
   pipeline's log, which is public in a public repository.
5. Images of this repository other than the new and the previous one are deleted.

Exit codes of the run: 0 in place (or nothing to do), 1 not in place and what ran before runs again
(or nothing ran before), 2 not in place and the previous build did not come back, 64 refused, 75
another deploy is running.

### Setting it up, once

On the host, one folder (the examples use `/opt/openmontage`, mode 700) with three files:

- `engine.env`: the container's settings (`--env-file`), keys included. It never leaves the host.
- `deploy.json`: how the container is run on this host. For example:

  ```json
  {
    "repository": "ghcr.io/<owner>/openmontage-api",
    "env_file": "/opt/openmontage/engine.env",
    "publish": ["127.0.0.1:8710"],
    "cpuset": "0-5",
    "memory": "8g"
  }
  ```

- `deploy`: a copy of `docker/deploy/server-entry.sh`, mode 700.

And one line in the login's `~/.ssh/authorized_keys`, which ties the pipeline's key to that script
and to nothing else:

```
restrict,command="/opt/openmontage/deploy" ssh-ed25519 AAAA... pipeline
```

The host needs Docker and `python3` (3.6 or newer). A private image also needs the host logged in
to its registry.

| `deploy.json` | Meaning | Default |
|---|---|---|
| `repository` | the only image repository this host deploys | required |
| `env_file` | absolute path of the settings file | required |
| `publish` | host addresses that reach the API, each `IP:PORT` (the container listens on 8080) | required |
| `probe` | the address `/readyz` is asked on | the first of `publish` |
| `name` | the container's name | `openmontage-api` |
| `volume` | a Docker volume, or an absolute folder, mounted at `/data` | `openmontage-data` |
| `cpuset`, `memory` | `--cpuset-cpus` and `--memory` | not set |
| `shm_size` | `--shm-size` | `2g` |
| `stop_timeout` | seconds a stopping container gets to park its jobs | 40 |
| `ready_timeout` | seconds a started build gets to answer ready | 180 |
| `stable_seconds` | it must still be ready this long after its first yes | 5 |
| `quiet_wait` | seconds to wait for a moment with no job running; 0 never waits | 600 |
| `keep_releases` | how many release folders (the runs' records) are kept | 10 |

A spec with any other key is refused, and so is any value that is not what the table says: nothing
in it is ever passed to a shell. The three box options and `--init` are always applied.

In the repository's settings:

- an environment named `production`, limited to the `main` branch, with the secrets `DEPLOY_HOST`,
  `DEPLOY_PORT`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` (the private key) and `DEPLOY_KNOWN_HOSTS` (the
  host's `known_hosts` lines; for a port other than 22 they have the `[host]:port` form);
- the repository variable `DEPLOY_ENABLED` set to `true`.

### By hand

"Run workflow" on `main` with `image_tag` empty tests, builds and deploys as a push does. A changed
`engine.env` or `deploy.json` on the host takes effect with it. With `image_tag` set to an existing
tag (`sha-<commit>`) nothing is built and that build is deployed: this is how to go back.

The pipeline also starts each build once on its own runner, through the same two files ("Rehearse
the deploy on the runner"). That job never holds a deploy back.

## Agent boxes

A video job's agent is driven by the customer's prompt, so it never runs next to the server. Each
session's Claude CLI, and everything it starts, runs in a bubblewrap box (`engine/sandbox/`) that has:

- the system and the repository read-only, the job's project folder and a private `/tmp` writable,
  and nothing else of `/data`;
- its own process list (the server's processes and environment are not visible) and no network of
  its own;
- an environment built from a list: no provider key, no API token. A provider key's name is set to
  a placeholder so tools still see their provider as configured.

It reaches the outside through three sockets the API serves for that job only:

- **Claude gateway** (`gateway.py`): the CLI's `ANTHROPIC_BASE_URL`. The box holds a token valid for
  this job while it runs; the gateway accepts only that token, only the Messages API, only the
  job's models (`OPENMONTAGE_AGENT_MODEL` and small `claude-haiku-*` side models), meters usage and
  stops at 1.5x `AGENT_MAX_CLAUDE_USD`, then adds the real key.
- **Paid-tools desk** (`desk.py`): `BaseTool.execute` hands every call of a tool with runtime API or
  HYBRID to the desk, which refuses input URLs that are not on the public internet, holds the call to
  the budget, runs it in a short-lived provider box (the keys and the network, but only this project
  and the agent box's `/tmp`), and writes the ledger in the job folder the box cannot see. Local
  tools run in the agent box and are only noted, so the stage still follows what ran. A call
  identical to one still running for the job (the same tool and inputs, as a batch script asking
  for one picture from two places produces) waits for it and is handed its result at no cost; the
  same call after the first has finished is a deliberate redo and runs again.
- **Web proxy** (`webproxy.py`): the box's `HTTP(S)_PROXY`, for WebFetch and downloads. Public
  addresses on ports 80 and 443 only, checked after the name resolves; a byte budget per job and a
  `web.log` in the job folder.

`OPENMONTAGE_AGENT_SANDBOX=required` is the image's setting; `off` runs the agent unboxed and is for
development hosts and the test suite only.

A video kit render keeps Chrome's temporary files in the box's own memory filesystem (`/dev/shm`),
not in the job folder on disk. Remotion starts Chrome so that its shared memory, the frames it hands
between its own processes, lives in files under its temp folder; on disk that is 7 to 8 GB of writes
for a 30 second video, and a slow disk then sets the pace of the render (the same project: 115 to
139 s on disk, 29 to 31 s in memory, frame for frame the same picture). In memory it is about 1 GB
for each render in progress. The kit uses `/dev/shm` only when it is a memory filesystem with at
least 2 GB free and writes which it was into `renders/kit_render.json` (`chrome_temp`); the rule is
in `remotion-composer/kit/engine/browserTemp.ts`. `KIT_CHROME_TEMP=disk` on the container switches
this off for every job.

## Drawing in the cloud

A video's final draw is the heavy step: on this machine it holds about 4.6 GB of memory for about a
minute (Chrome, Remotion's frame cache for the clips, the encoder), so the memory of the server sets how
many videos can finish at the same moment. `KIT_RENDER=cloud` on the container moves that one step to
Remotion Lambda. Everything else of a job stays where it is.

- `kit render` stages the project as always, then asks for the draw before it opens a browser. In a job
  the request is a paid tool call like any other (`cloud_render`, `tools/video/cloud_render.py`): the
  paid-tools desk holds it to the budget, runs it in a provider box and writes its real cost into the
  ledger. The agent box still has no network and none of the credentials.
- The provider box uploads the composition with the video's media to the server's own S3 bucket, draws it
  with the deployed function, downloads the file to `renders/<name>_raw.mp4` and deletes what it uploaded
  (`remotion-composer/kit/cli/cloud.mjs`). The drawn file is deleted too, and expires by itself after a
  day if a call was cut off; an upload left behind by such a call is removed by a later one.
- `kit render` then finishes the file exactly as after a local draw (sound, colour tags, checks), and
  `renders/kit_render.json` says `renderer: "cloud"` with what the upload, the draw and the download took.
- If the draw does not come back as a file, for any reason, `kit render` draws on this machine as before
  and the record says why (`renderer: "local"`, `cloud.error`). A video is never lost to the cloud step.

Measured with 15, 29 and 58 second videos (2026-12-19): an upload of 12 to 25 s, a draw of 30 to 45 s, a
download of 3 s, for $0.026, $0.05 and $0.10 in function time. The same 15 second video drawn on this machine
took 46 s. The cloud leaves this machine holding under 1 GB instead of 4.6 GB. Five at once (2026-11-16) did
not slow each other's draw; their uploads shared the line.

Both draws use the same picture settings (`remotion-composer/kit/engine/draw.ts`), and every frame is
captured as PNG. Remotion's default is JPEG, which is faster to capture but puts wrong colours into the file:
a JPEG holds BT.601 numbers, and the BT.709 setting labels them without converting (about 6 levels off on
average and up to 20 on a colour chart, against 1 to 3 with PNG).

Setting it up, once per AWS account and region:

1. A role and a user with the two policies Remotion prints (`npx remotion lambda policies role` and
   `... policies user`), and `npx remotion lambda policies validate`.
2. `npx remotion lambda functions deploy` with the same Remotion version as `remotion-composer`'s
   `@remotion/lambda` (the function is found by its version). A function with 3008 MB of memory, 4096 MB
   of disk and a 300 second timeout drew every video above.
3. On the container: `REMOTION_AWS_ACCESS_KEY_ID`, `REMOTION_AWS_SECRET_ACCESS_KEY`, `REMOTION_AWS_REGION`
   and `KIT_RENDER=cloud`.

Each function draws 8 frames: 55 functions for a 15 second video, 113 for 30 seconds, and never more than 180
(a longer video gets more frames for each). A draw lasts as long as its slowest piece, so heavy moments are
what to look at when one is slow. An account's limit on functions running at once sets how many videos can be
drawn in the same moment (`npx remotion lambda quotas`); a draw that finds none free falls back to this
machine. `KIT_CLOUD_FRAMES_PER_FUNCTION` gives each function more frames, which uses fewer of them for one
video and takes longer. `@remotion/lambda` has to stay at exactly the version of the other Remotion packages.

## A voice for each video

A video with a spoken script gets one voice, made for its presenter (`tools/audio/voiceover_tts.py`,
`lib/eleven_voices.py`). The director describes the speaker; the tool designs a voice from that
description (ElevenLabs Voice Design), saves it, and speaks every line with Eleven v4 Turbo. Set
`ELEVENLABS_VOICE_API_KEY` to switch it on. Without the key every video is spoken by a stock voice
through fal, chosen by the presenter's gender and age.

- **The voice is kept as long as the video.** It is saved on the ElevenLabs account under the name
  `om-<installation id>-<job id>`, so a revision speaks a changed line in the same voice. The
  cleanup that removes a job after `JOB_TTL_HOURS` removes its voice in its next round (every 15
  minutes); a deleted job's voice goes the same way.
- **What the account limits, and what happens then.** Voices saved at once: a new video that finds
  no slot free removes the oldest voice this installation keeps (never one younger than 20 minutes,
  never a voice it did not make). When no voice can be saved (the month's voice creations are used
  up, no slot can be freed, a save is refused, a line will not be spoken) the call goes down an
  order by itself, and the job gets a warning that says why:
  1. the saved voice, as above;
  2. **the design's own recording.** A design speaks any text of 100 to 1,000 characters in the
     new voice, and a design that saves nothing uses no slot and none of the month's creations
     (ten in a row moved only the character count). So the whole script is given as that text
     and the recording is cut into the lines (`lib/videokit/cut.py`: the transcriber finds the
     words, each cut is moved into the pause between two lines). The voice still fits the
     presenter. It cannot speak again;
  3. a stock voice through fal, chosen by the presenter's gender and age. Also at once when the
     design itself is refused (a description that names a real person), ElevenLabs cannot be
     reached, too few characters are left, or the script is longer than 1,000 characters.

  Every line comes from the same step. A video never has two voices.
- **A revision of a video whose voice is gone** (removed to make room) **or was a recording** keeps
  its spoken words and says so. It does not speak one line in another voice.
- **`VOICEOVER_FIRST_CHOICE=recording`** makes every new video start at step 2: no voice is ever
  saved, so the month's limit and the slots do not matter, at about twice the price a video and
  without changing a spoken line later. Unset, the order starts at the saved voice.
- **Cost.** ElevenLabs reports each spoken line in its own units, and a design counts the
  characters of its text once. The tool adds them up and turns them into dollars at
  `ELEVENLABS_USD_PER_1K_UNITS` (default 0.35). That line of a job's cost is the tool's own figure:
  unlike a fal line, it cannot be checked against the provider's bill call by call. About $0.07 for
  a 30 second script with a saved voice, about $0.15 as a recording (the whole script is the
  design's text). A call that goes down the order costs what its steps cost.
- **Two installations on one account** (a local one and a server) each need their own
  `OPENMONTAGE_INSTANCE_ID`; each then removes only its own voices. They still share the account's
  slots and monthly counts.
- The key under the name `ELEVENLABS_API_KEY` works too, but that name also switches on the direct
  ElevenLabs tools (single lines, music, soundtracks) for every job, on the same allowance.

## Enhanced realism

`options.realism` (`off` by default; `basic`, `high` or `extreme`) runs PhotoRealify's pipeline on
every photo a video is made from, before any take or clip is made from it: an OpenAI image edit
with the level's prompt (GPT Image 2.5 Sunburst, quality high, size auto), then fal's Topaz
generative upscale (Wonder 3.5, 2x, PhotoRealify's face settings). The presenter portrait gets it
first, so every take and every variant of the presenter starts from the realistic face. Graphics
with text (screens of apps, diagrams, text cards, logos) are made with `realism: false`, and a
transparent cut-out never gets it. The code is `tools/graphics/realism.py`; a test pins its prompts
and settings to PhotoRealify's (`apps/upscale/backend/handler.py` in MultiSaaS).

- **Time:** about a minute per picture, five at a time per job (the desk queues the rest). A
  2-minute chaptered video took 12.6 minutes instead of 9.6.
- **Cost:** about $0.13 to $0.15 per picture (the edit at the usage OpenAI reports, the upscale at
  $0.08 per started 8 megapixels), about $1 per minute of video. **Raise `max_budget_usd` by about
  that much when the option is on** (a 2-minute video: about $2 more), or the video can run out of
  budget before its last pictures and clips. The pass's cost sits on each picture's own cost line.
- **Failures:** each step gets three rounds within six minutes. A step that still fails leaves the
  picture as generated (or realistic but not enlarged), and the job's warnings name it.
- **Sizes:** the result is 3072x2048; the video models and image edits are sent a 2048-pixel copy
  (`tools/media_inputs.py`).

## High quality

`options.quality` (`normal` by default, or `high`) decides what the moving footage is made with. In a
`high` job every presenter take and every clip is made on Meta's Muse Video 2 (720p, people who move
and gesture like people); a `normal` job uses H3 Max Turbo, as before. Pictures, voice, music,
captions and the edit are the same in both. The director calls the same two tools either way: they
read the option from the project's `.job.json` and switch by themselves (`tools/video/muse.py`), so a
`high` job never falls back to the fast model by habit and a `normal` one cannot reach Muse. A
revision, a resume and every chapter keep the quality of the video they belong to.

- **Cost:** $0.08 a second of footage, in whole seconds, 4 at least (H3 Max Turbo: $0.04). Settlement
  replaces it with fal's real bill, which is half of that until 1 January 2027. **Raise
  `max_budget_usd` by about $0.50 plus $0.05 per second of video when the option is on.**
- **Time:** 40 to 60 seconds a take and 30 to 40 a clip, made at the same time: one or two minutes
  more per video.
- **Failures:** when the provider is busy a request fails within seconds, unbilled; it is sent again
  for up to four minutes. One its content check refuses is sent once more. When there is still no
  clip after that, or none within six minutes, that one is made on the full H3 Max model at the same
  price, and the job's warnings name it. So a high quality video is never lost to the model, and the
  warnings say how often it did not deliver.
- **No lip repair:** a take whose lips are wrong is made again.

## Design notes

- `engine/jobs/` - disk-backed job store (atomic writes), FIFO resource limiters that queue
  (never fail) jobs, an asyncio job manager with admission control, cancel, restart recovery and
  TTL cleanup.
- `engine/agent/` - the `VIDEO` / `REVISE` runners: `brief.py` renders the unattended brief
  (prompt + references + the locked production rules + the generation budget with
  degrade-gracefully semantics), `session.py` runs one Claude Agent SDK session (scrubbed env,
  auth self-check, per-message journal, cost from the result message, and one continuous turn: a
  tool allow-list, long Bash limits, background tasks off), `runner.py` maps tool calls to job
  stages live, mirrors the job's tool ledger (`lib/job_ledger.py`, written from
  `tools/base_tool.py`) into the cost lines, persists the session id for restart-resume, keeps
  the session itself in the project on the data volume so revisions and resumes survive a
  redeploy, stops anything a finished session left running, and collects `exports/` + `RUN_REPORT.md` into job files. The SDK version is pinned because it
  decides how sessions behave: after a rebuild or upgrade run `scripts/agent_session_smoke.py`
  in the container (about $0.01, no paid tools). Agent model/limits: `OPENMONTAGE_AGENT_MODEL`
  (default `claude-haiku-5-5`), `AGENT_MAX_TURNS`, `AGENT_WALL_TIME_MINUTES`,
  `AGENT_MAX_CLAUDE_USD`, `AGENT_CONCURRENCY`. The generation budget per job is
  `options.max_budget_usd` (default `DEFAULT_MAX_BUDGET_USD`).
- `engine/runners.py` - `TOOL_RUN` wraps one registry tool (internal API).
- `engine/assets.py` - uploaded references, SHA-256 de-duplicated, with an SSRF guard for URL
  ingestion.
