import { useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { projectHit } from '../lib/project';
import { fmtT } from '../lib/shorts';
import type { ShortPlan, ShortRender, VideoItem } from '../lib/types';
import { askConfirm, attempt, notify } from './Dialog';
import { usePublish } from './PublishPanel';

export interface ShelfItem { video: VideoItem; plan: ShortPlan; render?: ShortRender }
const WORKING = ['waiting', 'ready', 'voice', 'subtitles', 'framing', 'rendering', 'pictures'];
/** In the render queue now (or failed there): shown with its stage instead of as a finished short. */
export const inQueue = (p: ShortPlan) => !!p.queue && (WORKING.includes(p.queue.state) || p.queue.state === 'failed');
/** Made but not rendered: nothing is voiced, drawn or rendered until the wizard's Render step (BUG-2046). */
export const isDraft = (p: ShortPlan) => p.queue?.state === 'draft' && !p.renders?.length;
const STAGE: Record<string, string> = { waiting: 'Waiting', ready: 'Waiting', pictures: 'Pictures', voice: 'Voice-over', subtitles: 'Transcribing', framing: 'Finding the speaker', rendering: 'Rendering', failed: 'Failed' };
interface ReportRow { id: number; title: string; language: string }

/** Every report short that is rendered, a draft or in the render queue: the queue and drafts first (newest added first), then renders, newest first. */
export function shelfItems(videos: VideoItem[]): ShelfItem[] {
  const out: ShelfItem[] = [];
  for (const video of videos) for (const plan of video.plans || []) {
    if (!plan.report) continue;
    const render = plan.renders?.[0];
    if (render || inQueue(plan) || isDraft(plan)) out.push({ video, plan, render });
  }
  const at = (i: ShelfItem) => inQueue(i.plan) || isDraft(i.plan) ? 1e12 + (i.plan.queue!.at || 0) : i.render!.at;
  return out.sort((a, b) => at(b) - at(a));
}

const titleOf = (p: ShortPlan) => p.report?.package?.title || p.title;

/** The shelf's items as blocks: a series' episodes together (in episode order) where its first episode stands, the rest alone. */
function seriesBlocks(items: ShelfItem[]) {
  const out: Array<{ series?: { id: string; title?: string }; items: ShelfItem[] }> = [];
  const seen = new Map<string, number>();
  for (const i of items) {
    const sr = i.plan.report?.series;
    if (!sr?.id) { out.push({ items: [i] }); continue; }
    if (!seen.has(sr.id)) { seen.set(sr.id, out.length); out.push({ series: { id: sr.id, title: sr.title }, items: [] }); }
    out[seen.get(sr.id)!].items.push(i);
  }
  for (const b of out) if (b.series) b.items.sort((x, y) => (x.plan.report?.series?.n ?? 0) - (y.plan.report?.series?.n ?? 0));
  return out;
}

export function YouTubeLogo() {
  return (
    <svg viewBox="0 0 28 20" className="h-4 w-auto" aria-label="YouTube">
      <rect width="28" height="20" rx="5" fill="#FF0000" />
      <path d="M11 5.5v9l8-4.5z" fill="#FFFFFF" />
    </svg>
  );
}

export function InstagramLogo() {
  return (
    <svg viewBox="0 0 24 24" className="h-4 w-4" aria-label="Instagram">
      <defs><linearGradient id="ig-g" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stopColor="#FEDA75" /><stop offset="0.4" stopColor="#FA7E1E" /><stop offset="0.7" stopColor="#D62976" /><stop offset="1" stopColor="#4F5BD5" /></linearGradient></defs>
      <rect width="24" height="24" rx="6" fill="url(#ig-g)" />
      <rect x="5" y="5" width="14" height="14" rx="4" fill="none" stroke="#FFFFFF" strokeWidth="2" />
      <circle cx="12" cy="12" r="3.3" fill="none" stroke="#FFFFFF" strokeWidth="2" />
      <circle cx="16.6" cy="7.4" r="1.1" fill="#FFFFFF" />
    </svg>
  );
}

// The debunk shorts made from news stories in Telegram (app/news.py). They are not plans on a library video, so
// they get their own section; Instagram is posted by hand, so the card carries the file and the caption.
interface NewsShort { title: string; length: number; at: number; url: string; description: string; hashtags: string[] }
interface NewsRow { id: number; title: string; verdict: string; outlet: string; lang: string; thumb: string; short: NewsShort | null }
const VERDICT_BG: Record<string, string> = { FALSE: 'bg-red-700', MISLEADING: 'bg-orange-600', 'PARTLY TRUE': 'bg-yellow-600', TRUE: 'bg-green-700', UNPROVEN: 'bg-slate-600' };

function NewsShorts({ query }: { query: string }) {
  const [rows, setRows] = useState<NewsRow[]>([]);
  const [playing, setPlaying] = useState<number | null>(null);
  useEffect(() => {
    const load = () => void api<NewsRow[]>('/api/news').then(r => setRows(r.filter(x => x.short))).catch(() => {});
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, []);
  const q = query.trim().toLowerCase();
  const shown = rows.filter(n => !q || `${n.short!.title} ${n.title} ${n.outlet}`.toLowerCase().includes(q));
  if (!shown.length) return null;
  const caption = (s: NewsShort) => [s.title, s.description, s.hashtags.join(' ')].filter(Boolean).join('\n\n');
  const drop = async (n: NewsRow) => {
    const a = await attempt(api<{ files: number; bytes: number; busy: boolean }>(`/api/news/${n.id}/assets`), 'Survey the story');
    if (!a) return;
    if (a.busy) { notify('This story is still being made. Wait for it to finish, then delete it.', 'error'); return; }
    const mb = (a.bytes / 1048576).toFixed(a.bytes < 10485760 ? 1 : 0);
    if (!await askConfirm(`Delete “${n.short?.title || n.title}”?`,
      `${a.files} files, ${mb} MB: the story, its pictures, voice-overs, renders, the Telegram copy and its work files. This cannot be undone.`,
      { label: `Delete ${mb} MB`, danger: true })) return;
    const r = await attempt(api<{ files: number; bytes: number }>(`/api/news/${n.id}`, { method: 'DELETE' }), 'Delete the story');
    if (!r) return;
    setRows(rs => rs.filter(x => x.id !== n.id));
    notify(`Deleted: ${r.files} files, ${(r.bytes / 1048576).toFixed(1)} MB freed.`);
  };
  return (
    <div>
      <div className="sticky top-0 z-10 px-2 py-1 bg-[#0e1118] border-b border-slate-800 text-[10px] font-semibold uppercase tracking-wider text-slate-400">📰 News debunk shorts</div>
      <div className="p-2 grid grid-cols-2 gap-2">
        {shown.map(n => {
          const s = n.short!;
          return (
            <div key={n.id} className="rounded overflow-hidden border border-slate-800 hover:border-slate-600">
              <div className="relative block w-full aspect-[9/16] bg-slate-900">
                {playing === n.id
                  ? <video src={s.url} controls autoPlay className="w-full h-full object-cover" onEnded={() => setPlaying(null)} />
                  : <button onClick={() => setPlaying(n.id)} className="w-full h-full" title="Play">
                      {n.thumb ? <img src={n.thumb} alt="" className="w-full h-full object-cover" /> : <video src={`${s.url}#t=4`} preload="metadata" muted className="w-full h-full object-cover pointer-events-none" />}
                    </button>}
                <span className={`absolute top-1 left-1 px-1 rounded text-[9px] font-bold text-white ${VERDICT_BG[n.verdict] ?? 'bg-sky-700'}`}>{n.verdict || 'NEWS'} · {n.lang === 'Malayalam' ? 'ML' : 'EN'}</span>
                <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums">{fmtT(s.length)}</span>
              </div>
              <div className="px-1.5 pt-1 pb-1 text-[11px] leading-tight line-clamp-2" title={s.title}>{s.title || n.title}</div>
              <div className="px-1.5 pb-1.5 flex gap-x-2">
                <button onClick={() => void attempt(navigator.clipboard.writeText(caption(s)).then(() => notify('Caption copied — title, description and hashtags.')), 'Copy the caption')}
                  className="text-[10px] text-sky-300 hover:text-sky-200" title="Title, description and hashtags, for Instagram">copy caption</button>
                <button onClick={() => void attempt(api('/api/reveal', { method: 'POST', json: { path: s.url } }), 'Show in folder')}
                  className="text-[10px] text-slate-400 hover:text-slate-100">folder</button>
                <button onClick={() => void drop(n)} className="ml-auto text-[10px] text-rose-400/80 hover:text-rose-300"
                  title="Delete the story and every file it made (shows the size first)">delete</button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** The Shorts tab: the shorts made from report points, grouped by the report they came from. */
export function ShortsShelf({ videos, current, onPlay, onOpen }: {
  videos: VideoItem[]; current: number | null; onPlay: (item: ShelfItem | null) => void;
  /** A draft opens in the wizard — the one place a draft is rendered (GAP-02). */
  onOpen?: (item: ShelfItem) => void;
}) {
  const [query, setQuery] = useState('');
  const [reports, setReports] = useState<Record<number, ReportRow>>({});
  useEffect(() => { void api<ReportRow[]>('/api/reports').then(rs => setReports(Object.fromEntries(rs.map(r => [r.id, r])))).catch(() => {}); }, []);
  const all = useMemo(() => shelfItems(videos), [videos]);
  const working = all.filter(i => inQueue(i.plan) && i.plan.queue!.state !== 'failed').length;
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const shown = q ? all.filter(i => projectHit(q, i.plan.report?.recordId) || `${titleOf(i.plan)} ${i.video.title} ${reports[i.plan.report!.runId]?.title ?? ''}`.toLowerCase().includes(q)) : all;
    const by = new Map<number, ShelfItem[]>();
    for (const i of shown) by.set(i.plan.report!.runId, [...(by.get(i.plan.report!.runId) ?? []), i]);
    return [...by.entries()];
  }, [all, query, reports]);
  const drop = async (i: ShelfItem) => {
    if (!i.render) return;
    if (!await askConfirm(`Delete the render of “${titleOf(i.plan)}”?`, 'The video file is deleted from SlideBook. The copy in the report\'s project folder is kept.', { label: 'Delete', danger: true })) return;
    await attempt(api(`/api/videos/${i.video.id}/plans/${i.plan.id}/render`, { method: 'DELETE', json: { url: i.render.url } }), 'Delete the render');
  };
  const dropProject = async (i: ShelfItem) => {
    const s = await attempt(api<{ title: string; files: number; bytes: number; shorts: number; reports: number }>(`/api/videos/${i.video.id}/project`), 'Survey the project');
    if (!s) return;
    const mb = (s.bytes / 1048576).toFixed(s.bytes < 10485760 ? 1 : 0);
    if (!await askConfirm(`Delete the whole project “${s.title}”?`,
      `${s.files} files, ${mb} MB: the source video, its transcript, ${s.reports} report${s.reports === 1 ? '' : 's'}, ${s.shorts} short${s.shorts === 1 ? '' : 's'}, every thumbnail, voice-over, picture, render and Telegram copy. The posts on YouTube and Instagram stay up. This cannot be undone.`,
      { label: `Delete ${mb} MB`, danger: true })) return;
    const r = await attempt(api<{ files: number; bytes: number }>(`/api/videos/${i.video.id}/project`, { method: 'DELETE' }), 'Delete the project');
    if (r) notify(`Project deleted: ${r.files} files, ${(r.bytes / 1048576).toFixed(1)} MB freed.`);
  };
  const [syncing, setSyncing] = useState(false);
  const syncThumbs = async () => {
    setSyncing(true);
    const rows = await attempt(api<{ sid: number; project: number; result: string; error?: string }[]>('/api/youtube/thumbs-sync', { method: 'POST', json: {} }), 'YouTube thumbnails');
    setSyncing(false);
    if (!rows) return;
    const sent = rows.filter(r => r.result === 'sent'), failed = rows.filter(r => r.result === 'failed');
    const tag = (r: { sid: number; project: number }) => `P${r.project} · S${r.sid}`;
    notify(`YouTube thumbnails: ${sent.length} updated${sent.length ? ` (${sent.map(tag).join(', ')})` : ''}, ${rows.length - sent.length - failed.length} already right`
      + (failed.length ? `, ${failed.length} failed: ${failed.map(r => `${tag(r)} — ${r.error}`).join('; ')}` : '') + '.', failed.length ? 'error' : 'info');
  };
  const queueAct = (i: ShelfItem, what: 'abort' | 'retry') =>
    void attempt(api(`/api/videos/${i.video.id}/plans/${i.plan.id}/queue/${what}`, { method: 'POST' }), what === 'abort' ? 'Abort' : 'Retry');
  const count = groups.reduce((n, [, items]) => n + items.length, 0);

  const tile = (i: ShelfItem) => {
    const r = i.plan.report!;
    const lang = (r.lang || r.language) === 'Malayalam' ? 'ML' : 'EN';
    const points = r.itemIds?.length ?? 1;
    const q = inQueue(i.plan) ? i.plan.queue! : null;
    const working = q && q.state !== 'failed';
    const draft = isDraft(i.plan);
    return (
      <div key={i.plan.id} className={`group rounded overflow-hidden border ${current === i.plan.id ? 'border-amber-400 ring-1 ring-amber-400' : 'border-slate-800 hover:border-slate-600'}`}>
        <button onClick={() => onPlay(i)} className="relative block w-full aspect-[9/16] bg-slate-900">
          {r.thumb ? <img src={`${r.thumb}?v=${Math.round(r.thumbAt ?? 0)}`} alt="" className={`w-full h-full object-cover ${q ? 'opacity-60' : ''}`} />
            : i.render ? <video src={`${i.render.url}#t=4`} preload="metadata" muted className="w-full h-full object-cover pointer-events-none" />
            : <span className="absolute inset-0 grid place-items-center text-[10px] text-slate-500">Thumbnail not made yet</span>}
          {q && (
            <span className={`absolute inset-x-0 top-1/2 -translate-y-1/2 mx-1 px-1 py-0.5 rounded text-[10px] font-semibold text-center ${working ? 'bg-sky-950/90 text-sky-200 animate-pulse' : 'bg-rose-950/90 text-rose-200'}`}>
              {STAGE[q.state] ?? q.state}{working && i.video.busy ? ` · ${i.video.busy}` : ''}
            </span>
          )}
          {draft && <span className="absolute inset-x-0 top-1/2 -translate-y-1/2 mx-1 px-1 py-0.5 rounded text-[10px] font-semibold text-center bg-slate-900/90 text-slate-200">Draft — not rendered</span>}
          <span className={`absolute top-1 left-1 px-1 rounded text-[9px] font-bold text-white ${lang === 'ML' ? 'bg-fuchsia-700' : 'bg-sky-700'}`}>{r.recordId ? `P${r.recordId} · ` : ''}{r.sid ? `S${r.sid} · ` : ''}{lang}</span>
          {points > 1 && <span className="absolute top-1 right-1 px-1 rounded bg-black/80 text-[9px] text-amber-200">{points} points</span>}
          {i.render && <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums">{fmtT(i.render.length)}</span>}
          {r.package?.description && <span className="absolute bottom-1 left-1 px-1 rounded bg-emerald-800/90 text-[9px] text-emerald-100" title="Title and description written">ready</span>}
        </button>
        <div className="px-1.5 pt-1 pb-1 text-[11px] leading-tight line-clamp-2" title={titleOf(i.plan)}>{titleOf(i.plan)}</div>
        {q?.state === 'failed' && <div className="px-1.5 pb-1 text-[10px] leading-snug text-rose-300/90 line-clamp-4" title={q.error}>{q.error}</div>}
        <div className="px-1.5 pb-1.5 flex gap-x-2">
          {working && <button onClick={() => queueAct(i, 'abort')} className="text-[10px] text-rose-300 hover:text-rose-200" title="Stop this short now; Retry makes it again">■ abort</button>}
          {q?.state === 'failed' && <button onClick={() => queueAct(i, 'retry')} className="text-[10px] text-sky-300 hover:text-sky-200">retry</button>}
          {draft && onOpen && <button onClick={() => onOpen(i)} className="px-2 py-0.5 rounded text-[10px] font-bold border border-amber-500 text-amber-100 hover:bg-amber-500/15" title="Audio, the render, then title, thumbnails, description and upload — the only way a draft is rendered">Open in the wizard</button>}
          {i.render && !q && <>
            <YouTubeButton videoId={i.video.id} planId={i.plan.id} />
            <button onClick={() => void attempt(api('/api/reveal', { method: 'POST', json: { path: i.render!.saved || i.render!.url } }), 'Show in folder')}
              className="text-[10px] text-slate-400 hover:text-slate-100" title={i.render.saved || ''}>folder</button>
            <button onClick={() => drop(i)} className="ml-auto text-[10px] text-rose-400/80 hover:text-rose-300" title="Only this short's video file">delete render</button>
          </>}
        </div>
        {(r.publish?.videoId || r.instagram?.permalink) && (
          <div className="px-1.5 pb-1.5 flex items-center gap-2">
            {r.publish?.videoId && <a href={`https://youtu.be/${r.publish.videoId}`} title="Open on YouTube"><YouTubeLogo /></a>}
            {r.instagram?.permalink && <a href={r.instagram.permalink} title="Open on Instagram"><InstagramLogo /></a>}
            <button onClick={() => void dropProject(i)} className="ml-auto px-1.5 py-0.5 rounded border border-rose-700 text-[10px] text-rose-300 hover:bg-rose-950"
              title="The whole video project out of SlideBook, every file of it. The posts stay up.">Delete</button>
          </div>
        )}
      </div>
    );
  };

  return (
    <>
      <div className="px-2 py-1.5 flex items-center gap-2 border-b border-slate-800">
        <div className="relative flex-1">
          <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search shorts or P#" className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
          {query && <button onClick={() => setQuery('')} className="absolute right-1.5 top-1 text-slate-500 hover:text-slate-200 text-[12px]">✕</button>}
        </div>
        {working > 0 && <span className="text-[10px] text-sky-300 animate-pulse">{working} rendering</span>}
        <span className="text-[11px] text-slate-500 tabular-nums">{query ? `${count}/${all.length}` : all.length}</span>
      </div>
      <button onClick={() => onPlay(null)} className={`mx-2 mt-2 px-2 py-1 rounded border text-[11px] text-left ${current === null ? 'border-amber-400 text-amber-200' : 'border-slate-700 text-slate-300 hover:border-slate-500'}`}>
        Activity — progress, AI calls and tokens for every short
      </button>
      {/* One step for the shorts already on YouTube: each gets the thumbnail it should show (the vertical one for a
          Short), thumbnails only (BUG-2088). */}
      <button disabled={syncing} onClick={() => void syncThumbs()} className="mx-2 mt-1 px-2 py-1 rounded border border-red-700 text-[11px] text-left text-red-100 hover:bg-red-900/30 disabled:opacity-50"
        title="Every short on YouTube gets its thumbnail as SlideBook picks it now — the vertical one for a Short. Titles and descriptions are not touched.">
        {syncing ? '⏳ Updating YouTube thumbnails…' : '▶ Update YouTube thumbnails (all shorts)'}
      </button>
      <div className="flex-1 overflow-auto">
        <NewsShorts query={query} />
        {groups.map(([runId, items]) => (
          <div key={runId}>
            <div className="sticky top-0 z-10 px-2 py-1 bg-[#0e1118] border-b border-slate-800 text-[10px] font-semibold uppercase tracking-wider text-slate-400 truncate" title={reports[runId]?.title}>
              {reports[runId]?.title || `Report ${runId}`}
            </div>
            <div className="p-2 grid grid-cols-2 gap-2">
              {/* A series is a set (Nishad, 2026-12-03): its episodes sit together under its one title. */}
              {seriesBlocks(items).map(blk => blk.series ? (
                <div key={blk.series.id} className="col-span-2 rounded border border-amber-900/60 p-1.5 flex flex-col gap-1.5">
                  <span className="text-[10px] font-semibold text-amber-200 truncate">🎞 {blk.series.title || 'Series — title not given yet'} · {blk.items.length} episode{blk.items.length === 1 ? '' : 's'}</span>
                  <div className="grid grid-cols-2 gap-2">{blk.items.map(i => tile(i))}</div>
                </div>
              ) : blk.items.map(i => tile(i)))}
            </div>
          </div>
        ))}
        {!all.length && <p className="p-3 text-[11px] text-slate-500">Nothing made yet. Analyse a video, press 🎯 Debunk on its Virality tab, then run the wizard on the draft.</p>}
      </div>
    </>
  );
}

/** One click: the short to YouTube as Private, with its title, description, hashtags and thumbnail. */
function YouTubeButton({ videoId, planId }: { videoId: number; planId: number }) {
  const { pub, error, start, busy, label, done } = usePublish(videoId, planId);
  if (done && pub.url) return <a href={pub.url} target="_blank" rel="noreferrer" className="text-[10px] text-emerald-300 hover:text-emerald-200" title="On YouTube as Private">▶ YouTube</a>;
  const failed = error || (pub.state === 'failed' ? pub.error : '');
  return (
    <button onClick={() => void start()} disabled={busy} title={failed || 'Upload to YouTube as Private (writes a title and description first if there are none)'}
      className={`text-[10px] disabled:opacity-60 ${failed ? 'text-rose-300' : 'text-sky-300 hover:text-sky-200'}`}>
      {busy ? label.replace('Upload to YouTube (private)', '…') : failed ? '↑ YouTube (failed, retry)' : '↑ YouTube'}
    </button>
  );
}
