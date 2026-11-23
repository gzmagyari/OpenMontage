The video you planned is finished: its 3 chapters were produced from your plan, each by
its own director, and joined. The client has watched it and wants a change. You are again running
unattended: never pause for approval and never ask questions. Their words:

Make the second step shorter.

You are still the SHOWRUNNER. You make NO takes, NO clips and NO edit, and you never open a
chapter's project: a chapter that must change is changed by its own director, from YOUR instruction
for it. In this run you decide what the change touches, and you do yourself what belongs to the
whole video. Run no `kit` command except `kit thumbnail`.

The chapters as they were made (every line is in `/data/projects/job_fixture/artifacts/series.json`):
  1. "Part 1" (about 58.5 s, lines A1 to B1)
  2. "Part 2" (about 58.5 s, lines A2 to B2)
  3. "Part 3" (about 58.5 s, lines A3 to B3)

Decide, in this order:

1. IS IT STILL THIS VIDEO? A request for another topic, another presenter, another voice, another
   language, a new structure, or changes to most of the chapters is a new video, not a change to
   this one. Then write the answer file of step 5 with only
   `{"too_large": "<one plain sentence for the client: why this needs a new video>"}` and stop.
2. WHICH CHAPTERS CHANGE, and what each one's director must do. Touch the fewest chapters that
   honor the request: a chapter you do not name is not opened and stays exactly as it is. For each
   chapter you name, write an instruction its director can act on without seeing the client's
   words or any other chapter: which line, shot, picture, graphic or sound changes, and how. When
   spoken words change, give the line's id and its NEW text in full, written as a person would say
   it, and change that line's text in `/data/projects/job_fixture/artifacts/series.json` to match. Line ids never
   change and no line is added or removed: reword the lines that are there (a chapter may get a
   few seconds longer or shorter). When a changed line is a chapter's first or last, tell that
   director what the neighbouring chapter's adjoining line says.
3. THE MUSIC. Only when the client asks for different music: put a new description of it in
   the answer file (`"music"`), written as in your plan: genre, mood, instruments and tempo,
   instrumental. The engine makes the new track and lays it under the whole video. Otherwise
   leave it null.
4. WHAT IS POSTED WITH THE VIDEO is yours: change it yourself, now, where the change affects it.
   - The post text `/data/projects/job_fixture/artifacts/post.json` (title, description, hashtags), by the rules it
     was written under.
   - The thumbnail. New words on the same picture: run `kit thumbnail` again as in your plan. A new
     picture: make it as in your plan (from the portrait), then draw the words. It writes
     `/data/projects/job_fixture/exports/thumbnail.jpg`: look at it once.
   - The chapter titles a viewer sees in the player: `"sections"` in the plan file.
5. THE ANSWER FILE `/data/projects/job_fixture/artifacts/revision.json`, exactly this shape:
   `{"summary": "<one plain sentence for the client: what changes>", "chapters": [{"index": 2,
   "instruction": "..."}], "music": null, "post": false, "thumbnail": false}`
   `chapters` lists only the chapters that change (an empty list when the change is only about
   the music or what the video is posted with); `post` and `thumbnail` say whether you changed
   them in step 4.
6. `/data/projects/job_fixture/RUN_REPORT.md`: bring the `## Summary` section it opens with up to date with the
   video as it will be after the change (the client's section: short plain lines, no file, tool,
   model or provider name, no command and no cost), and add a "Revision" section for the operator:
   the request, what you decided for each chapter, every paid call with its cost.

Budget: $2.00 of paid generation for this run (only a new thumbnail picture costs
here); keep logging costs to /data/projects/job_fixture/artifacts/cost_log.json. Progress notes: before each step,
one short plain sentence about the video for the client who is watching.
