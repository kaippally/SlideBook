import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { api, subscribe, useJobs } from '../lib/api';
import type { Transcript, VideoItem } from '../lib/types';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { NoticeHost, askConfirm, attempt, notify } from './Dialog';
import { Splitter, usePanelSize } from './Splitter';
import { ShortsShelf, inQueue, isDraft, shelfItems } from './ShortsShelf';
import { ShortsActivity } from './ShortsActivity';
import { PackageWizard } from './PackageWizard';
import { AssetsPanel } from './AssetsPanel';
import { openWindow } from '../lib/windows';
import { useVideos } from '../lib/videos';
import { MadeEditor, MadeList, useMade } from './MadeVideos';

const fmt = (t: number) => {
  const s = Math.max(0, t);
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, sec = s % 60;
  const ss = sec.toFixed(1).padStart(4, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
};

function useTranscript(id: number | null, state: string | undefined): Transcript | null {
  const [tr, setTr] = useState<Transcript | null>(null);
  useEffect(() => {
    setTr(null);
    if (!id) return;
    let live = true;
    api<Transcript>(`/api/videos/${id}/transcript`).then(t => { if (live) setTr(t); }).catch(() => {});
    return () => { live = false; };
  }, [id, state]);
  return tr;
}

/** The timeline: drag anywhere on it to scrub, drag the amber handles or band to set the range. */
function Timeline({ duration, start, end, time, onRange, onSeek, onPlayRange }: {
  duration: number; start: number; end: number; time: number;
  onRange: (s: number, e: number) => void; onSeek: (t: number) => void; onPlayRange: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  // Shift+wheel zooms the whole timeline about the playhead: it keeps its place on screen while the frames on
  // either side grow outward, and the scrollbar below shows how much of the video is in view.
  const [zoom, setZoom] = useState(1);
  const [scroll, setScroll] = useState(0);
  const anchor = useRef<{ t: number; x: number } | null>(null);
  const live = useRef({ zoom, time, duration });
  live.current = { zoom, time, duration };
  useEffect(() => { setZoom(1); }, [duration]);
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      if (!e.shiftKey) return;
      e.preventDefault();
      const { zoom: z, time: t, duration: d } = live.current;
      if (!d) return;
      const max = Math.max(1, d / 5);
      const next = Math.min(max, Math.max(1, z * Math.exp(-(e.deltaY || e.deltaX) * 0.002)));
      if (next === z) return;
      const w = el.clientWidth * z, px = (t / d) * w - el.scrollLeft;
      // The playhead holds its place; if it is scrolled out of view, the moment under the mouse does instead.
      if (px >= 0 && px <= el.clientWidth) anchor.current = { t, x: px };
      else {
        const mx = e.clientX - el.getBoundingClientRect().left;
        anchor.current = { t: ((el.scrollLeft + mx) / w) * d, x: mx };
      }
      setZoom(next);
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);
  useLayoutEffect(() => {
    const el = scroller.current, a = anchor.current;
    if (!el || !a || !duration) return;
    anchor.current = null;
    el.scrollLeft = (a.t / duration) * el.clientWidth * zoom - a.x;
  }, [zoom]);
  // A playhead that runs (or is sent) out of view brings the view with it.
  useEffect(() => {
    const el = scroller.current;
    if (!el || zoom <= 1 || !duration || anchor.current) return;
    const px = (time / duration) * el.clientWidth * zoom - el.scrollLeft;
    if (px < 0 || px > el.clientWidth) el.scrollLeft += px - el.clientWidth * 0.1;
  }, [time]);
  const at = (clientX: number) => {
    const r = ref.current!.getBoundingClientRect();
    return Math.min(duration, Math.max(0, ((clientX - r.left) / r.width) * duration));
  };
  const follow = (fn: (t: number) => void) => {
    const move = (ev: MouseEvent) => fn(at(ev.clientX));
    const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };
  const drag = (which: 'start' | 'end' | 'body') => (e: React.MouseEvent) => {
    e.preventDefault(); e.stopPropagation();
    const t0 = at(e.clientX), s0 = start, e0 = end;
    follow(t => {
      if (which === 'start') onRange(Math.min(t, e0 - 1), e0);
      else if (which === 'end') onRange(s0, Math.max(t, s0 + 1));
      else { const d = Math.min(Math.max(t - t0, -s0), duration - e0); onRange(s0 + d, e0 + d); }
    });
  };
  const scrub = (e: React.MouseEvent) => { e.preventDefault(); onSeek(at(e.clientX)); follow(onSeek); };
  const pct = (t: number) => `${duration ? (t / duration) * 100 : 0}%`;
  const thumbDrag = (e: React.MouseEvent) => {
    e.preventDefault();
    const el = scroller.current;
    if (!el) return;
    const x0 = e.clientX, s0 = el.scrollLeft, k = el.scrollWidth / el.clientWidth;
    const move = (ev: MouseEvent) => { el.scrollLeft = s0 + (ev.clientX - x0) * k; };
    const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };
  const trackClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const el = scroller.current;
    if (!el || e.target !== e.currentTarget) return;
    const r = e.currentTarget.getBoundingClientRect();
    el.scrollLeft = ((e.clientX - r.left) / r.width) * el.scrollWidth - el.clientWidth / 2;
  };
  return (
    <div>
    <div ref={scroller} onScroll={e => setScroll(e.currentTarget.scrollLeft)}
      className="tl-scroll overflow-x-auto overflow-y-hidden -mt-5 pt-5 pb-1"
      title={zoom > 1 ? `Zoom ${zoom.toFixed(1)}× · Shift+wheel to zoom` : 'Shift+wheel to zoom'}>
    <div className="flex flex-col gap-1" style={{ width: `${zoom * 100}%` }}>
      <div ref={ref} onMouseDown={scrub} onMouseMove={e => setHover(at(e.clientX))} onMouseLeave={() => setHover(null)}
        className="relative h-10 rounded bg-slate-800/70 cursor-col-resize select-none">
        <div onMouseDown={drag('body')} onDoubleClick={e => { e.stopPropagation(); onPlayRange(); }}
          title="Double-click to play the range" className="absolute inset-y-0 bg-amber-400/25 border-y border-amber-400/60 cursor-grab"
          style={{ left: pct(start), width: `calc(${pct(end)} - ${pct(start)})` }} />
        {(['start', 'end'] as const).map(w => (
          <div key={w} onMouseDown={drag(w)} title={w === 'start' ? 'In' : 'Out'}
            className="absolute inset-y-[-3px] w-2.5 -ml-[5px] rounded-sm bg-amber-400 cursor-ew-resize hover:bg-amber-300"
            style={{ left: pct(w === 'start' ? start : end) }} />
        ))}
        <div className="absolute inset-y-[-4px] w-0.5 -ml-px bg-white pointer-events-none" style={{ left: pct(time) }} />
        <div onMouseDown={e => { e.stopPropagation(); scrub(e); }} title="Drag the playhead"
          className="absolute -top-3 w-3.5 h-3.5 -ml-[7px] rounded-full bg-white ring-2 ring-slate-900 shadow cursor-ew-resize hover:scale-125 transition-transform z-10"
          style={{ left: pct(time) }} />
        {hover !== null && (
          <div className="absolute -top-5 -translate-x-1/2 px-1 rounded bg-black/80 text-[10px] tabular-nums pointer-events-none" style={{ left: pct(hover) }}>{fmt(hover)}</div>
        )}
      </div>
    </div>
    </div>
    {zoom > 1 && (
      <div onMouseDown={trackClick} className="relative h-2.5 mt-0.5 rounded-full bg-slate-800/80 cursor-pointer" title={`Zoom ${zoom.toFixed(1)}×`}>
        <div onMouseDown={thumbDrag} className="absolute inset-y-0 rounded-full bg-slate-500 hover:bg-slate-400 cursor-grab"
          style={{ left: `${(scroll / ((scroller.current?.clientWidth || 1) * zoom)) * 100}%`, width: `${100 / zoom}%` }} />
      </div>
    )}
    </div>
  );
}

const sentBy = (v: VideoItem) => (v.senders || []).map(s => s.name || (s.username ? '@' + s.username : s.id)).join(', ');

export function VideoBrowser() {
  const videos = useVideos();
  const jobs = useJobs();
  const [selId, setSelId] = useState<number | null>(() => Number(getUiSetting('videos:selected')) || null);
  const [query, setQuery] = useState('');
  const [link, setLink] = useState('');
  const [range, setRange] = useState<[number, number]>([0, 0]);
  const [time, setTime] = useState(0);
  const [playRange, setPlayRange] = useState(false);
  const [paused, setPaused] = useState(true);
  const [leftTab, setLeftTab] = useState<'videos' | 'shorts' | 'made'>(() => { const t = getUiSetting('videos:leftTab'); return t === 'shorts' || t === 'made' ? t : 'videos'; });
  const madeMode = leftTab === 'made';
  const made = useMade();
  const [madeId, setMadeId] = useState<number | null>(() => Number(getUiSetting('videos:made')) || null);
  useEffect(() => { setUiSetting('videos:made', madeId ? String(madeId) : ''); }, [madeId]);
  useEffect(() => { if (madeMode) void made.reload(); }, [madeMode]); // eslint-disable-line react-hooks/exhaustive-deps
  // The short you had open, kept across a reload (BUG-2084).
  const [shortPid, setShortPid] = useState<number | null>(() => Number(getUiSetting('videos:short')) || null);
  useEffect(() => { setUiSetting('videos:short', shortPid ? String(shortPid) : ''); }, [shortPid]);
  const shortsMode = leftTab === 'shorts';
  const shelf = useMemo(() => shelfItems(videos), [videos]);
  const shortItem = useMemo(() => shelf.find(x => x.plan.id === shortPid) ?? null, [shelf, shortPid]);
  // The canvas always plays the latest render, even while a new one is being made; the log is a tab on the right.
  const shortUrl = shortItem?.render ? `${shortItem.render.url}?v=${shortItem.render.at}` : null;
  const shortBusy = !!shortItem && inQueue(shortItem.plan);
  const [rightTab, setRightTab] = useState<'details' | 'log' | 'assets'>('log');
  // Only a new pick chooses the tab: a render starting must not leave Details, or the open Upload wizard unmounts.
  useEffect(() => {
    // A wizard that was open on this short when the page reloaded opens again, so Details is the tab.
    const wizard = !!shortItem && getUiSetting('videos:wizard') === String(shortItem.plan.id);
    setRightTab(wizard && shortItem?.render ? 'details' : !shortItem || shortBusy || !shortItem.render ? 'log' : 'details');
  }, [shortItem?.plan.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const shortTitles = useMemo(() => Object.fromEntries(videos.flatMap(v => (v.plans || []).filter(p => p.report)
    .map(p => [`${v.id}:${p.id}`, `${p.report?.sid ? `S${p.report.sid} · ` : ''}${p.report?.package?.title || p.title}`]))), [videos]);
  const pendingPlay = useRef<string | null>(null);
  const [playTick, setPlayTick] = useState(0);
  const [libW, setLibW, resetLibW] = usePanelSize('library', 300, 180, 520);
  const [bottomH, setBottomH, resetBottomH] = usePanelSize('bottom', 300, 120, 720);
  const vref = useRef<HTMLVideoElement>(null);

  const sel = videos.find(v => v.id === selId) ?? null;
  const tr = useTranscript(sel?.id ?? null, sel?.transcriptState);
  const duration = sel?.duration || vref.current?.duration || 0;
  useEffect(() => { if (selId) setUiSetting('videos:selected', String(selId)); }, [selId]);
  useEffect(() => { setRange([0, sel?.duration || 0]); setTime(0); setPlayRange(false); }, [selId, sel?.duration]);
  useEffect(() => { setPaused(true); }, [selId]);
  useEffect(() => { setUiSetting('videos:leftTab', leftTab); if (leftTab === 'videos') setShortPid(null); }, [leftTab]);
  // A short previewed from the Reports tab: waiting here when this window was just opened for it, or sent live when it was open.
  useEffect(() => {
    const play = (url: string) => { setLeftTab('shorts'); pendingPlay.current = url; setPlayTick(t => t + 1); };
    const waiting = getUiSetting('videos:play');
    if (waiting) { setUiSetting('videos:play', ''); play(waiting); }
    return subscribe(msg => { if (msg.type === 'videosPlay') { setUiSetting('videos:play', ''); play(msg.url); } });
  }, []);
  useEffect(() => {
    const url = pendingPlay.current;
    const hit = url && shelf.find(x => x.render?.url === url);
    if (hit) { pendingPlay.current = null; setShortPid(hit.plan.id); }
  }, [shelf, leftTab, playTick]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? videos.filter(v => `${v.title} ${v.uploader} ${v.url} ${sentBy(v)}`.toLowerCase().includes(q)) : videos;
  }, [videos, query]);
  // The newest one-click debunk of this video: the fact-check job, then the report and the draft it goes on to.
  const debunkJob = jobs.find(j => sel && j.url === sel.url && j.options?.debunk) ?? null;
  const debunking = !!debunkJob && (['awaiting', 'pending', 'running', 'held'].includes(debunkJob.status) || !!debunkJob.options?.chaining);

  const seek = useCallback((t: number) => { if (vref.current) vref.current.currentTime = t; setTime(t); }, []);
  const [start, end] = range;
  const setIn = () => setRange([Math.min(time, end - 1), end]);
  const setOut = () => setRange([start, Math.max(time, start + 1)]);
  const playSel = () => { const v = vref.current; if (!v) return; v.currentTime = start; setPlayRange(true); void v.play(); };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON', 'VIDEO'].includes(t.tagName)) return;
      const v = vref.current;
      if (e.key === 'i' || e.key === 'I') setIn();
      else if (e.key === 'o' || e.key === 'O') setOut();
      else if (e.key === ' ' && v) { e.preventDefault(); if (v.paused) void v.play(); else v.pause(); }
      else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && v) {
        e.preventDefault();
        seek(Math.min(duration, Math.max(0, v.currentTime + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 5 : 1))));
      } else if ((e.key === ',' || e.key === '.') && v) { v.pause(); seek(Math.max(0, v.currentTime + (e.key === ',' ? -1 : 1) / 30)); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const deleteVideo = async (v: VideoItem) => {
    const f = await api<{ files: number; bytes: number; renders: number; plans: number; sharedWithBook: boolean }>(`/api/videos/${v.id}/files`).catch(() => null);
    const parts = f ? [
      `${f.files} file${f.files === 1 ? '' : 's'} (${(f.bytes / 1048576).toFixed(0)} MB) will be deleted from disk:`,
      '• the downloaded video' + (f.sharedWithBook ? ' — kept, a slide book still uses it' : ''),
      f.renders ? `• ${f.renders} rendered short${f.renders === 1 ? '' : 's'}` : null,
      f.plans ? `• ${f.plans} short${f.plans === 1 ? '' : 's'}, and the transcript` : '• the transcript',
      '',
      'Copies you saved to your own folders are kept. This cannot be undone.',
    ].filter(x => x !== null).join(String.fromCharCode(10)) : 'Its files will be deleted from disk. This cannot be undone.';
    if (!await askConfirm(`Delete “${v.title || v.url}”?`, parts, { label: 'Delete', danger: true })) return;
    if (v.id === selId) setSelId(null);
    const r = await attempt(api<{ files: number }>(`/api/videos/${v.id}`, { method: 'DELETE' }), 'Delete video');
    if (!r) return;
    notify(`Deleted — ${r.files} file${r.files === 1 ? '' : 's'} removed from disk.`);
  };

  const add = async () => {
    const url = link.trim();
    if (!url) return;
    const v = await attempt(api<VideoItem & { existing?: { warning: string } }>('/api/videos', { method: 'POST', json: { url } }), 'Add video');
    if (v) { setLink(''); setSelId(v.id); if (v.existing) notify(v.existing.warning); }
  };
  // One-click debunk of the whole video (BUG-2058): the same chain as Telegram's — fact-check, the Malayalam report,
  // the worst points picked — ending in a DRAFT short on the Shorts tab, which only the upload wizard renders.
  const debunk = async () => {
    if (!sel) return;
    const r = await attempt(api(`/api/videos/${sel.id}/debunk`, { method: 'POST', json: {} }), 'One-click debunk');
    if (r) notify('Debunk started: fact-check, then the Malayalam report, then a draft short on the Shorts tab.');
  };

  const ready = sel?.status === 'ready';
  const btn = 'px-3 py-1.5 rounded text-xs font-semibold border disabled:opacity-40 disabled:cursor-not-allowed';

  const videoProps: React.VideoHTMLAttributes<HTMLVideoElement> = {
    onTimeUpdate: e => {
      const t = e.currentTarget.currentTime;
      setTime(t);
      if (playRange && t >= end) { e.currentTarget.pause(); setPlayRange(false); }
    },
    onPlay: () => setPaused(false),
    onPause: () => { setPaused(true); setPlayRange(false); },
    onLoadedMetadata: e => { if (!sel?.duration) setRange([0, e.currentTarget.duration]); if (time) e.currentTarget.currentTime = time; },
  };

  return (
    <div className="h-screen grid bg-[#0b0e13] text-slate-200"
      style={shortsMode
        ? { gridTemplateColumns: `${libW}px auto minmax(0,1fr) 440px`, gridTemplateRows: 'minmax(0,1fr)' }
        : madeMode ? { gridTemplateColumns: `${libW}px auto minmax(0,1fr)`, gridTemplateRows: 'minmax(0,1fr)' }
        : { gridTemplateColumns: `${libW}px auto minmax(0,1fr)`, gridTemplateRows: `minmax(0,1fr) auto ${bottomH}px` }}>
      {/* Library */}
      <aside className="flex flex-col min-h-0 border-r border-slate-800">
        <div className="flex border-b border-slate-800 text-[12px]">
          {(['videos', 'shorts', 'made'] as const).map(t => (
            <button key={t} onClick={() => setLeftTab(t)}
              className={`flex-1 py-1.5 font-semibold ${leftTab === t ? 'text-amber-300 border-b-2 border-amber-400' : 'text-slate-400 hover:text-slate-200'}`}>
              {t === 'videos' ? 'Videos' : t === 'shorts' ? 'Shorts' : 'Made videos'}
            </button>
          ))}
        </div>
        {madeMode ? (
          <MadeList groups={made.groups} current={madeId} onPick={setMadeId} />
        ) : leftTab === 'shorts' ? (
          <ShortsShelf videos={videos} current={shortItem?.plan.id ?? null} onPlay={i => setShortPid(i?.plan.id ?? null)} />
        ) : <>
        <div className="p-2 flex gap-1 border-b border-slate-800">
          <input value={link} onChange={e => setLink(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') void add(); }}
            placeholder="Paste a video link" className="flex-1 min-w-0 bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
          <button onClick={add} className="px-2 rounded border border-slate-700 text-[11px] hover:border-slate-500">Add</button>
        </div>
        <div className="px-2 py-1.5 flex items-center gap-2 border-b border-slate-800">
          <div className="relative flex-1">
            <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search" className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
            {query && <button onClick={() => setQuery('')} className="absolute right-1.5 top-1 text-slate-500 hover:text-slate-200 text-[12px]">✕</button>}
          </div>
          <span className="text-[11px] text-slate-500 tabular-nums">{query ? `${shown.length}/${videos.length}` : videos.length}</span>
        </div>
        <div className="flex-1 min-h-0 overflow-auto p-2 grid grid-cols-2 auto-rows-max gap-2 content-start">
          {shown.map(v => (
            <button key={v.id} onClick={() => setSelId(v.id)}
              className={`group relative text-left rounded overflow-hidden border ${v.id === selId ? 'border-amber-400 ring-1 ring-amber-400' : 'border-slate-800 hover:border-slate-600'}`}>
              <div className="relative aspect-video bg-slate-900">
                {v.thumb && <img src={`/media/${v.thumb}`} alt="" className="w-full h-full object-cover" />}
                {v.duration > 0 && <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums">{fmt(v.duration).replace(/\.\d$/, '')}</span>}
                {v.origin !== 'app' && <span className="absolute top-1 left-1 px-1 rounded bg-sky-900/90 text-[9px] text-sky-200" title="Sent by Telegram">TG</span>}
                {v.plans?.length > 0 && <span className="absolute bottom-1 left-1 px-1 rounded bg-fuchsia-800/90 text-[9px] text-fuchsia-100" title="Shorts made from it">{v.plans.length} shorts</span>}
                {v.status !== 'ready' && (
                  <div className="absolute inset-0 grid place-items-center bg-black/60 p-1 text-center text-[10px]">
                    {v.status === 'failed'
                      ? <span className="text-rose-300">Failed <span role="button" onClick={e => { e.stopPropagation(); void api(`/api/videos/${v.id}/retry`, { method: 'POST' }); }} className="underline">retry</span></span>
                      : <span className="text-slate-300">{v.step || 'Queued'}</span>}
                  </div>
                )}
                <span role="button" title="Delete from the library and from disk" onClick={e => { e.stopPropagation(); void deleteVideo(v); }}
                  className="absolute top-1 right-1 hidden group-hover:block px-1 rounded bg-black/80 text-[10px] text-rose-300">✕</span>
              </div>
              <div className="px-1.5 py-1 text-[11px] leading-tight line-clamp-2">{v.title || v.url}</div>
              {sentBy(v) && <div className="px-1.5 pb-1 -mt-0.5 text-[10px] text-sky-300/80 truncate" title={`Sent on Telegram by ${sentBy(v)}`}>from {sentBy(v)}</div>}
            </button>
          ))}
          {!videos.length && <div className="col-span-2 p-3 text-[11px] text-slate-500">No videos yet. Links sent to the Telegram bot land here.</div>}
        </div>
        </>}
      </aside>
      <Splitter dir="col" size={libW} onSize={setLibW} onReset={resetLibW} />

      {/* Canvas */}
      <main className="min-h-0 min-w-0 flex flex-col bg-black">
        <div className="px-3 py-1.5 border-b border-slate-800 text-[12px] flex items-center gap-2 min-w-0">
          <span className="truncate">
            {madeMode ? <span className="text-slate-500">Every video SlideBook made. Change a thumbnail, title, series or episode here, then send it to YouTube.</span>
              : shortsMode ? (shortItem ? <><span className="font-semibold">{shortItem.plan.report?.package?.title || shortItem.plan.title}</span><span className="text-slate-500"> · {shortItem.video.title}</span></> : <span className="text-slate-500">Pick a short</span>)
              : sel ? <><span className="font-semibold">{sel.title || sel.url}</span>{sel.uploader && <span className="text-slate-500"> · {sel.uploader}</span>}{sentBy(sel) && <span className="text-sky-300/80"> · sent by {sentBy(sel)}</span>}</> : <span className="text-slate-500">Pick a video</span>}
          </span>
        </div>
        <div className="flex-1 min-h-0 relative grid place-items-center">
          {madeMode ? <MadeEditor groups={made.groups} id={madeId} onChanged={made.reload} />
          : shortsMode ? (shortUrl ? <>
            <video key={shortUrl} src={shortUrl} controls preload="metadata" className="absolute inset-0 w-full h-full object-contain" />
            {shortBusy && <span className="absolute top-2 left-2 px-2 py-0.5 rounded bg-sky-950/90 text-[11px] text-sky-200 animate-pulse">Previous render: a new one is being made, see the Log tab</span>}
          </> : shortItem ? (
            <div className="flex flex-col items-center gap-2 text-sm text-slate-400">
              {shortItem.plan.report?.thumb && <img src={shortItem.plan.report.thumb} alt="" className="max-h-[60vh] rounded opacity-70" />}
              <span>{shortBusy ? 'Not rendered yet: progress is in the Log tab on the right' : 'No render yet'}</span>
            </div>
          ) : <span className="text-slate-500 text-sm">Pick a short on the left. The log for every short is on the right.</span>
          ) : ready && sel ? (
            <video ref={vref} key={sel.id} src={sel.video} controls className="absolute inset-0 w-full h-full object-contain" {...videoProps} />
          ) : sel ? <div className="text-slate-500 text-sm">{sel.status === 'failed' ? sel.error : sel.step || 'Downloading…'}</div> : null}
        </div>
      </main>

      {shortsMode && (
        <aside className="min-h-0 flex flex-col border-l border-slate-800 bg-[#0b0d12]">
          <div className="flex border-b border-slate-800 text-[12px]">
            {(['details', 'log', 'assets'] as const).map(t => (
              <button key={t} onClick={() => setRightTab(t)}
                className={`flex-1 py-1.5 font-semibold ${rightTab === t ? 'text-amber-300 border-b-2 border-amber-400' : 'text-slate-400 hover:text-slate-200'}`}>
                {t === 'details' ? 'Details' : t === 'assets' ? 'Assets' : <>Log{shortBusy && <span className="ml-1 text-sky-300 animate-pulse">●</span>}</>}
              </button>
            ))}
          </div>
          <div className="flex-1 min-h-0 relative overflow-auto">
            {rightTab === 'assets' ? (shortItem ? <AssetsPanel key={shortItem.video.id} videoId={shortItem.video.id} /> : <p className="p-3 text-[11px] text-slate-500">Pick a short to see its video's assets.</p>)
              : rightTab === 'log' ? <ShortsActivity item={shortItem} titles={shortTitles} compact />
              : shortItem?.render ? <PackageWizard key={shortItem.plan.id} videoId={shortItem.video.id} planId={shortItem.plan.id} runId={shortItem.plan.report!.runId} itemId={shortItem.plan.report!.itemId} />
              : shortItem && isDraft(shortItem.plan) ? <p className="p-3 text-[11px] text-slate-500">A draft: nothing is voiced, drawn or rendered yet. Run the Wizard in the Telegram app (title → thumbnails → description → render), or press Debunk on the card.</p>
              : <p className="p-3 text-[11px] text-slate-500">The title and description appear here once the short is rendered.</p>}
          </div>
        </aside>
      )}

      {!shortsMode && !madeMode && <div className="col-span-full"><Splitter dir="row" size={bottomH} onSize={setBottomH} onReset={resetBottomH} sign={-1} /></div>}

      {/* Control */}
      {!shortsMode && !madeMode && (
      <section className="col-span-full min-h-0 overflow-auto border-t border-slate-800 bg-[#11151c] px-3 py-2 flex flex-col gap-2">
        <Timeline duration={duration} start={start} end={end} time={time} onRange={(s, e) => setRange([s, e])} onSeek={seek} onPlayRange={playSel} />
        <div className="flex items-center gap-2 text-[11px]">
          <button onClick={() => { const v = vref.current; if (v) { if (v.paused) void v.play(); else v.pause(); } }} disabled={!ready}
            className="px-2 py-1 rounded border border-slate-700 disabled:opacity-40 w-14">{paused ? '▶' : '❚❚'}</button>
          <button onClick={setIn} disabled={!ready} className="px-2 py-1 rounded border border-slate-700 disabled:opacity-40">Set in <span className="opacity-50">I</span></button>
          <span className="tabular-nums text-amber-300">{fmt(start)}</span>
          <span className="text-slate-600">→</span>
          <span className="tabular-nums text-amber-300">{fmt(end)}</span>
          <button onClick={setOut} disabled={!ready} className="px-2 py-1 rounded border border-slate-700 disabled:opacity-40">Set out <span className="opacity-50">O</span></button>
          <span className="text-slate-500 tabular-nums">length {fmt(end - start)}</span>
          <button onClick={playSel} disabled={!ready} className="px-2 py-1 rounded border border-slate-700 disabled:opacity-40">▶ Range</button>
          <button onClick={() => setRange([0, duration])} disabled={!ready} className="px-2 py-1 rounded border border-slate-700 disabled:opacity-40">Whole video</button>
          <span className="text-slate-600 hidden 2xl:inline">← → seek · , . frame · Space play</span>
          <span className="ml-auto tabular-nums text-slate-400">{fmt(time)} / {fmt(duration)}</span>
          <button onClick={() => openWindow('/help', 'SlideBook Help', 900, 900)} className="px-2 py-1 rounded border border-slate-700" title="Help — the same guide the Telegram app shows">? Help</button>
        </div>
        <div className="flex items-center gap-2">
          <button disabled={!ready || debunking} onClick={() => void debunk()} className={`${btn} border-blue-500 bg-blue-600 hover:bg-blue-500 text-white`}
            title="The whole video: fact-check, the Malayalam report, the worst points picked — a draft short on the Shorts tab for the upload wizard">🎯 One-click debunk</button>
          {debunkJob && <span className={`text-[11px] truncate ${debunkJob.status === 'failed' ? 'text-rose-300' : debunking ? 'text-sky-300 animate-pulse' : 'text-slate-400'}`} title={debunkJob.error}>
            {debunkJob.status === 'failed' ? debunkJob.error || 'Failed' : debunkJob.step || debunkJob.status}</span>}
          {sel?.busy && <span className="text-[11px] text-sky-300 animate-pulse">{sel.busy}…</span>}
        </div>
        {ready && sel && tr && tr.lines.length > 0 && end - start < duration - 0.5 && (
          <RangeSubs tr={tr} start={start} end={end} time={time} title={sel.title} onSeek={seek} />
        )}
      </section>)}

      <NoticeHost />
    </div>
  );
}

const srtStamp = (t: number) => {
  const ms = Math.round(Math.max(0, t) * 1000);
  const p = (n: number, w = 2) => String(n).padStart(w, '0');
  return `${p(Math.floor(ms / 3600000))}:${p(Math.floor(ms / 60000) % 60)}:${p(Math.floor(ms / 1000) % 60)},${p(ms % 1000, 3)}`;
};

/** The transcript lines inside the selected range, live as the range moves: click a line to seek, copy or save as SRT. */
function RangeSubs({ tr, start, end, time, title, onSeek }: {
  tr: Transcript; start: number; end: number; time: number; title: string; onSeek: (t: number) => void;
}) {
  const list = useRef<HTMLDivElement>(null);
  const rows = useMemo(() => tr.lines.map((l, i) => ({ t: l.t, e: tr.ends[i] ?? l.t + 3, text: l.text }))
    .filter(r => r.e > start && r.t < end), [tr, start, end]);
  const cur = rows.findIndex(r => time >= r.t && time < r.e);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-i="${cur}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [cur]);
  const copy = () => { void navigator.clipboard.writeText(rows.map(r => r.text).join('\n')); notify('Copied'); };
  const saveSrt = () => {
    const srt = rows.map((r, n) => `${n + 1}\n${srtStamp(Math.max(r.t, start) - start)} --> ${srtStamp(Math.min(r.e, end) - start)}\n${r.text}\n`).join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([srt], { type: 'text/plain' }));
    a.download = `${(title || 'range').replace(/[<>:"/\\|?*]/g, '').slice(0, 60)} ${fmt(start)}-${fmt(end)}.srt`.replace(/:/g, '.');
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return (
    <div className="text-[11px]">
      <div className="flex items-center gap-2 mb-1">
        <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-500">Transcript in range</h4>
        <span className="text-slate-500 tabular-nums">{rows.length} line{rows.length === 1 ? '' : 's'}</span>
        <button disabled={!rows.length} onClick={copy} className="ml-auto px-1.5 rounded border border-slate-700 hover:border-slate-500 disabled:opacity-40">Copy</button>
        <button disabled={!rows.length} onClick={saveSrt} title="Timed from the range start"
          className="px-1.5 rounded border border-slate-700 hover:border-slate-500 disabled:opacity-40">.srt</button>
      </div>
      <div ref={list} className="max-h-32 overflow-auto">
        {rows.map((r, i) => (
          <button key={r.t} data-i={i} onClick={() => onSeek(r.t)}
            className={`w-full flex gap-2 text-left px-1 py-0.5 rounded ${i === cur ? 'bg-amber-400/15 text-amber-100' : 'text-slate-300 hover:bg-slate-800/70'}`}>
            <span className="tabular-nums text-slate-500 shrink-0">{fmt(r.t)}</span>
            <span>{r.text}</span>
          </button>
        ))}
        {!rows.length && <p className="text-slate-500">No speech in this range.</p>}
      </div>
    </div>
  );
}
