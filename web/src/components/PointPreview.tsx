import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, askConfirm, attempt, notify } from './Dialog';
import { TakeRecorder } from './TakeRecorder';

// One point rendered alone at 540x960 — its clips, card, pictures, map and (on the last point) the progress report,
// with its voice-over and no music, outro or watermark (BUG-2121). The real render reuses the voice it makes.
// `short`: the same point as a Short of its own — ElevenLabs voice, full size, watermark, ducked score into the outro,
// sent to Telegram when done (Nishad, 2026-12-05).

interface Preview { state: 'working' | 'done' | 'error'; step?: string; url?: string; at?: number; error?: string; dur?: number }
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

export function PointPreview({ base, itemId, n, dirty, save, short = false }: { base: string; itemId: string; n: number; dirty: boolean; save: () => Promise<unknown>; short?: boolean }) {
  const [pv, setPv] = useState<Preview | null>(null);
  const [open, setOpen] = useState(false);
  const path = `${base}/${short ? 'point-shorts' : 'previews'}`;
  const what = short ? 'Short' : 'Preview';
  const load = useCallback(() => {
    void api<Record<string, Preview>>(path).then(all => setPv(all[itemId] ?? null)).catch(() => {});
  }, [path, itemId]);
  useEffect(load, [load]);
  const working = pv?.state === 'working';
  useEffect(() => {
    if (!working) return;
    const t = window.setInterval(load, 2000);
    return () => window.clearInterval(t);
  }, [working, load]);
  const [wasWorking, setWasWorking] = useState(false);
  useEffect(() => {
    if (working) setWasWorking(true);
    else if (wasWorking && pv?.state === 'done') { setWasWorking(false); setOpen(true); }
    else if (wasWorking && pv?.state === 'error') { setWasWorking(false); notify(`${what} of point ${n + 1}: ${pv.error}`, 'error'); }
  }, [working, pv, wasWorking, n, what]);
  const make = async () => {
    if (dirty && !(await save())) return;
    if (short) {
      const pr = await attempt(api<{ usd: number }>(`${path}/${encodeURIComponent(itemId)}/price`), 'Price');
      if (!pr || !await askConfirm(`Make point ${n + 1} a Short?`, `Voices this point with ElevenLabs (about $${pr.usd.toFixed(2)}, free if this exact text was voiced before), renders it full size with the music and the outro, and sends it to Telegram.`, { label: 'Make the Short' })) return;
    }
    const all = await attempt(api<Record<string, Preview>>(path, { method: 'POST', json: { itemId } }), what);
    if (all) setPv(all[itemId] ?? null);
  };
  return <>
    <button className={`${btn} ${short ? 'border-fuchsia-600 text-fuchsia-100' : 'border-teal-600 text-teal-100'}`} disabled={working} onClick={() => void make()}
      title={short ? 'This point alone as a Short: the clip, the ElevenLabs narration with its visuals, then the outro; background music ducked under the voice, fading out into the outro (billed)'
        : 'Renders just this point, small and quick: the clips, the card, its pictures and map, the voice-over — no music. The real render reuses the voice.'}>
      {working ? `⏳ ${pv?.step ?? (short ? 'Making the Short' : 'Previewing')}…` : short ? (pv?.url ? '↻ Short again' : '🎬 Make a Short') : pv?.url ? '↻ Preview again' : '▶ Preview'}</button>
    {!working && pv?.url && (
      <button className={`${btn} ${short ? 'border-fuchsia-800 text-fuchsia-200' : 'border-teal-800 text-teal-200'}`} onClick={() => setOpen(true)} title={pv.at ? `Made ${new Date(pv.at * 1000).toLocaleString()}` : ''}>
        ▶ Watch{pv.dur ? ` ${Math.round(pv.dur)} s` : ''}</button>
    )}
    {open && pv?.url && (
      <Dialog title={`Point ${n + 1} — ${short ? 'Short' : 'preview'}`} onClose={() => setOpen(false)} width="w-auto">
        {/* Sized to the screen so the scrubber always shows under the picture (Nishad, 2026-12-04). */}
        <video src={`${pv.url}?v=${pv.at ?? 0}`} controls autoPlay className="block mx-auto h-[calc(90vh-140px)] w-auto aspect-[9/16] bg-black rounded" />
      </Dialog>
    )}
  </>;
}

// Point 0: the welcome the operator records on camera; played before the first clip once approved and ticked.
export function WelcomePoint({ base, body: b0, onSaved }: { base: string; heading?: string; body: string; onSaved: () => void }) {
  const [body, setBody] = useState(b0);
  useEffect(() => { setBody(b0); }, [b0]);
  const dirty = body !== b0;
  const save = async () => {
    const r = await attempt(api(`${base}/audio/script`, { method: 'PUT', json: { itemId: 'welcome', heading: '', body } }), 'Save the welcome');
    if (r) onSaved();
    return r;
  };
  return (
    <div className="rounded border border-slate-800 p-2 flex flex-col gap-1.5 text-[11px]">
      <span className="text-[12px] text-slate-200">Point 0 — Welcome</span>
      <span className="text-[10px] text-slate-500">Your own welcome on camera, played before the clip being reacted to. Write what the teleprompter shows, record it, approve the take and tick “Recorded clip”. Without a take the short starts with the first clip.</span>
      <textarea value={body} onChange={e => setBody(e.target.value)} rows={3} placeholder="What you will say"
        className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200" />
      <div className="flex gap-1.5 items-center">
        <button className={`${btn} border-slate-700 text-slate-200`} disabled={!dirty} onClick={() => void save()}>Save</button>
        <TakeRecorder base={base} itemId="welcome" n={-1} dirty={dirty} save={save} />
        {dirty && <span className="text-[10px] text-amber-300">not saved</span>}
      </div>
    </div>
  );
}
