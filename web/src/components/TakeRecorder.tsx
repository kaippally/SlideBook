import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, askConfirm, attempt } from './Dialog';
import { openPrompter } from '../lib/prompter';

// A point's camera take (BUG-2098, BUG-2099). Record video opens the teleprompter; Stop saves the take and a 540p cache.
// The review screen: Review has Gemini cut out fillers, false starts and repeats and pick the best attempt of each line;
// the picks are checkboxes, Play edit plays the cache jumping over what is dropped (no render), Approve cuts the final
// edit from the original with subtitles and an SRT. A line never said well asks for the point to be recorded again.

export interface Clip { id: number; a: number; b: number; text: string; kind: string; keep: boolean; reason: string; sentences: number[]; script?: string; w0?: number; w1?: number }
export interface Verdict { retake: boolean; missing: number[]; lines: string[]; notes: string }
export interface Take {
  state: string; error?: string; source?: string; video?: string; proxy?: string; dur?: number; clips?: Clip[]; segs?: [number, number][];
  verdict?: Verdict; edit?: string; editDur?: number; subbed?: string; srt?: string; approved?: [number, number][]; heard?: boolean; use?: boolean;
}
export const TAKE_LABEL: Record<string, string> = { saving: 'Saving the take', caching: 'Making the review cache', reviewing: 'Gemini is reviewing',
  editing: 'Cutting the edit', hearing: 'Hearing the edit for the subtitles', subtitling: 'Burning in subtitles' };
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
const KIND: Record<string, string> = { script: 'text-emerald-300', filler: 'text-slate-500', aside: 'text-slate-500' };
const kindLabel = (c: Clip) => c.kind !== 'script' ? c.kind : `line ${c.sentences.join(', ')}`;
// The clip's words in the script's spelling; the part a later reading replaced, or a doubled opening, dimmed.
function ClipWords({ c }: { c: Clip }) {
  const ws = (c.script || c.text || '—').split(' ');
  const a = c.w0 ?? 0, b = c.w1 ?? ws.length;
  return <span className="text-slate-100">
    {a > 0 && <span className="text-slate-600 line-through">{ws.slice(0, a).join(' ')} </span>}
    {ws.slice(a, b).join(' ')}
    {b < ws.length && <span className="text-slate-600 line-through"> {ws.slice(b).join(' ')}</span>}
  </span>;
}
const secs = (t: number) => `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, '0')}`;
const same = (x?: [number, number][], y?: [number, number][]) => JSON.stringify(x ?? []) === JSON.stringify(y ?? []);

// The teleprompter is an Edge window and the wizard may be in another browser, so they share nothing but the server:
// a take is re-read every 2 s while it is being worked on, recorded, or its teleprompter is open.
export function useTake(base: string, itemId: string, watch = false, onError?: (msg: string) => void) {
  const [take, setTake] = useState<Take | null>(null);
  const [rec, setRec] = useState(false);
  const load = useCallback(() => {
    void api<{ takes: Record<string, Take>; recording: { itemId: string } | null }>(`${base}/takes`)
      .then(t => { setTake(t.takes[itemId] ?? null); setRec(t.recording?.itemId === itemId); }).catch(() => {});
  }, [base, itemId]);
  useEffect(load, [load]);
  const working = !!take && take.state in TAKE_LABEL;
  useEffect(() => {
    if (!working && !rec && !watch) return;
    const t = window.setInterval(load, 2000);
    return () => window.clearInterval(t);
  }, [working, rec, watch, load]);
  const call = async (path: string, what: string, json: unknown, method = 'POST') => {
    const p = api(`${base}/takes${path}`, { method, json });
    const r = onError ? await p.catch((e: Error) => { onError(`${what}: ${e.message ?? e}`); return undefined; }) : await attempt(p, what);
    if (r) load();
    return r;
  };
  return { take, rec, working, load, call };
}

export function TakeRecorder({ base, itemId, n, dirty, save }: { base: string; itemId: string; n: number; dirty: boolean; save: () => Promise<unknown> }) {
  const [watch, setWatch] = useState(0);
  const { take, rec, working, load, call } = useTake(base, itemId, watch > Date.now());
  const [open, setOpen] = useState<false | 'take' | 'preview'>(false);
  const record = async () => {
    if (dirty && !(await save())) return;
    if (take && !rec && !(await askConfirm('Record a new take?', 'This point already has a take. A new recording replaces it.', { label: 'Record again' }))) return;
    if (await attempt(openPrompter(base, itemId, n + 1), 'Teleprompter')) setWatch(Date.now() + 30 * 60_000);
  };
  const chip = !take ? null
    : take.state === 'error' ? ['⚠ Take', 'border-rose-700 text-rose-200']
    : working ? [`⏳ ${TAKE_LABEL[take.state]}…`, 'border-amber-700 text-amber-200']
    : take.verdict?.retake ? ['⚠ Re-record suggested', 'border-rose-700 text-rose-200']
    : take.state === 'done' ? [`✓ Take ${Math.round(take.editDur ?? 0)} s`, 'border-emerald-700 text-emerald-200']
    : take.state === 'reviewed' ? [`▶ Take — cut to ${Math.round((take.segs ?? []).reduce((s, [a, b]) => s + b - a, 0))} s, approve it`, 'border-sky-700 text-sky-200']
    : [`▶ Take ${Math.round(take.dur ?? 0)} s`, 'border-slate-600 text-slate-200'];
  return <>
    <button className={`${btn} ${rec ? 'border-red-500 bg-red-800 text-white' : 'border-red-700 text-red-100'}`} onClick={() => void record()}
      title="Opens the teleprompter for this point: it follows your voice, counts down 3-2-1 and has OBS record the take, which is attached here">
      {rec ? '● Recording…' : dirty ? '● Save & record video' : '● Record video'}</button>
    {chip && <button className={`${btn} ${chip[1]}`} onClick={() => setOpen('take')} title={take?.error || 'Open the take'}>{chip[0]}</button>}
    {take?.video && (
      <button className={`${btn} border-sky-700 text-sky-100`} disabled={working} onClick={() => void call('/review', 'Autocut', { itemId })}
        title="Cuts the take: the last attempt at each line stays, every earlier attempt, filler and aside goes">
        {take.state === 'reviewing' || take.state === 'caching' ? '✂ Cutting…' : take.segs?.length ? '✂ Autocut again' : '✂ Autocut'}</button>
    )}
    {!!take?.segs?.length && take.state !== 'reviewing' && (
      <button className={`${btn} border-amber-600 text-amber-100`} onClick={() => setOpen('preview')} title="Plays the cut, jumping over what was dropped — nothing is rendered">
        ▶ Preview</button>
    )}
    {take && (
      <label className={`flex items-center gap-1 text-[11px] ${take.use ? 'text-amber-200' : 'text-slate-400'}`}
        title={take.subbed ? 'Ticked: the short plays your recorded, subtitled take for this point. Unticked: the card with the AI voice.' : 'Approve the take first — the short uses its final, subtitled cut'}>
        <input type="checkbox" checked={!!take.use} disabled={working || !take.subbed}
          onChange={e => void call('/use', e.target.checked ? 'Use the recorded clip' : 'Use the AI voice', { itemId, use: e.target.checked }, 'PUT')} />
        {take.use ? 'Recorded clip' : 'AI voice'} <span className="text-slate-500">(tick = recorded clip)</span>
      </label>
    )}
    {open && take && <TakeReview take={take} n={n} working={working} call={call} onRecord={() => { setOpen(false); void record(); }}
      onClose={() => { setOpen(false); load(); }} itemId={itemId} autoplay={open === 'preview'} />}
  </>;
}

function TakeReview({ take, n, working, call, onRecord, onClose, itemId, autoplay }: {
  take: Take; n: number; working: boolean; itemId: string; onRecord: () => void; onClose: () => void; autoplay: boolean;
  call: (path: string, what: string, json: unknown, method?: string) => Promise<unknown>;
}) {
  const [mode, setMode] = useState<'edit' | 'whole' | 'final'>(autoplay ? 'edit' : take.state === 'done' ? 'final' : take.segs?.length ? 'edit' : 'whole');
  const vref = useRef<HTMLVideoElement>(null);
  const segs = take.segs ?? [];
  // Play edit: the cache plays with a jump over every dropped stretch — the edit as it will be, before any render.
  useEffect(() => {
    if (mode !== 'edit') return;
    let raf = 0;
    const tick = () => {
      const v = vref.current;
      if (v && !v.paused && segs.length) {
        const t = v.currentTime;
        if (!segs.some(([a, b]) => t >= a - 0.05 && t < b)) {
          const next = segs.find(([a]) => a > t - 0.05);
          if (next) v.currentTime = next[0]; else v.pause();
        }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [mode, segs]);
  const src = mode === 'final' ? take.subbed : take.proxy ?? take.video;
  const seek = (t: number) => { const v = vref.current; if (v) { v.currentTime = t; void v.play(); } };
  const keep = (c: Clip, on: boolean) => void call('/keep', 'Keep', { itemId, keep: { [c.id]: on } }, 'PUT');
  const remove = async () => {
    if (!(await askConfirm('Delete the take?', 'The take, its cache, the edit and the SRT are deleted. The original OBS file stays where OBS saved it.', { label: 'Delete', danger: true }))) return;
    if (await call('', 'Delete the take', { itemId }, 'DELETE')) onClose();
  };
  const v = take.verdict;
  const kept = segs.reduce((s, [a, b]) => s + b - a, 0);
  const stale = take.state === 'done' && !same(take.segs, take.approved);
  return (
    <Dialog title={`Point ${n + 1} — camera take`} onClose={onClose} width="w-[980px]">
      <div className="flex flex-col gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5">
          {(['edit', 'whole', 'final'] as const).map(m => (
            <button key={m} disabled={m === 'edit' ? !segs.length : m === 'final' ? !take.subbed : !src}
              className={`${btn} ${mode === m ? 'border-amber-500 text-amber-100' : 'border-slate-700 text-slate-300'}`} onClick={() => setMode(m)}>
              {m === 'edit' ? `▶ Play edit${segs.length ? ` (${Math.round(kept)} s)` : ''}` : m === 'whole' ? `Whole take (${Math.round(take.dur ?? 0)} s)` : '✓ Final, subtitled'}</button>
          ))}
          <span className={`ml-2 ${take.state === 'error' ? 'text-rose-300' : working ? 'text-amber-300' : 'text-slate-400'}`}>
            {take.state === 'error' ? `⚠ ${take.error}` : working ? `⏳ ${TAKE_LABEL[take.state]}…` : take.state === 'done' ? (stale ? 'Picks changed since the final cut — approve again' : take.heard === false ? '✓ Approved — subtitles from the script (hearing the edit failed)' : '✓ Approved and rendered') : ''}</span>
          <span className="ml-auto flex gap-1.5">
            <button className={`${btn} border-sky-700 text-sky-100`} disabled={working || !take.proxy} onClick={() => void call('/review', 'Review', { itemId })}
              title="Gemini hears every clip against the script, drops fillers, false starts and repeats and picks the best attempt of each line">{take.clips ? 'Review again' : '◎ Review'}</button>
            <button className={`${btn} border-emerald-600 text-emerald-100`} disabled={working || !take.clips || (take.state === 'done' && !stale)}
              onClick={() => void call('/approve', 'Approve', { itemId })} title="Cuts the final edit from the full-quality take and burns in the subtitles">✓ Approve</button>
            <button className={`${btn} border-red-700 text-red-100`} onClick={onRecord}>● Record again</button>
            <button className={`${btn} border-rose-700 text-rose-200`} onClick={() => void remove()}>Delete</button>
          </span>
        </div>
        {src ? <video ref={vref} key={`${mode}:${src}`} src={src} controls autoPlay={autoplay && mode === 'edit'} className="w-full max-h-[45vh] bg-black rounded"
          onPlay={e => { if (mode === 'edit' && segs.length && !segs.some(([a, b]) => e.currentTarget.currentTime >= a && e.currentTarget.currentTime < b)) e.currentTarget.currentTime = segs.find(([a]) => a > e.currentTarget.currentTime)?.[0] ?? segs[0]![0]; }} />
          : <p className="text-slate-500">The take is still being saved.</p>}
        {v && (
          <div className={`rounded border p-2 ${v.retake ? 'border-rose-700 bg-rose-950/40' : 'border-emerald-800 bg-emerald-950/30'}`}>
            <div className={v.retake ? 'text-rose-200 font-semibold' : 'text-emerald-200 font-semibold'}>
              {v.retake ? '⚠ Re-record this point — not every line was said cleanly' : `✓ Usable — ${Math.round(kept)} s after the cuts`}</div>
            {v.notes && <p className="text-slate-300">{v.notes}</p>}
            {v.lines.length > 0 && <ul className="list-disc pl-5 text-rose-200">{v.lines.map((l, i) => <li key={i}>Line {v.missing[i]}: {l}</li>)}</ul>}
          </div>
        )}
        {take.clips && (
          <div className="max-h-[32vh] overflow-auto rounded border border-slate-800">
            {take.clips.map(c => (
              <div key={c.id} className={`grid grid-cols-[24px_90px_110px_1fr_180px] gap-2 items-center px-2 py-1 border-b border-slate-900 ${c.keep ? '' : 'opacity-50'}`}>
                <input type="checkbox" checked={c.keep} disabled={working} onChange={e => keep(c, e.target.checked)} title="Keep this clip in the edit" />
                <button className="text-left tabular-nums text-sky-300 hover:underline" onClick={() => { setMode('whole'); window.setTimeout(() => seek(c.a), 60); }}>{secs(c.a)}–{secs(c.b)}</button>
                <span className={KIND[c.kind] ?? 'text-slate-300'}>{kindLabel(c)}</span>
                <ClipWords c={c} />
                <span className="text-slate-500 truncate" title={c.reason}>{c.reason}</span>
              </div>
            ))}
          </div>
        )}
        <div className="flex flex-wrap gap-3 text-slate-400">
          {take.video && <a href={take.video} download className="text-sky-300 underline">Original take</a>}
          {take.subbed && <a href={take.subbed} download className="text-sky-300 underline">Final, subtitled</a>}
          {take.edit && <a href={take.edit} download className="text-sky-300 underline">Final, clean</a>}
          {take.srt && <a href={take.srt} download className="text-sky-300 underline">SRT</a>}
          <span className="truncate max-w-[420px]" title={take.source}>OBS file: {take.source}</span>
        </div>
      </div>
    </Dialog>
  );
}
