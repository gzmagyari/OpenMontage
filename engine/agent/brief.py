"""Builds the unattended-run brief for one video job.

The template generalizes the two trial briefs that produced user-accepted
videos (2026-11-05): unattended preamble, delegated approvals, the locked
audio-first production rules, review gates, budget-with-graceful-degrade,
and the report/exports contract the runner collects afterwards.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

# The one image model for every generated image (owner's choice, 2026-11-07): as real-looking as
# Sunburst and about three times faster (10 s against 34 s for a high 1024x1536 portrait).
IMAGE_MODEL = "gpt-image-2.6-flare"
IMAGE_QUALITY = "high"

# One suggested presenter per run, picked from the job id. Left to its own defaults, every run
# describes the same person (five November 2026 runs all wrote a late-20s woman, shoulder-length
# brown hair, hoop earrings, window light) and the image model renders what reads as the same
# woman in every video. The card varies with the job; the director adapts it to the product.
_AGES = ["early 20s", "mid 20s", "early 30s", "late 30s", "mid 40s", "early 50s", "60s"]
_GENDERS = [("woman", "her"), ("man", "his")]
_HERITAGES = ["Black", "East Asian", "South Asian", "Latin American", "Middle Eastern", "white",
              "Southeast Asian", "mixed-heritage"]
_HAIR = ["short cropped hair", "curly shoulder-length hair", "long hair tied back", "a buzz cut",
         "a neat afro", "salt-and-pepper short hair", "a loose bun", "box braids",
         "slicked-back dark hair", "a short grey crop"]
_WARDROBE = ["a denim jacket over a white tee", "a plain black t-shirt", "a checked flannel shirt",
             "a grey hoodie", "a navy blazer over a t-shirt", "a chunky knitted jumper",
             "an open-collar linen shirt", "a work apron over a henley", "a retro track jacket",
             "a dark turtleneck"]
_SETTINGS = ["in a bright kitchen", "on an evening city street",
             "in a home office lit by a warm desk lamp", "on a sunlit balcony",
             "at a workshop bench", "in the driver's seat of a parked car in daylight",
             "at a gym entrance", "on a leafy park path", "in a quiet cafe corner",
             "at a tidy studio desk in soft light"]


def presenter_card(job_key: str) -> str:
    """A concrete presenter suggestion: stable for one job, different across jobs."""
    digest = hashlib.sha256(job_key.encode("utf-8")).digest()

    def pick(options: list, index: int):
        return options[digest[index] % len(options)]

    gender, pronoun = pick(_GENDERS, 0)
    return (f"a {pick(_HERITAGES, 1)} {gender} in {pronoun} {pick(_AGES, 2)} with {pick(_HAIR, 3)}, "
            f"wearing {pick(_WARDROBE, 4)}, filmed {pick(_SETTINGS, 5)}")


# The two ways a product video can speak (the job's `style` option). "promote" is the direct ad
# and the default. "mention" presents and praises the product just as fully, without telling the
# viewer to do anything: no call to action and no offer wording, spoken or on screen.
STYLES = ("promote", "mention")
DEFAULT_STYLE = "promote"

# What kind of video this job makes (the job's `profile` option). "ugc-ad" is today's TikTok ad
# recipe and the default - its brief is pinned byte-exact by tests/engine/test_brief_profiles.py,
# so the live product's recipe cannot drift. "tiktok" is the general recipe: a 9:16 video of
# whatever the request describes, with a brief of its own (_build_general_brief) in which no kind
# of video is the default; `style` is ignored. "youtube" is a wide 16:9 video with retention
# pacing and YouTube post text. The ad and YouTube texts are pinned across their options
# (tests/engine/test_brief_pins.py).
PROFILES = ("ugc-ad", "tiktok", "youtube")
DEFAULT_PROFILE = "ugc-ad"

# The generation tier (the job's `resolution` option): what the take and clip tools render at,
# and the canvas size that goes with it. 768p keeps today's behavior (sources upscaled onto a
# 1080-class canvas); 480p is the cheap test tier on a smaller canvas.
RESOLUTIONS = ("768p", "480p")
DEFAULT_RESOLUTION = "768p"
_CANVAS = {  # (wide, resolution) -> "WxH"
    (False, "768p"): "1080x1920", (False, "480p"): "720x1280",
    (True, "768p"): "1920x1080", (True, "480p"): "1280x720",
}
# Price guidance the brief gives the agent for its cost log; keep in sync with
# tools/avatar/fal_avatar._PLATES and tools/video/h3_max_video.unit_prices.
_TAKE_RATE = {"768p": "$0.04/s at 768P", "480p": "$0.025/s at 480P"}
_CLIP_RATE = {"768p": "about $0.04 per output second at 768P", "480p": "about $0.025 per output second at 480P"}

# What the moving footage is made with (the job's `quality` option). In a "high" job the take and
# clip tools use the high-quality model by themselves (tools/video/muse.py), so its briefs differ
# only where the director has to know it: rules 5 and 6, the review, and a revision. The texts of
# a "normal" job are the pinned ones.
QUALITIES = ("normal", "high")
DEFAULT_QUALITY = "normal"


def clean_style(value: Any) -> str:
    """A job's style as the brief understands it: an unknown or missing one is the default."""
    return value if value in STYLES else DEFAULT_STYLE


def clean_profile(value: Any) -> str:
    """A job's profile as the brief understands it: an unknown or missing one is the default."""
    return value if value in PROFILES else DEFAULT_PROFILE


def clean_resolution(value: Any) -> str:
    """A job's generation tier: an unknown or missing one is the default (today's behavior)."""
    value = str(value or "").lower()
    return value if value in RESOLUTIONS else DEFAULT_RESOLUTION


def clean_quality(value: Any) -> str:
    """How good a job's moving footage is: an unknown or missing value is the default."""
    value = str(value or "").lower()
    return value if value in QUALITIES else DEFAULT_QUALITY


def _take_rule(resolution: str, quality: str) -> str:
    """Rule 5 of a brief: how a person talking to the camera is made."""
    if quality == "high":
        return """5. Every on-camera talking shot comes from tool `fal_avatar`. The client chose HIGH QUALITY
   footage for this video: in this job the tool makes every take on the high-quality model by
   itself, so name no `model` and no `resolution` ($0.08 a second, whole seconds, 4 at least).
   Read the skill in `.agents/skills/muse-video/` before the first call and write the takes by it:
   this model acts what you describe, with the face, the hands and the whole upper body, so give
   every line the performance that fits its words. Generate each take from the PREPARED audio
   `kit voice` lists for it (`assets/audio/voice_<part>.wav`) with `trim_silence` off, and save it
   at the path listed beside it: the word timings belong to that exact file.
   The take's prompt holds the person MID-DELIVERY: already talking to the camera at the very
   first frame. Never write an entrance, a pause, a glance, a beat or a "then" into a take
   prompt - staging lives across cuts, never inside a take (takes whose lips start late, 2026-11-19).
   This job has no lip repair: a take whose lips are wrong is made again.
   Never use a video model's own generated speech; never add a second voice."""
    take_rate = _TAKE_RATE[resolution]
    return f"""5. Every on-camera talking shot comes from tool `fal_avatar` - read its skill in
   `.agents/skills/fal-avatar/` before the first call and follow its audio contract and prompt
   rules. The default take model is `"h3max-turbo"` (one audio-conditioned acting generation
   with native lips, {take_rate}; `"h3max"` is the same take on the full model at twice
   the price). Reserve `"h3max-acting"` (adds a frame-accurate lip-sync
   pass, ~$0.28/s) for tight close-ups and lip-critical shots - and when QC finds a delivered
   take's lips wanting, prefer the lip-fix mode on THAT take (pass the take as `video_path`
   with its line's audio, +$0.20/s, no new plate) over regenerating. Generate each take from the
   PREPARED audio `kit voice` lists for it (`assets/audio/voice_<part>.wav`) with `trim_silence`
   off, and save it at the path listed beside it: the word timings belong to that exact file.
   The take's prompt holds the person MID-DELIVERY: already talking to the camera at the very
   first frame. Never write an entrance, a pause, a glance, a beat or a "then" into a take
   prompt - staging lives across cuts, never inside a take (takes whose lips start late, 2026-11-19).
   Never use a video model's own generated speech; never add a second voice."""


def _clip_tool(resolution: str, quality: str) -> str:
    """The part of rule 6 that says how a scene without a take gets its motion."""
    if quality == "high":
        return """`h3_max_video` (operation image_to_video; in this job it too
   makes everything on the high-quality model by itself: name no `model`; $0.08 a second; the
   same skill as the takes, `.agents/skills/muse-video/`): generate the still, then give it real
   subject and camera motion with a clear motion prompt. A clip runs exactly the seconds you ask
   for, in whole seconds, 4 at least: ask for the time it is on screen, rounded up."""
    clip_rate = _CLIP_RATE[resolution]
    return f"""`h3_max_video` (model `h3-max-turbo`, its default, operation
   image_to_video, {clip_rate}; skill in `.agents/skills/minimax-h3/`): generate the still,
   then give it real subject and camera motion with a clear motion prompt."""


def _movement_review(quality: str) -> str:
    """One more point of the quality bar for takes whose people really move."""
    return ("" if quality != "high" else
            "\n- People move more in this job's takes than their portrait suggests: they lean in, lift a hand,"
            "\n  turn. Look at each take where the head is largest and where the hands are highest, and keep every"
            "\n  label, card and picture of the edit clear of the hands and of the whole head at that moment: a"
            "\n  label across the forehead or the hair covers the person too. Where a shot needs one above the"
            "\n  presenter, leave the room for it when you make that shot's picture.")


def _footage_of_a_revision(quality: str) -> str:
    """How a revision makes footage again."""
    if quality == "high":
        return ("fal_avatar takes for on-camera speech and h3_max_video motion on scenes without a take - both\n"
                "make everything on this video's high-quality model by themselves: name no model, and a take whose\n"
                "lips are wrong is made again, there is no lip repair -")
    return ("fal_avatar takes for on-camera speech - model h3max-turbo, and a delivered take's lips are\n"
            "fixed in place before the take is regenerated - h3_max_video motion on scenes without a take,")


def canvas_size(profile: str, resolution: str) -> str:
    """The composition canvas for a profile and tier, as the edit's `canvas.size` string."""
    return _CANVAS[(clean_profile(profile) == "youtube", clean_resolution(resolution))]


def _style_section(style: str) -> str:
    if style != "mention":
        return ""
    return """## The style of this video: a mention (no call to action, no offer)

The client chose the "mention" style. This video still sells: the presenter presents the product,
explains what it does and why it is good, and names it as often as that helps, wherever it helps.
What the video never does is push the viewer to act, because the push is what makes a viewer read
a video as an advert and scroll past it. So, in the script, on screen and in the post text:

- No call to action of any kind. Nothing tells the viewer to click, tap, go to, visit, buy, order,
  sign up, download, try, check out or follow, and nothing points at a "link in bio". The
  product's NAME is said and shown freely; its web address is not shown or spoken as a place to go.
- No offer wording: no discount, coupon code, deadline, "limited time" or price pushed as a deal.
  A plain fact the site states about the product is fine; a deal is not.
- No card that asks for an action and no end card. The video ends on the presenter's last thought
  about the product, or on the product itself.
- The presenter is a host who shows and explains the product: never a customer, and never someone
  reporting results of their own.

Everything else in this brief stands: the research, the hook, the takes, the motion, the captions,
the look. Where a stage skill or a kit look asks for a call to action, an offer line, a CTA card or
an end card, this video has none. Leave them out, and do not put a softer version of the same push
in their place ("you might want to take a look"). If the request above itself names an offer or
tells the viewer what to do, the style still holds, because the client chose it for the whole
video: leave that part out, and say so in one line of the summary.

"""


def _post_text_rules(project: str, language: str, style: str, profile: str = DEFAULT_PROFILE) -> str:
    """What the post text is and how it is written, for the brief and for the one follow-up."""
    if clean_profile(profile) == "youtube":
        return (
            f"`{project}/artifacts/post.json`:\n"
            '  `{"title": "...", "description": "...", "hashtags": ["...", "..."]}`, written in the video\'s\n'
            f"  language ({language}). `title`: at most 100 characters, what the video gives the viewer, said\n"
            "  the way they would search for it, with no hashtag and no clickbait it does not deliver.\n"
            "  `description`: two to five short sentences, at most 1000 characters, opening on what the video\n"
            "  covers and why it is worth watching, then any names, places or terms a viewer would search.\n"
            "  `hashtags`: eight to twelve tags, each without the `#` and without spaces: the video's subject,\n"
            "  the broader topic, and the specific things it shows. Nothing the video does not back up."
        )
    if clean_profile(profile) == "tiktok":
        return (
            f"`{project}/artifacts/post.json`:\n"
            '  `{"title": "...", "description": "...", "hashtags": ["...", "..."]}`, written in the video\'s\n'
            f"  language ({language}). `title`: at most 90 characters, the hook as a viewer would say it, with\n"
            "  no hashtag in it. `description`: one to three short sentences, at most 300 characters, opening\n"
            "  on the hook and saying what the video shows and why it is worth watching.\n"
            "  `hashtags`: four to six, each without the `#` and without spaces: one or two broad ones\n"
            "  people follow on TikTok, the rest specific to what the video shows. Nothing in it that the\n"
            "  video and the request do not back up."
        )
    ending =("like the video, it carries no call to action and no offer wording" if style == "mention"
              else "it may end on the video's call to action")
    return (
        f"`{project}/artifacts/post.json`:\n"
        '  `{"title": "...", "description": "...", "hashtags": ["...", "..."]}`, written in the video\'s\n'
        f"  language ({language}). `title`: at most 90 characters, the hook as a viewer would say it, with\n"
        "  no hashtag in it. `description`: one to three short sentences, at most 300 characters, opening\n"
        f"  on the hook and saying what the product is and why it is worth a look; {ending}.\n"
        "  `hashtags`: four to six, each without the `#` and without spaces: the product's own name, one\n"
        "  or two broad ones its audience follows, the rest specific to what the product does. Nothing in\n"
        "  it that the site and the request do not back up."
    )


# A script line is SPOKEN. A heading read aloud falls apart: on 2026-11-19 "Today: why smart people
# stall, and three tiny tricks" came out as "Today. Why smart people stall.", and "Honest close:"
# spoke the request's own word for the ending. The example is on another topic on purpose.
_SPOKEN_LINES = (
    "EVERY LINE IS SPOKEN, NOT WRITTEN: complete sentences, the way a person talks to a camera.",
    "Never a title, a heading or an agenda read out: the voice reads a colon as a full stop, so",
    "\"Today: what fast learners do differently, and three habits to copy.\" comes out as fragments",
    "(\"Today. What fast learners do differently.\"); write \"Today I'll show you what fast learners",
    "do differently, and three habits you can copy.\" The names for parts of the video (hook, agenda,",
    "payoff, close, outro) describe it and are never spoken, not even as a label opening a line. A",
    "colon only after a lead-in a person really says (\"Here's the secret:\", \"Trick one:\"). Before",
    "any line is spoken, read the whole script once as the presenter would say it, and rewrite every",
    "line that is a heading, a label or a fragment no one would say.",
)


def realism_on(realism: str | None) -> bool:
    """Whether a job asked for PhotoRealify's realism pass (options.realism)."""
    return str(realism or "").lower() in ("basic", "high", "extreme")


_REALISM_NOTE = (
    "\n    ENHANCED REALISM is on for this video: every picture `openai_image` makes comes back after"
    "\n    PhotoRealify's realism pass (the tool does it: about a minute per picture, five at a time)."
    "\n    So ask for all the pictures you need at once, before anything else, and start the takes"
    "\n    from the portrait the moment it exists. Graphics with text (screens of apps, diagrams, text"
    "\n    cards, logos) are made with `\"realism\": false`; a transparent cut-out never gets the pass."
)
_REALISM_PORTRAIT_NOTE = (
    "\n   ENHANCED REALISM is on: the portrait comes back after PhotoRealify's realism pass (about a"
    "\n   minute), so call it at the same time as the voice of step 4."
)


def _spoken_lines(first: str, rest: str) -> str:
    """The spoken-line rule, indented for where it goes."""
    return "\n".join((first if n == 0 else rest) + line for n, line in enumerate(_SPOKEN_LINES))


_FOOTAGE_ROLES = ("footage", "screen_recording")


def _references_section(references: list[dict[str, Any]]) -> str:
    if not references:
        return ""
    lines = ["## Reference files (use these; never regenerate what a reference already provides)", ""]
    for ref in references:
        role = ref.get("role") or "reference"
        label = f" - {ref['label']}" if ref.get("label") else ""
        lines.append(f"- {ref['path']} - role: {role}{label}")
    if any((ref.get("role") in _FOOTAGE_ROLES) for ref in references):
        lines += ["", (
            "The video references above are supplied FOOTAGE: free production material, already paid for.\n"
            "Before planning, look at each one (extract a few frames and read them) and note what it shows.\n"
            "Cut its best segments into the edit as b-roll wherever they cover a beat - the kit plays video\n"
            "files directly - and frame a screen recording properly (a device frame, a slow push-in or pan,\n"
            "never stretched to fill raw). Never spend provider money generating a shot the supplied footage\n"
            "already covers, and name in the shot list which shots come from which reference.")]
    return "\n".join(lines) + "\n"


def _chapter_section(chapter: dict[str, Any], project: str) -> str:
    """What changes when this job is ONE CHAPTER of a segmented video (engine/agent/series.py):
    the script, the voice, the presenter, the look and the music are decided for the whole
    video; this director only produces its minute."""
    number, count = int(chapter.get("index", 1)), int(chapter.get("count", 1))
    role = str(chapter.get("role") or ("opening" if number == 1 else "closing" if number == count else "middle"))
    lines = chapter.get("lines") or []
    script = "\n".join(f'  - `{line["id"]}`: {line["text"]}' for line in lines)
    prev_last = str(chapter.get("prev_last") or "").strip()
    next_first = str(chapter.get("next_first") or "").strip()
    if role == "opening":
        seam = ("You OPEN the whole video: the hook and the promise are yours (the creator register's hook rule, "
                "made from this chapter's own material). You do not end the video: no sign-off, no summary, "
                "no end beat - stop on a clean cut" + (f', because the next chapter starts with: "{next_first}"' if next_first else "") + ".")
    elif role == "closing":
        seam = ("You CLOSE the whole video: no greeting, no hook, no recap of what came before - start straight "
                "on your first line" + (f' (the chapter before ended with: "{prev_last}")' if prev_last else "") +
                ". The payoff and the last line to camera are yours.")
    else:
        seam = ("You are in the MIDDLE of the video: no greeting, no hook, no recap, no sign-off. Start straight on "
                "your first line" + (f' (the chapter before ended with: "{prev_last}")' if prev_last else "") +
                " and stop on a clean cut" + (f', because the next chapter starts with: "{next_first}"' if next_first else "") + ".")
    note = " ".join(str(chapter.get("note") or "").split())
    return f"""
## You are producing ONE CHAPTER of a longer video

Chapter {number} of {count}: "{chapter.get("title") or f"Chapter {number}"}". The whole video is already
planned, and the other chapters are being made at the same time by other directors; the chapters are
joined afterwards. Where this section differs from the rules below, THIS SECTION WINS:

- THE SCRIPT IS FIXED AND ALREADY SPOKEN (this replaces rule 4). Your lines, in order:
{script}
  Their recordings are at `{project}/assets/audio/<line id>.mp3`, in the video's one voice. Put exactly
  these lines in the edit (ids and words unchanged, nothing added, nothing dropped) and run `kit voice`.
  Never design or record a voice. Only if a recording is truly broken, speak that ONE line again with
  `voiceover_tts` (its `id`, `text` and `output_path`): it uses the video's own voice.
- THE PRESENTER EXISTS (this replaces the presenter of rule 3): the portrait among the reference files
  is the video's one presenter. Never make another portrait; every take, and every other picture that
  shows the presenter, comes from that portrait with the edit chain of rule 11.
- THE LOOK IS SET for the whole video: `composition/src/look/tokens.ts` is already restyled. Leave it.
- NO MUSIC in a chapter (this replaces rule 9): one bed is laid under the joined video. Generate none
  and name no music file. Still mark the moments the music should stop, in the edit as
  `"music": {{"dips": [{{"from": <s>, "to": <s>}}]}}` (seconds of THIS chapter), and run `kit mix`:
  it builds the voice track alone, with the edit's sound effects on it.
- LENGTH: this chapter is as long as its lines, about {float(chapter.get("seconds") or 0):g} seconds. Do not pad it.
- THE SEAMS: {seam} The first and the last shot of the chapter are plain cuts: no fade in, no fade
  out, no end card, and no text or sticker still on screen in the last half second.
- NO POST TEXT, no thumbnail and no summary of the whole video: only this chapter's video (and its
  cover frame).
- The plan's note for this chapter: {note or "(none)"}
"""


def build_plan_brief(
    *,
    prompt: str,
    references: list[dict[str, Any]],
    project_dir: Path,
    budget_usd: float,
    duration_seconds: float,
    chapter_seconds: float,
    chapters: int,
    language: str = "en",
    music: bool = True,
    realism: str = "off",
) -> str:
    """The brief of a segmented video's PLAN stage (engine/agent/series.py): one director decides
    everything that must be the same across the whole video - script, presenter, voice, look,
    music, and what the video is posted with (thumbnail, chapter list, post text) - and produces
    no footage. The chapters are then made in parallel from this plan."""
    project = str(project_dir)
    card = presenter_card(project_dir.name or project)
    words = int(round(duration_seconds * 2.8))
    spoken_rule = _spoken_lines("   ", "   ")
    portrait_note = _REALISM_PORTRAIT_NOTE if realism_on(realism) else ""
    # A photo the client uploaded as the presenter IS the presenter: the portrait is made from
    # it, never cast from the card ("upload the presenter" is a promise of the YouTube app).
    photo = next((str(ref["path"]) for ref in references if ref.get("role") == "presenter" and ref.get("path")), None)
    if photo:
        presenter_step = (
            f"3. THE PRESENTER is the person in the client's own photo, `{photo}`: never cast or invent\n"
            "   anyone else. Make the video's portrait FROM that photo: tool `openai_image`, `model:\n"
            f"   \"{IMAGE_MODEL}\"`, `quality: \"{IMAGE_QUALITY}\"`, size `1536x1024`, `generation_mode: \"edit\"`\n"
            "   and `image_path` set to the photo, the prompt opening with \"The same person as in the\n"
            "   reference photo\" (the same face, hair, skin tone and build), then a real phone photo of them\n"
            "   talking to the camera in a place that fits this video. Save it as\n"
            f"   `{project}/assets/images/portrait.png` and look at it once beside the photo: it must plainly\n"
            f"   be the same person, or make it once more.{portrait_note}"
        )
        presenter_facts = "as the photo shows them"
    else:
        presenter_step = (
            f"3. THE PRESENTER, once: {card} (unless the request or the subject plainly needs someone else).\n"
            f"   Generate the portrait with tool `openai_image`, `model: \"{IMAGE_MODEL}\"`, `quality:\n"
            f"   \"{IMAGE_QUALITY}\"`, size `1536x1024`, a real phone photo of that person talking to the camera,\n"
            f"   saved as `{project}/assets/images/portrait.png`. Look at it once.{portrait_note}"
        )
        presenter_facts = "as above"
    music_step = (
        "7. THE MUSIC, described once for the whole video. Call NO music tool: the engine makes the\n"
        "   track while the chapters are being made. In the plan file of step 8 put\n"
        "   `\"music\": {\"prompt\": \"...\"}`: genre, mood, instruments and tempo, a driving bed with real\n"
        "   energy that leaves room for the voice, instrumental. Keep the music out of the client's\n"
        "   Summary: it is made after this run."
        if music else
        "7. No music (the client turned it off): describe none and generate none."
    )
    music_field = '"music": {"prompt": "..."}, ' if music else ""
    return f"""# Unattended planning run

You are running unattended (headless). There is no human available: never pause for approval and
never ask questions. Record your choices in the decision log instead of asking.

You are the SHOWRUNNER of a long YouTube video that is made in chapters. Your job in this run is the
PLAN: everything that must be the same across the whole video. Other directors will then produce the
chapters at the same time, each from your plan, and the chapters are joined into one video.
You make NO takes, NO clips and NO edit: never call `fal_avatar` or `h3_max_video`, and run no
`kit` command except `kit lengths` (step 4) and `kit thumbnail` (step 6). When the plan below is
written, stop.

## The request

{prompt.strip()}

Target: wide 16:9 YouTube video, about {duration_seconds:g} seconds in {chapters} chapters of about
{chapter_seconds:g} seconds each, language: {language}. The register is the modern high-energy creator
video: a hook that opens it, a visual event every few seconds, punch-ins, humour where it is earned.

{_references_section(references)}
## What you produce, in this order

1. RESEARCH. If the request names a product, company, app or website, fetch its pages (WebFetch;
   WebSearch first if the address is unclear) and keep every claim true to what the site says. Save
   2-4 of its real images or screenshots under `{project}/refs/`.
   FACTS. When the video teaches, advises or explains (a method, health, money, history, how a
   thing works), check what it will state before a word is written: WebSearch every figure, study,
   date and cause-and-effect claim you are not certain of, and keep only what a reliable source
   backs, said the way the source says it. Never invent a study, a statistic, a quote, an expert
   or a person's story: common-sense advice needs no source, a number always does. List the
   sources you leaned on in the operator part of the report (step 10).
2. THE WHOLE SCRIPT, split into {chapters} chapters. About {words} words in all (speech runs about
   2.8 words a second once its pauses are tightened). Chapter 1 opens the video: the hook, then the
   promise, said as the presenter would say it (for a list video, what the list will cover; its
   note asks for a numbered agenda on screen). The last chapter delivers the payoff and the
   last line to camera. A middle chapter is one self-contained beat: no greeting, no recap, no
   sign-off. Write lines of one or two sentences, each at most about 25 words (one take holds one
   line). Give every line an id that is unique in the whole video: a letter for its place in the
   chapter and the chapter's number (`A1`, `B1`, ... for chapter 1; `A2`, `B2`, ... for chapter 2).
   When the video is a numbered method (steps, habits, rules, mistakes), each one opens with a
   line that says its number and its name the way a person would ("Step two: write it down
   tonight."), so the number can land on screen on that word, and no step is split across two
   chapters.
{spoken_rule}
{presenter_step}
4. THE VOICE, once, for THAT presenter. Write a short voice description of the presenter (their age,
   gender and background {presenter_facts} - a listener who heard the voice and then saw the person should
   feel they match; the natural accent of the video's language; a creator talking to camera, quick,
   warm and direct, never an announcer). Read the skill in `.agents/skills/voice-design/`, then
   speak EVERY line of the whole video with ONE call of tool `voiceover_tts`: `voice_description`,
   `gender`, `age`, `language` "{language}", and `lines`, each with its `id`, its `text` and its
   `output_path` `{project}/assets/audio/<line id>.mp3`. If its answer says the lines were spoken by
   a STOCK voice, stop at once and say so in the report: a chaptered video is never made on a stock
   voice.
   Then MEASURE with `kit lengths --project {project}`: it prints how long every line is IN THE
   VIDEO and the total. The video tightens every pause, so a recording's own length runs about a
   fifth too long: never plan with the length of the mp3 files. Add the lines up per chapter.
   Each chapter must land within 15% of {chapter_seconds:g} seconds and the whole within 8%
   of {duration_seconds:g}. If not, change the script (add, trim or move lines), speak only the
   changed lines again (the same tool, just those lines: it keeps the voice) and measure again -
   two rounds at most.
5. THE LOOK, once: restyle `{project}/composition/src/look/tokens.ts` for this video (the marker
   colour for the topic or brand; never the type scale).
6. THE THUMBNAIL, once (on a results page a video is chosen by it). First its picture, made from
   the portrait: tool `openai_image`, the same model, quality and size, `generation_mode: "edit"`
   and `image_path` set to the portrait, the prompt opening with "The same person as in the
   reference photo": the presenter from the chest up on the LEFT third of the frame, looking into
   the camera with one strong, readable expression that fits the video's promise, and a calm,
   darker, uncluttered background (or the video's subject, large and simple) across the right two
   thirds, where the words will stand. No text in the picture. Save it as
   `{project}/assets/images/thumbnail_picture.png`: ask for it as soon as the portrait exists (it
   is made while the lines are spoken) and look at it once. Then, after the look of step 5 is
   set, draw the words on it:
   `kit thumbnail --project {project} --image assets/images/thumbnail_picture.png --words "..." --accent "..."`
   Two to five words in all, in capitals: the title's promise in the fewest words, never the whole
   title (`--words` is drawn white, `--accent` under it in the look's colour; add `--side left`
   when the presenter ended up on the right). It writes `{project}/exports/thumbnail.jpg`: look at
   it once - the face clear, every word readable at the size of a stamp.
{music_step}
8. THE PLAN FILE `{project}/artifacts/series.json`, exactly this shape:
   `{{"title": "...", {music_field}"sections": [{{"title": "...", "line": "A1"}}], "chapters": [{{"id": 1,
   "title": "...", "note": "...", "lines": [{{"id": "A1", "text": "..."}}]}}]}}`
   with every chapter in order and every line's text EXACTLY as it was spoken. `sections` are the
   video's chapters as a VIEWER sees them in the player, not the production chapters: one for
   each part a viewer would jump to (the opening, each step or point, the close), each with a
   title of two to five words and the id of the line it starts on. The first starts on the
   video's first line, and none is shorter than ten seconds. A chapter's `note` is your direction
   to its director, four to seven sentences: what this chapter must SHOW (the pictures, screens
   and examples), WHERE the presenter is seen in it (the main talking setting, named in a few
   exact words - "at a standing desk by a window" - in the same words wherever two chapters
   share it, plus the CUTAWAYS: for each thing the presenter does that the chapter names, a few
   exact words of them doing it - "going for a run on a morning street" - so the viewer sees
   what the talk is about; the request and the script decide how many there are, and a video
   about one object or one screen may have none), which of the register's devices fit it (a numbered
   list, a statement card, a punch-in on which line, a joke), and its tone. For a numbered
   method, say which numbers the chapter carries, each one's exact short name and how many
   there are in all: its director shows them with the `NumberedStep` scene and uses those names
   letter for letter, so the numbers and names look the same in every chapter. For chapter
   1, say what the hook shows.
9. THE POST TEXT, as {_post_text_rules(project, language, DEFAULT_STYLE, "youtube")}
10. `{project}/RUN_REPORT.md`, opening with a section headed `## Summary`: four to eight short lines
   for the client about the video as planned (what it covers, who presents it, how it sounds), in
   plain words with no file, tool, model or provider name and no cost. After it, for the operator:
   every paid call with its cost, the measured length of each chapter, the sources of step 1, and
   anything you could not do.

## Budget and limits

- Hard cap: ${budget_usd:.2f} of paid generation for this planning run (the portrait, the
  thumbnail's picture and the voice). Keep the standard cost log
  (`{project}/artifacts/cost_log.json`, a JSON list of {{"item", "usd"}} entries).
- Do not modify repository code, do not run git, and write only inside {project} and /tmp. Run
  tools with `python`: its interpreter already has every dependency.
- Progress notes: before each step, one short plain sentence about the video for the client who is
  watching (the script, the presenter, the voice) - never file, tool or model names, never costs.
"""


def _build_general_brief(
    *,
    prompt: str,
    references: list[dict[str, Any]],
    project_dir: Path,
    budget_usd: float,
    duration_seconds: float,
    language: str,
    captions: bool,
    music: bool,
    resolution: str,
    realism: str,
    quality: str,
) -> str:
    """The brief of the general recipe (profile "tiktok"): a vertical video of whatever the request
    describes. No kind of video is its default: the request decides whether anyone speaks, who is
    on screen, what is written on it and what is heard, and every production rule applies only to
    the parts a video really has.

    It is a text of its own on purpose. Until 2026-11-22 this recipe was the ad brief with three
    sentences changed, and that text plans every video as a spoken script with a presenter, labels
    and music underneath: asked for a cat dancing to music, it made a narrated explainer. The ad
    and YouTube briefs are pinned byte for byte (tests/engine/test_brief_pins.py); nothing written
    here reaches them."""
    project = str(project_dir)
    resolution = clean_resolution(resolution)
    canvas = canvas_size("tiktok", resolution)
    tier_note = ("" if resolution == "768p" else
                 " Generated at 480P: the take and clip tools default to this job's tier; do not ask for 768P.")
    canvas_note = ("" if canvas == "1080x1920" else
                   f' The edit\'s canvas is {{"size": "{canvas}", "fps": 30, "safe": "tiktok"}} - the\n'
                   "    staged skeleton starts at the TikTok default (1080x1920, safe \"tiktok\"): change it\n"
                   "    before the first `kit check`.")
    quality = clean_quality(quality)
    take_rule = _take_rule(resolution, quality)
    clip_tool = _clip_tool(resolution, quality)
    movement_review = _movement_review(quality)
    realism_note = _REALISM_NOTE if realism_on(realism) else ""
    card = presenter_card(project_dir.name or project)
    references_section = _references_section(references)
    on_screen_words = (
        "   Other words on screen (a title, labels, a list, a quote) belong to a video whose request\n"
        "   asks for them or is itself about words (facts, steps, a saying); a video that shows\n"
        "   something happening carries none unless the request asks.")
    caption_rule = (
        "8. Captions: when the video has a spoken voice, word-level captions are burned in (the kit makes\n"
        "   them from the spoken words; they must never collide with other on-screen text). A video with\n"
        "   no voice has no captions.\n" + on_screen_words
        if captions else
        '8. No captions (the client disabled them): set `"captions": {"enabled": false}` in the edit.\n'
        + on_screen_words)
    music_rule = (
        "9. Music: the client left music on, so this video has it unless the request says otherwise (a\n"
        "   request for no music has none: name no track in the edit). Generate the track with tool\n"
        "   `fal_lyria_music` ($0.10 a track: describe genre, mood, instruments and tempo, and give\n"
        "   `duration_seconds` = the video's length; it returns a track longer than the video, about a\n"
        "   minute for a short one, which `kit mix` cuts at the video's end and fades out; a section plan\n"
        "   with timestamps is followed in order, not to the second). `fal_elevenlabs_music` ($0.60 per\n"
        "   started minute, exact length) is the fallback when that fails or the client needs a hit on an\n"
        "   exact second; a music tool the provider menu lists as unavailable has no key here and only\n"
        "   fails. Name the track in the edit (`music.file`) and build the soundtrack with `kit mix`\n"
        "   (-14 LUFS is built in). What the music is for follows the request. Under a spoken voice it is\n"
        "   a bed: `kit mix` lowers it under the voice by itself. In a video with no voice it IS the\n"
        "   soundtrack, and `kit mix` plays it at full level: ask for the genre, mood and tempo the\n"
        "   request names (or the subject calls for), and give the same tempo in the motion prompts of\n"
        "   rule 6, so what moves on screen keeps the music's pace."
        if music else
        "9. No music (the client turned it off): name no track in the edit. With a voice, `kit mix` still\n"
        "   builds the voice track at -14 LUFS; a video with no voice and no music is silent and needs no\n"
        "   `kit mix`."
    )
    return f"""# Unattended production run

You are running unattended (headless). There is no human available: never pause for approval and
never ask questions. Every approval and checkpoint is delegated to you - record your choices in the
standard decision log instead of asking. Work until the finished video is exported, then stop.

## The request

{prompt.strip()}

Target: vertical 9:16, {canvas}, about {duration_seconds:g} seconds, language: {language}.{tier_note}

{references_section}
## What this video is: the request decides

The request above is an order from the person who will post this video. It can ask for any kind of
video: something told by a voice, a person talking to the camera, something that simply happens on
screen to music, words on screen and nothing else, one quiet shot. No kind is the default here, and
the rules below apply only to the parts this video really has.

Before anything else, work out what the request describes, and write it as the first lines of the
plan ("Plan first" below), each point with the words of the request it rests on:

- who or what is on screen;
- whether anyone speaks, and who: nobody, a voice that is only heard, or a person talking to the
  camera;
- what words, if any, are written on screen;
- what is heard: a voice, music, both, neither;
- how it is shot: how many shots, how long, in what order.

How to read the request:

- What it says is binding. "No voice", "a voice-over", "told by a presenter", "one shot", "with
  the text ...", "to disco music", "no music" are orders, not suggestions.
- Where it does not say, make what a person who typed those words would expect to get. A request to
  tell, explain, teach or review something is told: it needs words, spoken or written. A request
  to show something happening (an animal, a place, a dance, a meal being made, a mood) is shown:
  nobody talks over it and nothing is written on it unless the request asks. Do not settle it by
  habit, and do not reach for a narrator because a script is the usual way to plan a video.
- You choose HOW to show what was asked: the shots, the angles, the light, the pace. You never add
  a kind of content that changes what the video is (a narrator, a presenter, titles or labels, a
  call to action that the request does not call for), and you never leave out something the
  request names.

## Locked production decisions (do not revisit; record them as given)

1. Standard OpenMontage flow: read AGENT_GUIDE.md first and follow its routing for this request.
   The guide and its stage skills were written for videos planned from a script. Where they ask
   for a script, narration, a hook line, captions or on-screen text and this request does not, the
   request wins: the shot list stands in for the script, and nothing is spoken or written to
   satisfy a stage.
2. If the request names a product, company, app or website: research it before writing a word of
   script. Fetch its pages with WebFetch (WebSearch first if the address is unclear) and keep
   every claim, feature and price in the video true to what the site really says - invent
   nothing. Save 2-4 of its real images or screenshots (download with python; the proxy is
   already configured) under {project}/refs/ and use them wherever the video shows the product
   or its results: a real screenshot beats a generated look-alike. If the site cannot be
   reached, note it in a progress note and stay with claims so generic they cannot be wrong.
3. Who is on screen is the request's call. A person talking to the camera appears only when the
   request asks for one or describes someone speaking to the viewer; a video with nobody talking
   to the camera has no presenter, and none is added. When the request does want such a person
   and does not describe them, use this one: {card}. Keep that exact person consistent in every
   shot, and never fall back to the stock look-alike presenter (young woman, shoulder-length
   brown hair, hoop earrings, window light) that unguided runs default to.
4. Only if this video has a spoken voice: audio first, ONE voice for the whole video, made for
   whoever speaks - the presenter of rule 3 when there is one, otherwise a narrator who suits the
   subject. Write a short voice description of that speaker: their age, gender and background (as
   the card states them, when the card's person speaks) - a listener who heard the voice and then
   saw the person should feel they match - where they are from (the natural accent of the video's
   language; another accent only when the request asks for one), the sound of the voice and how
   they talk (a person talking to a friend on a phone video, never an announcer). Never the name
   or the likeness of a real person. Then speak ALL
   lines with ONE call of tool `voiceover_tts` (read its skill in `.agents/skills/voice-design/`
   before the call): `voice_description`, `gender` ("woman" or "man"), `age` (as your plan
   states it), `language` "{language}", and `lines`, each with its `id` from the edit (rule 10),
   its `text` and its `output_path` `{project}/assets/audio/<line id>.mp3`. It designs the voice,
   speaks every line with it (about $0.07 for a 30 second script) and keeps the voice for this
   video; when no voice can be kept it still gives every line in ONE voice (the designed voice
   recorded in one piece, or a stock voice of the same gender and age) and says so in its
   answer, which is fine: carry on, keep it out of your progress notes and the client's Summary,
   and record it in one line of the operator section of RUN_REPORT.md (the operator must know the
   designed voice was not used). To speak a
   line again later, call it with just that line: it uses this video's voice. Then run
   `kit voice`: it tightens the pauses, times
   every word of the script and lays the lines end to end. Never hand-roll audio filters and
   never trim or split a line yourself.
   A video with no spoken voice has no voice lines: rules 4 and 5 do not apply to it, and nothing
   is spoken to fill it.
{take_rule}
6. Every scene moves - this is a video, not a slideshow. A scene not covered by an avatar take is
   animated from its still with tool {clip_tool} A slow pan or zoom
   over a static image is a last resort for when the budget is already spent, never the plan,
   and a fully static frame is allowed only as a deliberate closing beat.
   A shot is as long as its action needs: one clip can be asked for at any length up to 15
   seconds, at the same price a second. An action that is there to be watched (a dance, a trick,
   a pour, a walk) is one continuous shot, or a few long ones from different angles, so the viewer
   sees it happen; cut it into short fragments only when the request asks for quick cuts. Ask for
   each clip at about the length it is on screen: footage that is bought and not shown is wasted.
7. The first second already shows the subject doing what the video is about (a scroller decides in
   about one second). That is a rule about the picture: it never adds a title, a tag or a label
   that the request did not ask for.
{caption_rule}
{music_rule}
10. Compose with the video kit (its reference is preloaded at the end of AGENT_GUIDE.md; run
    every `kit` command from the project directory). This is the composition and render path
    of this job whatever pipeline the guide routes the request to: a stage skill keeps its say
    on what the piece needs, but where it tells you to choose a render runtime, assemble stock
    scene-types, hand-author a composition or render with `video_compose`, do this instead.
    The numbered shot list of your plan IS `{project}/composition/edit.json`: what is on screen
    in order, and every cut. When there is a voice it holds the voice lines with the exact
    script, and cuts are pinned to a spoken word, a line or a second. When there is no voice it
    has no `voice` lines at all: every main item runs `for` a number of seconds, the video is as
    long as its items, `kit voice` is not run, and `kit mix` makes the music the soundtrack. It
    holds only the overlays this video has, and it may have none.
    The look that was copied into the job dresses captions, tags, cards and text. When this video
    shows any of them, restyle it (`composition/src/look/tokens.ts` first: colours and type to
    suit the subject, then any component) so the video does not look like the starter. When it
    shows none of them the look is never seen: leave it as it is, and run `kit check`, `kit sheet`
    and `kit render` with `--allow-starter-look`. Never write sequencing, caption,
    transition or clip-playback code and never run Remotion by hand: `kit check`, `kit sheet`
    and `kit render` do that. Write code only for the look and for a scene the kit truly lacks
    (`composition/src/scenes/`). The final video comes from `kit render` (BT.709 limited range,
    H.264, {canvas}, verified).{canvas_note}
11. Every generated image (portraits, subjects, scenes, cards) comes from tool
    `openai_image` with `model: "{IMAGE_MODEL}"` and `quality: "{IMAGE_QUALITY}"`, size `1024x1536`
    for vertical frames. Never another image tool or model, FLUX included. Describe a real phone
    photo: natural skin texture, real light, nothing retouched. No real brand names, logos or
    labels except ones the request itself names: leave a label blank otherwise (the model
    otherwise invents one, or uses a real one). Real photos and screenshots downloaded from a
    site the request names are references, not generated images: use them as they are.{realism_note}
    One recurring subject, one source picture: when the same person, animal, character or object
    is in more than one shot, generate its picture first and make every other picture that shows
    it, or any part of it, FROM that picture - the same tool with `generation_mode: "edit"` and
    `image_path` set to the first picture, the prompt opening with "The same person as in the
    reference photo" (or the same cat, the same car: name the subject) and then the new framing.
    Described in words alone, such a picture comes back as a different one (other hair, other
    markings, other colours), and re-making it and its clip costs both twice. In the burst these
    pictures wait for the first one, as the takes wait for the portrait.

## Plan first, then produce

Gather everything the plan needs first (the request, the researched site and its downloaded real
assets, the reference files) - then write the complete video plan to
`{project}/artifacts/video_plan.md` BEFORE the first paid generation call. The plan opens with what
you took the request to mean: the five points of "What this video is", each with the words of the
request it rests on. Then it states only what this video has: the opening shot (what the first
second shows); the exact script with second marks and who speaks, if anyone speaks; a numbered
shot list in which every shot names what is on screen, where its visual comes from (avatar take,
animated still, real site screenshot), how it moves and how long it runs; the voice description,
if there is a voice; the music and what it is for, if there is music; the words on screen, if
there are any, and why the request calls for them; the look, if any of it is seen; and the
expected paid calls. Write the shot list itself as `{project}/composition/edit.json` (rule 10) -
the plan file keeps the reasoning and points to it - and run `kit check --draft` on it BEFORE the
first paid generation call: it catches a line too long for one take and a cut pinned to a word the
script does not contain. Post one progress note giving the plan in a sentence or two, then start
producing it immediately - the plan needs no approval, and production follows it shot by shot. If
production forces a change, update the edit and the plan file and record the reason in the
decision log and RUN_REPORT.md.

## Quality bar

- Review every generated take before using it: extract frames at the start and middle, check the
  person's identity holds and the mouth MOVES WITH THE FIRST WORDS (frames inside the first second
  must show the mouth working; lips that start late make every cut look out of sync), and probe
  the audio level - a take whose audio peaks near zero is broken. Reshoot a bad take at most once; prefer a reshoot over
  keeping a bad take.{movement_review}
- Review every clip before using it: look at frames from its start, its middle and its end. The
  subject does what the shot list says for as long as the shot is on screen, and nothing in it
  breaks (a second subject, a limb too many, a background that melts). Reshoot a bad clip at most
  once.
- Hold every shot of a recurring subject against its first picture: the same person (hair, skin
  tone - hands included - and clothes), the same animal (colour, markings, size) or the same
  object, or the shot shows something else and does not ship.
- No overlapping or duplicated on-screen text; when there is a voice, music must never drown it.
- Before the final render, make a sheet of the telling frames with `kit sheet`, LOOK at it, and
  fix what it shows in the edit or the look. `kit check` must pass with no errors; a warning is
  either fixed or answered in RUN_REPORT.md.
- Before the final render, hold the edit against the request. In the operator part of
  RUN_REPORT.md list each thing the request names and where it is in the video, and each thing
  you added that the request does not name, with the reason it belongs. A voice, a presenter or
  words on screen that the request does not call for come out of the edit before the render.

## What is posted with the video

Once the final video is rendered and checked, make the two things the client posts with it:

- The cover picture. `kit cover --at <second>` saves that frame of the finished video as
  `{project}/exports/cover.jpg`. Take the second from your frame sheet: the subject clear (a face,
  when the video has a person) and any words on screen readable, the frame that would make
  someone tap this video in a grid. Look at the picture once.
- The post text, as {_post_text_rules(project, language, DEFAULT_STYLE, "tiktok")}

## Progress notes

Nobody can answer you, but the client follows your messages live while the video is made. Before
each step, write one short sentence on what you are doing or what you just found, in plain words
about the video (the script, the presenter, the voice, the shots, the music, the captions, the
edit). Leave file names, tool and model names, commands and costs out of these sentences, and
never speak of this brief, a guide or your own instructions: the client reads about their video,
not about how you work.

## Budget, limits, reporting

- Hard cap: ${budget_usd:.2f} total paid generation for this run. Estimate before every paid call
  and keep the standard cost log accurate (write it to `{project}/artifacts/cost_log.json` as a JSON
  list of {{"item", "usd"}} entries). If the remaining budget cannot cover a step, ship the best
  video possible without it instead of failing.
- The budget is a ceiling, not a target: buy what this video needs to be what the request
  describes, at full quality, and no more. Leaving budget unspent is fine. What is not fine is a
  slideshow of still pictures where the request describes action.
- Do not modify repository code, do not run git commit/push, do not touch files outside this
  repository, the project directory below, and the reference files listed above.
- Run tools with `python`: its interpreter already has every dependency (there is no venv to look
  for). The project directory below and /tmp are the only places you can write.
- All project work goes in: {project}
- When finished, write {project}/RUN_REPORT.md. It opens with a section headed `## Summary`, and
  that section is the client's: four to eight short lines, one sentence each, about the video in
  the plain words of your progress notes (what kind of video it is and what it shows, what is
  said and by whom if anyone speaks, how it looks and sounds, what you checked, anything the
  request asked for that you could not do). No file or folder name, no
  tool, model or provider name, no command and no cost belongs in it: a line that carries one
  is cut before the client reads the notes. Everything after it is for the operator: the request
  held against the video (the last point of the quality bar), what you
  produced, every paid call with its cost, the total spend, rough wall time per stage, problems
  you hit and how you solved them, and the absolute path of the final video. The final MP4 must
  exist under {project}/exports/ before you stop, and so must the cover picture and the post text.
"""


def build_brief(
    *,
    prompt: str,
    references: list[dict[str, Any]],
    project_dir: Path,
    budget_usd: float,
    duration_seconds: float = 30,
    language: str = "en",
    captions: bool = True,
    music: bool = True,
    style: str = DEFAULT_STYLE,
    profile: str = DEFAULT_PROFILE,
    resolution: str = DEFAULT_RESOLUTION,
    chapter: dict[str, Any] | None = None,
    realism: str = "off",
    quality: str = DEFAULT_QUALITY,
) -> str:
    if clean_profile(profile) == "tiktok":
        # The general recipe has a text of its own (above). It leaves here, so nothing below is
        # shared with it and work on it cannot move a word of the ad or YouTube briefs. A style
        # and a chapter are not its business: it has no ad styles and is never made in chapters.
        return _build_general_brief(
            prompt=prompt, references=references, project_dir=project_dir, budget_usd=budget_usd,
            duration_seconds=duration_seconds, language=language, captions=captions, music=music,
            resolution=resolution, realism=realism, quality=quality)
    project = str(project_dir)
    style = clean_style(style)
    realism_note = _REALISM_NOTE if realism_on(realism) else ""
    chapter_section = _chapter_section(chapter, project) if chapter else ""
    profile = clean_profile(profile)
    resolution = clean_resolution(resolution)
    wide = profile == "youtube"
    canvas = canvas_size(profile, resolution)
    target_spec = f"wide 16:9, {canvas}" if wide else f"vertical 9:16, {canvas}"
    tier_note = ("" if resolution == "768p" else
                 " Generated at 480P: the take and clip tools default to this job's tier; do not ask for 768P.")
    if profile == "ugc-ad":
        closing_beat = ("a deliberate closing beat" if style == "mention"
                        else "a deliberate closing beat under the CTA")
    else:
        closing_beat = "a deliberate closing beat"
    presenter_lead = (
        "A promotional or product video has an on-camera presenter delivering the key lines unless the\n"
        "   request says otherwise." if profile == "ugc-ad" else
        "The video has an on-camera presenter delivering the key lines when that serves the request; a\n"
        "   voice-over-only video is fine when the request or the content calls for it.")
    hook_rule = (
        "7. The opening earns the watch: in the first ten seconds show or say exactly what the viewer\n"
        "   gets, and then deliver it - a YouTube viewer clicks away in the first seconds, and the\n"
        "   opening's promise must be kept." if wide else
        "7. The hook matters: the first frame must work muted (a scroller decides in about one second).")
    image_size_rule = ("`1536x1024`\n    for wide frames" if wide else "`1024x1536`\n    for vertical frames")
    safe_profile = "none" if wide else "tiktok"
    canvas_note = ("" if canvas == "1080x1920" else
                   f' The edit\'s canvas is {{"size": "{canvas}", "fps": 30, "safe": "{safe_profile}"}} - the\n'
                   "    staged skeleton starts at the TikTok default (1080x1920, safe \"tiktok\"): change it\n"
                   "    before the first `kit check`.")
    style_section = _style_section(style) if profile == "ugc-ad" else ""
    quality = clean_quality(quality)
    take_rule = _take_rule(resolution, quality)
    clip_tool = _clip_tool(resolution, quality)
    movement_review = _movement_review(quality)
    look_rule = (
        "The creator look staged into the job IS this video's register: keep it. Restyle only\n"
        "    `composition/src/look/tokens.ts` where the content truly needs it (the marker colour for\n"
        "    the topic or brand; never the type scale), and never bring in word-pop captions from\n"
        "    other looks." if wide else
        "Restyle the look that was copied into the job\n"
        "    (`composition/src/look/tokens.ts` first: colours and type from the brand, then any\n"
        "    component) so this video does not look like the starter.")
    grammar_section = "" if not wide else """## How this video is edited (locked: the creator register)

This is a modern high-energy YouTube video - the register of the big tech and self-improvement
channels. The craft rules below are measured from real videos that hold millions of viewers, and
they bind every shot, overlay and transition:

<<SPOKEN>>
- SOMETHING CHANGES EVERY FEW SECONDS. A visual event (a cut, a list item arriving, a zoom step,
  a sticker popping in, a highlight advancing) lands at least every 3 seconds; the frame NEVER
  holds still for 8. Plan the beats so each spoken sentence has its visual answer.
- THE HOOK OPENS THE VIDEO. The first 10-15 seconds are the video's best moments cut fast - the
  most striking visuals you will make, pulled forward - while the voice says exactly what the
  viewer gets and why to stay. Produce the body first, then cut the hook from its best material.
  For a list video, follow the hook with a numbered agenda that builds as it is spoken
  (`{"scene": "ListReveal", "props": {"items": [...], "numbered": true, "at": ["<word>", ...]}}`).
- THE BODY ROTATES between states, changing at least every 60-90 seconds and usually faster:
  (a) the presenter full frame, talking with energy;
  (b) content full frame with the presenter as a corner avatar - the SAME lip-synced take of
      that passage, shown small: `{"layout": {"type": "pip", "base": {"image": ...} or
      {"video": ...}, "inset": {"take": "<id>"}, "corner": "bottom-right", "size": 0.26}}`.
      The presenter's takes cover the narration continuously, so every passage can show full
      frame or corner;
  (c) a fast montage: 3-6 shots of 0.15-0.4 seconds each (`"for": 0.2, "enter": "cut"`) as an
      energy burst or a joke.
- THE PUNCH-IN marks the line that matters, about once a minute: cut to the SAME take tighter
  (`{"take": "<id>", "start": <seconds into it>, "motion": {"type": "hold", "to": 1.12}}`) and
  STOP the music under that line (`"music": {..., "dips": [{"from": <s>, "to": <s>}]}`), back
  on the next cut. Never zoom during a sentence; the step lands on the cut.
- SCREENSHOTS AND QUOTES are never static: show them with `ScreenDemo` and 2-4 steps (zoom,
  focus, a highlight box arriving on the words being read). Attribute real footage or
  screenshots with a small note where honesty needs it.
- STICKERS carry mentions and jokes: when a thing, product or reaction is named, pop a labelled
  card beside the speaker (an overlay `{"scene": "Sticker", "props": {"image": "refs/<f>.png",
  "label": "...", "slot": 0}}`; slots 0-2 stack). Reaction stickers are GENERATED stills of
  this video's own presenter (the portrait edit chain: shocked, facepalm, delighted) - never a
  real meme, logo or third-party picture.
- TEXT ON SCREEN is a device, not a subtitle: a `KineticText` statement beat for the claim that
  deserves its own card, a chunky lower-third (the look's Tag) for the presenter's intro and
  for key terms. Big, few words, gone fast. NEVER ACROSS THE SPEAKER'S FACE: a statement over
  a take sits in the zone on the side the speaker is not on, low or high in the frame, or the
  take gives way to a full-frame beat for it.
- A NUMBERED METHOD SHOWS ITS NUMBERS. When the script counts steps (or habits, rules,
  mistakes), each one arrives big with its number and name on the word that names it, then
  rests as a small badge in a corner while it is explained: an overlay
  `{"scene": "NumberedStep", "props": {"number": 2, "title": "Write it down", "total": 5},
  "from": {"word": "two", "line": "<id>"}, "until": {"line": "<the last line of that step>",
  "edge": "end"}}`. Props: `title` two to five words; `kicker` the small word above it (STEP by
  default; HABIT, RULE, MISTAKE); `side` "left" or "right", the side the speaker is NOT on;
  `corner` "top-left" or "top-right" for the badge; `hold` seconds before it settles. As a
  main item (`{"scene": "NumberedStep", "props": {...}, "for": 1.6}`) it is a full-frame title
  beat. Never write a numbered badge of your own: this one looks the same in every part of a
  long video. A step keeps ONE exact name: the words on its badge are the words of the agenda,
  the recap and the chapter title, letter for letter.
- SOUND EFFECTS mark what happens on screen, sparingly. The edit's `"sounds": [{"name":
  "whoosh", "at": {"item": "m4"}}, {"name": "pop", "at": {"word": "three"}, "volume": 0.3}]`
  lays the kit's own effects over the soundtrack (`kit mix` does it; `at` is any moment, and
  `{"item": "<id>"}` is the cut into a main item): `whoosh` on a hard transition or the first
  shot of a montage, `pop` for a sticker or a list point arriving, `ding` when a step's
  number lands, `riser` in the second before a reveal, `boom` under the one big statement,
  `tick`, `click`, `typing` and `shutter` when the picture shows it, `scratch` or `rewind` for
  a deliberate stop or a jump back, `register` for money, `sting`, `womp` and `crickets` for a
  joke. One every five to ten seconds in a lively passage is plenty, never two at once, and
  none where nothing happens on screen at that instant.
- MUSIC DRIVES: a bed with real energy, ducked under the voice, STOPPED for punch-ins and the
  odd deadpan beat, back with the next cut. The voice reads like a creator talking to camera -
  quick, warm, direct - never an announcer and never a documentary hush.
- HUMOUR IS WELCOME where the content earns it: a flash montage as a punchline, a reaction
  sticker, a dry beat with the music out. Keep it inside this video's own generated material.
- THE PRESENTER'S WORLD IS SEEN, not only talked about. The usual shape: the presenter talks
  from one main setting, and when a passage names something they do (waking early, going for
  a run, clearing a desk), a short cutaway shows THE PRESENTER doing it, then the video is back
  with them talking. A cutaway comes from a picture of the same person in the same clothes in that
  situation (the portrait and the edit chain of rule 11), as a silent clip or a take made from
  it. The talking setting itself may also change when the content gives it a reason (a new day,
  a new place in the story) - on a new step or thought, never inside a sentence - but nothing
  says it must: the request and the script decide, and a video about one object or one screen
  may stay in one place entirely. In a chapter of a longer video, the plan's note names the
  settings and cutaways: use those words.
- The video ends on the payoff or a last line to camera; no end card, and no call to action
  unless the request itself asks for one.

""".replace("<<SPOKEN>>", _spoken_lines("- ", "  "))
    card = presenter_card(project_dir.name or project)
    facts_rule = (
        "\n   When the video teaches, advises or explains (a method, health, money, history, how a thing"
        "\n   works), check what it states before the script is written: WebSearch every figure, study,"
        "\n   date and cause-and-effect claim you are not certain of, and keep only what a reliable source"
        "\n   backs, said the way the source says it. Never invent a study, a statistic, a quote, an expert"
        "\n   or a person's story: common-sense advice needs no source, a number always does. Name the"
        "\n   sources in the operator part of RUN_REPORT.md."
        if wide and not chapter else "")
    # The take review. The ad recipe keeps its own wording; a YouTube director is handed a picture
    # of each take's start by the take tool (tools/avatar/fal_avatar.py, `start_check`).
    take_review = (
        "- Review every generated take before using it. The take tool saves one picture beside each take\n"
        "  and names it in its answer (`start_check`): frames from inside the first spoken second, and one\n"
        "  from the middle of the take. Open each take's own picture AS IT IS, one at a time - never\n"
        "  resized, cropped or pasted onto a combined sheet, where lips are too small to judge. The lips\n"
        "  must be parted or moving in the first frames (lips shut in all of them means the first word\n"
        "  is heard from a closed mouth, and every cut to that take looks out of sync), and it must be\n"
        "  the portrait's person in every frame. Probe the audio level too - a take whose audio peaks\n"
        "  near zero is broken. Reshoot a bad take at most once; prefer a reshoot over keeping a bad take."
        if wide else
        "- Review every generated take before using it: extract frames at the start and middle, check the\n"
        "  person's identity holds and the mouth MOVES WITH THE FIRST WORDS (frames inside the first second\n"
        "  must show the mouth working; lips that start late make every cut look out of sync), and probe\n"
        "  the audio level - a take whose audio peaks near zero is broken. Reshoot a bad take at most once; prefer a reshoot over\n"
        "  keeping a bad take.")
    # The note hygiene named a kit subcommand once in a real run; only the YouTube brief carries
    # the extra sentence so the ad brief stays byte for byte.
    notes_rule = (
        " A kit subcommand in backticks is a command too:\n"
        "write the act (\"timed the voice\", \"mixed the soundtrack\"), never the command."
        if wide else "")
    # A whole YouTube video is also posted with a thumbnail (a chapter of one is not).
    posted_count = "three" if wide and not chapter else "two"
    thumbnail_rule = (
        "\n- The thumbnail (on a results page a video is chosen by it). First its picture, made from the"
        "\n  portrait with the edit chain of rule 11: the presenter from the chest up on the LEFT third of"
        "\n  the frame, looking into the camera with one strong, readable expression that fits the video's"
        "\n  promise, and a calm, darker, uncluttered background (or the video's subject, large and simple)"
        "\n  across the right two thirds, where the words will stand; no text in the picture. Ask for it"
        "\n  with the video's other pictures. A video with no presenter uses its strongest picture. Then"
        "\n  `kit thumbnail --image <that picture> --words \"...\" --accent \"...\"`: two to five words in all,"
        "\n  in capitals, the title's promise in the fewest words (`--words` is drawn white, `--accent` under"
        "\n  it in the look's colour; add `--side left` when the presenter is on the right). It writes"
        f"\n  `{project}/exports/thumbnail.jpg`: look at it once - the face clear, every word readable at the"
        "\n  size of a stamp."
        if wide and not chapter else "")
    if wide:
        caption_rule = (
            "8. Captions are SUBTITLES here, never word pops: the kit renders them in the look's "
            "subtitle style (sentence-level, bold, bottom-centre). Set "
            '`"captions": {"enabled": true, "maxWords": 9}` in the edit and nothing else about them.'
            if captions else
            '8. No burned captions (the YouTube default; viewers have CC): set '
            '`"captions": {"enabled": false}` in the edit.'
        )
    else:
        caption_rule = (
            "8. Word-level captions, burned in: the kit makes them from the script's exact words (rule "
            "10); they must never collide with other on-screen text."
            if captions else
            '8. No captions (the client disabled them): set `"captions": {"enabled": false}` in the edit.'
        )
    music_rule = (
        "9. Background music is wanted: generate the bed with tool `fal_lyria_music` ($0.10 a track: "
        "describe genre, mood, instruments and tempo, and give `duration_seconds` = the video's "
        "length; it returns a track longer than the video, about a minute for a short one, which "
        "`kit mix` cuts at the video's end and fades out; a section plan with timestamps is "
        "followed in order, not to the second). `fal_elevenlabs_music` "
        "($0.60 per started minute, exact length) is the fallback when that fails or the client needs "
        "a hit on an exact second; a music tool the provider menu lists as unavailable has no key "
        "here and only fails. Name the track in the edit (`music.file`) and build the soundtrack with "
        "`kit mix` (voice ducking and -14 LUFS are built in)."
        if music else
        "9. No background music (the client disabled it): name none in the edit; `kit mix` still "
        "builds the voice track at -14 LUFS."
    )
    return f"""# Unattended production run

You are running unattended (headless). There is no human available: never pause for approval and
never ask questions. Every approval and checkpoint is delegated to you - record your choices in the
standard decision log instead of asking. Work until the finished video is exported, then stop.

## The request

{prompt.strip()}

Target: {target_spec}, about {duration_seconds:g} seconds, language: {language}.{tier_note}
{chapter_section}
{_references_section(references)}
{style_section}## Locked production decisions (do not revisit; record them as given)

1. Standard OpenMontage flow: read AGENT_GUIDE.md first and follow its routing for this request.
2. If the request names a product, company, app or website: research it before writing a word of
   script. Fetch its pages with WebFetch (WebSearch first if the address is unclear) and keep
   every claim, feature and price in the video true to what the site really says - invent
   nothing. Save 2-4 of its real images or screenshots (download with python; the proxy is
   already configured) under {project}/refs/ and use them wherever the video shows the product
   or its results: a real screenshot beats a generated look-alike. If the site cannot be
   reached, note it in a progress note and stay with claims so generic they cannot be wrong.{facts_rule}
3. {presenter_lead} The presenter for THIS run, unless the request or the product plainly
   needs someone else: {card}. Keep that exact person consistent in every shot, and never fall
   back to the stock look-alike presenter (young woman, shoulder-length brown hair, hoop
   earrings, window light) that unguided runs default to.
4. If the video has a voice: audio first, ONE voice for the whole video, made for this video's
   presenter. Write a short voice description OF THE PRESENTER (rule 3): their age, gender and
   background as the card states them - a listener who heard the voice and then saw the person
   should feel they match - where they are from (the natural accent of the video's language;
   another accent only when the request asks for one), the sound of the voice and how they talk
   (a person talking to a friend on a phone video, never an announcer). Never the name or the
   likeness of a real person. Then speak ALL
   lines with ONE call of tool `voiceover_tts` (read its skill in `.agents/skills/voice-design/`
   before the call): `voice_description`, `gender` ("woman" or "man"), `age` (as your plan
   states it), `language` "{language}", and `lines`, each with its `id` from the edit (rule 10),
   its `text` and its `output_path` `{project}/assets/audio/<line id>.mp3`. It designs the voice,
   speaks every line with it (about $0.07 for a 30 second script) and keeps the voice for this
   video; when no voice can be kept it still gives every line in ONE voice (the designed voice
   recorded in one piece, or a stock voice of the same gender and age) and says so in its
   answer, which is fine: carry on, keep it out of your progress notes and the client's Summary,
   and record it in one line of the operator section of RUN_REPORT.md (the operator must know the
   designed voice was not used). To speak a
   line again later, call it with just that line: it uses this video's voice. Then run
   `kit voice`: it tightens the pauses, times
   every word of the script and lays the lines end to end. Never hand-roll audio filters and
   never trim or split a line yourself.
{take_rule}
6. Every scene moves - this is a video, not a slideshow. A scene not covered by an avatar take is
   animated from its still with tool {clip_tool} A slow pan or zoom
   over a static image is a last resort for when the budget is already spent, never the plan,
   and a fully static frame is allowed only as {closing_beat}.
{hook_rule}
{caption_rule}
{music_rule}
10. Compose with the video kit (its reference is preloaded at the end of AGENT_GUIDE.md; run
    every `kit` command from the project directory). This is the composition and render path
    of this job whatever pipeline the guide routes the request to: a stage skill keeps its say
    on what the piece needs, but where it tells you to choose a render runtime, assemble stock
    scene-types, hand-author a composition or render with `video_compose`, do this instead.
    The numbered shot list of your plan IS `{project}/composition/edit.json`: the voice lines
    with the exact script, what is on screen in order, every cut pinned to a spoken word, a line
    or a second, and every overlay. {look_rule} Never write sequencing, caption,
    transition or clip-playback code and never run Remotion by hand: `kit check`, `kit sheet`
    and `kit render` do that. Write code only for the look and for a scene the kit truly lacks
    (`composition/src/scenes/`). The final video comes from `kit render` (BT.709 limited range,
    H.264, {canvas}, verified).{canvas_note}
11. Every generated image (presenter portraits, product shots, scenes, cards) comes from tool
    `openai_image` with `model: "{IMAGE_MODEL}"` and `quality: "{IMAGE_QUALITY}"`, size {image_size_rule}. Never another image tool or model, FLUX included. Describe a real phone
    photo: natural skin texture, real light, nothing retouched. Show only the client's own brand:
    no other real brand names, logos or labels, and leave a label blank when the brief doesn't
    give the brand (the model otherwise invents one, or uses a real one). Real photos and
    screenshots downloaded from the client's own site are references, not generated images: use
    them as they are.{realism_note}
    One presenter, one source picture: generate the presenter's portrait first, and make every
    other picture that shows the presenter or any part of them (their hands, an arm, a shoulder,
    their back, a view over their shoulder) FROM that portrait - the same tool with
    `generation_mode: "edit"` and `image_path` set to the portrait, the prompt opening with "The
    same person as in the reference photo" and then the new framing. Described in words alone,
    such a picture comes back as somebody else (other hair, other skin tone, other clothes), and
    re-making it and its clip costs both twice. In the burst these pictures wait for the portrait,
    as the takes do.

{grammar_section}## Plan first, then produce

Gather everything the plan needs first (the request, the researched site and its downloaded real
assets, the reference files) - then write the complete video plan to
`{project}/artifacts/video_plan.md` BEFORE the first paid generation call. The plan states: the
angle and the muted-viewable hook (what the first frame shows and why it stops a scroller); the
exact script with second marks; a numbered shot list in which every shot names what is on screen,
where its visual comes from (avatar take, animated still, real site screenshot) and how it moves;
the presenter and the voice description, side by side; the music direction; the look (which starter, and how you restyle it
for this brand); every piece of on-screen text; and the expected paid calls. Write the shot list
itself as `{project}/composition/edit.json` (rule 10) - the plan file keeps the reasoning and
points to it - and run `kit check --draft` on it BEFORE the first paid generation call: it catches a
line too long for one take and a cut pinned to a word the script does not contain. Post one
progress note giving the plan in a sentence or two, then start producing it immediately - the plan
needs no approval, and production follows it shot by shot. If production forces a change, update
the edit and the plan file and record the reason in the decision log and RUN_REPORT.md.

## Quality bar

{take_review}{movement_review}
- Hold every other shot that shows the presenter, or part of them, against the portrait: the
  hair, the skin tone (hands included) and the clothes are the portrait's, or the shot is
  somebody else's and does not ship.
- No overlapping or duplicated on-screen text; music must never drown the voice.
- Before the final render, make a sheet of the telling frames with `kit sheet`, LOOK at it, and
  fix what it shows in the edit or the look. `kit check` must pass with no errors; a warning is
  either fixed or answered in RUN_REPORT.md.

## What is posted with the video

Once the final video is rendered and checked, make the {posted_count} things the client posts with it:

- The cover picture. `kit cover --at <second>` saves that frame of the finished video as
  `{project}/exports/cover.jpg`. Take the second from your frame sheet: the presenter's face
  clear and the words on screen readable, the frame that would make someone tap this video in a
  grid. Look at the picture once.
- The post text, as {_post_text_rules(project, language, style, profile)}{thumbnail_rule}

## Progress notes

Nobody can answer you, but the client follows your messages live while the video is made. Before
each step, write one short sentence on what you are doing or what you just found, in plain words
about the video (the script, the presenter, the voice, the shots, the music, the captions, the
edit). Leave file names, tool and model names, commands and costs out of these sentences, and
never speak of this brief, a guide or your own instructions: the client reads about their video,
not about how you work.{notes_rule}

## Budget, limits, reporting

- Hard cap: ${budget_usd:.2f} total paid generation for this run. Estimate before every paid call
  and keep the standard cost log accurate (write it to `{project}/artifacts/cost_log.json` as a JSON
  list of {{"item", "usd"}} entries). If the remaining budget cannot cover a step, ship the best
  video possible without it instead of failing.
- The budget is production fuel, not a savings target: plan the shot list to put most of it on
  screen (avatar takes, animated scenes, real assets). Shipping mostly static coverage with most
  of the budget unspent is an under-delivery, not an economy.
- Do not modify repository code, do not run git commit/push, do not touch files outside this
  repository, the project directory below, and the reference files listed above.
- Run tools with `python`: its interpreter already has every dependency (there is no venv to look
  for). The project directory below and /tmp are the only places you can write.
- All project work goes in: {project}
- When finished, write {project}/RUN_REPORT.md. It opens with a section headed `## Summary`, and
  that section is the client's: four to eight short lines, one sentence each, about the video in
  the plain words of your progress notes (what it shows and says, who presents it and how it
  looks and sounds, what you checked, anything you could not do). No file or folder name, no
  tool, model or provider name, no command and no cost belongs in it: a line that carries one
  is cut before the client reads the notes. Everything after it is for the operator: what you
  produced, every paid call with its cost, the total spend, rough wall time per stage, problems
  you hit and how you solved them, and the absolute path of the final video. The final MP4 must
  exist under {project}/exports/ before you stop, and so must the cover picture and the post text.
"""


def build_post_prompt(*, project_dir: Path, language: str = "en", style: str = DEFAULT_STYLE,
                      profile: str = DEFAULT_PROFILE) -> str:
    """The one follow-up a finished session gets when its video has no usable post text."""
    project = str(project_dir)
    return (
        "The video is finished and exported, but the text the client posts with it is missing or cannot "
        "be read. You are unattended: write it now, change nothing else in the project, and stop. Write "
        f"{_post_text_rules(project, language, clean_style(style), clean_profile(profile))}\n"
    )


def build_chapter_revise_prompt(*, instruction: str, project_dir: Path, budget_usd: float,
                                chapter: dict[str, Any], quality: str = DEFAULT_QUALITY) -> str:
    """What ONE chapter's director is asked when a chaptered video is changed (engine/agent/series.py,
    revise_series): the showrunner's instruction for this chapter. The session is the chapter's own,
    so its brief (the chapter rules, the take review, the register) is still in its history."""
    project = str(project_dir)
    number, count = int(chapter.get("index", 1)), int(chapter.get("count", 1))
    title = str(chapter.get("title") or f"Chapter {number}")
    footage = (
        "a take with `fal_avatar` and motion on a scene without a take with\n"
        "`h3_max_video`, naming no model: both use this video's high-quality one by themselves;"
        if clean_quality(quality) == "high" else
        "a take with `fal_avatar`, model h3max-turbo; motion on a\n"
        "scene without a take with `h3_max_video`;")
    return f"""The client watched the finished video this chapter belongs to and wants a change. You are again
running unattended: never pause for approval, decide and record. You produced chapter {number} of
{count}, "{title}". What the showrunner asks of THIS chapter:

{instruction.strip()}

Everything your brief said about producing one chapter still holds: the lines are this chapter's
alone, the presenter is the portrait, the look is set, a chapter has no music, and no post text,
thumbnail or summary of the whole video is yours. The other chapters are NOT being changed, so the
chapter still starts and ends on plain cuts, on the same first and last shot unless the change is
about them.

Apply the change with the smallest edit that honors it: reuse every asset that is still right and
make again only what the change touches ({footage} a new picture with {IMAGE_MODEL} at {IMAGE_QUALITY}
quality, from the portrait when it shows the presenter). A spoken line that changes is spoken again
with `voiceover_tts`, called with just that line (its `id`, its new `text` and its `output_path`
`{project}/assets/audio/<line id>.mp3`): it uses the video's own voice. If it answers that the voice
no longer exists or cannot speak again, leave the spoken words as they are, apply the rest and say
so in the report; never speak a line in another voice. A take made again is reviewed as before: open
its start picture as it is. Then change `{project}/composition/edit.json`, run `kit voice` again if
a spoken line changed, then `kit mix`, `kit check`, `kit sheet` and `kit render --name <a new name>`.

Additional paid-generation budget for this change: ${budget_usd:.2f}; keep logging costs to
{project}/artifacts/cost_log.json.

Export the changed chapter as a NEW file under {project}/exports/ (never overwrite the previous
export). Before you stop, add a "Revision" section to {project}/RUN_REPORT.md for the operator: what
was asked, what you changed, every paid call with its cost.
"""


def build_series_revise_prompt(*, feedback: str, project_dir: Path, budget_usd: float,
                               chapters: list[dict[str, Any]], music: bool = True) -> str:
    """What the SHOWRUNNER of a chaptered video is asked when the client wants a change
    (engine/agent/series.py, revise_series): which chapters it touches and what each one's director
    must do, and what belongs to the whole video (the music, the post text, the thumbnail). The
    session is the plan's own, continued: no footage is made in it."""
    project = str(project_dir)
    listing = []
    for chapter in chapters:
        lines = chapter.get("lines") or []
        ids = f'{lines[0]["id"]} to {lines[-1]["id"]}' if len(lines) > 1 else (lines[0]["id"] if lines else "-")
        listing.append(f'  {int(chapter["index"])}. "{chapter.get("title")}" (about {float(chapter.get("seconds") or 0):g} s, '
                       f'lines {ids})')
    music_step = (
        "3. THE MUSIC. Only when the client asks for different music: put a new description of it in\n"
        "   the answer file (`\"music\"`), written as in your plan: genre, mood, instruments and tempo,\n"
        "   instrumental. The engine makes the new track and lays it under the whole video. Otherwise\n"
        "   leave it null."
        if music else
        "3. THE MUSIC. This video has no music (the client turned it off): leave `\"music\"` null.")
    return f"""The video you planned is finished: its {len(chapters)} chapters were produced from your plan, each by
its own director, and joined. The client has watched it and wants a change. You are again running
unattended: never pause for approval and never ask questions. Their words:

{feedback.strip()}

You are still the SHOWRUNNER. You make NO takes, NO clips and NO edit, and you never open a
chapter's project: a chapter that must change is changed by its own director, from YOUR instruction
for it. In this run you decide what the change touches, and you do yourself what belongs to the
whole video. Run no `kit` command except `kit thumbnail`.

The chapters as they were made (every line is in `{project}/artifacts/series.json`):
{chr(10).join(listing)}

Decide, in this order:

1. IS IT STILL THIS VIDEO? A request for another topic, another presenter, another voice, another
   language, a new structure, or changes to most of the chapters is a new video, not a change to
   this one. Then write the answer file of step 5 with only
   `{{"too_large": "<one plain sentence for the client: why this needs a new video>"}}` and stop.
2. WHICH CHAPTERS CHANGE, and what each one's director must do. Touch the fewest chapters that
   honor the request: a chapter you do not name is not opened and stays exactly as it is. For each
   chapter you name, write an instruction its director can act on without seeing the client's
   words or any other chapter: which line, shot, picture, graphic or sound changes, and how. When
   spoken words change, give the line's id and its NEW text in full, written as a person would say
   it, and change that line's text in `{project}/artifacts/series.json` to match. Line ids never
   change and no line is added or removed: reword the lines that are there (a chapter may get a
   few seconds longer or shorter). When a changed line is a chapter's first or last, tell that
   director what the neighbouring chapter's adjoining line says.
{music_step}
4. WHAT IS POSTED WITH THE VIDEO is yours: change it yourself, now, where the change affects it.
   - The post text `{project}/artifacts/post.json` (title, description, hashtags), by the rules it
     was written under.
   - The thumbnail. New words on the same picture: run `kit thumbnail` again as in your plan. A new
     picture: make it as in your plan (from the portrait), then draw the words. It writes
     `{project}/exports/thumbnail.jpg`: look at it once.
   - The chapter titles a viewer sees in the player: `"sections"` in the plan file.
5. THE ANSWER FILE `{project}/artifacts/revision.json`, exactly this shape:
   `{{"summary": "<one plain sentence for the client: what changes>", "chapters": [{{"index": 2,
   "instruction": "..."}}], "music": null, "post": false, "thumbnail": false}}`
   `chapters` lists only the chapters that change (an empty list when the change is only about
   the music or what the video is posted with); `post` and `thumbnail` say whether you changed
   them in step 4.
6. `{project}/RUN_REPORT.md`: bring the `## Summary` section it opens with up to date with the
   video as it will be after the change (the client's section: short plain lines, no file, tool,
   model or provider name, no command and no cost), and add a "Revision" section for the operator:
   the request, what you decided for each chapter, every paid call with its cost.

Budget: ${budget_usd:.2f} of paid generation for this run (only a new thumbnail picture costs
here); keep logging costs to {project}/artifacts/cost_log.json. Progress notes: before each step,
one short plain sentence about the video for the client who is watching.
"""


def build_revise_prompt(*, feedback: str, project_dir: Path, budget_usd: float,
                        style: str = DEFAULT_STYLE, quality: str = DEFAULT_QUALITY) -> str:
    project = str(project_dir)
    footage = _footage_of_a_revision(clean_quality(quality))
    kept_style = (
        "\nThis video is in the mention style: it presents and praises the product with no call to action, "
        "no offer wording and no end card. The revision keeps that, unless the feedback itself asks for one.\n"
        if clean_style(style) == "mention" else "")
    return f"""The client reviewed the video you produced in this session and wants a revision. You are again
running unattended: never pause for approval, decide and record. Their feedback:

{feedback.strip()}

Read {project}/artifacts/video_plan.md first to see what the video was built to be, then apply the
feedback with the smallest change that honors it: reuse every asset that is still right, regenerate
only what the feedback touches, and keep every locked production decision from the original brief
(one voice, {footage}
{IMAGE_MODEL} at {IMAGE_QUALITY} quality for any new image, review gates). A spoken line that
changes is spoken again with `voiceover_tts`, called with just that line (its `id`, `text` and
`output_path`): it uses the video's own voice. If it answers that the voice no longer exists or
cannot speak again, leave the spoken words as they are, apply the rest of the feedback and say so in
the summary; never speak one line in another voice. When
{project}/composition/edit.json exists the video was made with the video kit: change the edit, the
look or a scene, run `kit voice` again only if a spoken line changed, then `kit check`, `kit sheet`
and `kit render --name <a new name>`. Otherwise edit the existing composition code as it is.
Update the plan file where the revision changes it.
{kept_style}Additional paid-generation budget for this revision: ${budget_usd:.2f}; keep logging costs to
{project}/artifacts/cost_log.json.

Export the revised video as a NEW file under {project}/exports/ (do not overwrite the previous
export). If the revision changes the frame the cover shows, make the cover again from the new
export (`kit cover --at <second>`); if it changes the spoken words or what the video says about the
product, bring {project}/artifacts/post.json (the post's title, description and hashtags) up to
date. Before you stop, update {project}/RUN_REPORT.md: add a "Revision" section, and bring the
`## Summary` section it opens with up to date with the revised video (write one if the report has
none). That section is the client's: short lines, one sentence each, in the plain words of your
progress notes, with no file, tool, model or provider name, no command and no cost in it.
"""
