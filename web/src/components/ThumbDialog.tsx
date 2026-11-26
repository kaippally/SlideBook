import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, attempt, notify } from './Dialog';

// The thumbnail generator. Gemini drafts a prompt (the idea, how to show it, vertical, dramatic light in the video's
// colours, a title with the names of the people shown), the operator edits it, picks photos from the report's own
// frames (each named, correctable) and has Gemini draw it. Everything autosaves. Used in the dialog that opens before
// a report short is rendered (the thumbnail opens the short for 3 s) and in the Videos window's Shorts panel.

export interface MakeRequest { runId: number; itemId: string; lang: 'English' | 'Malayalam'; force: boolean }
interface Who { name: string; look?: string; byHand?: boolean }
interface ThumbState { lang: string; prompt: string; picks: string[]; url: string; refs: string[]; names: string[]; people: Record<string, Who>; stale: boolean }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

export function ThumbEditor({ runId, itemId, lang, compact, onState }: {
  runId: number; itemId: string; lang: 'English' | 'Malayalam'; compact?: boolean;
  /** Told whenever the thumbnail or the busy state changes. */
  onState?: (s: { url: string; busy: boolean }) => void;
}) {
  const base = `/api/runs/${runId}/items/${itemId}/thumb`;
  const [st, setSt] = useState<ThumbState | null>(null);
  const [prompt, setPrompt] = useState('');
  const [picks, setPicks] = useState<string[]>([]);
  const [people, setPeople] = useState<Record<string, Who>>({});
  const [draftedFor, setDraftedFor] = useState('');
  const [drafting, setDrafting] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [saved, setSaved] = useState<'' | 'saving' | 'saved'>('');

  const cast = (ps: string[], who: Record<string, Who>) => JSON.stringify(ps.map(u => [u, who[u]?.name ?? '?']));
  const take = (r: ThumbState, drafted: boolean) => {
    setSt(r); setPrompt(r.prompt); setPicks(r.picks); setPeople(p => ({ ...p, ...r.people }));
    if (drafted || !r.stale) setDraftedFor(cast(r.picks, r.people));
  };
  useEffect(() => { onState?.({ url: st?.url ?? '', busy: drafting || drawing }); }, [st?.url, drafting, drawing]); // eslint-disable-line react-hooks/exhaustive-deps

  // A newly picked photo: ask who it shows (Gemini's guess, kept per photo; a name set by hand wins).
  const toggle = (u: string) => {
    if (picks.includes(u)) { setPicks(picks.filter(x => x !== u)); return; }
    if (picks.length >= 6) return;
    setPicks([...picks, u]);
    if (!people[u]) void api<Who>(`/api/runs/${runId}/who?url=${encodeURIComponent(u)}`).then(w => setPeople(p => ({ ...p, [u]: w }))).catch(() => {});
  };
  const rename = async (u: string, name: string) => {
    const w = await attempt(api<Who>(`/api/runs/${runId}/who`, { method: 'PUT', json: { url: u, name } }), 'Name');
    if (w) setPeople(p => ({ ...p, [u]: w }));
  };

  const draft = async (photos?: string[]) => {
    setDrafting(true);
    const r = await attempt(api<ThumbState>(`${base}/draft`, { method: 'POST', json: { lang, picks: photos ?? (picks.length ? picks : undefined) } }), 'Draft the prompt');
    setDrafting(false);
    if (r) take(r, true);
  };

  useEffect(() => {
    setSt(null);
    void api<ThumbState>(`${base}?lang=${lang}`).then(r => {
      take(r, false);
      if (!r.prompt) void draft(r.picks);
    }).catch(e => notify(String(e.message || e), 'error'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, lang]);

  // Every edit to the prompt and every photo picked is saved a moment later: closing, a crash or a power cut never
  // loses the work, and it is all here again the next time these points are opened.
  useEffect(() => {
    if (!st || drafting) return;
    if (prompt === st.prompt && JSON.stringify(picks) === JSON.stringify(st.picks)) return;
    setSaved('saving');
    const t = window.setTimeout(() => {
      void api<ThumbState>(base, { method: 'PUT', json: { lang, prompt, picks } })
        .then(r => { setSt(s => (s ? { ...s, prompt: r.prompt, picks: r.picks } : r)); setSaved('saved'); })
        .catch(() => setSaved(''));
    }, 700);
    return () => window.clearTimeout(t);
  }, [prompt, picks, st, drafting, base, lang]);

  const generate = async () => {
    setDrawing(true);
    const r = await attempt(api<ThumbState>(base, { method: 'POST', json: { lang, prompt, picks } }), 'Thumbnail');
    setDrawing(false);
    if (r) setSt(s => ({ ...(s ?? r), url: r.url }));
  };

  if (!st) return <p className="text-slate-500 text-[11px]">Loading…</p>;
  const busy = drafting || drawing;
  const stale = !!prompt && !!draftedFor && draftedFor !== cast(picks, people);
  const names = [...new Set([...st.names, ...picks.map(u => people[u]?.name).filter((n): n is string => !!n && n !== 'unknown')])];
  const preview = (
    <div className={`${compact ? 'w-[110px]' : 'w-[230px]'} shrink-0 flex flex-col gap-1`}>
      {!compact && <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Thumbnail</span>}
      <div className="w-full aspect-[9/16] rounded border border-slate-700 bg-black grid place-items-center overflow-hidden">
        {drawing ? <span className="text-[11px] text-sky-300 animate-pulse">Drawing…</span>
          : st.url ? <a href={st.url} target="_blank" rel="noreferrer"><img src={st.url} alt="" className="w-full h-full object-cover" /></a>
          : <span className="px-2 text-center text-[10px] text-slate-500">Not made yet</span>}
      </div>
    </div>
  );
  return (
    <div className={`flex ${compact ? 'gap-2' : 'gap-4'}`}>
      <div className="flex-1 min-w-0 flex flex-col gap-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Photos sent to Gemini <span className="normal-case font-normal text-slate-500">· up to 6 · check who each shows · {picks.length} picked</span></span>
        <div className="flex gap-1.5 overflow-x-auto pb-1">
          {[...new Set([...picks, ...st.refs])].map(u => {
            const on = picks.includes(u);
            const w = people[u];
            return (
              <div key={u} className={`shrink-0 flex flex-col gap-0.5 ${compact ? 'w-[84px]' : 'w-[112px]'}`}>
                <button onClick={() => toggle(u)} className={`relative rounded overflow-hidden border-2 ${on ? 'border-amber-400' : 'border-transparent hover:border-slate-500'}`}>
                  <img src={u} alt="" className={`${compact ? 'h-12' : 'h-16'} w-full object-cover block`} />
                  {on && <span className="absolute top-0.5 left-0.5 min-w-[16px] h-4 px-1 rounded-full bg-amber-400 text-[10px] font-bold text-black grid place-items-center">{picks.indexOf(u) + 1}</span>}
                </button>
                {on && (w
                  ? <select value={w.name} onChange={e => void rename(u, e.target.value)} title={w.look || ''}
                      className={`w-full bg-[#0d1117] border rounded px-1 py-0.5 text-[10px] ${w.byHand ? 'border-amber-600 text-amber-100' : 'border-slate-700 text-slate-200'}`}>
                      {[...new Set([...names, w.name, 'unknown'])].map(n => <option key={n} value={n}>{n}</option>)}
                    </select>
                  : <span className="text-[10px] text-sky-300 animate-pulse">Who is this…</span>)}
              </div>
            );
          })}
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Prompt</span>
          {saved && <span className="text-[10px] text-slate-500">{saved === 'saving' ? 'Saving…' : 'Saved'}</span>}
          <button className={`${btn} ml-auto ${stale ? 'border-amber-500 text-amber-100' : 'border-slate-700 text-slate-300'} hover:border-slate-500`} disabled={busy || !picks.length} onClick={() => void draft()}>{drafting ? 'Gemini is writing…' : 'Redraft with Gemini'}</button>
        </div>
        {stale && <span className="text-[10px] text-amber-300">The photos or names changed since this was written: redraft so everyone is in it.</span>}
        <textarea value={prompt} onChange={e => setPrompt(e.target.value)} rows={compact ? 7 : 11} className={field} disabled={drafting}
          placeholder={drafting ? 'Gemini is writing the prompt…' : 'What the idea is, how to show it, vertical, dramatic light, a title with the names'} />
        <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100 hover:bg-fuchsia-500/15 font-semibold`} disabled={busy || !prompt.trim() || !picks.length} onClick={() => void generate()}>
          {drawing ? 'Gemini is drawing…' : st.url ? 'Generate again with Gemini' : 'Generate thumbnail with Gemini'}
        </button>
      </div>
      {preview}
    </div>
  );
}

export function ThumbDialog({ req, onClose, onStarted }: { req: MakeRequest; onClose: () => void; onStarted: () => void }) {
  const [state, setState] = useState({ url: '', busy: false });
  const [starting, setStarting] = useState(false);
  const start = async () => {
    if (starting) return;
    setStarting(true);
    const r = await attempt(api<{ made: boolean }>(`/api/runs/${req.runId}/items/${req.itemId}/short`, { method: 'POST', json: { lang: req.lang, force: req.force } }), 'Make short');
    setStarting(false);
    if (r) { notify(r.made ? 'Queued: the short is being made' : 'This point already has a short (Remake makes a new one)'); onStarted(); onClose(); }
  };
  const parts = req.itemId.split('+');
  const points = parts.filter(x => !x.startsWith('v:')).length;
  return (
    <Dialog title={`Thumbnail · ${req.lang === 'Malayalam' ? 'മലയാളം' : 'English'} short${parts.length > 1 ? ` · ${points} points${parts.length > points ? ` + ${parts.length - points} videos` : ''}` : ''}`}
      onClose={onClose} onAccept={state.busy || starting ? undefined : () => void start()}
      acceptLabel={state.url ? 'Start render' : 'Start render without a thumbnail'} width="w-[900px]">
      <ThumbEditor runId={req.runId} itemId={req.itemId} lang={req.lang} onState={setState} />
      <p className="mt-2 text-[11px] text-slate-500">Each photo goes to Gemini labelled with its name. The thumbnail opens the short for its first 3 seconds and is embedded as its cover; the Kaipps Cafe logo is laid over the whole short at 20%.</p>
    </Dialog>
  );
}
