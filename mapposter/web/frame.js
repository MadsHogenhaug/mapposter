// Draws a picture frame, or a hanger, around the poster. Only for looking at: it is never printed.
// Sizes are in cm on the wall, like the paper; the types and colours come from FRAMES in web.py.
const LIP = 0.4;                                   // how far the frame reaches in over the paper
const HANGER = { out: 0.5, over: 0.7, cord: 0.12 };  // sticks out, covers the paper, cord's rise / width

/** How much wall the frame takes on each side of a w cm wide poster. */
export function frameSpace(kind, frames, w) {
  if (!frames[kind]) return { top: 0, side: 0, bottom: 0 };
  const wide = frames[kind].width;
  if (kind === "hanger") {
    const bar = wide - HANGER.over;
    return { top: bar + HANGER.cord * w, side: HANGER.out, bottom: bar };
  }
  return { top: wide - LIP, side: wide - LIP, bottom: wide - LIP };
}

function randomFrom(seed) {                        // the same grain every time
  return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
}
const mix = (hex, other, part) => {
  const parts = c => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16));
  const a = parts(hex), b = parts(other);
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * part)).join(" ")})`;
};
const lit = (color, by) => mix(color, by > 0 ? "#ffffff" : "#000000", Math.abs(by));

/** One straight piece, `long` by `wide`, outer edge at y = 0. `light` is how the light falls on it. */
function piece(pen, long, wide, cm, color, kind, light, seed) {
  const random = randomFrom(seed);
  pen.fillStyle = lit(color, light);
  pen.fillRect(0, 0, long, wide);
  if (kind === "wood" || kind === "hanger") {
    for (let n = 0; n < 9 * wide / cm; n++) {
      const y = random() * wide, bend = (random() - .5) * .25 * cm, from = random() * long * .7;
      pen.strokeStyle = lit(color, random() < .7 ? -.35 : .3);
      pen.globalAlpha = .1 + random() * .25;
      pen.lineWidth = Math.max((.02 + random() * .05) * cm, .4);
      pen.beginPath();
      pen.moveTo(from, y);
      pen.bezierCurveTo(from + long * .2, y + bend, from + long * .4, y - bend, from + long * (.5 + random() * .5), y);
      pen.stroke();
    }
    pen.globalAlpha = 1;
  }
  if (kind === "metal") {                          // a soft shine along the length
    const shine = pen.createLinearGradient(0, 0, long, 0);
    for (const [at, strength] of [[0, .05], [.25, .38], [.45, .06], [.75, .26], [1, 0]])
      shine.addColorStop(at, `rgb(255 255 255 / ${strength})`);
    pen.fillStyle = shine;
    pen.fillRect(0, 0, long, wide);
  }
  // rounded edges: light on the outer one, shade on the inner one; a painted frame has a step too
  const edge = pen.createLinearGradient(0, 0, 0, wide);
  edge.addColorStop(0, "rgb(255 255 255 / .3)"); edge.addColorStop(.14, "rgb(255 255 255 / 0)");
  edge.addColorStop(.8, "rgb(0 0 0 / 0)"); edge.addColorStop(1, "rgb(0 0 0 / .28)");
  pen.fillStyle = edge;
  pen.fillRect(0, 0, long, wide);
  if (kind === "painted") {
    pen.fillStyle = "rgb(0 0 0 / .16)"; pen.fillRect(0, wide * .62, long, Math.max(wide * .05, .7));
    pen.fillStyle = "rgb(255 255 255 / .2)"; pen.fillRect(0, wide * .67, long, Math.max(wide * .05, .7));
  }
}

/** Draws the frame for a W x H px poster at `cm` px per cm. The canvas covers poster and frame. */
export function drawFrame(canvas, kind, color, frames, W, H, w, cm) {
  const { top, side, bottom } = frameSpace(kind, frames, w);
  const sharp = devicePixelRatio || 1, wide = frames[kind].width * cm;
  const [width, height] = [W + 2 * side * cm, H + (top + bottom) * cm];
  Object.assign(canvas, { width: Math.round(width * sharp), height: Math.round(height * sharp) });
  Object.assign(canvas.style, { width: `${width}px`, height: `${height}px` });
  const pen = canvas.getContext("2d");
  pen.scale(sharp, sharp);
  if (kind === "hanger") {
    const rise = HANGER.cord * W, x = width / 2;
    pen.strokeStyle = "#6d5a48"; pen.lineWidth = Math.max(.12 * cm, 1);
    pen.beginPath(); pen.moveTo(width * .08, rise + wide * .3); pen.lineTo(x, .3 * cm);
    pen.lineTo(width * .92, rise + wide * .3); pen.stroke();
    pen.fillStyle = "#4a4039";
    pen.beginPath(); pen.arc(x, .3 * cm, Math.max(.22 * cm, 1.8), 0, 7); pen.fill();
    for (const [y, seed] of [[rise, 11], [height - wide, 23]]) {
      pen.save(); pen.translate(0, y); piece(pen, width, wide, cm, color, kind, 0, seed); pen.restore();
    }
    return;
  }
  // four pieces with mitred corners: top, right, bottom, left
  for (const [n, light] of [.06, -.05, -.1, 0].entries()) {
    const long = n % 2 ? height : width;
    pen.save();
    pen.translate(...[[0, 0], [width, 0], [width, height], [0, height]][n]);
    pen.rotate(n * Math.PI / 2);
    pen.beginPath(); pen.moveTo(0, 0); pen.lineTo(long, 0); pen.lineTo(long - wide, wide); pen.lineTo(wide, wide);
    pen.closePath();
    pen.save(); pen.clip(); piece(pen, long, wide, cm, color, kind, light, 7 + n * 31); pen.restore();
    pen.strokeStyle = "rgb(0 0 0 / .3)"; pen.lineWidth = .6;      // the joint in the corner
    pen.beginPath(); pen.moveTo(0, 0); pen.lineTo(wide, wide); pen.stroke();
    pen.restore();
  }
}
