"""The ad recipe ("ugc-ad") and the YouTube recipe are pinned.

Every brief and follow-up prompt the engine writes for these two recipes must equal a stored copy,
byte for byte (tests/engine/fixtures/pins/). The general recipe ("tiktok") has its own text, and work
on it must not move one character of what the other two directors read: this file is the proof.

To change one of the pinned recipes on purpose: make the change, run
`python tests/engine/test_brief_pins.py --write`, and review the diff of the fixtures like any other
change. Captured 2026-11-22 from the code as it was before the general recipe got its own text.
"""

import sys
from pathlib import Path, PurePosixPath

import pytest

if __name__ == "__main__":  # run as a script: make the repository importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.agent.brief import (build_brief, build_chapter_revise_prompt, build_plan_brief, build_post_prompt,
                                build_revise_prompt, build_series_revise_prompt)

PINS = Path(__file__).parent / "fixtures" / "pins"
# PurePosixPath so every text (and its stored copy) reads the same on every platform.
PROJECT = PurePosixPath("/data/projects/job_fixture")
PICTURE = {"path": "/proj/refs/01_product_x.png", "role": "product", "label": "the product"}
FOOTAGE = {"path": "/proj/refs/02_screen.mp4", "role": "screen_recording", "label": "the app in use"}
PORTRAIT = {"path": "/proj/refs/00_portrait.png", "role": "presenter", "label": "the video's presenter"}


def _brief(**overrides):
    kwargs = dict(prompt="FIXTURE PROMPT", references=[PICTURE], project_dir=PROJECT, budget_usd=4.5,
                  duration_seconds=30, language="en", captions=True, music=True, style="promote")
    kwargs.update(overrides)
    return build_brief(**kwargs)


def _chapter(index, count, **extra):
    chapter = {"index": index, "count": count, "title": f"Part {index}", "seconds": 58.5,
               "lines": [{"id": f"A{index}", "text": "The first line of this chapter."},
                         {"id": f"B{index}", "text": "And the second one."}],
               "note": "Show the desk, then the list. A punch-in on the second line."}
    chapter.update(extra)
    return chapter


def _plan(**overrides):
    kwargs = dict(prompt="FIXTURE PROMPT", references=[PICTURE], project_dir=PROJECT, budget_usd=1.5,
                  duration_seconds=180, chapter_seconds=60, chapters=3, language="en", music=True)
    kwargs.update(overrides)
    return build_plan_brief(**kwargs)


def _youtube(**overrides):
    return _brief(**{"profile": "youtube", "duration_seconds": 60, "captions": False, **overrides})


# name -> the text as the engine writes it today. One entry per option that changes a word of it.
CASES = {
    # The ad recipe: what ReelHatch sells.
    "ad_default": lambda: _brief(),
    "ad_mention": lambda: _brief(style="mention"),
    "ad_no_captions": lambda: _brief(captions=False),
    "ad_no_music": lambda: _brief(music=False),
    "ad_480p": lambda: _brief(resolution="480p"),
    "ad_no_references": lambda: _brief(references=[]),
    "ad_supplied_footage": lambda: _brief(references=[PICTURE, FOOTAGE]),
    "ad_realism": lambda: _brief(realism="high"),
    "ad_high_quality": lambda: _brief(quality="high"),
    "ad_spanish_45s": lambda: _brief(language="es", duration_seconds=45, budget_usd=6.25),
    "ad_post_prompt": lambda: build_post_prompt(project_dir=PROJECT, language="en", style="promote"),
    "ad_post_prompt_mention": lambda: build_post_prompt(project_dir=PROJECT, language="en", style="mention"),
    "ad_revision": lambda: build_revise_prompt(feedback="Make the logo bigger.", project_dir=PROJECT,
                                              budget_usd=2.0, style="promote"),
    "ad_revision_mention": lambda: build_revise_prompt(feedback="Make the logo bigger.", project_dir=PROJECT,
                                                      budget_usd=2.0, style="mention"),
    "ad_revision_high_quality": lambda: build_revise_prompt(feedback="Make the logo bigger.", project_dir=PROJECT,
                                                           budget_usd=3.0, style="promote", quality="high"),
    # The YouTube recipe.
    "youtube_default": lambda: _youtube(),
    "youtube_captions": lambda: _youtube(captions=True),
    "youtube_no_music": lambda: _youtube(music=False),
    "youtube_480p": lambda: _youtube(resolution="480p"),
    "youtube_style_is_ignored": lambda: _youtube(style="mention"),
    "youtube_no_references": lambda: _youtube(references=[]),
    "youtube_supplied_footage": lambda: _youtube(references=[PICTURE, FOOTAGE]),
    "youtube_realism": lambda: _youtube(realism="extreme"),
    "youtube_chapter_opening": lambda: _youtube(references=[PORTRAIT], chapter=_chapter(
        1, 3, next_first="So here is the second part.")),
    "youtube_chapter_middle": lambda: _youtube(references=[PORTRAIT], chapter=_chapter(
        2, 3, prev_last="That was the first part.", next_first="And now the last part.")),
    "youtube_chapter_closing": lambda: _youtube(references=[PORTRAIT], chapter=_chapter(
        3, 3, prev_last="That was the second part.")),
    "youtube_post_prompt": lambda: build_post_prompt(project_dir=PROJECT, language="en", profile="youtube"),
    "youtube_plan": lambda: _plan(),
    "youtube_plan_no_music": lambda: _plan(music=False),
    "youtube_plan_realism": lambda: _plan(realism="high", references=[]),
    # A photo the client uploaded as the presenter: the portrait is made from it, nobody is cast.
    "youtube_plan_uploaded_presenter": lambda: _plan(references=[PORTRAIT, PICTURE]),
    # A chaptered video changed by typing: the showrunner decides what it touches, and each touched
    # chapter's director gets the showrunner's instruction.
    "youtube_series_revision": lambda: build_series_revise_prompt(
        feedback="Make the second step shorter.", project_dir=PROJECT, budget_usd=2.0,
        chapters=[_chapter(1, 3), _chapter(2, 3), _chapter(3, 3)]),
    "youtube_series_revision_no_music": lambda: build_series_revise_prompt(
        feedback="Make the second step shorter.", project_dir=PROJECT, budget_usd=2.0,
        chapters=[_chapter(1, 3), _chapter(2, 3)], music=False),
    "youtube_chapter_revision": lambda: build_chapter_revise_prompt(
        instruction='Line B2 now reads: "And the shorter one." Speak it again and cut the take to it.',
        project_dir=PROJECT, budget_usd=1.5, chapter=_chapter(2, 3)),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_ad_and_youtube_recipes_read_exactly_as_pinned(name):
    stored = PINS / f"{name}.md"
    assert stored.is_file(), f"no pinned copy for {name}: run this file with --write and review it"
    assert CASES[name]() == stored.read_text(encoding="utf-8"), (
        f"the text of {name} changed. The ad and YouTube recipes are pinned: if the change is meant, "
        "run `python tests/engine/test_brief_pins.py --write` and review the diff of the fixtures.")


def test_every_pinned_copy_belongs_to_a_case():
    assert sorted(path.stem for path in PINS.glob("*.md")) == sorted(CASES)


def test_the_default_ad_brief_is_the_one_the_older_pin_holds():
    older = Path(__file__).parent / "fixtures" / "brief_ugc_default.md"
    assert CASES["ad_default"]() == older.read_text(encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        raise SystemExit("usage: python tests/engine/test_brief_pins.py --write")
    PINS.mkdir(parents=True, exist_ok=True)
    for stale in PINS.glob("*.md"):
        if stale.stem not in CASES:
            stale.unlink()
    for name, make in sorted(CASES.items()):
        (PINS / f"{name}.md").write_text(make(), encoding="utf-8", newline="\n")
    print(f"wrote {len(CASES)} pinned texts to {PINS}")
