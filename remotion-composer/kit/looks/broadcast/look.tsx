// The "broadcast" look's components: the register of a modern YouTube explainer.
// Everything here is yours to change for the video in hand: restyle through tokens.ts
// first, then edit or replace any component below. Nothing in this look bounces,
// pulses or pops; entrances are a quiet fade and a small rise.

import React from 'react';
import {Easing, interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {clamp01, fonts, type CaptionProps, type CardProps, type Look, type TagProps} from '@kit/engine';
import type {ChromeProps} from '@kit/scenes';
import {tokens} from './tokens.ts';

const C = tokens.color;
const FONT = tokens.font.display;
fonts.inter();

/** Sizes are drawn for a 1080-wide frame and scale with the canvas. */
const useUnit = (): number => useVideoConfig().width / 1080;
const str = (v: unknown, fallback = ''): string => (typeof v === 'string' ? v : fallback);

/** A quiet fade with a small rise; no overshoot anywhere in this look. */
const useEnter = (delay = 0, frames = 8) => {
  const frame = useCurrentFrame();
  return interpolate(frame - delay, [0, frames], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
    easing: Easing.out(Easing.cubic),
  });
};

/** A small rectangular label (kept for scene compatibility; this look uses it sparingly). */
export const Chip: React.FC<{label: string; dot?: string; style?: React.CSSProperties; delay?: number}> = ({label, dot, style, delay = 0}) => {
  const u = useUnit();
  const p = useEnter(delay);
  return (
    <div
      style={{
        position: 'absolute',
        display: 'flex',
        alignItems: 'center',
        gap: 12 * u,
        padding: `${10 * u}px ${18 * u}px`,
        borderRadius: tokens.shape.radius * u,
        background: 'rgba(250,250,248,0.92)',
        color: C.ink,
        fontFamily: FONT,
        fontWeight: 600,
        fontSize: 28 * u,
        letterSpacing: 0.5 * u,
        whiteSpace: 'nowrap',
        boxShadow: '0 4px 18px rgba(0,0,0,0.22)',
        opacity: delay > 0 ? p : 1,
        transform: delay > 0 ? `translateY(${(1 - p) * 10 * u}px)` : undefined,
        ...style,
      }}
    >
      {dot ? <span style={{width: 10 * u, height: 10 * u, borderRadius: 5 * u, background: dot}} /> : null}
      {label}
    </div>
  );
};

// ---- tag: a LOWER-THIRD, not a pill. A thin accent rule and the words on a soft bar,
// bottom-left of its zone. Use it for the presenter's intro and for key terms.

const Tag: React.FC<TagProps> = ({text, props, zone, frames}) => {
  const frame = useCurrentFrame();
  const {height} = useVideoConfig();
  const u = useUnit();
  const p = useEnter(0, 7);
  const out = frame > frames ? clamp01((frame - frames) / 6) : 0;
  const lines = text.split('\n');
  return (
    <div style={{position: 'absolute', inset: 0, opacity: p * (1 - out)}}>
      <div
        style={{
          position: 'absolute',
          left: zone.x + 24 * u,
          // A lower third lives at the bottom of the FRAME, whatever zone the engine
          // hands tags by default; subtitles sit centre, this sits left, no collision.
          top: height - (96 + 44 * lines.length) * u,
          display: 'flex',
          alignItems: 'stretch',
          gap: 16 * u,
          transform: `translateY(${(1 - p) * 10 * u}px)`,
        }}
      >
        <div style={{width: 5 * u, borderRadius: 3 * u, background: str(props.dot, C.accent)}} />
        <div
          style={{
            padding: `${10 * u}px ${20 * u}px`,
            borderRadius: tokens.shape.radius * u,
            background: 'rgba(16,17,20,0.66)',
            color: C.paper,
            fontFamily: FONT,
            fontWeight: 600,
            fontSize: tokens.lowerThird.size * u,
            lineHeight: 1.3,
            letterSpacing: 0.3 * u,
            whiteSpace: 'nowrap',
          }}
        >
          {lines.map((line, i) => (
            <div key={i} style={i > 0 ? {fontWeight: 400, fontSize: tokens.lowerThird.size * 0.82 * u, opacity: 0.85} : undefined}>{line}</div>
          ))}
        </div>
      </div>
    </div>
  );
};

// ---- text: the opening title moment. One line, large clean type over the shot,
// a text shadow instead of a plate. Gone within a couple of seconds.

const Text: React.FC<TagProps> = ({text, props, zone, frames}) => {
  const frame = useCurrentFrame();
  const u = useUnit();
  const p = useEnter(0, 9);
  const out = frame > frames ? clamp01((frame - frames) / 8) : 0;
  const lines = text.split('\n');
  const longest = lines.reduce((a, b) => (b.length > a.length ? b : a), '');
  const size = Math.min((typeof props.size === 'number' ? props.size : 92) * u, (zone.w - 120 * u) / (0.54 * Math.max(1, longest.length)));
  return (
    <div
      style={{
        position: 'absolute', left: zone.x, top: zone.y, width: zone.w, height: zone.h,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        opacity: p * (1 - out), transform: `translateY(${(1 - p) * 16 * u}px)`,
      }}
    >
      <div
        style={{
          fontFamily: FONT, fontWeight: 700, fontSize: size, lineHeight: 1.12,
          letterSpacing: -1 * u, color: str(props.color, C.paper), textAlign: 'center',
          whiteSpace: 'nowrap', textShadow: '0 2px 10px rgba(0,0,0,0.55), 0 0 44px rgba(0,0,0,0.35)',
        }}
      >
        {lines.map((line, i) => <div key={i}>{line}</div>)}
      </div>
    </div>
  );
};

// ---- captions: SUBTITLES. A sentence on a soft scrim, bottom-centre, one colour,
// one size, no karaoke timing and no pop. The spoken word is not highlighted.

const Caption: React.FC<CaptionProps> = ({group, zone}) => {
  const u = useUnit();
  const p = useEnter(0, 5);
  return (
    <div style={{position: 'absolute', left: zone.x, top: zone.y, width: zone.w, height: zone.h, display: 'flex', alignItems: 'flex-end', justifyContent: 'center'}}>
      <div
        style={{
          marginBottom: 28 * u,
          maxWidth: zone.w * 0.82,
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'center',
          gap: group.spaced ? `0 ${12 * u}px` : 0,
          direction: group.rtl ? 'rtl' : 'ltr',
          padding: `${10 * u}px ${22 * u}px`,
          borderRadius: tokens.shape.radius * u,
          background: 'rgba(16,17,20,0.60)',
          opacity: p,
          fontFamily: FONT,
          fontWeight: 500,
          fontSize: tokens.caption.size * u,
          lineHeight: 1.3,
          letterSpacing: 0.2 * u,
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

// ---- cards: this look has NO promotional end card. If an edit names one anyway, it
// renders as a quiet ending: a gentle darkening and a single line, nothing else.

const QuietEnd: React.FC<CardProps> = ({props}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const u = useUnit();
  const shade = interpolate(frame, [0, Math.round(0.6 * fps)], [0, 1], {extrapolateRight: 'clamp'});
  const p = useEnter(Math.round(0.3 * fps), 10);
  return (
    <div style={{position: 'absolute', inset: 0}}>
      <div style={{position: 'absolute', inset: 0, background: `rgba(16,17,20,${0.55 * shade})`}} />
      <div style={{position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 18 * u, fontFamily: FONT, color: C.paper, opacity: p}}>
        {props.title ? <div style={{fontSize: 72 * u, fontWeight: 700, letterSpacing: -1 * u, textAlign: 'center', textShadow: '0 2px 10px rgba(0,0,0,0.5)'}}>{str(props.title)}</div> : null}
        {props.sub ? <div style={{fontSize: 34 * u, fontWeight: 400, opacity: 0.9, textAlign: 'center'}}>{str(props.sub)}</div> : null}
      </div>
    </div>
  );
};

// ---- pieces of ready-made scenes

/** Before/after: a hairline divider and two small labels; no knobs, no dots. */
const BeforeAfterChrome: React.FC<ChromeProps> = ({d, afterSide, labels, labelInset, labelTop}) => {
  const u = useUnit();
  const beforeSide = afterSide === 'left' ? 'right' : 'left';
  return (
    <>
      <div style={{position: 'absolute', top: 0, bottom: 0, left: `${d * 100}%`, width: 3 * u, marginLeft: -1.5 * u, background: C.paper, boxShadow: '0 0 14px rgba(0,0,0,0.3)'}} />
      {labels ? <Chip label={labels.after} style={{[afterSide]: labelInset, top: labelTop}} /> : null}
      {labels ? <Chip label={labels.before} style={{[beforeSide]: labelInset, top: labelTop}} /> : null}
    </>
  );
};

/** The frame around media in card and picture-in-picture layouts: a hairline edge. */
const Frame: React.FC<{children: React.ReactNode; style?: React.CSSProperties}> = ({children, style}) => {
  const u = useUnit();
  return <div style={{borderRadius: tokens.shape.radius * u, border: `${1.5 * u}px solid rgba(250,250,248,0.35)`, boxShadow: '0 16px 44px rgba(0,0,0,0.35)', overflow: 'hidden', ...style}}>{children}</div>;
};

export const look: Look = {
  name: 'broadcast',
  tokens,
  background: C.ink,
  Caption,
  Tag,
  Text,
  cards: {end: QuietEnd},
  cardZones: {end: 'full'},
  Frame,
  parts: {BeforeAfterChrome},
  // Calm entrances everywhere: no overshoot, no bounce.
  motion: {enter: {damping: 32, stiffness: 120, mass: 1}},
};
