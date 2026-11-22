# Unattended production run

You are running unattended (headless). There is no human available: never pause for approval and
never ask questions. Every approval and checkpoint is delegated to you - record your choices in the
standard decision log instead of asking. Work until the finished video is exported, then stop.

## The request

FIXTURE PROMPT

Target: vertical 9:16, 1080x1920, about 30 seconds, language: en.

## Reference files (use these; never regenerate what a reference already provides)

- /proj/refs/01_product_x.png - role: product - the product

## The style of this video: a mention (no call to action, no offer)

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

## Locked production decisions (do not revisit; record them as given)

1. Standard OpenMontage flow: read AGENT_GUIDE.md first and follow its routing for this request.
2. If the request names a product, company, app or website: research it before writing a word of
   script. Fetch its pages with WebFetch (WebSearch first if the address is unclear) and keep
   every claim, feature and price in the video true to what the site really says - invent
   nothing. Save 2-4 of its real images or screenshots (download with python; the proxy is
   already configured) under /data/projects/job_fixture/refs/ and use them wherever the video shows the product
   or its results: a real screenshot beats a generated look-alike. If the site cannot be
   reached, note it in a progress note and stay with claims so generic they cannot be wrong.
3. A promotional or product video has an on-camera presenter delivering the key lines unless the
   request says otherwise. The presenter for THIS run, unless the request or the product plainly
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
7. The hook matters: the first frame must work muted (a scroller decides in about one second).
8. Word-level captions, burned in: the kit makes them from the script's exact words (rule 10); they must never collide with other on-screen text.
9. Background music is wanted: generate the bed with tool `fal_lyria_music` ($0.10 a track: describe genre, mood, instruments and tempo, and give `duration_seconds` = the video's length; it returns a track longer than the video, about a minute for a short one, which `kit mix` cuts at the video's end and fades out; a section plan with timestamps is followed in order, not to the second). `fal_elevenlabs_music` ($0.60 per started minute, exact length) is the fallback when that fails or the client needs a hit on an exact second; a music tool the provider menu lists as unavailable has no key here and only fails. Name the track in the edit (`music.file`) and build the soundtrack with `kit mix` (voice ducking and -14 LUFS are built in).
10. Compose with the video kit (its reference is preloaded at the end of AGENT_GUIDE.md; run
    every `kit` command from the project directory). This is the composition and render path
    of this job whatever pipeline the guide routes the request to: a stage skill keeps its say
    on what the piece needs, but where it tells you to choose a render runtime, assemble stock
    scene-types, hand-author a composition or render with `video_compose`, do this instead.
    The numbered shot list of your plan IS `/data/projects/job_fixture/composition/edit.json`: the voice lines
    with the exact script, what is on screen in order, every cut pinned to a spoken word, a line
    or a second, and every overlay. Restyle the look that was copied into the job
    (`composition/src/look/tokens.ts` first: colours and type from the brand, then any
    component) so this video does not look like the starter. Never write sequencing, caption,
    transition or clip-playback code and never run Remotion by hand: `kit check`, `kit sheet`
    and `kit render` do that. Write code only for the look and for a scene the kit truly lacks
    (`composition/src/scenes/`). The final video comes from `kit render` (BT.709 limited range,
    H.264, 1080x1920, verified).
11. Every generated image (presenter portraits, product shots, scenes, cards) comes from tool
    `openai_image` with `model: "gpt-image-2.6-flare"` and `quality: "high"`, size `1024x1536`
    for vertical frames. Never another image tool or model, FLUX included. Describe a real phone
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

- Review every generated take before using it: extract frames at the start and middle, check the
  person's identity holds and the mouth MOVES WITH THE FIRST WORDS (frames inside the first second
  must show the mouth working; lips that start late make every cut look out of sync), and probe
  the audio level - a take whose audio peaks near zero is broken. Reshoot a bad take at most once; prefer a reshoot over
  keeping a bad take.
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
  language (en). `title`: at most 90 characters, the hook as a viewer would say it, with
  no hashtag in it. `description`: one to three short sentences, at most 300 characters, opening
  on the hook and saying what the product is and why it is worth a look; like the video, it carries no call to action and no offer wording.
  `hashtags`: four to six, each without the `#` and without spaces: the product's own name, one
  or two broad ones its audience follows, the rest specific to what the product does. Nothing in
  it that the site and the request do not back up.

## Progress notes

Nobody can answer you, but the client follows your messages live while the video is made. Before
each step, write one short sentence on what you are doing or what you just found, in plain words
about the video (the script, the presenter, the voice, the shots, the music, the captions, the
edit). Leave file names, tool and model names, commands and costs out of these sentences, and
never speak of this brief, a guide or your own instructions: the client reads about their video,
not about how you work.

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
