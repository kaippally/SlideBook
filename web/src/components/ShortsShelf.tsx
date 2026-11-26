import { useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { fmtT } from '../lib/shorts';
import type { ShortPlan, ShortRender, VideoItem } from '../lib/types';
import { askConfirm, attempt } from './Dialog';

export interface ShelfItem { video: VideoItem; plan: ShortPlan; render: ShortRender }
interface ReportRow { id: number; title: string; language: string }

/** Every rendered report short, newest render first. */
export function shelfItems(videos: VideoItem[]): ShelfItem[] {
  const out: ShelfItem[] = [];
  for (const video of videos) for (const plan of video.plans || []) {
    const render = plan.report && plan.renders?.[0];
    if (render) out.push({ video, plan, render });
  }
  return out.sort((a, b) => b.render.at - a.render.at);
}

const titleOf = (p: ShortPlan) => p.report?.package?.title || p.title;

/** The Shorts tab: the shorts made from report points, grouped by the report they came from. */
export function ShortsShelf({ videos, current, onPlay }: {
  videos: VideoItem[]; current: number | null; onPlay: (item: ShelfItem) => void;
}) {
  const [query, setQuery] = useState('');
  const [reports, setReports] = useState<Record<number, ReportRow>>({});
  useEffect(() => { void api<ReportRow[]>('/api/reports').then(rs => setReports(Object.fromEntries(rs.map(r => [r.id, r])))).catch(() => {}); }, []);
  const all = useMemo(() => shelfItems(videos), [videos]);
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const shown = q ? all.filter(i => `${titleOf(i.plan)} ${i.video.title} ${reports[i.plan.report!.runId]?.title ?? ''}`.toLowerCase().includes(q)) : all;
    const by = new Map<number, ShelfItem[]>();
    for (const i of shown) by.set(i.plan.report!.runId, [...(by.get(i.plan.report!.runId) ?? []), i]);
    return [...by.entries()];
  }, [all, query, reports]);
  const drop = async (i: ShelfItem) => {
    if (!await askConfirm(`Delete the render of “${titleOf(i.plan)}”?`, 'The video file is deleted from SlideBook. The copy in the report\'s project folder is kept.', { label: 'Delete', danger: true })) return;
    await attempt(api(`/api/videos/${i.video.id}/plans/${i.plan.id}/render`, { method: 'DELETE', json: { url: i.render.url } }), 'Delete the render');
  };
  const count = groups.reduce((n, [, items]) => n + items.length, 0);

  return (
    <>
      <div className="px-2 py-1.5 flex items-center gap-2 border-b border-slate-800">
        <div className="relative flex-1">
          <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search shorts" className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
          {query && <button onClick={() => setQuery('')} className="absolute right-1.5 top-1 text-slate-500 hover:text-slate-200 text-[12px]">✕</button>}
        </div>
        <span className="text-[11px] text-slate-500 tabular-nums">{query ? `${count}/${all.length}` : all.length}</span>
      </div>
      <div className="flex-1 overflow-auto">
        {groups.map(([runId, items]) => (
          <div key={runId}>
            <div className="sticky top-0 z-10 px-2 py-1 bg-[#0e1118] border-b border-slate-800 text-[10px] font-semibold uppercase tracking-wider text-slate-400 truncate" title={reports[runId]?.title}>
              {reports[runId]?.title || `Report ${runId}`}
            </div>
            <div className="p-2 grid grid-cols-2 gap-2">
              {items.map(i => {
                const r = i.plan.report!;
                const lang = (r.lang || r.language) === 'Malayalam' ? 'ML' : 'EN';
                const points = r.itemIds?.length ?? 1;
                return (
                  <div key={i.plan.id} className={`group rounded overflow-hidden border ${current === i.plan.id ? 'border-amber-400 ring-1 ring-amber-400' : 'border-slate-800 hover:border-slate-600'}`}>
                    <button onClick={() => onPlay(i)} className="relative block w-full aspect-[9/16] bg-slate-900">
                      {r.thumb ? <img src={r.thumb} alt="" className="w-full h-full object-cover" />
                        : <video src={`${i.render.url}#t=4`} preload="metadata" muted className="w-full h-full object-cover pointer-events-none" />}
                      <span className={`absolute top-1 left-1 px-1 rounded text-[9px] font-bold text-white ${lang === 'ML' ? 'bg-fuchsia-700' : 'bg-sky-700'}`}>{lang}</span>
                      {points > 1 && <span className="absolute top-1 right-1 px-1 rounded bg-black/80 text-[9px] text-amber-200">{points} points</span>}
                      <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums">{fmtT(i.render.length)}</span>
                      {r.package?.description && <span className="absolute bottom-1 left-1 px-1 rounded bg-emerald-800/90 text-[9px] text-emerald-100" title="Title and description written">ready</span>}
                    </button>
                    <div className="px-1.5 pt-1 pb-1 text-[11px] leading-tight line-clamp-2" title={titleOf(i.plan)}>{titleOf(i.plan)}</div>
                    <div className="px-1.5 pb-1.5 flex gap-x-2">
                      <button onClick={() => void attempt(api('/api/reveal', { method: 'POST', json: { path: i.render.saved || i.render.url } }), 'Show in folder')}
                        className="text-[10px] text-slate-400 hover:text-slate-100" title={i.render.saved || ''}>folder</button>
                      <button onClick={() => drop(i)} className="ml-auto text-[10px] text-rose-400/80 hover:text-rose-300">delete</button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
        {!all.length && <p className="p-3 text-[11px] text-slate-500">No report shorts yet. In SlideBook's Analytics tab, press Make English short or Make മലയാളം short on a point.</p>}
      </div>
    </>
  );
}
