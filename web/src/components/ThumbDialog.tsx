import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, attempt, notify } from './Dialog';

// Before a report short is rendered: Gemini drafts a thumbnail prompt (the idea, how to show it, vertical, dramatic
// light in the video's colours, a title with the speaker's name), the operator edits it, picks the speaker photo
// from the report's own frames and has Gemini draw it. The thumbnail opens the short for its first 3 s.

export interface MakeRequest { runId: number; itemId: string; lang: 'English' | 'Malayalam'; force: boolean }
interface ThumbState { lang: string; prompt: string; picks: string[]; url: string; refs: string[] }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

export function ThumbDialog({ req, onClose, onStarted }: { req: MakeRequest; onClose: () => void; onStarted: () => void }) {
  const base = `/api/runs/${req.runId}/items/${req.itemId}/thumb`;
  const [st, setSt] = useState<ThumbState | null>(null);
  const [prompt, setPrompt] = useState('');
  const [picks, setPicks] = useState<string[]>([]);
  const toggle = (u: string) => setPicks(cur => (cur.includes(u) ? cur.filter(x => x !== u) : cur.length >= 6 ? cur : [...cur, u]));
  const [drafting, setDrafting] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [starting, setStarting] = useState(false);

  const draft = async (photos?: string[]) => {
    setDrafting(true);
    const r = await attempt(api<ThumbState>(`${base}/draft`, { method: 'POST', json: { lang: req.lang, picks: photos ?? (picks.length ? picks : undefined) } }), 'Draft the prompt');
    setDrafting(false);
    if (r) { setSt(r); setPrompt(r.prompt); setPicks(r.picks); }
  };

  useEffect(() => {
    void api<ThumbState>(`${base}?lang=${req.lang}`).then(r => {
      setSt(r); setPrompt(r.prompt); setPicks(r.picks);
      if (!r.prompt) void draft(r.picks);
    }).catch(e => notify(String(e.message || e), 'error'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, req.lang]);

  const generate = async () => {
    setDrawing(true);
    const r = await attempt(api<ThumbState>(base, { method: 'POST', json: { lang: req.lang, prompt, picks } }), 'Thumbnail');
    setDrawing(false);
    if (r) setSt(r);
  };

  const start = async () => {
    if (starting) return;
    setStarting(true);
    await attempt(api(base, { method: 'PUT', json: { lang: req.lang, prompt, picks } }), 'Save the prompt');
    const r = await attempt(api<{ made: boolean }>(`/api/runs/${req.runId}/items/${req.itemId}/short`, { method: 'POST', json: { lang: req.lang, force: req.force } }), 'Make short');
    setStarting(false);
    if (r) { notify(r.made ? 'Queued: the short is being made' : 'This point already has a short (Remake makes a new one)'); onStarted(); onClose(); }
  };

  const busy = drafting || drawing || starting;
  return (
    <Dialog title={`Thumbnail · ${req.lang === 'Malayalam' ? 'മലയാളം' : 'English'} short${req.itemId.includes('+') ? ` · ${req.itemId.split('+').length} points` : ''}`} onClose={onClose} onAccept={busy ? undefined : () => void start()}
      acceptLabel={st?.url ? 'Start render' : 'Start render without a thumbnail'} width="w-[860px]">
      {!st ? <p className="text-slate-500">Loading…</p> : (
        <div className="flex gap-4">
          <div className="flex-1 min-w-0 flex flex-col gap-2">
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Photos sent to Gemini <span className="normal-case font-normal text-slate-500">· click to pick several (up to 6), in the order picked · {picks.length} picked</span></span>
            <div className="flex gap-1.5 overflow-x-auto pb-1">
              {[...new Set([...picks, ...st.refs])].map(u => (
                <button key={u} onClick={() => toggle(u)} className={`relative shrink-0 rounded overflow-hidden border-2 ${picks.includes(u) ? 'border-amber-400' : 'border-transparent hover:border-slate-500'}`}>
                  <img src={u} alt="" className="h-16 w-auto block" />
                  {picks.includes(u) && <span className="absolute top-0.5 left-0.5 min-w-[16px] h-4 px-1 rounded-full bg-amber-400 text-[10px] font-bold text-black grid place-items-center">{picks.indexOf(u) + 1}</span>}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Prompt</span>
              <button className={`${btn} ml-auto border-slate-700 text-slate-300 hover:border-slate-500`} disabled={busy} onClick={() => void draft()}>{drafting ? 'Gemini is writing…' : 'Redraft with Gemini'}</button>
            </div>
            <textarea value={prompt} onChange={e => setPrompt(e.target.value)} rows={11} className={field} disabled={drafting}
              placeholder={drafting ? 'Gemini is writing the prompt…' : 'What the idea is, how to show it, vertical, dramatic light, a title with the speaker\'s name'} />
            <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100 hover:bg-fuchsia-500/15 font-semibold`} disabled={busy || !prompt.trim() || !picks.length} onClick={() => void generate()}>
              {drawing ? 'Gemini is drawing…' : st.url ? 'Generate again with Gemini' : 'Generate thumbnail with Gemini'}
            </button>
            <p className="text-[11px] text-slate-500">The thumbnail opens the short for its first 3 seconds and is embedded as its cover. Then, for each point, its clips fade in followed by its analysis; the outro comes last.</p>
          </div>
          <div className="w-[230px] shrink-0 flex flex-col gap-1">
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Thumbnail</span>
            <div className="w-[230px] aspect-[9/16] rounded border border-slate-700 bg-black grid place-items-center overflow-hidden">
              {drawing ? <span className="text-[11px] text-sky-300 animate-pulse">Drawing…</span>
                : st.url ? <img src={st.url} alt="" className="w-full h-full object-cover" />
                : <span className="px-3 text-center text-[11px] text-slate-500">Not made yet</span>}
            </div>
          </div>
        </div>
      )}
    </Dialog>
  );
}
