import { useEffect, useMemo, useState } from 'react';
import { api, subscribe } from '../lib/api';
import { askConfirm, attempt, notify } from './Dialog';
import { ReportView } from './ReportsPanel';
import { ShortDefaultsPanel, type ShortLang } from './ShortDefaultsPanel';
import { ClipTray } from './ClipTray';
import { CostBox, Est } from './AiCost';

// The single window's pipeline tabs (Nishad, 2026-12-03): Analyse → Virality → Debunk. A link is analysed — the transcript
// and one virality score, nothing else spent — and every later product is the operator's button.

export interface Virality {
  score: number; hook: number; emotion: number; clarity: number; shareability: number; novelty: number;
  why: string; tips: string; hooks?: string[]; enough?: boolean; short?: boolean; at?: number;
  moments?: Array<{ t: string; quote: string; why: string }>;
}
export interface Reception { verdict: string; confidence: string; read: number; total?: number; idea?: string; summary?: string; corrections?: string[]; at?: number }
export interface Draft { planId: number; title: string; sid?: number; state: string; error: string; rendered: boolean; runId: number; itemId: string; lang: string; series?: { id: string; n: number; of: number; title?: string } | null; points: number }
export interface Pipeline {
  videoId: number; url: string; youtube: boolean;
  record: { id: number; kind: string; lang: string; speakers: string[]; names: Record<string, string>; title: string; duration: number; version: number; lines: number } | null;
  virality: Virality | null; reception: Reception | null;
  analysis: { id: number; version: number; at: number; bookId?: string | null } | null;
  reports: Array<{ id: number; version: number; language: string; at: number; baseRun: number | null; title: string }>;
  drafts: Draft[]; bookId: string | null;
  job: { id: number; status: string; step: string; debunk: boolean; book: boolean } | null;
}

export function usePipeline(videoId: number | null) {
  const [p, setP] = useState<Pipeline | null>(null);
  const reload = () => (videoId ? api<Pipeline>(`/api/videos/${videoId}/pipeline`).then(setP).catch(() => {}) : Promise.resolve(setP(null)));
  useEffect(() => { setP(null); void reload(); }, [videoId]); // eslint-disable-line react-hooks/exhaustive-deps
  // A job or a short of this video moving on refreshes it — at most every two seconds (a render reports often).
  useEffect(() => {
    let timer: number | null = null;
    const off = subscribe(msg => {
      if (!videoId || timer !== null) return;
      if (msg.type === 'job' || (msg.type === 'video' && msg.video?.id === videoId)) {
        timer = window.setTimeout(() => { timer = null; void reload(); }, 2000);
      }
    });
    return () => { off(); if (timer !== null) window.clearTimeout(timer); };
  }, [videoId]); // eslint-disable-line react-hooks/exhaustive-deps
  return { p, reload };
}

const btn = 'px-3 py-1.5 rounded border text-[12px] font-semibold disabled:opacity-40 disabled:cursor-not-allowed';
const hms = (s: number) => { const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = Math.floor(s % 60); return `${h ? h + ':' : ''}${String(m).padStart(h ? 2 : 1, '0')}:${String(x).padStart(2, '0')}`; };
const secs = (t: string) => t.split(':').map(Number).reduce((a, b) => a * 60 + b, 0);

function JobLine({ p }: { p: Pipeline }) {
  if (!p.job) return null;
  return <span className={`text-[11px] ${p.job.status === 'held' ? 'text-amber-300' : 'text-sky-300 animate-pulse'}`}>⟳ {p.job.step || p.job.status}</span>;
}

// ── 1 Analyse: the button for a video with no transcript yet ──
export function AnalyseBox({ url, p, onDone, duration }: { url: string; p: Pipeline; onDone: () => void; duration?: number }) {
  const [kind, setKind] = useState<'single' | 'debate' | 'panel'>('single');
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    const r = await attempt(api('/api/analyse', { method: 'POST', json: { url, kind, origin: 'app' } }), 'Analyse');
    setBusy(false);
    if (r) { notify('Analysing: the transcript, then the virality score. Nothing else is spent.'); onDone(); }
  };
  return (
    <div className="m-auto max-w-[560px] flex flex-col gap-2 p-4 text-[12px]">
      <h3 className="text-[13px] font-semibold text-slate-100">Analyse this video</h3>
      <p className="text-slate-400">SlideBook transcribes it once and scores its virality — one Gemini call. The fact-check, the report, slides and shorts wait for your button.</p>
      <div className="flex gap-1">
        {([['single', 'One speaker'], ['debate', 'Debate / interview'], ['panel', 'Panel with a moderator']] as const).map(([k, l]) => (
          <button key={k} onClick={() => setKind(k)} className={`px-2 py-1 rounded border text-[11px] ${kind === k ? 'border-amber-400 text-amber-100' : 'border-slate-700 text-slate-400 hover:border-slate-500'}`}>{l}</button>
        ))}
      </div>
      <span className="text-[10px] text-slate-500">A debate or panel is transcribed with who said what.</span>
      <button disabled={busy || !!p.job} onClick={() => void go()} className={`${btn} self-start border-sky-500 bg-sky-700/40 text-sky-50`}>{busy ? 'Queuing…' : '🔎 Analyse'}</button>
      <Est parts={[['transcribeMinute', Math.max(1, Math.ceil((duration || 0) / 60))], ['virality', 1]]} note="The transcript, one Gemini call per minute of video (none for a YouTube video with real captions), and the virality score." />
      <JobLine p={p} />
    </div>
  );
}

// ── 2 Transcript: the record, the speakers' names, the original video's comments, and a slide book on request ──
export function TranscriptTab({ p, onSeek, onChanged }: { p: Pipeline; onSeek: (t: number) => void; onChanged: () => void }) {
  const rec = p.record!;
  const [lines, setLines] = useState<Array<{ t: number; text: string; speaker?: string }> | null>(null);
  const [names, setNames] = useState<Record<string, string>>(rec.names || {});
  const [reading, setReading] = useState(false);
  const [q, setQ] = useState('');
  useEffect(() => { setLines(null); void api<{ lines: Array<{ t: number; text: string; speaker?: string }> }>(`/api/records/${rec.id}`).then(r => setLines(r.lines)).catch(() => setLines([])); }, [rec.id]);
  useEffect(() => { setNames(rec.names || {}); }, [rec.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = useMemo(() => { const n = q.trim().toLowerCase(); return (lines ?? []).filter(l => !n || l.text.toLowerCase().includes(n)); }, [lines, q]);
  const saveNames = async () => { if (await attempt(api(`/api/records/${rec.id}/names`, { method: 'PUT', json: { names } }), 'Speaker names')) notify('Names saved — every later analysis, report and answer uses them.'); };
  const comments = async () => {
    setReading(true);
    const r = await attempt(api<Reception>(`/api/records/${rec.id}/reception`, { method: 'POST', json: {} }), 'Read the comments');
    setReading(false);
    if (r) onChanged();
  };
  const book = async () => {
    if (!await askConfirm('Make a slide book?', p.analysis ? 'It is made from the fact-check this video already has — no new Claude call.' : 'This video has no fact-check yet: Claude analyses it first (about $1–3 of the Claude subscription).', { label: 'Make the slide book' })) return;
    if (await attempt(api(`/api/records/${rec.id}/book`, { method: 'POST', json: {} }), 'Make a slide book')) notify('Making the slide book — it opens in the Slides tab when it is ready.');
  };
  const r = p.reception;
  return (
    <div className="h-full min-h-0 grid grid-cols-[minmax(0,1fr)_340px]">
      <div className="min-h-0 flex flex-col border-r border-slate-800">
        <div className="px-3 py-1.5 flex items-center gap-2 border-b border-slate-800 text-[11px]">
          <span className="text-slate-400">P{rec.id} · transcript v{rec.version} · {rec.lines} lines · {rec.lang || '?'}</span>
          <div className="relative ml-auto w-[260px]">
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search the transcript" className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
            {q && <button onClick={() => setQ('')} className="absolute right-1.5 top-1 text-slate-500 hover:text-slate-200 text-[12px]">✕</button>}
          </div>
          <span className="tabular-nums text-slate-500">{q ? `${shown.length}/${lines?.length ?? 0}` : lines?.length ?? ''}</span>
        </div>
        <div className="flex-1 min-h-0 overflow-auto px-2 py-1 text-[12px]">
          {!lines ? <p className="text-slate-500 p-2">Loading…</p> : shown.map((l, i) => (
            <button key={i} onClick={() => onSeek(l.t)} className="w-full flex gap-2 text-left px-1 py-0.5 rounded hover:bg-slate-800/70">
              <span className="tabular-nums text-slate-500 shrink-0 w-14">{hms(l.t)}</span>
              {l.speaker && <span className="shrink-0 text-sky-300/80 w-24 truncate">{names[l.speaker] || l.speaker}</span>}
              <span className="text-slate-200">{l.text}</span>
            </button>
          ))}
        </div>
      </div>
      <div className="min-h-0 overflow-auto p-3 flex flex-col gap-3 text-[12px]">
        {rec.speakers.length > 0 && (
          <section className="flex flex-col gap-1">
            <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Who is speaking</h4>
            {rec.speakers.map(s => (
              <label key={s} className="flex items-center gap-2"><span className="w-20 text-slate-400 truncate">{s}</span>
                <input value={names[s] || ''} onChange={e => setNames(n => ({ ...n, [s]: e.target.value }))} placeholder="Real name"
                  className="flex-1 bg-[#0d1117] border border-slate-700 rounded px-2 py-0.5 text-[12px]" /></label>
            ))}
            <button onClick={() => void saveNames()} className={`${btn} self-start border-slate-600 text-slate-200`}>Save names</button>
          </section>
        )}
        <section className="flex flex-col gap-1">
          <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Comments on the original video</h4>
          <p className="text-[11px] text-slate-500">How the audience of THIS video — the one you may react to — took its idea. Never your own videos. One Claude call.</p>
          {p.youtube ? (
            <span className="flex items-center gap-2"><button disabled={reading} onClick={() => void comments()} className={`${btn} border-sky-600 text-sky-100`}>{reading ? 'Reading the comments…' : r ? '💬 Read them again' : '💬 Read the comments'}</button><Est parts={[['comments', 1]]} /></span>
          ) : <span className="text-[11px] text-slate-500">Only a YouTube video&apos;s comments can be read.</span>}
          {r && r.verdict && (
            <div className="rounded border border-slate-800 p-2 flex flex-col gap-1">
              <span className="font-semibold">{({ accepted: '👍 Accepted', rejected: '👎 Rejected', divided: '⚖️ Divided', unclear: '❔ Unclear' } as Record<string, string>)[r.verdict] ?? r.verdict}
                <span className="font-normal text-slate-400"> · {r.confidence} confidence · {r.read} comments read</span></span>
              {r.idea && <span className="text-slate-300">Idea: {r.idea}</span>}
              {r.summary && <span className="text-slate-400">{r.summary}</span>}
              {(r.corrections || []).map(c => <span key={c} className="text-rose-300/90">✗ {c}</span>)}
            </div>
          )}
        </section>
        <section className="flex flex-col gap-1">
          <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Slide book</h4>
          <p className="text-[11px] text-slate-500">Made only when you ask: the fact-check cards for the OBS show.</p>
          {p.bookId ? <button onClick={() => window.dispatchEvent(new CustomEvent('sb-tab', { detail: 'slides' }))} className={`${btn} self-start border-slate-600 text-slate-200`}>Open its slide book</button>
            : <span className="flex items-center gap-2"><button disabled={!!p.job} onClick={() => void book()} className={`${btn} border-slate-600 text-slate-200`}>📖 Make a slide book</button>
                <Est parts={p.analysis ? [] : [['factcheck', 1]]} note={p.analysis ? 'Made from the fact-check it already has.' : 'Claude fact-checks it first.'} /></span>}
        </section>
      </div>
    </div>
  );
}

// ── 3 Virality: the score, the moments worth reacting to, and the Debunk button ──
export function ViralityTab({ p, onSeek, onChanged }: { p: Pipeline; onSeek: (t: number) => void; onChanged: () => void }) {
  const rec = p.record!;
  const v = p.virality;
  const [scoring, setScoring] = useState(false);
  const [note, setNote] = useState('');
  const [count, setCount] = useState(0);
  const rescore = async () => {
    setScoring(true);
    const r = await attempt(api(`/api/records/${rec.id}/virality`, { method: 'POST', json: {} }), 'Score the virality');
    setScoring(false);
    if (r) onChanged();
  };
  const debunk = async () => {
    const reused = p.analysis ? 'Its fact-check is reused.' : 'Claude fact-checks it';
    if (!await askConfirm('Debunk this video?', `${reused}${p.analysis ? ' Claude' : ','} writes the report in the video's own language and picks the strongest points; a draft then waits for the wizard. About $1–3 of the Claude subscription.`, { label: '🎯 Debunk' })) return;
    if (await attempt(api(`/api/records/${rec.id}/debunk`, { method: 'POST', json: { ...(note.trim() ? { note: note.trim() } : {}), ...(count ? { count } : {}) } }), 'Debunk')) {
      notify('Debunk queued — the report and the draft appear in the Debunk tab.');
      onChanged();
    }
  };
  const bars: Array<[keyof Virality, string]> = [['hook', 'Hook'], ['emotion', 'Emotion'], ['clarity', 'Clarity'], ['shareability', 'Shareable'], ['novelty', 'Novel']];
  return (
    <div className="h-full min-h-0 overflow-auto p-4 grid grid-cols-[minmax(0,1fr)_380px] gap-6 text-[12px]">
      <div className="flex flex-col gap-3 min-w-0">
        {!v ? <p className="text-slate-400">Not scored yet. {p.job ? 'The analysis is still running.' : ''}</p> : <>
          <div className="flex items-baseline gap-3">
            <span className={`text-[42px] font-bold tabular-nums ${v.score >= 60 ? 'text-emerald-300' : v.score >= 35 ? 'text-amber-300' : 'text-rose-300'}`}>{v.score}</span>
            <span className="text-slate-400">/ 100 virality</span>
            {v.enough === false && <span className="px-2 py-0.5 rounded bg-rose-900/50 text-rose-200 text-[11px]">not enough material for a 10-minute video</span>}
          </div>
          <div className="grid grid-cols-[90px_1fr_30px] gap-x-2 gap-y-1 items-center max-w-[460px]">
            {bars.flatMap(([k, l]) => [<span key={`${k}l`} className="text-slate-400">{l}</span>,
              <div key={`${k}b`} className="h-2 rounded bg-slate-800"><div className="h-2 rounded bg-amber-400" style={{ width: `${(Number(v[k]) || 0) * 10}%` }} /></div>,
              <span key={`${k}n`} className="tabular-nums text-slate-300 text-right">{Number(v[k]) || 0}</span>])}
          </div>
          {v.why && <p className="text-slate-200 max-w-[760px]">{v.why}</p>}
          {v.tips && <p className="text-slate-400 max-w-[760px]">Angle: {v.tips}</p>}
          {!!v.hooks?.length && <div className="flex flex-col gap-0.5"><span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Opening lines</span>{v.hooks.map(h => <span key={h} className="text-slate-300">“{h}”</span>)}</div>}
          {!!v.moments?.length && (
            <div className="flex flex-col gap-1">
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Worth debunking — click a time to watch it</span>
              {v.moments.map((m, i) => (
                <div key={i} className="flex gap-2 rounded border border-slate-800 p-1.5">
                  <button onClick={() => onSeek(secs(m.t))} className="shrink-0 tabular-nums text-sky-300 hover:text-sky-200">{m.t}</button>
                  <div className="flex flex-col"><span className="text-slate-100">“{m.quote}”</span><span className="text-slate-400">{m.why}</span></div>
                </div>
              ))}
            </div>
          )}
        </>}
        <span className="flex items-center gap-2"><button disabled={scoring} onClick={() => void rescore()} className={`${btn} border-slate-600 text-slate-300`}>{scoring ? 'Scoring…' : v ? 'Score again' : 'Score it'}</button>
          <Est parts={[['virality', 1]]} /></span>
      </div>
      <div className="flex flex-col gap-2 rounded border border-slate-800 p-3 self-start">
        <h3 className="text-[13px] font-semibold text-slate-100">🎯 Debunk</h3>
        <p className="text-[11px] text-slate-400">Claude fact-checks the video (reused if it was done before), writes the ONE report in the video&apos;s language, picks the strongest points and saves a draft. Nothing is voiced, drawn or rendered until the wizard.</p>
        <span className="text-[11px] text-slate-400">Instruction (optional)</span>
        <textarea value={note} onChange={e => setNote(e.target.value)} rows={3} placeholder="e.g. focus on the health claims; the speaker is Chef Nalan"
          className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
        <label className="flex items-center gap-2 text-[11px] text-slate-400">Points Claude picks
          <select value={count} onChange={e => setCount(Number(e.target.value))} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-[12px]">
            <option value={0}>auto (5 for a long video, 3 for a reel)</option>{[3, 4, 5].map(n => <option key={n} value={n}>{n}</option>)}
          </select></label>
        <button disabled={!!p.job} onClick={() => void debunk()} className={`${btn} border-blue-500 bg-blue-600 hover:bg-blue-500 text-white`}>🎯 Debunk</button>
        <Est parts={[...(p.analysis ? [] : [['factcheck', 1] as ['factcheck', number]]), ['report', 1], ['rank', 1]]}
          note={p.analysis ? 'The fact-check is reused; Claude writes the report and picks the points.' : 'Claude fact-checks, writes the report and picks the points.'} />
        <JobLine p={p} />
        {p.reports.length > 0 && <button onClick={() => window.dispatchEvent(new CustomEvent('sb-tab', { detail: 'debunk' }))} className="text-[11px] text-sky-300 hover:text-sky-200 self-start">It has {p.reports.length} report{p.reports.length === 1 ? '' : 's'} — open the Debunk tab</button>}
      </div>
    </div>
  );
}

// ── 4 Debunk: the report, points picked into drafts (one video or a series), and the drafts of this video ──
export function DebunkTab({ p, onOpenDraft, onPreview }: { p: Pipeline; onOpenDraft: (planId: number) => void; onPreview: (url: string) => void }) {
  const [runId, setRunId] = useState<number | null>(p.reports[0]?.id ?? null);
  useEffect(() => { if (!runId || !p.reports.some(r => r.id === runId)) setRunId(p.reports[0]?.id ?? null); }, [p.reports]); // eslint-disable-line react-hooks/exhaustive-deps
  const [item, setItem] = useState<string | null>(null);
  const [lang, setLang] = useState<ShortLang>('English');
  const [collect, setCollect] = useState<string[]>([]);
  const [episodes, setEpisodes] = useState(1);
  const [request, setRequest] = useState('');
  const [writing, setWriting] = useState(false);
  const rep = p.reports.find(r => r.id === runId);
  useEffect(() => { setLang(rep?.language === 'Malayalam' ? 'Malayalam' : 'English'); setCollect([]); setItem(null); }, [runId]); // eslint-disable-line react-hooks/exhaustive-deps
  const select = (ids: string[]) => {
    setCollect(ids);
    document.querySelectorAll('iframe').forEach(f => f.contentWindow?.postMessage({ type: 'slidebook-report-select', items: ids }, '*'));
    if (runId) void api(`/api/runs/${runId}/selection`, { method: 'PUT', json: { items: ids } }).catch(() => {});
  };
  // One point from the report page: a draft of it (no thumbnail dialog — the wizard owns thumbnails, 2026-12-03).
  const draftOne = async (rid: number, iid: string, l: ShortLang, force: boolean) => {
    if (force && !await askConfirm('Start this point over?', 'Its draft is made again and any render of it is deleted from disk.', { label: 'Start over', danger: true })) return;
    const r = await attempt(api<{ planId: number; made: boolean }>(`/api/runs/${rid}/items/${iid}/short`, { method: 'POST', json: { lang: l, force } }), 'Draft');
    if (r) { notify(r.made ? 'Drafted — open it in the wizard.' : 'That point already has a draft.'); onOpenDraft(r.planId); }
  };
  useEffect(() => {
    const onMsg = (e: MessageEvent) => {
      const d = e.data || {};
      if (d.type === 'slidebook-report-item') { setItem(String(d.itemId)); if (d.lang === 'English' || d.lang === 'Malayalam') setLang(d.lang); }
      if (d.type === 'slidebook-report-selection' && Array.isArray(d.items)) setCollect(d.items.map(String));
      if (d.type === 'slidebook-preview-short') onPreview(String(d.url));
      if (d.type === 'slidebook-open-draft' && d.planId) onOpenDraft(Number(d.planId));
      if (d.type === 'slidebook-make-short' && (d.lang === 'English' || d.lang === 'Malayalam')) void draftOne(Number(d.runId), String(d.itemId), d.lang, !!d.force);
    };
    window.addEventListener('message', onMsg);
    return () => window.removeEventListener('message', onMsg);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const draftCollection = async (l: ShortLang) => {
    if (!runId || !collect.length) return;
    const points = collect.filter(x => !x.startsWith('x'));
    if (episodes > 1) {
      const n = Math.min(episodes, points.length);
      const parts = Array.from({ length: n }, (_, k) => points.slice(Math.round(k * points.length / n), Math.round((k + 1) * points.length / n)));
      const r = await attempt(api<{ shorts: Array<{ planId: number }> }>(`/api/runs/${runId}/shorts/debunk`, { method: 'POST', json: { ids: points, parts, lang: l } }), 'Draft the series');
      if (r) { notify(`Drafted a series of ${n} episodes — one title and one thumbnail design for the set.`); select([]); onOpenDraft(r.shorts[0].planId); }
      return;
    }
    const r = await attempt(api<{ planId: number }>(`/api/runs/${runId}/items/${collect.join('+')}/short`, { method: 'POST', json: { lang: l } }), 'Draft');
    if (r) { notify('Drafted — open it in the wizard.'); onOpenDraft(r.planId); }
  };
  const writeReport = async () => {
    if (!p.record) return;
    setWriting(true);
    const r = await attempt(api<{ runId: number }>(`/api/records/${p.record.id}/report`, { method: 'POST', json: { request } }), 'Write the report');
    setWriting(false);
    if (r) { setRequest(''); setRunId(r.runId); notify('Report written.'); }
  };
  if (!p.reports.length) return (
    <div className="m-auto max-w-[520px] p-4 text-[12px] text-slate-400 flex flex-col gap-2">
      <p>No report yet. Press <b>🎯 Debunk</b> on the Virality tab: Claude fact-checks the video, writes the report in its own language and drafts the strongest points.</p>
      <button onClick={() => window.dispatchEvent(new CustomEvent('sb-tab', { detail: 'virality' }))} className={`${btn} self-start border-blue-500 text-blue-100`}>Go to Virality</button>
    </div>
  );
  return (
    <div className="h-full min-h-0 grid grid-cols-[260px_minmax(0,1fr)_360px]">
      <aside className="min-h-0 overflow-auto border-r border-slate-800 p-2 flex flex-col gap-3 text-[12px]">
        <section className="flex flex-col gap-1">
          <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Reports</h4>
          {p.reports.map(r => (
            <button key={r.id} onClick={() => setRunId(r.id)} className={`text-left px-2 py-1 rounded border ${r.id === runId ? 'border-amber-400 text-amber-100' : 'border-slate-800 text-slate-300 hover:border-slate-600'}`}>
              <span className="block truncate">{r.title || `Report v${r.version}`}</span>
              <span className="text-[10px] text-slate-500">{r.language === 'Malayalam' ? 'മലയാളം' : r.language} · v{r.version} · {new Date(r.at * 1000).toLocaleDateString()}</span>
            </button>
          ))}
          {rep && <button onClick={() => void attempt(api(`/api/runs/${rep.id}/telegram`, { method: 'POST' }), 'Send').then(x => x && notify('Sent to Telegram as a PDF'))}
            className="self-start text-[11px] text-sky-300 hover:text-sky-200">Send this report to Telegram as a PDF</button>}
          <textarea value={request} onChange={e => setRequest(e.target.value)} rows={3} placeholder="A new report: how should it be made? Empty = your saved preferences. In the video's language."
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[11px]" />
          <span className="flex items-center gap-2"><button disabled={writing} onClick={() => void writeReport()} className={`${btn} border-slate-600 text-slate-200`}>{writing ? 'Claude is writing… (3–6 min)' : 'Write a new report'}</button><Est parts={[['report', 1]]} /></span>
        </section>
        <CostBox videoId={p.videoId} compact />
        <section className="flex flex-col gap-1">
          <h4 className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Drafts of this video</h4>
          {p.drafts.length === 0 && <span className="text-[11px] text-slate-500">None yet. Tick points on the report and draft them below it.</span>}
          {p.drafts.map(d => (
            <button key={d.planId} onClick={() => onOpenDraft(d.planId)} className="text-left px-2 py-1 rounded border border-slate-800 hover:border-slate-600">
              <span className="block truncate text-slate-200">{d.series ? `${d.series.title || 'Series'} · Ep ${d.series.n}/${d.series.of}` : d.title || 'Draft'}</span>
              <span className={`text-[10px] ${d.state === 'failed' ? 'text-rose-300' : d.rendered ? 'text-emerald-300' : 'text-slate-500'}`}>
                {d.sid ? `S${d.sid} · ` : ''}{d.points} point{d.points === 1 ? '' : 's'} · {d.state === 'draft' ? 'not rendered' : d.state}</span>
            </button>
          ))}
        </section>
      </aside>
      <div className="relative min-h-0 flex flex-col">
        <div className="relative flex-1 min-h-0">{runId && <ReportView runId={runId} />}</div>
        {runId && collect.length > 0 && (
          <div className="flex items-stretch border-t border-slate-800">
            <div className="flex-1 min-w-0"><ClipTray runId={runId} order={collect} onOrder={select} onRender={l => void draftCollection(l)} /></div>
            <div className="w-[150px] shrink-0 p-2 flex flex-col gap-1 border-l border-slate-800 text-[11px]">
              <span className="text-slate-400">Make it</span>
              <select value={episodes} onChange={e => setEpisodes(Number(e.target.value))} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
                <option value={1}>one video</option>{[2, 3, 4].map(n => <option key={n} value={n}>a series of {n}</option>)}
              </select>
              <span className="text-[10px] text-slate-500">A video runs as long as its content, 6–15 minutes; a series shares one title and one thumbnail design.</span>
            </div>
          </div>
        )}
      </div>
      <div className="min-h-0 border-l border-slate-800">
        <ShortDefaultsPanel runId={runId} itemId={item} lang={lang} onLang={setLang} onPreview={onPreview}
          locked={collect.length > 0} onMake={(iid, l, force) => runId && void draftOne(runId, iid, l, force)} />
      </div>
    </div>
  );
}
