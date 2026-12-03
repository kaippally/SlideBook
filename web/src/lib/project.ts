// The project number is the video's transcript record id — shared by its book, its reports and its shorts.
export const projectTag = (n?: number | null) => (n ? `P${n}` : '');

// "P15", "p15", "#15" or "15" finds project 15 exactly, so P1 never also matches P15.
export function projectHit(needle: string, ...ns: (number | null | undefined)[]) {
  const m = needle.trim().match(/^(?:p|#)?\s*(\d+)$/i);
  return !!m && ns.some(n => n === Number(m[1]));
}
