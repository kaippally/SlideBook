import { useEffect, useState } from 'react';
import { api, subscribe } from '../lib/api';
import { estimate, usd, useEstimates, type Action } from '../lib/aiCost';

// The likely cost beside an AI button (BUG-2124). `parts` is what one press runs: [[action, times], …].
export function Est({ parts, note }: { parts: Array<[Action, number]>; note?: string }) {
  const e = useEstimates();
  if (!e) return null;
  const n = estimate(e, parts);
  const guess = parts.some(([a]) => !e[a]?.seen);
  return (
    <span className="text-[10px] tabular-nums text-slate-400" title={`${guess ? 'A rough guess — this action has not run yet. ' : 'The mean of its recent calls on the cost ledger. '}${note ?? ''}`}>
      {usd(n)}{guess ? '?' : ''}
    </span>
  );
}

interface Breakdown { total: number; engines: Record<string, number>; draft?: number; items: Array<{ what: string; engine: string; calls: number; usd: number }> }

// What a video actually cost, by purpose (BUG-2124): every AI call booked to its source video — transcription, the
// virality score, Claude's fact-check and report, thumbnails, voice samples and voice-overs, searches, renders.
export function CostBox({ videoId, planId, compact }: { videoId: number; planId?: number; compact?: boolean }) {
  const [b, setB] = useState<Breakdown | null>(null);
  const [open, setOpen] = useState(!compact);
  const load = () => api<Breakdown>(`/api/videos/${videoId}/cost${planId ? `?pid=${planId}` : ''}`).then(setB).catch(() => {});
  useEffect(() => { void load(); }, [videoId, planId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    let t: number | null = null;
    const off = subscribe(m => {
      if (t !== null || !(m.type === 'job' || (m.type === 'video' && m.video?.id === videoId))) return;
      t = window.setTimeout(() => { t = null; void load(); }, 4000);
    });
    return () => { off(); if (t !== null) window.clearTimeout(t); };
  }, [videoId]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!b) return null;
  const money = (n: number) => `$${n.toFixed(n < 1 ? 3 : 2)}`;
  return (
    <div className="rounded border border-slate-800 bg-slate-900/40 p-2 text-[11px] flex flex-col gap-1">
      <button onClick={() => setOpen(o => !o)} className="flex items-center gap-2 text-left">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">AI cost of this video so far</span>
        <b className="tabular-nums text-slate-100">{money(b.total)}</b>
        <span className="text-slate-500">{Object.entries(b.engines).map(([k, v]) => `${k} ${money(v)}`).join(' · ')}</span>
        {b.draft !== undefined && <span className="text-slate-500">· this draft's render stages {money(b.draft)}</span>}
        <span className="ml-auto text-slate-500">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <div className="grid grid-cols-[minmax(0,1fr)_80px_50px_70px] gap-x-2 gap-y-0.5">
          {b.items.map(x => [
            <span key={`${x.what}${x.engine}w`} className="text-slate-300 truncate">{x.what}</span>,
            <span key={`${x.what}${x.engine}e`} className="text-slate-500">{x.engine}</span>,
            <span key={`${x.what}${x.engine}c`} className="text-slate-500 tabular-nums text-right">{x.calls}×</span>,
            <span key={`${x.what}${x.engine}u`} className="text-slate-200 tabular-nums text-right">{money(x.usd)}</span>,
          ])}
          {!b.items.length && <span className="col-span-4 text-slate-500">Nothing spent on it yet.</span>}
        </div>
      )}
      <span className="text-[10px] text-slate-600">Everything booked to the source video, all its drafts included. Gemini and ElevenLabs are priced from Settings → AI prices; Claude from the dollars it reports (inside the subscription).</span>
    </div>
  );
}
