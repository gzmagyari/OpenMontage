// The "creator" look's components: quick, bold, confident. Everything here is yours to
// change for the video in hand: restyle through tokens.ts first, then edit or replace
// any component below. Entrances are springy but short; nothing lingers.

import React from 'react';
import {Easing, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {clamp01, fonts, type CaptionProps, type CardProps, type Look, type TagProps} from '@kit/engine';
import type {ChromeProps} from '@kit/scenes';
import {tokens} from './tokens.ts';

const C = tokens.color;
const FONT = tokens.font.display;
fonts.spaceGrotesk(['300 700']);

/** Sizes are drawn for a 1080-wide frame and scale with the canvas. */
const useUnit = (): number => useVideoConfig().width / 1080;
const str = (v: unknown, fallback = ''): string => (typeof v === 'string' ? v : fallback);

/** A punchy white label pill. Use it in your own scenes too. */
export const Chip: React.FC<{label: string; dot?: string; style?: React.CSSProperties; delay?: number}> = ({label, dot, style, delay = 0}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const u = useUnit();
  const p = spring({frame: frame - delay, fps, config: {damping: 14, stiffness: 240, mass: 0.7}});
  return (
    <div
      style={{
        position: 'absolute',
        display: 'flex',
        alignItems: 'center',
        gap: 12 * u,
        padding: `${12 * u}px ${22 * u}px`,
        borderRadius: 999,
        background: C.paper,
        color: C.ink,
        fontFamily: FONT,
        fontWeight: 700,
        fontSize: 34 * u,
        letterSpacing: 0.5 * u,
        whiteSpace: 'nowrap',
        boxShadow: `0 ${10 * u}px ${30 * u}px rgba(0,0,0,0.35)`,
        opacity: delay > 0 ? Math.min(p, 1) : 1,
        transform: delay > 0 ? `scale(${0.7 + 0.3 * p})` : undefined,
        ...style,
      }}
    >
      {dot ? <span style={{width: 14 * u, height: 14 * u, borderRadius: 7 * u, background: dot}} /> : null}
      {label}
    </div>
  );
};

// ---- tag: a chunky lower-third - an accent block and the words on a white bar,
// bottom-left of the frame. The presenter's intro, key terms, step names.

const Tag: React.FC<TagProps> = ({text, props, zone, frames}) => {
  const frame = useCurrentFrame();
  const {fps, height} = useVideoConfig();
  const u = useUnit();
  const p = spring({frame, fps, config: {damping: 15, stiffness: 220, mass: 0.8}});
  const out = frame > frames ? clamp01((frame - frames) / 5) : 0;
  const lines = text.split('\n');
  return (
    <div style={{position: 'absolute', inset: 0, opacity: Math.min(p, 1) * (1 - out)}}>
      <div
        style={{
          position: 'absolute',
          left: zone.x + 24 * u,
          top: height - (104 + 48 * lines.length) * u,
          display: 'flex',
          alignItems: 'stretch',
          transform: `translateX(${(1 - p) * -40 * u}px)`,
        }}
      >
        <div style={{width: 12 * u, background: str(props.dot, C.accent), borderRadius: `${8 * u}px 0 0 ${8 * u}px`}} />
        <div
          style={{
            padding: `${12 * u}px ${24 * u}px`,
            borderRadius: `0 ${12 * u}px ${12 * u}px 0`,
            background: C.paper,
            color: C.ink,
            fontFamily: FONT,
            fontWeight: 700,
            fontSize: tokens.lowerThird.size * u,
            lineHeight: 1.25,
            whiteSpace: 'nowrap',
            boxShadow: `0 ${10 * u}px ${28 * u}px rgba(0,0,0,0.3)`,
          }}
        >
          {lines.map((line, i) => (
            <div key={i} style={i > 0 ? {fontWeight: 500, fontSize: tokens.lowerThird.size * 0.78 * u, opacity: 0.8} : undefined}>{line}</div>
          ))}
        </div>
      </div>
    </div>
  );
};

// ---- text: a bold statement over the shot; emphasis carried by size and shadow.

const Text: React.FC<TagProps> = ({text, props, zone, frames}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const u = useUnit();
  const p = spring({frame, fps, config: {damping: 14, stiffness: 200, mass: 0.8}});
  const out = frame > frames ? clamp01((frame - frames) / 6) : 0;
  const lines = text.split('\n');
  const longest = lines.reduce((a, b) => (b.length > a.length ? b : a), '');
  const size = Math.min((typeof props.size === 'number' ? props.size : 104) * u, (zone.w - 100 * u) / (0.56 * Math.max(1, longest.length)));
  return (
    <div
      style={{
        position: 'absolute', left: zone.x, top: zone.y, width: zone.w, height: zone.h,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        opacity: Math.min(p, 1) * (1 - out), transform: `scale(${0.88 + 0.12 * p})`,
      }}
    >
      <div
        style={{
          fontFamily: FONT, fontWeight: 700, fontSize: size, lineHeight: 1.08,
          letterSpacing: -1.5 * u, color: str(props.color, C.paper), textAlign: 'center',
          whiteSpace: 'nowrap', textShadow: `0 ${3 * u}px ${14 * u}px rgba(0,0,0,0.6), 0 0 ${50 * u}px rgba(0,0,0,0.4)`,
        }}
      >
        {lines.map((line, i) => <div key={i}>{line}</div>)}
      </div>
    </div>
  );
};

// ---- captions: bold SUBTITLES on a scrim - sentence-level, one colour, no karaoke.

const Caption: React.FC<CaptionProps> = ({group, zone}) => {
  const u = useUnit();
  const p = interpolate(useCurrentFrame(), [0, 4], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.out(Easing.cubic)});
  return (
    <div style={{position: 'absolute', left: zone.x, top: zone.y, width: zone.w, height: zone.h, display: 'flex', alignItems: 'flex-end', justifyContent: 'center'}}>
      <div
        style={{
          marginBottom: 26 * u,
          maxWidth: zone.w * 0.84,
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'center',
          gap: group.spaced ? `0 ${12 * u}px` : 0,
          direction: group.rtl ? 'rtl' : 'ltr',
          padding: `${10 * u}px ${24 * u}px`,
          borderRadius: 14 * u,
          background: 'rgba(14,15,19,0.68)',
          opacity: p,
          fontFamily: FONT,
          fontWeight: 700,
          fontSize: tokens.caption.size * u,
          lineHeight: 1.25,
          color: C.paper,
          textAlign: 'center',
        }}
      >
        {group.words.map((w, i) => (
          <span key={i}>{w.text}</span>
        ))}
      </div>
    </div>
  );
};

// ---- cards: the ending is a bold title beat, not a promo card. No button, no pulse.

const EndBeat: React.FC<CardProps> = ({props}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const u = useUnit();
  const shade = interpolate(frame, [0, Math.round(0.5 * fps)], [0, 1], {extrapolateRight: 'clamp'});
  const p = spring({frame: frame - Math.round(0.25 * fps), fps, config: {damping: 15, stiffness: 190, mass: 0.8}});
  return (
    <div style={{position: 'absolute', inset: 0}}>
      <div style={{position: 'absolute', inset: 0, background: `rgba(14,15,19,${0.6 * shade})`}} />
      <div style={{position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 20 * u, fontFamily: FONT, color: C.paper, opacity: Math.min(p, 1), transform: `translateY(${(1 - p) * 30 * u}px)`}}>
        {props.title ? <div style={{fontSize: 92 * u, fontWeight: 700, letterSpacing: -2 * u, textAlign: 'center', textShadow: `0 ${3 * u}px ${14 * u}px rgba(0,0,0,0.5)`}}>{str(props.title)}</div> : null}
        {props.sub ? <div style={{fontSize: 40 * u, fontWeight: 500, opacity: 0.92, textAlign: 'center'}}>{str(props.sub)}</div> : null}
      </div>
    </div>
  );
};

// ---- pieces of ready-made scenes

/** Before/after: a bold divider with labels in the look's pills. */
const BeforeAfterChrome: React.FC<ChromeProps> = ({d, afterSide, labels, labelInset, labelTop}) => {
  const u = useUnit();
  const beforeSide = afterSide === 'left' ? 'right' : 'left';
  return (
    <>
      <div style={{position: 'absolute', top: 0, bottom: 0, left: `${d * 100}%`, width: 5 * u, marginLeft: -2.5 * u, background: C.paper, boxShadow: '0 0 18px rgba(0,0,0,0.4)'}} />
      {labels ? <Chip label={labels.after} dot={C.positive} style={{[afterSide]: labelInset, top: labelTop}} /> : null}
      {labels ? <Chip label={labels.before} dot={C.negative} style={{[beforeSide]: labelInset, top: labelTop}} /> : null}
    </>
  );
};

/** The frame around media in card and picture-in-picture layouts: the accent ring.
 *  This is what rings the corner avatar in pip layouts. */
const Frame: React.FC<{children: React.ReactNode; style?: React.CSSProperties}> = ({children, style}) => {
  const u = useUnit();
  return (
    <div
      style={{
        borderRadius: 20 * u,
        border: `${tokens.ring.width * u}px solid ${C.accent}`,
        boxShadow: `0 ${18 * u}px ${48 * u}px rgba(0,0,0,0.45)`,
        overflow: 'hidden',
        ...style,
      }}
    >
      {children}
    </div>
  );
};

export const look: Look = {
  name: 'creator',
  tokens,
  background: C.ink,
  Caption,
  Tag,
  Text,
  cards: {end: EndBeat},
  cardZones: {end: 'full'},
  Frame,
  parts: {BeforeAfterChrome},
  // Quick, confident entrances with a touch of spring.
  motion: {enter: {damping: 16, stiffness: 240, mass: 0.7}},
};
