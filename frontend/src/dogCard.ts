import type { DogPage } from "./api";
import { dogNumber } from "./dogLabel";
import { formatTakenDay } from "./formatWhen";

/** The picture of a dog that someone sends to people outside the app.
 *
 * Everything on it is public the moment it is sent, so what may be said is
 * decided in `cardWords` and nowhere else. Never a place: not the area, not
 * the coarse cell, not the map. Nobody is named, and no day is given, only the
 * month they were first met, or the season or year when that is all we know. */

export interface CardWords {
  title: string;
  /** Said when there is no settled name; the number stands in for it. */
  unnamed: string | null;
  facts: string[];
  line: string | null;
}

export const LINE_MAX = 120;

type Known = Pick<DogPage, "name" | "number" | "first_seen" | "first_seen_precision" | "sighting_count" | "observer_count">;

export function cardWords(dog: Known, line = ""): CardWords {
  const first = new Date(`${dog.first_seen}T00:00:00`);
  const rough = dog.first_seen_precision === "season" || dog.first_seen_precision === "year";
  const since = rough ? formatTakenDay(first, dog.first_seen_precision)
    : first.toLocaleDateString("en-IN", { month: "long", year: "numeric" });
  const times = dog.sighting_count === 1 ? "once" : `${dog.sighting_count} times`;
  const by = dog.observer_count > 1 ? ` by ${dog.observer_count} people` : "";
  return {
    title: dog.name ?? dogNumber(dog.number),
    unnamed: dog.name ? null : "Still waiting for a name.",
    facts: [`Known since ${since}.`, `Seen ${times}${by}.`],
    line: line.replace(/\s+/g, " ").trim().slice(0, LINE_MAX) || null,
  };
}

const WIDTH = 1080;
const PAD = 56;
const INNER = WIDTH - PAD * 2;
const BORDER = 8;
// The card in the app, in its light colours whatever the phone is set to.
const PAPER = "#f7eee0";
const INK = "#33241b";
const TERRACOTTA = "#a5502e";
const CHROME = '"Silkscreen", monospace';
const BODY = '"Quicksand", system-ui, sans-serif';
// brand-pack/namma-indies/mark.svg, in its 32-unit box.
const MARK = "M9 25 C9 16 13 12 19 12 C24 12 27 15 27 19.5 C27 23.5 23.5 25.5 20.5 24 C18.3 22.9 18 20 20 18.7";

/** Lines no wider than `width`. A single word wider than that is broken. */
export function wrap(text: string, width: number, measure: (s: string) => number): string[] {
  const lines: string[] = [];
  let line = "";
  for (const word of text.split(" ")) {
    const next = line ? `${line} ${word}` : word;
    if (measure(next) <= width) { line = next; continue; }
    if (line) lines.push(line);
    line = "";
    for (const ch of word) {
      if (line && measure(line + ch) > width) { lines.push(line); line = ""; }
      line += ch;
    }
  }
  if (line) lines.push(line);
  return lines;
}

async function decode(photo: Blob): Promise<HTMLImageElement> {
  const url = URL.createObjectURL(photo);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    return img;
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** Draw the card. A canvas export is pixels only, so the file carries no metadata. */
export async function drawDogCard(photo: Blob, words: CardWords): Promise<Blob> {
  const title = `64px ${CHROME}`;
  const body = `500 38px ${BODY}`;
  const quote = `600 44px ${BODY}`;
  const [img] = await Promise.all([
    decode(photo),
    // A canvas does not wait for a web font; without this the first card is drawn in a fallback.
    ...[title, body, quote].map((f) => document.fonts?.load(f).catch(() => [])),
  ]);

  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("no canvas");
  const measured = (font: string, text: string) => {
    ctx.font = font;
    return wrap(text, INNER, (s) => ctx.measureText(s).width);
  };
  const rows: { text: string; font: string; height: number; colour: string; gap: number }[] = [];
  const add = (text: string | null, font: string, height: number, colour: string, gap: number) => {
    if (text) measured(font, text).forEach((t, n) => rows.push({ text: t, font, height, colour, gap: n ? 0 : gap }));
  };
  add(words.title, title, 76, TERRACOTTA, 40);
  add(words.line, quote, 58, INK, 20);
  add(words.unnamed, body, 52, INK, 20);
  words.facts.forEach((f, n) => add(f, body, 52, INK, n || words.unnamed ? 0 : 20));

  // The photograph keeps its own shape, so a dog at its edge is not cut off;
  // only something much taller or wider than a phone photo is trimmed.
  const photoH = Math.round(Math.min(1320, Math.max(620, (INNER * img.naturalHeight) / img.naturalWidth)));
  const footer = 120;
  canvas.width = WIDTH;
  canvas.height = PAD + photoH + rows.reduce((h, r) => h + r.height + r.gap, 0) + footer;

  ctx.fillStyle = PAPER;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = INK;
  ctx.fillRect(PAD - BORDER, PAD - BORDER, INNER + BORDER * 2, photoH + BORDER * 2);
  const scale = Math.max(INNER / img.naturalWidth, photoH / img.naturalHeight);
  const sw = INNER / scale;
  const sh = photoH / scale;
  ctx.drawImage(img, (img.naturalWidth - sw) / 2, (img.naturalHeight - sh) / 2, sw, sh, PAD, PAD, INNER, photoH);

  ctx.textBaseline = "middle";
  let y = PAD + photoH;
  for (const r of rows) {
    y += r.gap;
    ctx.font = r.font;
    ctx.fillStyle = r.colour;
    ctx.fillText(r.text, PAD, y + r.height / 2);
    y += r.height;
  }

  const mid = canvas.height - footer / 2 + 6;
  ctx.save();
  ctx.translate(PAD - 20, mid - 47);
  ctx.scale(2.5, 2.5);
  ctx.strokeStyle = TERRACOTTA;
  ctx.lineWidth = 3.2;
  ctx.lineCap = ctx.lineJoin = "round";
  ctx.stroke(new Path2D(MARK));
  ctx.restore();
  ctx.font = `600 32px ${BODY}`;
  ctx.fillStyle = TERRACOTTA;
  ctx.fillText("nammaindies.org", PAD + 66, mid);

  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("no picture"))), "image/jpeg", 0.9));
}
