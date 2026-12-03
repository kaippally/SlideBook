import { useEffect, useState } from 'react';
import { api } from './api';

// What each AI action is likely to cost (Nishad, 2026-12-03, BUG-2124): the mean of its recent calls on the ledger,
// fetched once and shared. `usd` for one press; `seen` = how many calls the mean is from (0 = a fallback guess).
export type Action = 'transcribeMinute' | 'virality' | 'comments' | 'rank' | 'titles' | 'description' | 'thumbPicture'
  | 'thumbPrompt' | 'translate' | 'lengthen' | 'latinise' | 'pictures' | 'pictureSearch' | 'voice' | 'factcheck' | 'report';
export type Estimates = Record<Action, { usd: number; seen: number }>;

let cache: { at: number; data: Estimates } | null = null;
const listeners = new Set<(e: Estimates) => void>();

async function refresh() {
  const data = await api<Estimates>('/api/ai-estimates');
  cache = { at: Date.now(), data };
  listeners.forEach(f => f(data));
}

export function useEstimates(): Estimates | null {
  const [e, setE] = useState<Estimates | null>(cache?.data ?? null);
  useEffect(() => {
    listeners.add(setE);
    if (!cache || Date.now() - cache.at > 5 * 60_000) void refresh().catch(() => {});
    return () => { listeners.delete(setE); };
  }, []);
  return e;
}

/** "≈ $0.42", "< $0.01" — a dollar amount as the buttons show it. */
export function usd(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return 'no AI cost';
  return n < 0.01 ? '< $0.01' : `≈ $${n < 1 ? n.toFixed(2) : n.toFixed(2)}`;
}

/** The estimate of several presses: sum of `count × action`. */
export function estimate(e: Estimates | null, parts: Array<[Action, number]>): number {
  if (!e) return 0;
  return parts.reduce((s, [a, k]) => s + (e[a]?.usd ?? 0) * k, 0);
}
