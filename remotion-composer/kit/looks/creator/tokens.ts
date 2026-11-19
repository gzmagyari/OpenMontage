// The "creator" look: the modern high-energy YouTube register (studied 2026-11-19 from
// MattVidPro, Matt Wolfe, Bijan Bowen, Paul J Lipsky, Leila Hormozi). Bold grotesk type,
// paper-white cards with deep soft shadows, ONE marker accent for highlights, rings and
// emphasis words. Entrances are quick and springy; sticker cards tilt. Captions, when a
// job asks for them, are bold subtitles - never karaoke word pops.
// Restyle it here first. This file is plain data (no imports), so the kit command can read it too.

export const tokens = {
  color: {
    ink: '#0E0F13',
    paper: '#FFFFFF',
    // The marker: highlights, rings, emphasis words, lower-third blocks.
    accent: '#FFC53D',
    negative: '#FF4D4D',
    positive: '#38C976',
  },
  font: {
    // Space Grotesk ships with the kit.
    display: 'Space Grotesk',
    body: 'Space Grotesk',
    weight: 700,
  },
  shape: {radius: 16, border: 0, offset: 0, shadow: 'soft' as const},
  caption: {size: 38},
  lowerThird: {size: 34},
  // The ring around picture-in-picture media and the avatar inset.
  ring: {width: 5},
};

export type Tokens = typeof tokens;

/** Facts the kit command checks without rendering. */
export const meta = {
  cardZones: {end: 'full'},
  captions: {maxWords: 8, maxChars: 36},
  contrastPairs: [
    {name: 'subtitle text on its scrim', fg: tokens.color.paper, bg: tokens.color.ink},
    {name: 'lower-third text on its bar', fg: tokens.color.ink, bg: tokens.color.paper},
    {name: 'emphasis word on a dark frame', fg: tokens.color.accent, bg: tokens.color.ink},
    {name: 'sticker label on the card', fg: tokens.color.ink, bg: tokens.color.paper},
  ],
};
