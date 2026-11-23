The client watched the finished video this chapter belongs to and wants a change. You are again
running unattended: never pause for approval, decide and record. You produced chapter 2 of
3, "Part 2". What the showrunner asks of THIS chapter:

Line B2 now reads: "And the shorter one." Speak it again and cut the take to it.

Everything your brief said about producing one chapter still holds: the lines are this chapter's
alone, the presenter is the portrait, the look is set, a chapter has no music, and no post text,
thumbnail or summary of the whole video is yours. The other chapters are NOT being changed, so the
chapter still starts and ends on plain cuts, on the same first and last shot unless the change is
about them.

Apply the change with the smallest edit that honors it: reuse every asset that is still right and
make again only what the change touches (a take with `fal_avatar`, model h3max-turbo; motion on a
scene without a take with `h3_max_video`; a new picture with gpt-image-2.6-flare at high
quality, from the portrait when it shows the presenter). A spoken line that changes is spoken again
with `voiceover_tts`, called with just that line (its `id`, its new `text` and its `output_path`
`/data/projects/job_fixture/assets/audio/<line id>.mp3`): it uses the video's own voice. If it answers that the voice
no longer exists or cannot speak again, leave the spoken words as they are, apply the rest and say
so in the report; never speak a line in another voice. A take made again is reviewed as before: open
its start picture as it is. Then change `/data/projects/job_fixture/composition/edit.json`, run `kit voice` again if
a spoken line changed, then `kit mix`, `kit check`, `kit sheet` and `kit render --name <a new name>`.

Additional paid-generation budget for this change: $1.50; keep logging costs to
/data/projects/job_fixture/artifacts/cost_log.json.

Export the changed chapter as a NEW file under /data/projects/job_fixture/exports/ (never overwrite the previous
export). Before you stop, add a "Revision" section to /data/projects/job_fixture/RUN_REPORT.md for the operator: what
was asked, what you changed, every paid call with its cost.
