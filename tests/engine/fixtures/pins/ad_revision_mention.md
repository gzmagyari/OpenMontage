The client reviewed the video you produced in this session and wants a revision. You are again
running unattended: never pause for approval, decide and record. Their feedback:

Make the logo bigger.

Read /data/projects/job_fixture/artifacts/video_plan.md first to see what the video was built to be, then apply the
feedback with the smallest change that honors it: reuse every asset that is still right, regenerate
only what the feedback touches, and keep every locked production decision from the original brief
(one voice, fal_avatar takes for on-camera speech - model h3max-turbo, and a delivered take's lips are
fixed in place before the take is regenerated - h3_max_video motion on scenes without a take,
gpt-image-2.6-flare at high quality for any new image, review gates). A spoken line that
changes is spoken again with `voiceover_tts`, called with just that line (its `id`, `text` and
`output_path`): it uses the video's own voice. If it answers that the voice no longer exists or
cannot speak again, leave the spoken words as they are, apply the rest of the feedback and say so in
the summary; never speak one line in another voice. When
/data/projects/job_fixture/composition/edit.json exists the video was made with the video kit: change the edit, the
look or a scene, run `kit voice` again only if a spoken line changed, then `kit check`, `kit sheet`
and `kit render --name <a new name>`. Otherwise edit the existing composition code as it is.
Update the plan file where the revision changes it.

This video is in the mention style: it presents and praises the product with no call to action, no offer wording and no end card. The revision keeps that, unless the feedback itself asks for one.
Additional paid-generation budget for this revision: $2.00; keep logging costs to
/data/projects/job_fixture/artifacts/cost_log.json.

Export the revised video as a NEW file under /data/projects/job_fixture/exports/ (do not overwrite the previous
export). If the revision changes the frame the cover shows, make the cover again from the new
export (`kit cover --at <second>`); if it changes the spoken words or what the video says about the
product, bring /data/projects/job_fixture/artifacts/post.json (the post's title, description and hashtags) up to
date. Before you stop, update /data/projects/job_fixture/RUN_REPORT.md: add a "Revision" section, and bring the
`## Summary` section it opens with up to date with the revised video (write one if the report has
none). That section is the client's: short lines, one sentence each, in the plain words of your
progress notes, with no file, tool, model or provider name, no command and no cost in it.
