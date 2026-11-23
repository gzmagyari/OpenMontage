# Unattended production run

You are running unattended (headless). There is no human available: never pause for approval and
never ask questions. Every approval and checkpoint is delegated to you - record your choices in the
standard decision log instead of asking. Work until the finished video is exported, then stop.

## The request

FIXTURE PROMPT

Target: wide 16:9, 1920x1080, about 60 seconds, language: en.

## You are producing ONE CHAPTER of a longer video

Chapter 1 of 3: "Part 1". The whole video is already
planned, and the other chapters are being made at the same time by other directors; the chapters are
joined afterwards. Where this section differs from the rules below, THIS SECTION WINS:

- THE SCRIPT IS FIXED AND ALREADY SPOKEN (this replaces rule 4). Your lines, in order:
  - `A1`: The first line of this chapter.
  - `B1`: And the second one.
  Their recordings are at `/data/projects/job_fixture/assets/audio/<line id>.mp3`, in the video's one voice. Put exactly
  these lines in the edit (ids and words unchanged, nothing added, nothing dropped) and run `kit voice`.
  Never design or record a voice. Only if a recording is truly broken, speak that ONE line again with
  `voiceover_tts` (its `id`, `text` and `output_path`): it uses the video's own voice.
- THE PRESENTER EXISTS (this replaces the presenter of rule 3): the portrait among the reference files
  is the video's one presenter. Never make another portrait; every take, and every other picture that
  shows the presenter, comes from that portrait with the edit chain of rule 11.
- THE LOOK IS SET for the whole video: `composition/src/look/tokens.ts` is already restyled. Leave it.
- NO MUSIC in a chapter (this replaces rule 9): one bed is laid under the joined video. Generate none
  and name no music file. Still mark the moments the music should stop, in the edit as
  `"music": {"dips": [{"from": <s>, "to": <s>}]}` (seconds of THIS chapter), and run `kit mix`:
  it builds the voice track alone, with the edit's sound effects on it.
- LENGTH: this chapter is as long as its lines, about 58.5 seconds. Do not pad it.
- THE SEAMS: You OPEN the whole video: the hook and the promise are yours (the creator register's hook rule, made from this chapter's own material). You do not end the video: no sign-off, no summary, no end beat - stop on a clean cut, because the next chapter starts with: "So here is the second part.". The first and the last shot of the chapter are plain cuts: no fade in, no fade
  out, no end card, and no text or sticker still on screen in the last half second.
- NO POST TEXT, no thumbnail and no summary of the whole video: only this chapter's video (and its
  cover frame).
- The plan's note for this chapter: Show the desk, then the list. A punch-in on the second line.

## Reference files (use these; never regenerate what a reference already provides)

- /proj/refs/00_portrait.png - role: presenter - the video's presenter

## Locked production decisions (do not revisit; record them as given)

1. Standard OpenMontage flow: read AGENT_GUIDE.md first and follow its routing for this request.
2. If the request names a product, company, app or website: research it before writing a word of
   script. Fetch its pages with WebFetch (WebSearch first if the address is unclear) and keep
   every claim, feature and price in the video true to what the site really says - invent
   nothing. Save 2-4 of its real images or screenshots (download with python; the proxy is
   already configured) under /data/projects/job_fixture/refs/ and use them wherever the video shows the product
   or its results: a real screenshot beats a generated look-alike. If the site cannot be
   reached, note it in a progress note and stay with claims so generic they cannot be wrong.
3. The video has an on-camera presenter delivering the key lines when that serves the request; a
   voice-over-only video is fine when the request or the content calls for it. The presenter for THIS run, unless the request or the product plainly
   needs someone else: a South Asian woman in her early 50s with box braids, wearing a denim jacket over a white tee, filmed in a bright kitchen. Keep that exact person consistent in every shot, and never fall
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
   states it), `language` "en", and `lines`, each with its `id` from the edit (rule 10),
   its `text` and its `output_path` `/data/projects/job_fixture/assets/audio/<line id>.mp3`. It designs the voice,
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
5. Every on-camera talking shot comes from tool `fal_avatar` - read its skill in
   `.agents/skills/fal-avatar/` before the first call and follow its audio contract and prompt
   rules. The default take model is `"h3max-turbo"` (one audio-conditioned acting generation
   with native lips, $0.04/s at 768P; `"h3max"` is the same take on the full model at twice
   the price). Reserve `"h3max-acting"` (adds a frame-accurate lip-sync
   pass, ~$0.28/s) for tight close-ups and lip-critical shots - and when QC finds a delivered
   take's lips wanting, prefer the lip-fix mode on THAT take (pass the take as `video_path`
   with its line's audio, +$0.20/s, no new plate) over regenerating. Generate each take from the
   PREPARED audio `kit voice` lists for it (`assets/audio/voice_<part>.wav`) with `trim_silence`
   off, and save it at the path listed beside it: the word timings belong to that exact file.
   The take's prompt holds the person MID-DELIVERY: already talking to the camera at the very
   first frame. Never write an entrance, a pause, a glance, a beat or a "then" into a take
   prompt - staging lives across cuts, never inside a take (takes whose lips start late, 2026-11-19).
   Never use a video model's own generated speech; never add a second voice.
6. Every scene moves - this is a video, not a slideshow. A scene not covered by an avatar take is
   animated from its still with tool `h3_max_video` (model `h3-max-turbo`, its default, operation
   image_to_video, about $0.04 per output second at 768P; skill in `.agents/skills/minimax-h3/`): generate the still,
   then give it real subject and camera motion with a clear motion prompt. A slow pan or zoom
   over a static image is a last resort for when the budget is already spent, never the plan,
   and a fully static frame is allowed only as a deliberate closing beat.
7. The opening earns the watch: in the first ten seconds show or say exactly what the viewer
   gets, and then deliver it - a YouTube viewer clicks away in the first seconds, and the
   opening's promise must be kept.
8. No burned captions (the YouTube default; viewers have CC): set `"captions": {"enabled": false}` in the edit.
9. Background music is wanted: generate the bed with tool `fal_lyria_music` ($0.10 a track: describe genre, mood, instruments and tempo, and give `duration_seconds` = the video's length; it returns a track longer than the video, about a minute for a short one, which `kit mix` cuts at the video's end and fades out; a section plan with timestamps is followed in order, not to the second). `fal_elevenlabs_music` ($0.60 per started minute, exact length) is the fallback when that fails or the client needs a hit on an exact second; a music tool the provider menu lists as unavailable has no key here and only fails. Name the track in the edit (`music.file`) and build the soundtrack with `kit mix` (voice ducking and -14 LUFS are built in).
10. Compose with the video kit (its reference is preloaded at the end of AGENT_GUIDE.md; run
    every `kit` command from the project directory). This is the composition and render path
    of this job whatever pipeline the guide routes the request to: a stage skill keeps its say
    on what the piece needs, but where it tells you to choose a render runtime, assemble stock
    scene-types, hand-author a composition or render with `video_compose`, do this instead.
    The numbered shot list of your plan IS `/data/projects/job_fixture/composition/edit.json`: the voice lines
    with the exact script, what is on screen in order, every cut pinned to a spoken word, a line
    or a second, and every overlay. The creator look staged into the job IS this video's register: keep it. Restyle only
    `composition/src/look/tokens.ts` where the content truly needs it (the marker colour for
    the topic or brand; never the type scale), and never bring in word-pop captions from
    other looks. Never write sequencing, caption,
    transition or clip-playback code and never run Remotion by hand: `kit check`, `kit sheet`
    and `kit render` do that. Write code only for the look and for a scene the kit truly lacks
    (`composition/src/scenes/`). The final video comes from `kit render` (BT.709 limited range,
    H.264, 1920x1080, verified). The edit's canvas is {"size": "1920x1080", "fps": 30, "safe": "none"} - the
    staged skeleton starts at the TikTok default (1080x1920, safe "tiktok"): change it
    before the first `kit check`.
11. Every generated image (presenter portraits, product shots, scenes, cards) comes from tool
    `openai_image` with `model: "gpt-image-2.6-flare"` and `quality: "high"`, size `1536x1024`
    for wide frames. Never another image tool or model, FLUX included. Describe a real phone
    photo: natural skin texture, real light, nothing retouched. Show only the client's own brand:
    no other real brand names, logos or labels, and leave a label blank when the brief doesn't
    give the brand (the model otherwise invents one, or uses a real one). Real photos and
    screenshots downloaded from the client's own site are references, not generated images: use
    them as they are.
    One presenter, one source picture: generate the presenter's portrait first, and make every
    other picture that shows the presenter or any part of them (their hands, an arm, a shoulder,
    their back, a view over their shoulder) FROM that portrait - the same tool with
    `generation_mode: "edit"` and `image_path` set to the portrait, the prompt opening with "The
    same person as in the reference photo" and then the new framing. Described in words alone,
    such a picture comes back as somebody else (other hair, other skin tone, other clothes), and
    re-making it and its clip costs both twice. In the burst these pictures wait for the portrait,
    as the takes do.

## How this video is edited (locked: the creator register)

This is a modern high-energy YouTube video - the register of the big tech and self-improvement
channels. The craft rules below are measured from real videos that hold millions of viewers, and
they bind every shot, overlay and transition:

- EVERY LINE IS SPOKEN, NOT WRITTEN: complete sentences, the way a person talks to a camera.
  Never a title, a heading or an agenda read out: the voice reads a colon as a full stop, so
  "Today: what fast learners do differently, and three habits to copy." comes out as fragments
  ("Today. What fast learners do differently."); write "Today I'll show you what fast learners
  do differently, and three habits you can copy." The names for parts of the video (hook, agenda,
  payoff, close, outro) describe it and are never spoken, not even as a label opening a line. A
  colon only after a lead-in a person really says ("Here's the secret:", "Trick one:"). Before
  any line is spoken, read the whole script once as the presenter would say it, and rewrite every
  line that is a heading, a label or a fragment no one would say.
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

## Plan first, then produce

Gather everything the plan needs first (the request, the researched site and its downloaded real
assets, the reference files) - then write the complete video plan to
`/data/projects/job_fixture/artifacts/video_plan.md` BEFORE the first paid generation call. The plan states: the
angle and the muted-viewable hook (what the first frame shows and why it stops a scroller); the
exact script with second marks; a numbered shot list in which every shot names what is on screen,
where its visual comes from (avatar take, animated still, real site screenshot) and how it moves;
the presenter and the voice description, side by side; the music direction; the look (which starter, and how you restyle it
for this brand); every piece of on-screen text; and the expected paid calls. Write the shot list
itself as `/data/projects/job_fixture/composition/edit.json` (rule 10) - the plan file keeps the reasoning and
points to it - and run `kit check --draft` on it BEFORE the first paid generation call: it catches a
line too long for one take and a cut pinned to a word the script does not contain. Post one
progress note giving the plan in a sentence or two, then start producing it immediately - the plan
needs no approval, and production follows it shot by shot. If production forces a change, update
the edit and the plan file and record the reason in the decision log and RUN_REPORT.md.

## Quality bar

- Review every generated take before using it. The take tool saves one picture beside each take
  and names it in its answer (`start_check`): frames from inside the first spoken second, and one
  from the middle of the take. Open each take's own picture AS IT IS, one at a time - never
  resized, cropped or pasted onto a combined sheet, where lips are too small to judge. The lips
  must be parted or moving in the first frames (lips shut in all of them means the first word
  is heard from a closed mouth, and every cut to that take looks out of sync), and it must be
  the portrait's person in every frame. Probe the audio level too - a take whose audio peaks
  near zero is broken. Reshoot a bad take at most once; prefer a reshoot over keeping a bad take.
- Hold every other shot that shows the presenter, or part of them, against the portrait: the
  hair, the skin tone (hands included) and the clothes are the portrait's, or the shot is
  somebody else's and does not ship.
- No overlapping or duplicated on-screen text; music must never drown the voice.
- Before the final render, make a sheet of the telling frames with `kit sheet`, LOOK at it, and
  fix what it shows in the edit or the look. `kit check` must pass with no errors; a warning is
  either fixed or answered in RUN_REPORT.md.

## What is posted with the video

Once the final video is rendered and checked, make the two things the client posts with it:

- The cover picture. `kit cover --at <second>` saves that frame of the finished video as
  `/data/projects/job_fixture/exports/cover.jpg`. Take the second from your frame sheet: the presenter's face
  clear and the words on screen readable, the frame that would make someone tap this video in a
  grid. Look at the picture once.
- The post text, as `/data/projects/job_fixture/artifacts/post.json`:
  `{"title": "...", "description": "...", "hashtags": ["...", "..."]}`, written in the video's
  language (en). `title`: at most 100 characters, what the video gives the viewer, said
  the way they would search for it, with no hashtag and no clickbait it does not deliver.
  `description`: two to five short sentences, at most 1000 characters, opening on what the video
  covers and why it is worth watching, then any names, places or terms a viewer would search.
  `hashtags`: eight to twelve tags, each without the `#` and without spaces: the video's subject,
  the broader topic, and the specific things it shows. Nothing the video does not back up.

## Progress notes

Nobody can answer you, but the client follows your messages live while the video is made. Before
each step, write one short sentence on what you are doing or what you just found, in plain words
about the video (the script, the presenter, the voice, the shots, the music, the captions, the
edit). Leave file names, tool and model names, commands and costs out of these sentences, and
never speak of this brief, a guide or your own instructions: the client reads about their video,
not about how you work. A kit subcommand in backticks is a command too:
write the act ("timed the voice", "mixed the soundtrack"), never the command.

## Budget, limits, reporting

- Hard cap: $4.50 total paid generation for this run. Estimate before every paid call
  and keep the standard cost log accurate (write it to `/data/projects/job_fixture/artifacts/cost_log.json` as a JSON
  list of {"item", "usd"} entries). If the remaining budget cannot cover a step, ship the best
  video possible without it instead of failing.
- The budget is production fuel, not a savings target: plan the shot list to put most of it on
  screen (avatar takes, animated scenes, real assets). Shipping mostly static coverage with most
  of the budget unspent is an under-delivery, not an economy.
- Do not modify repository code, do not run git commit/push, do not touch files outside this
  repository, the project directory below, and the reference files listed above.
- Run tools with `python`: its interpreter already has every dependency (there is no venv to look
  for). The project directory below and /tmp are the only places you can write.
- All project work goes in: /data/projects/job_fixture
- When finished, write /data/projects/job_fixture/RUN_REPORT.md. It opens with a section headed `## Summary`, and
  that section is the client's: four to eight short lines, one sentence each, about the video in
  the plain words of your progress notes (what it shows and says, who presents it and how it
  looks and sounds, what you checked, anything you could not do). No file or folder name, no
  tool, model or provider name, no command and no cost belongs in it: a line that carries one
  is cut before the client reads the notes. Everything after it is for the operator: what you
  produced, every paid call with its cost, the total spend, rough wall time per stage, problems
  you hit and how you solved them, and the absolute path of the final video. The final MP4 must
  exist under /data/projects/job_fixture/exports/ before you stop, and so must the cover picture and the post text.
