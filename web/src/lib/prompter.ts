import { api } from './api';

// The teleprompter's voice following (BUG-2098): the last few heard words are matched, loosely, against the script
// near where the reader is, and the reader is placed after the best match. Forward is easy, a jump back (restarting
// a sentence) needs more agreement, a far jump either way is never taken.

export const normWord = (w: string) => w.toLowerCase().normalize('NFC').replace(/[^\p{L}\p{M}\p{N}]+/gu, '');

function similar(a: string, b: string): number {
  if (a === b) return 1;
  if (!a || !b) return 0;
  const m = a.length, n = b.length;
  let prev = Array.from({ length: n + 1 }, (_, j) => j);
  for (let i = 1; i <= m; i++) {
    const cur = [i];
    for (let j = 1; j <= n; j++) cur[j] = Math.min(prev[j]! + 1, cur[j - 1]! + 1, prev[j - 1]! + (a[i - 1] === b[j - 1] ? 0 : 1));
    prev = cur;
  }
  return 1 - prev[n]! / Math.max(m, n);
}

const SAME = 0.7;

/** The index of the next word to read, or null when the heard words do not place the reader. */
export function follow(script: string[], pos: number, heard: string[]): number | null {
  const h = heard.filter(Boolean).slice(-6);
  if (!h.length || !script.length) return null;
  let best: number | null = null, bestScore = 0;
  for (let e = Math.max(0, pos - 20); e <= Math.min(script.length - 1, pos + 30); e++) {
    let i = h.length - 1, j = e, score = 0, miss = 0;
    while (i >= 0 && j >= 0 && miss <= 2) {
      if (similar(h[i]!, script[j]!) >= SAME) { score++; i--; j--; }
      else if (j > 0 && similar(h[i]!, script[j - 1]!) >= SAME) { j--; miss++; }
      else { i--; miss++; }
    }
    if (similar(h[h.length - 1]!, script[e]!) < SAME) continue;
    const dist = e + 1 - pos;
    const need = dist >= 0 && dist <= 4 && h[h.length - 1]!.length >= 3 ? 1 : dist >= -1 && dist <= 12 ? 2 : 3;
    if (score < need) continue;
    const rank = score - Math.abs(dist) * 0.05;
    if (best === null || rank > bestScore) { best = e + 1; bestScore = rank; }
  }
  return best;
}


/** Opens the teleprompter for one point — in Edge, by the server, where it was last left (its voice following needs a
 *  browser whose speech recognition works; BUG-2099). */
export async function openPrompter(base: string, itemId: string, n: number) {
  await api('/api/prompter/open', { method: 'POST', json: { base, item: itemId, n } });
}
