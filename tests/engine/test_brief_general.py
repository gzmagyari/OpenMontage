"""The general recipe (profile "tiktok"): a vertical video of whatever the request describes.

Its brief has no default kind of video. The request decides whether anyone speaks, who is on
screen, what is written on it and what is heard, and every production rule applies only to the
parts a video really has. Before 2026-11-22 the recipe was the ad brief with three sentences
changed: asked for a cat dancing to music, it planned a narrated explainer with labels and music
underneath. These tests hold what was taken out, and what must still be there for a video that
does have a voice or a presenter.
"""

from pathlib import PurePosixPath

from engine.agent.brief import build_brief, build_post_prompt

PROJECT = PurePosixPath("/data/projects/job_fixture")


def _build(**overrides):
    kwargs = dict(prompt="FIXTURE PROMPT", references=[], project_dir=PROJECT, budget_usd=3.0,
                  duration_seconds=15, language="en", captions=True, music=True, profile="tiktok")
    kwargs.update(overrides)
    return build_brief(**kwargs)


def _flat(text):
    return " ".join(text.split())


def _between(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


def test_the_request_decides_what_kind_of_video_it_is():
    brief = _build()
    flat = _flat(brief)
    # Said before any production rule, so the rules are read in its light.
    assert brief.index("## What this video is: the request decides") < brief.index("## Locked production decisions")
    assert "No kind is the default here" in flat
    assert "the rules below apply only to the parts this video really has" in flat
    # What the request says is binding, in both directions.
    assert 'What it says is binding. "No voice", "a voice-over", "told by a presenter"' in flat
    # Where it is silent: what the person typing it would expect, told or shown.
    assert "make what a person who typed those words would expect to get" in flat
    assert "is told: it needs words, spoken or written" in flat
    assert "is shown: nobody talks over it and nothing is written on it unless the request asks" in flat
    assert "do not reach for a narrator because a script is the usual way to plan a video" in flat
    # The director chooses how, never what.
    assert "You never add a kind of content that changes what the video is" in flat
    assert "you never leave out something the request names" in flat


def test_no_kind_of_video_is_named_more_often_than_its_opposite():
    """The reading rule gives each side one sentence: a lean in the wording becomes a lean in the videos."""
    section = _between(_build(), "## What this video is: the request decides", "## Locked production decisions")
    flat = _flat(section)
    assert flat.count("is told:") == 1 and flat.count("is shown:") == 1
    # Orders that add something and orders that take something away are both quoted.
    for order in ('"No voice"', '"a voice-over"', '"told by a presenter"', '"no music"', '"to disco music"'):
        assert order in flat, order


def test_what_made_every_video_a_narrated_one_is_gone():
    for brief in (_build(), _build(captions=False), _build(music=False), _build(resolution="480p")):
        flat = _flat(brief)
        for leaning in (
            "has an on-camera presenter delivering the key lines",   # somebody always spoke
            "a voice-over-only video is fine",                       # ... and silence was not on the menu
            "The presenter for THIS run",                            # a presenter on every run
            "the presenter and the voice description, side by side",  # the plan demanded both
            "the exact script with second marks; a numbered",        # ... and a script
            "The hook matters",                                      # produced a title tag on a dance
            "muted-viewable hook",
            "every piece of on-screen text",
            "Background music is wanted: generate the bed",          # music was always underneath
            "production fuel",                                       # more shots were always better
            "under-delivery",
            "the client's own brand",                                # the video was an advert
            "made for this video's presenter",
            "colours and type from the brand",
        ):
            assert leaning not in flat, leaning


def test_a_voice_a_presenter_and_captions_are_there_when_the_video_has_them():
    brief = _build(language="es")
    ad = build_brief(prompt="FIXTURE PROMPT", references=[], project_dir=PROJECT, budget_usd=3.0,
                     duration_seconds=15, language="es")
    # The voice tool's contract and the whole take rule are the ad recipe's, word for word.
    voice_contract = _between(ad, "Then speak ALL", "5. Every on-camera talking shot")
    assert "ONE call of tool `voiceover_tts`" in voice_contract and '`language` "es"' in voice_contract
    assert voice_contract.rstrip() in brief
    take_rule = _between(ad, "5. Every on-camera talking shot", "6. Every scene moves")
    assert "`fal_avatar`" in take_rule and "MID-DELIVERY" in take_rule
    assert "5. Every on-camera talking shot" + take_rule in brief
    flat = _flat(brief)
    # ... but none of it is a step every video goes through.
    assert "4. Only if this video has a spoken voice: audio first, ONE voice for the whole video" in flat
    assert "the presenter of rule 3 when there is one, otherwise a narrator who suits the subject" in flat
    assert "A video with no spoken voice has no voice lines: rules 4 and 5 do not apply to it" in flat
    assert "A person talking to the camera appears only when the request asks for one" in flat
    assert "a video with nobody talking to the camera has no presenter, and none is added" in flat
    # The suggested person is still there for a request that wants one and describes none.
    assert "When the request does want such a person and does not describe them, use this one: a " in flat
    assert "never fall back to the stock look-alike presenter" in flat


def test_captions_belong_to_a_voice_and_other_words_to_a_request_that_asks():
    on = _flat(_build(captions=True))
    assert "8. Captions: when the video has a spoken voice, word-level captions are burned in" in on
    assert "A video with no voice has no captions." in on
    off = _build(captions=False)
    assert '8. No captions (the client disabled them): set `"captions": {"enabled": false}` in the edit.' in off
    assert "word-level captions are burned in" not in off
    for flat in (on, _flat(off)):
        assert "Other words on screen (a title, labels, a list, a quote) belong to a video whose request asks for them" in flat
        assert "a video that shows something happening carries none unless the request asks" in flat
        # The opening is a rule about the picture, never a licence for a title.
        assert "7. The first second already shows the subject doing what the video is about" in flat
        assert "it never adds a title, a tag or a label that the request did not ask for" in flat


def test_music_is_a_bed_under_a_voice_and_the_soundtrack_without_one():
    on = _flat(_build(music=True))
    assert "9. Music: the client left music on, so this video has it unless the request says otherwise" in on
    assert "`fal_lyria_music` ($0.10 a track" in on and "`fal_elevenlabs_music`" in on
    assert "Under a spoken voice it is a bed: `kit mix` lowers it under the voice by itself." in on
    assert "In a video with no voice it IS the soundtrack, and `kit mix` plays it at full level" in on
    assert "give the same tempo in the motion prompts of rule 6" in on
    off = _flat(_build(music=False))
    assert "9. No music (the client turned it off): name no track in the edit." in off
    assert "`fal_lyria_music`" not in off and "IS the soundtrack" not in off
    assert "a video with no voice and no music is silent and needs no `kit mix`" in off


def test_a_video_with_no_voice_is_spelled_out_for_the_kit():
    flat = _flat(_build())
    assert "When there is no voice it has no `voice` lines at all: every main item runs `for` a number of seconds" in flat
    assert "`kit voice` is not run, and `kit mix` makes the music the soundtrack" in flat
    assert "It holds only the overlays this video has, and it may have none." in flat
    # A look nobody sees is not restyled: the kit's own switch for that.
    assert "When it shows none of them the look is never seen: leave it as it is" in flat
    assert "run `kit check`, `kit sheet` and `kit render` with `--allow-starter-look`" in flat
    # The guide's stages are script-shaped; the request wins over them.
    assert "the shot list stands in for the script, and nothing is spoken or written to satisfy a stage" in flat
    # The kit stays the only render path.
    assert "Compose with the video kit" in flat and "The final video comes from `kit render`" in flat


def test_a_shot_is_as_long_as_its_action():
    flat = _flat(_build())
    assert "6. Every scene moves - this is a video, not a slideshow." in flat
    assert "one clip can be asked for at any length up to 15 seconds, at the same price a second" in flat
    assert "is one continuous shot, or a few long ones from different angles" in flat
    assert "cut it into short fragments only when the request asks for quick cuts" in flat
    assert "footage that is bought and not shown is wasted" in flat


def test_one_recurring_subject_comes_from_one_picture_whatever_it_is():
    flat = _flat(_build())
    assert "One recurring subject, one source picture: when the same person, animal, character or object" in flat
    assert '`generation_mode: "edit"`' in flat
    assert "Hold every shot of a recurring subject against its first picture" in flat
    assert "No real brand names, logos or labels except ones the request itself names" in flat
    assert '`model: "gpt-image-2.6-flare"` and `quality: "high"`' in flat


def test_the_plan_opens_with_the_reading_and_holds_only_what_the_video_has():
    plan = _flat(_between(_build(), "## Plan first, then produce", "## Quality bar"))
    assert "The plan opens with what you took the request to mean" in plan
    assert "Then it states only what this video has" in plan
    for conditional in ("the exact script with second marks and who speaks, if anyone speaks",
                        "the voice description, if there is a voice",
                        "the music and what it is for, if there is music",
                        "the words on screen, if there are any, and why the request calls for them",
                        "the look, if any of it is seen"):
        assert conditional in plan, conditional
    assert "BEFORE the first paid generation call" in plan and "`kit check --draft`" in plan


def test_the_edit_is_held_against_the_request_before_the_render():
    flat = _flat(_build())
    assert "Before the final render, hold the edit against the request." in flat
    assert "each thing you added that the request does not name, with the reason it belongs" in flat
    assert "A voice, a presenter or words on screen that the request does not call for come out of the edit" in flat
    assert "Review every clip before using it" in flat
    assert "when there is a voice, music must never drown it" in flat
    # The customer hears what could not be done; the operator gets the list.
    assert "anything the request asked for that you could not do" in flat
    assert "the request held against the video (the last point of the quality bar)" in flat


def test_the_budget_is_a_ceiling():
    flat = _flat(_build(budget_usd=3.0))
    assert "Hard cap: $3.00 total paid generation for this run." in flat
    assert "The budget is a ceiling, not a target" in flat
    assert "Leaving budget unspent is fine." in flat
    assert "a slideshow of still pictures where the request describes action" in flat


def test_the_format_the_tier_and_the_references_are_handled_as_before():
    brief = _build()
    assert "Target: vertical 9:16, 1080x1920, about 15 seconds, language: en." in brief
    assert "H.264, 1080x1920, verified" in brief and "`1024x1536`" in brief
    assert "$0.04/s at 768P" in brief and "about $0.04 per output second at 768P" in brief
    small = _build(resolution="480p")
    assert "Target: vertical 9:16, 720x1280" in small and "Generated at 480P" in small
    assert '"size": "720x1280", "fps": 30, "safe": "tiktok"' in small
    assert "$0.025/s at 480P" in small and "about $0.025 per output second at 480P" in small
    refs = _build(references=[{"path": "/proj/refs/01_cat.png", "role": "product", "label": "the cat"},
                              {"path": "/proj/refs/02_walk.mp4", "role": "footage", "label": "a walk"}])
    assert "## Reference files (use these; never regenerate what a reference already provides)" in refs
    assert "- /proj/refs/01_cat.png - role: product - the cat" in refs
    assert "The video references above are supplied FOOTAGE" in refs
    assert refs.index("## Reference files") < refs.index("## What this video is")
    assert "ENHANCED REALISM is on for this video" in _build(realism="high")
    assert "ENHANCED REALISM" not in brief


def test_an_ad_style_and_a_chapter_are_not_its_business():
    plain = _build()
    assert _build(style="mention") == plain and _build(style="promote") == plain
    assert _build(chapter={"index": 1, "count": 3, "lines": [{"id": "A1", "text": "x"}]}) == plain
    assert "ONE CHAPTER" not in plain and "## The style of this video" not in plain


def test_the_post_text_uses_tags_people_follow_on_tiktok():
    for text in (_build(), build_post_prompt(project_dir=PROJECT, language="en", profile="tiktok")):
        flat = _flat(text)
        assert "artifacts/post.json" in flat
        assert "one or two broad ones people follow on TikTok" in flat
        assert "the rest specific to what the video shows" in flat
    # The cover is about the subject, which is not always a person.
    assert "the subject clear (a face, when the video has a person) and any words on screen readable" in _flat(_build())


def test_the_brief_is_plain_ascii():
    for brief in (_build(), _build(captions=False, music=False), _build(resolution="480p", realism="high")):
        brief.encode("ascii")
