// Thumbnails are shown as SETS (Nishad, 2026-12-01, BUG-2061): each set one column, the landscape on top and the
// vertical under it, the columns sized to the space there is. A thumbnail names its other shape in `pair`.

export interface ThumbPair<T> { wide?: T; tall?: T }

export function pairSets<T>(items: T[], name: (t: T) => string, pair: (t: T) => string | undefined, wide: (t: T) => boolean): ThumbPair<T>[] {
  const byName = new Map(items.map(t => [name(t), t]));
  const seen = new Set<string>();
  const out: ThumbPair<T>[] = [];
  for (const t of items) {
    if (seen.has(name(t))) continue;
    seen.add(name(t));
    const other = pair(t) ? byName.get(pair(t)!) : undefined;
    if (other && !seen.has(name(other))) seen.add(name(other));
    const both = other && wide(other) !== wide(t) ? [t, other] : [t];
    out.push({ wide: both.find(wide), tall: both.find(x => !wide(x)) });
  }
  return out;
}

/** The grid every thumbnail set sits in: as many columns as fit, each at least 100 px wide. */
export const SET_GRID = 'grid gap-2 content-start grid-cols-[repeat(auto-fill,minmax(100px,1fr))]';
