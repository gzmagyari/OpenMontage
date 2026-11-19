// A labelled picture card that pops in beside the speaker when a thing is mentioned -
// the creator-video "sticker": slightly rotated, hard presence, gone when its time is up.
// Use it as an overlay ({"scene": "Sticker", ...}); several may stack down a side.

import React from 'react';
import {Img, spring, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {useShot} from '../engine/context.tsx';
import type {Rect} from '../engine/types.ts';
import {clamp01, surface, useDress} from '../engine/ui.tsx';

export type StickerProps = {
  /** The picture on the card (a project-relative file). */
  image: string;
  /** A short label under the picture (optional). */
  label?: string;
  /** Degrees of tilt (default alternates -3 with the slot). */
  rotate?: number;
  /** Which side of the frame the card sits on when no zone is given. */
  side?: 'left' | 'right';
  /** 0, 1, 2 ... stacks several cards down the side without overlap. */
  slot?: number;
  /** Fraction of the frame width the card takes (default 0.21). */
  size?: number;
  /** Set by the engine when used as an overlay. */
  zone?: Rect;
  frames?: number;
};

export const Sticker: React.FC<StickerProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const shot = useShot();
  const d = useDress();
  const total = p.frames ?? shot.frames;
  const slot = p.slot ?? 0;
  const w = width * (p.size ?? 0.21);
  const pad = 10 * d.u;
  const labelH = p.label ? 44 * d.u : 0;
  const h = w * 0.75 + pad * 2 + labelH;
  const side = p.side ?? 'right';
  const x = p.zone ? p.zone.x + (side === 'right' ? p.zone.w - w - 24 * d.u : 24 * d.u)
                   : side === 'right' ? width - w - width * 0.04 : width * 0.04;
  const y = p.zone ? p.zone.y + 16 * d.u + slot * (h + 18 * d.u)
                   : height * 0.12 + slot * (h + 18 * d.u);
  const pop = spring({frame, fps, config: {damping: 13, stiffness: 240, mass: 0.7}});
  const out = frame > total ? clamp01((frame - total) / 5) : 0;
  const rotate = p.rotate ?? (slot % 2 ? 2.5 : -3);
  return (
    <div
      style={{
        position: 'absolute', left: x, top: y, width: w, padding: pad,
        ...surface(d, {radius: Math.min(d.radius, 14 * d.u)}),
        opacity: Math.min(pop, 1) * (1 - out),
        transform: `rotate(${rotate}deg) scale(${0.6 + 0.4 * pop})`,
        transformOrigin: '50% 20%',
      }}
    >
      <Img
        src={staticFile(p.image)}
        style={{width: '100%', height: w * 0.75, objectFit: 'cover', borderRadius: Math.min(d.radius, 10 * d.u), display: 'block'}}
      />
      {p.label ? (
        <div style={{paddingTop: pad, fontFamily: d.font, fontWeight: 700, fontSize: 26 * d.u, lineHeight: 1.1, color: d.ink, textAlign: 'center', overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis'}}>
          {p.label}
        </div>
      ) : null}
    </div>
  );
};
