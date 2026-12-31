// What a voice session reads aloud (A1, ADR-0050): an answer as plain words, cut into parts so that
// the first one can play while the Spark still makes the next. Pure functions, no page needed.

export const MAX_SPOKEN_CHARS = 1500;
const FIRST = 100;
const LEAST = 80;
/** Making a part keeps the session busy, at most about 7 seconds for this many characters. */
export const MOST = 300;
const OVER = 80;

/** An answer as words to say: no Markdown signs, code or links, and not longer than a turn allows. */
export function spoken(markdown: string): string {
  const plain = markdown
    .replace(/```[\s\S]*?(```|$)/g, " (code, shown on the screen) ")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    // A heading, list item or paragraph without a full stop still ends there.
    .replace(/([\p{L}\p{N})%*_`])[ \t]*\n(?=[ \t]*(?:\n|#{1,6}\s|[-*+]\s|\d+\.\s))/gu, "$1.\n")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, "")
    .replace(/[*_`|~]/g, " ")
    .replace(/\s+/g, " ")
    .replace(/([.!?:;,])? \.(?= |$)/g, (_, before: string | undefined) => before ?? ".")
    .trim();
  if (plain.length <= MAX_SPOKEN_CHARS) return plain;
  const more = " The rest is on the screen.";
  const cut = plain.slice(0, MAX_SPOKEN_CHARS - more.length);
  return cut.slice(0, Math.max(cut.lastIndexOf(". ") + 1, cut.length - 200)) + more;
}

const SHORT = /(?:^|[\s(])(?:Dr|Mr|Mrs|Ms|Prof|St|No|vs|approx|e\.g|i\.e|\d+)\.$/i;

/** Where sentences end in ``text``: positions just after the sign. */
function ends(text: string): number[] {
  return [...text.matchAll(/[.!?…]["'”’)\]]*(?= )/g)]
    .map((m) => m.index + m[0].length)
    .filter((at) => !SHORT.test(text.slice(Math.max(0, at - 12), at)));
}

/** The length of the next part: whole sentences up to ``room``, else up to a comma, else one
 * sentence that is a little longer, else up to a space. */
function next(text: string, room: number): number {
  if (text.length <= room) return text.length;
  const found = ends(text);
  const whole = found.filter((at) => at <= room).at(-1);
  if (whole !== undefined) return whole;
  const head = text.slice(0, room);
  const comma = Math.max(...[", ", "; ", ": "].map((sign) => head.lastIndexOf(sign))) + 1;
  if (comma > room / 3) return comma;
  const longer = [...found, text.length].find((at) => at <= room + OVER);
  if (longer !== undefined) return longer;
  const space = head.lastIndexOf(" ");
  return space > 0 ? space : room;
}

/** Seconds, measured on this Spark (docs/BENCHMARKS.md): how long a part takes until the page has
 * it, and how long it plays. */
export const making = (chars: number): number => 2.3 + 0.0163 * chars;
export const playing = (chars: number): number => 0.051 * chars;

/** ``words`` in parts, in order and complete. The first is short, so that it plays soon; each next
 * one is as long as the Spark can make while the sound that is already waiting plays. */
export function parts(words: string): string[] {
  const made: string[] = [];
  let rest = words.trim();
  let room = FIRST;
  let waiting = 0; // seconds of sound not yet played when the next part is asked for
  while (rest) {
    const part = rest.slice(0, next(rest, room)).trim();
    waiting = (made.length ? Math.max(0, waiting - making(part.length)) : 0) + playing(part.length);
    made.push(part);
    rest = rest.slice(part.length).trim();
    room = Math.round(Math.min(MOST, Math.max(LEAST, (waiting - making(0)) / 0.0163)));
  }
  return made;
}
