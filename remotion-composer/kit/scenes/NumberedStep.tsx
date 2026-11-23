// A numbered step. When a video counts its steps (or habits, rules, mistakes), each one opens
// with its number and its name big on screen, then settles into a small badge in a corner that
// stays while that step is explained. As an overlay it sits over the speaker; as a main item
// it is a title beat on a backdrop. One scene for every chapter of a long video, so the
// numbers look the same from the first step to the last.

import React from 'react';
import {spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {useShot} from '../engine/context.tsx';
import type {Rect} from '../engine/types.ts';
import {HEAD_START, clamp01, surface, useDress} from '../engine/ui.tsx';
import {Backdrop, type BackdropSpec} from './Backdrop.tsx';

export type NumberedStepProps = {
  /** The step's number (or a short mark such as "A"). */
  number: number | string;
  /** The step's name: two to five words. */
  title: string;
  /** The small word above the name while it is big: "STEP" (default), "HABIT", "RULE", "MISTAKE"; "" for none. */
  kicker?: string;
  /** How many there are in all: the small line then reads "STEP 2 OF 5". */
  total?: number;
  /** Seconds the big arrival holds before it settles into the corner badge (default 1.5). */
  hold?: number;
  /** Where the big arrival sits: the side the speaker is NOT on (default left; a main item centres it). */
  side?: 'left' | 'right' | 'center';
  /** The corner the badge rests in (default top-left). */
  corner?: 'top-left' | 'top-right';
  /** Behind the step when it fills the frame as a main item. */
  backdrop?: BackdropSpec;
  /** Set by the engine when used as an overlay. */
  zone?: Rect;
  frames?: number;
};

/** How much bigger the arrival is than the resting badge. */
const BIG = 2.2;

export const NumberedStep: React.FC<NumberedStepProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const shot = useShot();
  const d = useDress();
  const overlay = p.zone !== undefined;
  const total = p.frames ?? shot.frames;
  // Sizes follow the shorter edge, so the badge reads the same in a wide and in a tall video.
  const s = Math.min(width, height) / 1080;
  const title = String(p.title ?? '').trim();
  const number = String(p.number ?? '').trim();
  const kicker = p.kicker === undefined ? 'STEP' : String(p.kicker).trim();
  const label = (kicker ? `${kicker}${p.total ? ` ${number} OF ${p.total}` : ''}` : '').toUpperCase();

  // The badge as it rests in its corner. The big arrival is the same badge, scaled up; the
  // name is sized so that the arrival never grows wider than its share of the frame.
  const disc = 96 * s;
  const gap = 16 * s;
  const padX = 24 * s;
  const room = (width * (overlay ? 0.58 : 0.84)) / BIG - disc - gap - padX * 2;
  const font = Math.max(26 * s, Math.min(48 * s, room / (0.56 * Math.max(1, title.length))));

  const hold = overlay ? Math.min(Math.round((p.hold ?? 1.5) * fps), Math.max(8, total - 12)) : Number.POSITIVE_INFINITY;
  const pop = spring({frame: frame + (overlay ? 0 : HEAD_START), fps, config: {damping: 12, stiffness: 230, mass: 0.7}});
  const settle = overlay ? spring({frame: frame - hold, fps, config: {damping: 19, stiffness: 160, mass: 0.8}}) : 0;
  const out = frame > total ? clamp01((frame - total) / 6) : 0;

  // Where the badge is held, and by which point of itself (0 its left or top edge, 1 its right
  // or bottom edge): placed by its own size, so nothing here depends on how wide the name is.
  const side = p.side ?? (overlay ? 'left' : 'center');
  const corner = p.corner ?? 'top-left';
  const big = {
    x: side === 'right' ? width * 0.94 : side === 'center' ? width * 0.5 : width * 0.06,
    // Over footage the arrival sits in the lower third, under a speaker's face in a close-up.
    y: overlay ? height * 0.71 : height * 0.5,
    fx: side === 'right' ? 1 : side === 'center' ? 0.5 : 0,
    fy: 0.5,
  };
  const rest = {x: corner === 'top-right' ? width * 0.965 : width * 0.035, y: height * 0.06, fx: corner === 'top-right' ? 1 : 0, fy: 0};
  const mix = (a: number, b: number) => a + (b - a) * settle;
  const fx = mix(big.fx, rest.fx);
  const fy = mix(big.fy, rest.fy);
  const scale = mix(BIG, 1) * (0.72 + 0.28 * pop);

  return (
    <div style={{position: 'absolute', inset: 0}}>
      {overlay ? null : <Backdrop spec={p.backdrop} />}
      <div
        style={{
          position: 'absolute', left: mix(big.x, rest.x), top: mix(big.y, rest.y), width: 'max-content',
          transform: `translate(${-fx * 100}%, ${-fy * 100}%) scale(${scale})`, transformOrigin: `${fx * 100}% ${fy * 100}%`,
          opacity: Math.min(1, pop * 1.6) * (1 - out),
        }}
      >
        {label ? (
          <div
            style={{
              position: 'absolute', left: disc + gap, bottom: disc * 0.93 + 6 * s,
              padding: `${3 * s}px ${9 * s}px`, borderRadius: 5 * s, background: d.ink, color: d.paper,
              fontFamily: d.font, fontWeight: 700, fontSize: 15 * s, letterSpacing: 1.8 * s, lineHeight: 1.2,
              whiteSpace: 'nowrap', opacity: 1 - clamp01(settle * 1.6),
            }}
          >
            {label}
          </div>
        ) : null}
        <div style={{display: 'flex', alignItems: 'center', gap}}>
          <div
            style={{
              ...surface(d, {bg: d.accent, radius: disc / 2}), width: disc, height: disc, flexShrink: 0,
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              fontFamily: d.font, fontWeight: d.weight, fontSize: disc * (number.length > 1 ? 0.44 : 0.58), lineHeight: 1,
            }}
          >
            {number}
          </div>
          {title ? (
            <div
              style={{
                ...surface(d), height: disc * 0.86, padding: `0 ${padX}px`, display: 'flex', alignItems: 'center',
                fontFamily: d.font, fontWeight: d.weight, fontSize: font, lineHeight: 1, whiteSpace: 'nowrap',
              }}
            >
              {title}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
};
