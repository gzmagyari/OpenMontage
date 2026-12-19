---
name: muse-video
description: Takes and clips of a job made in HIGH QUALITY. fal_avatar and h3_max_video send every call of such a job to the high-quality model by themselves; this is how to write for it and what to check. Read before the first fal_avatar or h3_max_video call when the brief says the client chose high quality. Not for any other job.
---

# Takes and clips in a high quality job

The tools, their inputs and the files they save are the ones every job has: `fal_avatar` for a
person talking to the camera, `h3_max_video` for everything else that moves. What differs is the
model behind them. It acts: people gesture with the words, lean in, use their hands and the things
they hold. It does that from what you write, so the prompt matters more here than elsewhere.

| | In a high quality job |
|---|---|
| Model | chosen by the tool, for every call. Name no `model` and no `resolution` |
| Price | $0.08 a second |
| Length | whole seconds, 4 at least. A take gets its length from its audio; a clip runs exactly the seconds you ask for |
| Time | about 40 to 60 seconds a take, 30 to 40 a clip; a few minutes when the model is busy. Send them all at once, not one after another |
| Lip repair | none. A take with wrong lips is made again |

## A take

```json
{
  "image_path": "<the portrait, or a picture made from it>",
  "audio_path": "<this take's PREPARED audio: assets/audio/voice_<part>.wav from `kit voice`>",
  "prompt": "She is already talking straight into her phone camera, mid-sentence, speaking clearly with full natural mouth movement from her very first word, warm and excited like she is telling a friend, lifting the small amber serum bottle beside her cheek and tapping its white dropper cap with one finger, natural head movements. The phone is propped on her desk, steady framing exactly as in the picture: the same woman with short curly hair, the same green cardigan, the same bright kitchen. Real smartphone video.",
  "output_path": "<the path `kit voice` lists beside the audio>"
}
```

The tool adds the rest by itself: the words of the line and when they are spoken, the portrait as the
first frame, and the order to say the recording exactly as it is. So write only the performance:

- **Open on speech.** "Already talking, mid-sentence, full natural mouth movement from the very first
  word." Never an entrance, a pause, a glance or a "then".
- **One mood and one or two gestures that fit THIS line.** Holding up three fingers for "three
  steps", pointing at her cheek while she talks about her skin, tapping the product when she names it.
  Takes that all share one gesture look like one take used five times.
- **Name what must stay the same**: the hair, the clothes, the room, and every object in the hand,
  with its colours. A thing that is not named can change or vanish.
- **Say what you want to see**, not what you do not: a thing that is named tends to appear.
- Do not write the words of the line, seconds, "@Image1", "lips in sync" or anything about music.

## A clip

`h3_max_video` with `operation: "image_to_video"`, the still as `image_path`, the `prompt`, and
`duration`: the seconds it is on screen, rounded up.

- **One action that fills the clip** and starts in its first second: what the subject does, what
  moves around it, what the camera does. "She lifts the cup, takes a slow sip, lowers it and breaks
  into a small smile; a strand of hair moves; people and cars pass behind the window. Handheld phone
  video, natural window light, real skin texture."
- **Use people and hands.** That is where this model is best: a hand opens the jar, someone turns
  and laughs. A camera that only drifts over a still wastes it.
- **Lettering that must stay** (the client's label, a sign): repeat its exact words in quotes and say
  it is printed there and stays unchanged.
- Very fast movement costs fine detail. Nobody speaks unless the prompt says so.
- A clip that must also end on a given picture takes it as `end_image_url`.

## What the model's own check refuses

Famous people and film characters, sexual content, instructions for harm, and realistic deception
such as a fake endorsement. The presenter is a person who shows and uses the product: never dress or
introduce them as a doctor, a scientist, a celebrity or a named customer. When a clip is refused, or
the model is busy, the tool sends it again and at last makes it another way by itself. Do not send the
same call again because it took long.

## Review every take and clip

- Look at frames from the start, the middle and the end, as they are. It is the portrait's person
  throughout, with five fingers on a hand, and nothing has appeared or changed (a second bottle, a
  drawstring, another label).
- The mouth moves with the first words.
- People move more than a still suggests. Look at the moment the head is largest and the hands are
  highest, and keep the edit's labels, cards and pictures clear of the hands and the whole head,
  forehead and hair included.
- Make a bad one again once, saying more clearly what should be seen.
