// The "broadcast" look: a modern YouTube explainer. Neutral surfaces, ONE restrained
// accent used for rules and labels, clean grotesk type, no chips, no bounce, no cards.
// Captions here are SUBTITLES: sentence-level, small, single colour, no karaoke.
// Restyle it here first. This file is plain data (no imports), so the kit command can read it too.

export const tokens = {
  color: {
    ink: '#101114',
    paper: '#FAFAF8',
    // The one restrained accent (rules, lower-third marks, diagram accents).
    accent: '#3E8ED0',
    negative: '#C25757',
    positive: '#5FA86F',
  },
  font: {
    // Inter ships with the kit, in every weight.
    display: 'Inter',
    body: 'Inter',
    weight: 600,
  },
  shape: {radius: 10, border: 0, offset: 0, shadow: 'soft' as const},
  // Subtitle type size, drawn for a 1080-wide frame (scales with the canvas width).
  caption: {size: 34},
  lowerThird: {size: 30},
};

export type Tokens = typeof tokens;

/** Facts the kit command checks without rendering. */
export const meta = {
  cardZones: {end: 'full'},
  // Sentence-level subtitles, not word pops.
  captions: {maxWords: 10, maxChars: 42},
  contrastPairs: [
    {name: 'subtitle text on its scrim', fg: tokens.color.paper, bg: tokens.color.ink},
    {name: 'lower-third text on its bar', fg: tokens.color.paper, bg: tokens.color.ink},
    {name: 'title text on the frame', fg: tokens.color.paper, bg: tokens.color.ink},
    {name: 'label text on a label', fg: tokens.color.ink, bg: tokens.color.paper},
  ],
};
