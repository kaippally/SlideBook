import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, askConfirm, attempt } from './Dialog';
import { TAKES_CHANNEL, openPrompter } from './Prompter';

// A point's camera take (BUG-2098): Record video opens the teleprompter for this point; the take it records stays
// listed here — its state, the subtitled copy, the SRT — and opens in a player.

interface Take { video?: string; subbed?: string; srt?: string; dur?: number; state: string; error?: string; at?: number; source?: string }
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
const LABEL: Record<string, string> = { saving: 'Saving the take…', transcribing: 'Transcribing the take…', subtitling: 'Burning in the subtitles…' };

export function TakeRecorder({ base, itemId, n, dirty, save }: { base: string; itemId: string; n: number; dirty: boolean; save: () => Promise<unknown> }) {
  const [take, setTake] = useState<Take | null>(null);
  const [rec, setRec] = useState(false);
  const [open, setOpen] = useState(false);
  const load = useCallback(() => {
    void api<{ takes: Record<string, Take>; recording: { itemId: string } | null }>(`${base}/takes`)
      .then(t => { setTake(t.takes[itemId] ?? null); setRec(t.recording?.itemId === itemId); }).catch(() => {});
  }, [base, itemId]);
  useEffect(load, [load]);
  useEffect(() => {
    const ch = new BroadcastChannel(TAKES_CHANNEL);
    ch.onmessage = e => { if (e.data === itemId) load(); };
    return () => ch.close();
  }, [itemId, load]);
  const working = !!take && take.state in LABEL;
  useEffect(() => {
    if (!working) return;
    const t = window.setInterval(load, 3000);
    return () => window.clearInterval(t);
  }, [working, load]);

  const record = async () => {
    if (dirty && !(await save())) return;
    if (take && !rec && !(await askConfirm('Record a new take?', 'This point already has a take. A new recording replaces it.', { label: 'Record again' }))) return;
    openPrompter(base, itemId, n + 1);
  };
  const remove = async () => {
    if (!(await askConfirm('Delete the take?', 'The take, its subtitled copy and the SRT are deleted. The original OBS file stays where OBS saved it.', { label: 'Delete', danger: true }))) return;
    if (await attempt(api(`${base}/takes`, { method: 'DELETE', json: { itemId } }), 'Delete the take')) { setOpen(false); load(); }
  };
  const redo = async () => {
    if (await attempt(api(`${base}/takes/subtitle`, { method: 'POST', json: { itemId } }), 'Subtitles')) load();
  };
  const play = take?.subbed || take?.video;
  return <>
    <button className={`${btn} ${rec ? 'border-red-500 bg-red-800 text-white' : 'border-red-700 text-red-100'}`} onClick={() => void record()}
      title="Opens the teleprompter for this point: it follows your voice, counts down 3-2-1 and has OBS record the take, which is attached here">
      {rec ? '● Recording…' : dirty ? '● Save & record video' : '● Record video'}</button>
    {take && (
      <button className={`${btn} ${take.state === 'error' ? 'border-rose-700 text-rose-200' : working ? 'border-amber-700 text-amber-200' : 'border-emerald-700 text-emerald-200'}`}
        onClick={() => setOpen(true)} title={take.error || 'Open the take'}>
        {take.state === 'error' ? '⚠ Take' : working ? `⏳ ${LABEL[take.state]}` : `▶ Take${take.dur ? ` ${Math.round(take.dur)} s` : ''}`}</button>
    )}
    {open && take && (
      <Dialog title={`Point ${n + 1} — camera take`} onClose={() => setOpen(false)} width="w-[760px]">
        <div className="flex flex-col gap-2">
          {play ? <video key={play} src={play} controls className="w-full max-h-[60vh] bg-black rounded" /> : <p className="text-slate-500">The take is still being copied in.</p>}
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className={take.state === 'error' ? 'text-rose-300' : working ? 'text-amber-300' : 'text-emerald-300'}>
              {take.state === 'error' ? `⚠ ${take.error}` : working ? LABEL[take.state] : take.subbed ? '✓ Subtitles burned in' : 'No subtitles yet'}</span>
            {take.video && <a href={take.video} download className="text-sky-300 underline">Original take</a>}
            {take.subbed && <a href={take.subbed} download className="text-sky-300 underline">Subtitled copy</a>}
            {take.srt && <a href={take.srt} download className="text-sky-300 underline">SRT</a>}
            <span className="text-slate-500 truncate max-w-[300px]" title={take.source}>OBS file: {take.source}</span>
            <button className={`${btn} ml-auto border-slate-700 text-slate-200`} disabled={working || !take.video} onClick={() => void redo()}>Redo subtitles</button>
            <button className={`${btn} border-rose-700 text-rose-200`} onClick={() => void remove()}>Delete</button>
          </div>
        </div>
      </Dialog>
    )}
  </>;
}
