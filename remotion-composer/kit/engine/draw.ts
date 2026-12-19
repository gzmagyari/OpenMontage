// How a video's final picture is drawn, in one place: `kit render` on this machine (cli/kit.mjs)
// and the draw on Remotion Lambda (cli/cloud.mjs) read it here, so a video looks the same from either.

/** The picture settings of the final draw.
 *
 *  Frames are captured as PNG. A JPEG frame (Remotion's default) holds BT.601 numbers, and the bt709
 *  setting takes them for BT.709 ones without converting: every video then carried BT.601 colours
 *  under a BT.709 label, about 6 levels off on average and up to 20 on a colour chart, so reds, greens
 *  and skin shifted in every player. A PNG frame is plain RGB, which is converted properly. */
export const DRAW = {codec: 'h264', imageFormat: 'png', crf: 18, pixelFormat: 'yuv420p', colorSpace: 'bt709'} as const;

// A draw lasts as long as its slowest piece, and a PNG frame takes a Lambda function nearly twice as long
// as a JPEG one did. So a function gets 8 frames where Remotion would give it 20.
const FRAMES_EACH = 8;
// Remotion takes no more than 200 functions for one video, and an account's limit is shared by all
// videos drawn in the same moment, so one video never takes everything it could.
const MOST_FUNCTIONS = 180;

/** How many frames each Lambda function draws, for a video of this many frames. `asked` is the
 *  server's own setting (KIT_CLOUD_FRAMES_PER_FUNCTION), when it has one. */
export function framesPerFunction(frames: number, asked = 0): number {
  let each = Math.max(asked >= 5 ? Math.round(asked) : FRAMES_EACH, Math.ceil(frames / MOST_FUNCTIONS));
  // Remotion joins the pieces by their decode times. A piece of one or two frames is encoded without
  // the two frames of look-ahead all others have, so as the last one it lands on the frames before it
  // and the picture ends early. The split never leaves such a piece.
  while (each < frames && (frames % each === 1 || frames % each === 2)) each += 1;
  return each;
}
