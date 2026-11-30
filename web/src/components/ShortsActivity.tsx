import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import type { ShelfItem } from './ShortsShelf';

interface Row { id: number; at: number; kind: 'ai' | 'stage' | 'step'; label: string; vid: number | null; pid: number | null; model: string; tin: number; tout: number; ok: number; error: string; ms: number }
interface Feed { rows: Row[]; totals: { tin: number; tout: number; aiOk: number; aiFailed: number; stageFailed: number }; last24h: { tin: number; tout: number } }

const n = (x: number) => x.toLocaleString('en-IN');
const clock = (s: number) => new Date(s * 1000).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });

/** The Shorts tab's centre when no finished short is playing: every Gemini call the shorts builder made (what for, the
 *  model, tokens in/out, success or the error) and every render stage and step, newest first, with token totals.
 *  With a short picked, only that short. */
export function ShortsActivity({ item, titles, compact }: { item: ShelfItem | null; titles: Record<string, string>; compact?: boolean }) {
  const [feed, setFeed] = useState<Feed | null>(null);
  const [failedOnly, setFailedOnly] = useState(false);
  const q = item ? `?vid=${item.video.id}&pid=${item.plan.id}&run=${item.plan.report?.runId ?? ''}&item=${encodeURIComponent(item.plan.report?.itemId ?? '')}` : '';
  useEffect(() => {
    let live = true;
    const load = () => api<Feed>(`/api/activity${q}`).then(f => { if (live) setFeed(f); }).catch(() => {});
    void load();
    const t = window.setInterval(load, 2000);
    return () => { live = false; window.clearInterval(t); };
  }, [q]);

  if (!feed) return <div className="p-3 text-slate-500 text-sm">Loading the activity…</div>;
  const rows = failedOnly ? feed.rows.filter(r => !r.ok) : feed.rows;
  const t = feed.totals;
  return (
    <div className="absolute inset-0 flex flex-col min-h-0 text-[12px]">
      <div className="px-3 py-2 border-b border-slate-800 flex flex-wrap items-center gap-x-5 gap-y-1">
        <span className="text-slate-400">{item ? 'This short' : 'All shorts'}</span>
        <span>Tokens <b className="tabular-nums text-slate-100">{n(t.tin + t.tout)}</b> <span className="text-slate-500 tabular-nums">({n(t.tin)} in · {n(t.tout)} out)</span></span>
        {!item && <span className="text-slate-400">Last 24 h <b className="tabular-nums text-slate-200">{n(feed.last24h.tin + feed.last24h.tout)}</b></span>}
        <span className="text-emerald-300 tabular-nums">✓ {t.aiOk} AI calls</span>
        <span className={`tabular-nums ${t.aiFailed ? 'text-rose-300' : 'text-slate-500'}`}>✕ {t.aiFailed} AI failed</span>
        <span className={`tabular-nums ${t.stageFailed ? 'text-rose-300' : 'text-slate-500'}`}>✕ {t.stageFailed} render failures</span>
        <label className="ml-auto flex items-center gap-1 text-slate-400"><input type="checkbox" checked={failedOnly} onChange={e => setFailedOnly(e.target.checked)} />Failures only</label>
      </div>
      <div className="flex-1 overflow-auto">
        <table className="w-full border-collapse">
          <thead className="sticky top-0 bg-[#0e1118] text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th className="px-2 py-1 text-left font-semibold">Time</th>
              {!item && !compact && <th className="px-2 py-1 text-left font-semibold">Short</th>}
              <th className="px-2 py-1 text-left font-semibold">What</th>
              {!compact && <th className="px-2 py-1 text-left font-semibold">Model</th>}
              <th className="px-2 py-1 text-right font-semibold">In</th>
              <th className="px-2 py-1 text-right font-semibold">Out</th>
              {!compact && <th className="px-2 py-1 text-right font-semibold">Time taken</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map(r => (
              <tr key={r.id} className={`border-b border-slate-900 align-top ${!r.ok ? 'bg-rose-950/30' : r.kind === 'stage' ? 'bg-slate-900/60' : ''}`}>
                <td className="px-2 py-1 text-slate-500 tabular-nums whitespace-nowrap">{compact ? clock(r.at).split(', ').pop() : clock(r.at)}</td>
                {!item && !compact && <td className="px-2 py-1 text-slate-400 max-w-[220px] truncate" title={titles[`${r.vid}:${r.pid}`]}>{r.pid ? titles[`${r.vid}:${r.pid}`] ?? `#${r.pid}` : '—'}</td>}
                <td className="px-2 py-1">
                  <span className={!r.ok ? 'text-rose-300' : r.kind === 'ai' ? 'text-sky-200' : r.kind === 'stage' ? 'text-slate-100 font-semibold' : 'text-slate-400'}>
                    {r.kind === 'ai' ? '◆ ' : r.kind === 'stage' ? (r.ok ? '● ' : '✕ ') : '· '}{r.label}
                  </span>
                  {compact && !item && r.pid && <div className="text-[10px] text-slate-500 truncate">{titles[`${r.vid}:${r.pid}`] ?? `#${r.pid}`}</div>}
                  {compact && r.model && <div className="text-[10px] text-slate-600">{r.model}{r.ms ? ` · ${(r.ms / 1000).toFixed(1)} s` : ''}</div>}
                  {r.error && <div className="text-[11px] text-rose-300/90 whitespace-pre-wrap break-words">{r.error}</div>}
                </td>
                {!compact && <td className="px-2 py-1 text-slate-500 whitespace-nowrap">{r.model}</td>}
                <td className="px-2 py-1 text-right tabular-nums text-slate-300">{r.kind === 'ai' ? n(r.tin) : ''}</td>
                <td className="px-2 py-1 text-right tabular-nums text-slate-300">{r.kind === 'ai' ? n(r.tout) : ''}</td>
                {!compact && <td className="px-2 py-1 text-right tabular-nums text-slate-500">{r.ms ? `${(r.ms / 1000).toFixed(1)} s` : ''}</td>}
              </tr>
            ))}
          </tbody>
        </table>
        {!rows.length && <p className="p-3 text-slate-500">{failedOnly ? 'No failures.' : 'Nothing yet. Activity is recorded from Build 64 on: each AI call and render step appears here as it happens.'}</p>}
      </div>
    </div>
  );
}
