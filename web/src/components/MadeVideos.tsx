import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { projectHit, projectTag } from '../lib/project';
import { openExternal } from '../lib/open';
import { pickImage } from '../lib/pickImage';
import { attempt, notify } from './Dialog';

// Every video SlideBook rendered, kept when its project is deleted (BUG-2097). The thumbnail is never inside the
// video, so it, the title and a series' title and episode stay editable here; nothing goes to YouTube until Send.

type Aspect = '9:16' | '16:9';
interface MadeThumb { url: string; base: string; text: string; baked: boolean }
interface MadeSeries { id: string; title: string; n: number; of: number }
export interface MadeVideo {
  id: number; runId: number; sid?: number; recordId?: number | null; title: string; lang: string; live: boolean; madeAt: number; length: number; points: number;
  reportTitle: string; sourceUrl: string; sourceTitle: string; series: MadeSeries | null;
  thumbs: Partial<Record<Aspect, MadeThumb>>;
  youtube?: { videoId: string; url: string; privacy: string; changed: boolean; titleChanged: boolean; thumbChanged: boolean; sentTitle: string } | null;
  instagram?: { mediaId: string; permalink: string } | null;
}
export interface MadeGroup { runId: number; reportTitle: string; sourceUrl: string; sourceTitle: string; count: number; files: { html?: string; pdf?: string }; videos: MadeVideo[] }

export function useMade() {
  const [groups, setGroups] = useState<MadeGroup[] | null>(null);
  const reload = useCallback(async () => { const g = await attempt(api<MadeGroup[]>('/api/made'), 'Made videos'); if (g) setGroups(g); }, []);
  useEffect(() => { void reload(); }, [reload]);
  return { groups, reload, setGroups };
}

const label = (m: MadeVideo) => m.title || m.series?.title || `Video ${m.id}`;

export function MadeList({ groups, current, onPick }: { groups: MadeGroup[] | null; current: number | null; onPick: (id: number) => void }) {
  const [query, setQuery] = useState('');
  const q = query.trim().toLowerCase();
  const shown = useMemo(() => (groups ?? []).map(g => ({
    ...g, videos: q ? g.videos.filter(v => projectHit(q, v.recordId) || [v.title, v.series?.title, g.reportTitle, g.sourceTitle].some(x => (x || '').toLowerCase().includes(q))) : g.videos,
  })).filter(g => g.videos.length), [groups, q]);
  const total = (groups ?? []).reduce((n, g) => n + g.count, 0);
  const count = shown.reduce((n, g) => n + g.videos.length, 0);
  return <>
    <div className="px-2 py-1.5 flex items-center gap-2 border-b border-slate-800">
      <div className="relative flex-1">
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search or P#" className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
        {query && <button onClick={() => setQuery('')} className="absolute right-1.5 top-1 text-slate-500 hover:text-slate-200 text-[12px]">✕</button>}
      </div>
      <span className="text-[11px] text-slate-500 tabular-nums">{q ? `${count}/${total}` : total}</span>
    </div>
    <div className="flex-1 min-h-0 overflow-auto">
      {groups === null && <p className="p-3 text-[11px] text-slate-500">Loading…</p>}
      {groups !== null && !total && <p className="p-3 text-[11px] text-slate-500">No video rendered yet. Every short rendered from a report is recorded here, and stays here when its project is deleted.</p>}
      {shown.map(g => (
        <div key={g.runId} className="border-b border-slate-800">
          <div className="px-2 pt-2 pb-1 text-[11px] text-slate-400 flex items-start gap-2">
            <span className="flex-1 line-clamp-2" title={g.reportTitle}>{g.reportTitle || `Report ${g.runId}`}</span>
            <span className="shrink-0 tabular-nums text-slate-500">{g.count} video{g.count === 1 ? '' : 's'}</span>
          </div>
          {g.videos.map(v => (
            <button key={v.id} onClick={() => onPick(v.id)}
              className={`w-full flex gap-2 px-2 py-1.5 text-left hover:bg-slate-800/50 ${current === v.id ? 'bg-amber-500/10 border-l-2 border-amber-400' : 'border-l-2 border-transparent'}`}>
              {v.thumbs['9:16']?.url
                ? <img src={v.thumbs['9:16'].url} alt="" className="w-9 h-16 object-cover rounded shrink-0" />
                : <span className="w-9 h-16 rounded bg-slate-800 shrink-0" />}
              <span className="min-w-0 flex flex-col gap-0.5 text-[11px]">
                <span className="line-clamp-2 text-slate-200">{label(v)}</span>
                {v.series && <span className="text-sky-300/80 truncate">{v.series.title || 'Series'} · Ep {v.series.n}{v.series.of ? `/${v.series.of}` : ''}</span>}
                <span className="flex gap-1.5 text-[10px] text-slate-500">
                  {v.recordId ? <span className="font-mono text-amber-200">{projectTag(v.recordId)}</span> : null}
                  {v.sid ? <span>S{v.sid}</span> : null}
                  {v.youtube && <span className={v.youtube.changed ? 'text-amber-300' : 'text-slate-400'}>YouTube{v.youtube.changed ? ' · changed' : ''}</span>}
                  {v.instagram && <span>Instagram</span>}
                  {!v.live && <span className="text-slate-500">project deleted</span>}
                </span>
              </span>
            </button>
          ))}
        </div>
      ))}
    </div>
  </>;
}

export function MadeEditor({ groups, id, onChanged }: { groups: MadeGroup[] | null; id: number | null; onChanged: () => Promise<void> }) {
  const group = groups?.find(g => g.videos.some(v => v.id === id)) ?? null;
  const m = group?.videos.find(v => v.id === id) ?? null;
  const [title, setTitle] = useState('');
  const [seriesTitle, setSeriesTitle] = useState('');
  const [episode, setEpisode] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState('');
  useEffect(() => {
    setTitle(m?.title ?? '');
    setSeriesTitle(m?.series?.title ?? '');
    setEpisode(m?.series ? String(m.series.n) : '');
    setText(m?.thumbs['9:16']?.text ?? m?.thumbs['16:9']?.text ?? '');
  }, [m?.id, m?.title, m?.series?.title, m?.series?.n]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!m || !group) return <span className="text-slate-500 text-sm">Pick a video on the left.</span>;

  const origText = m.thumbs['9:16']?.text ?? m.thumbs['16:9']?.text ?? '';
  const dirty = title !== m.title || (m.series ? seriesTitle !== m.series.title || episode !== String(m.series.n) : text !== origText);
  const baked = Object.values(m.thumbs).some(t => t?.baked);
  const run = async (what: string, p: Promise<unknown>) => {
    setBusy(what);
    try { if (await attempt(p, what)) await onChanged(); } finally { setBusy(''); }
  };
  const save = () => {
    const body: Record<string, unknown> = {};
    if (title !== m.title) body.title = title;
    if (m.series) {
      if (seriesTitle !== m.series.title) body.seriesTitle = seriesTitle;
      if (episode !== String(m.series.n)) body.episode = Number(episode);
    } else if (text !== origText) body.text = text;
    void run('Save', api(`/api/made/${m.id}`, { method: 'PATCH', json: body }));
  };
  const replace = async (aspect: Aspect) => {
    const image = await pickImage();
    if (image) void run('Picture', api(`/api/made/${m.id}/picture`, { method: 'POST', json: { aspect, image } }));
  };
  const send = () => run('Send to YouTube', api(`/api/made/${m.id}/youtube`, { method: 'POST' }).then(r => { notify('Sent to YouTube: title and thumbnail.'); return r; }));
  const episodes = m.series ? group.videos.filter(v => v.series?.id === m.series!.id) : [];

  return (
    <div className="absolute inset-0 overflow-auto bg-[#0b0e13] p-4 flex flex-col gap-4 text-[12px]">
      <div className="flex flex-col gap-1">
        <div className="text-sm font-semibold text-slate-100">{label(m)}</div>
        <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-400">
          <span>{group.reportTitle || `Report ${group.runId}`}</span>
          <span className="tabular-nums">{group.count} video{group.count === 1 ? '' : 's'} from this report</span>
          {m.sid ? <span>S{m.sid}</span> : null}
          <span className="tabular-nums">{m.points} point{m.points === 1 ? '' : 's'} · {Math.round(m.length)} s</span>
          <span className="tabular-nums">made {new Date(m.madeAt * 1000).toISOString().slice(0, 10)}</span>
          {!m.live && <span className="text-slate-500">project deleted: the files are gone, this record and the reports stay</span>}
        </div>
        <div className="flex flex-wrap gap-3 text-[11px]">
          {group.files.html && <a href={group.files.html} target="_blank" rel="noreferrer" className="text-sky-300 hover:underline">Report (HTML)</a>}
          {group.files.pdf && <a href={group.files.pdf} target="_blank" rel="noreferrer" className="text-sky-300 hover:underline">Report (PDF)</a>}
          {group.sourceUrl && <button onClick={() => openExternal(group.sourceUrl)} className="text-sky-300 hover:underline">Source video</button>}
        </div>
      </div>

      <div className="flex gap-4 items-end">
        {(['9:16', '16:9'] as const).map(a => (
          <div key={a} className="flex flex-col gap-1.5">
            <span className="text-[11px] text-slate-500">{a === '9:16' ? 'Vertical (Short, Instagram cover)' : 'Landscape (long video)'}</span>
            {m.thumbs[a]?.url
              ? <img src={m.thumbs[a]!.url} alt="" className={`${a === '9:16' ? 'h-72' : 'h-40'} rounded border border-slate-700 object-contain bg-black`} />
              : <div className={`${a === '9:16' ? 'h-72 w-40' : 'h-40 w-72'} rounded border border-dashed border-slate-700 grid place-items-center text-[11px] text-slate-500`}>No thumbnail</div>}
            <button disabled={!!busy} onClick={() => replace(a)} className="px-2 py-1 rounded border border-slate-700 text-[11px] hover:border-slate-500 disabled:opacity-50">
              {busy === 'Picture' ? 'Working…' : m.series ? 'Replace picture (every episode)' : 'Replace picture'}
            </button>
          </div>
        ))}
      </div>

      <div className="flex flex-col gap-2 max-w-xl">
        <label className="flex flex-col gap-1">
          <span className="text-[11px] text-slate-400">Title (YouTube)</span>
          <input value={title} onChange={e => setTitle(e.target.value)} maxLength={100} className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1" />
        </label>
        {m.series ? <>
          <div className="flex gap-2">
            <label className="flex-1 flex flex-col gap-1">
              <span className="text-[11px] text-slate-400">Series title: on the thumbnail of every episode</span>
              <input value={seriesTitle} onChange={e => setSeriesTitle(e.target.value)} className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1" />
            </label>
            <label className="w-24 flex flex-col gap-1">
              <span className="text-[11px] text-slate-400">Episode</span>
              <input type="number" min={1} value={episode} onChange={e => setEpisode(e.target.value)} className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1 tabular-nums" />
            </label>
          </div>
          {baked && <p className="text-[11px] text-slate-500">This picture already has its words in it, so only "Ep n" goes on. Replace the picture to have the series title drawn on it.</p>}
        </> : (
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-slate-400">Words on the thumbnail (one line per row)</span>
            <textarea value={text} onChange={e => setText(e.target.value)} rows={2} className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1" />
            {baked && <span className="text-[11px] text-slate-500">This picture already has words in it. Anything typed here goes on top. Replace the picture to start clean.</span>}
          </label>
        )}
        <div>
          <button disabled={!dirty || !!busy} onClick={save} className="px-3 py-1 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-40">
            {busy === 'Save' ? 'Saving…' : 'Save'}
          </button>
          <span className="ml-2 text-[11px] text-slate-500">Saving makes the thumbnails again. Nothing is sent to YouTube.</span>
        </div>
      </div>

      <div className="flex flex-col gap-1.5 max-w-xl border-t border-slate-800 pt-3">
        {m.youtube ? <>
          <div className="flex items-center gap-2">
            <button onClick={() => openExternal(m.youtube!.url)} className="text-sky-300 hover:underline">{m.youtube.url}</button>
            <span className="text-[11px] text-slate-500">{m.youtube.privacy}</span>
          </div>
          <div className="flex items-center gap-2">
            <button disabled={!!busy || dirty} onClick={send}
              className={`px-3 py-1 rounded text-xs font-semibold ${m.youtube.changed ? 'bg-amber-500 hover:bg-amber-400 text-black' : 'border border-slate-700 text-slate-300 hover:border-slate-500'} disabled:opacity-40`}>
              {busy === 'Send to YouTube' ? 'Sending…' : 'Send to YouTube'}
            </button>
            <span className="text-[11px] text-slate-500">
              {dirty ? 'Save first.' : m.youtube.changed ? `Changed since it was sent: ${[m.youtube.titleChanged && 'title', m.youtube.thumbChanged && 'thumbnail'].filter(Boolean).join(' and ')}.` : 'YouTube has this title and thumbnail.'}
            </span>
          </div>
        </> : <span className="text-[11px] text-slate-500">Not on YouTube.</span>}
        {m.instagram && <div className="text-[11px] text-slate-400">
          {m.instagram.permalink ? <button onClick={() => openExternal(m.instagram!.permalink)} className="text-sky-300 hover:underline">Instagram Reel</button> : 'On Instagram'}
          <span className="text-slate-500"> · Instagram cannot change a posted Reel's cover or caption.</span>
        </div>}
      </div>

      {episodes.length > 1 && (
        <div className="flex flex-col gap-1 max-w-xl border-t border-slate-800 pt-3">
          <span className="text-[11px] text-slate-400">Episodes recorded in this series</span>
          {episodes.map(e => <span key={e.id} className={`text-[11px] ${e.id === m.id ? 'text-amber-300' : 'text-slate-400'}`}>Ep {e.series!.n}: {label(e)}{e.youtube ? ' · YouTube' : ''}{!e.live ? ' · project deleted' : ''}</span>)}
        </div>
      )}
    </div>
  );
}
