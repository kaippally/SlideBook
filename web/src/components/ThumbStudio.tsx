import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { pairSets, SET_GRID } from '../lib/thumbSets';
import { ThumbSet } from './ThumbSet';

// The upload wizard's thumbnail step (Nishad, 2026-12-01, BUG-2051): pick a picture — a thumbnail already made on the
// left, or a photo of the people in the video on the right — type the words and, if wanted, a prompt, and ONE button
// makes the vertical AND the landscape thumbnail together. The words are laid on by code exactly as typed; the image
// model never draws letters. "Use this set" makes both the short's thumbnails.

type Aspect = '9:16' | '16:9';
interface Made { name: string; url: string; at: number; aspect?: string; layers?: { text: string; change?: string; style?: string; pair?: string } }
interface Refs { refs: string[]; people: Record<string, { name: string }>; blurred?: boolean }
interface InUse { url: string }
type Source = { kind: 'thumb'; name: string } | { kind: 'photo'; url: string } | null;

const btn = 'px-3 py-1.5 rounded border text-[12px] font-semibold disabled:opacity-40';

export function ThumbStudio({ videoId, planId, title, inUse, onUse, onOwn }: {
  videoId: number; planId: number; title: string; inUse: Record<Aspect, InUse>; onUse: (aspect: Aspect, url: string) => Promise<void>;
  /** A double-click on a picture: your own picture from this machine in that shape (BUG-2068). */
  onOwn?: (aspect: Aspect) => void;
}) {
  const plan = `/api/videos/${videoId}/plans/${planId}`;
  const [made, setMade] = useState<Made[] | null>(null);
  const [refs, setRefs] = useState<Refs | null>(null);
  const [src, setSrc] = useState<Source>(null);
  const [text, setText] = useState(title);
  // The prompt is the operator's, kept per video as typed; picking another picture never blanks it (2026-12-01).
  const promptKey = `thumbs:prompt:${videoId}`;
  const [prompt, setPrompt] = useState(() => getUiSetting(promptKey) || '');
  useEffect(() => { setUiSetting(promptKey, prompt); }, [promptKey, prompt]);
  const [busy, setBusy] = useState<'' | 'make' | 'use'>('');

  const loadMade = () => api<{ thumbnails: Made[] }>(`/api/videos/${videoId}/assets`).then(a => { setMade(a.thumbnails); return a.thumbnails; }).catch(() => [] as Made[]);
  const pickThumb = (m: Made | undefined) => {
    if (!m) return;
    setSrc({ kind: 'thumb', name: m.name });
    if (m.layers?.text) setText(m.layers.text);
    // A prompt typed into the old studio's style box lives in `style`; it comes back when the box is empty.
    const was = m.layers?.change || m.layers?.style || '';
    if (was) setPrompt(p => (m.layers?.change ? m.layers.change : p.trim() ? p : was));
  };
  useEffect(() => { void loadMade().then(all => pickThumb(all.find(m => m.url === inUse['9:16'].url) ?? all[0])); }, [videoId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void api<Refs>(`${plan}/thumb-refs?aspect=9:16`).then(setRefs).catch(() => setRefs({ refs: [], people: {} })); }, [plan]);

  const cur = src?.kind === 'thumb' ? made?.find(m => m.name === src.name) : undefined;
  const pair = cur?.layers?.pair ? made?.find(m => m.name === cur.layers!.pair) : undefined;
  const shown = src?.kind === 'photo' ? src.url : cur?.url;
  const wide = src?.kind === 'thumb' && cur?.aspect === '16:9';

  const generate = async () => {
    if (!src) return;
    setBusy('make');
    const r = await attempt(api<{ names: Record<Aspect, string> }>(`${plan}/thumb-generate`, {
      method: 'POST', json: { ...(src.kind === 'thumb' ? { name: src.name } : { photo: src.url }), text, prompt },
    }), 'Generate thumbnails');
    setBusy('');
    if (!r) return;
    const all = await loadMade();
    pickThumb(all.find(m => m.name === r.names['9:16']));
    // The server already made them the short's set (BUG-2054); this refreshes the wizard's copy of it.
    for (const a of ['9:16', '16:9'] as Aspect[]) if (r.names[a]) await onUse(a, `/media/thumbs/${r.names[a]}`);
    notify('Vertical and landscape made — they are this short\'s thumbnails now.');
  };
  const useSet = async () => {
    if (!cur) return;
    setBusy('use');
    for (const m of [cur, pair].filter((x): x is Made => !!x)) await onUse((m.aspect as Aspect) || '9:16', m.url);
    setBusy('');
  };
  const inUseAs = (m: Made) => (['9:16', '16:9'] as Aspect[]).filter(a => inUse[a].url === m.url);

  return (
    <div className="grid grid-cols-[240px_1fr_250px] gap-3 min-h-0 h-[calc(92vh-190px)]">
      <div className="flex flex-col gap-1.5 min-h-0">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Thumbnails made {made ? made.length : ''}</span>
        <div className={`flex-1 min-h-0 overflow-auto pr-1 ${SET_GRID}`}>
          {pairSets(made ?? [], m => m.name, m => m.layers?.pair, m => m.aspect === '16:9').map(s => {
            const tile = (m: Made) => {
              const u = inUseAs(m);
              return (
                <button key={m.name} onClick={() => pickThumb(m)} onDoubleClick={() => onOwn?.(m.aspect === '16:9' ? '16:9' : '9:16')}
                  title={`${m.layers?.text || m.name} — double-click to use your own picture`} className="flex flex-col gap-0.5 text-left hover:opacity-90">
                  <img src={`${m.url}?v=${m.at}`} alt="" className={`w-full ${m.aspect === '16:9' ? 'aspect-video' : 'aspect-[9/16]'} object-cover rounded`} loading="lazy" />
                  {u.length > 0 && <span className="text-[9px] px-1 rounded bg-emerald-900/60 text-emerald-200 self-start">{u.map(a => (a === '9:16' ? 'cover' : 'YouTube')).join(' + ')} in use</span>}
                </button>
              );
            };
            const on = src?.kind === 'thumb' && [s.wide?.name, s.tall?.name].includes(src.name);
            return <ThumbSet key={(s.wide ?? s.tall)!.name} wide={s.wide && tile(s.wide)} tall={s.tall && tile(s.tall)} selected={on} />;
          })}
          {made !== null && !made.length && <span className="col-span-full text-[11px] text-slate-500">None yet — pick a photo on the right.</span>}
        </div>
      </div>

      <div className="flex flex-col gap-2 min-h-0 items-center">
        {!shown ? <span className="text-slate-500 text-[12px] mt-10">Pick a thumbnail on the left or a photo on the right.</span> : (
          <div className="flex items-start gap-3 shrink min-h-0">
            <img src={shown} alt="" title="Double-click to use your own picture" onDoubleClick={() => onOwn?.(wide ? '16:9' : '9:16')} className={`rounded border border-slate-700 object-contain ${wide || src?.kind === 'photo' ? 'max-w-[560px] max-h-[44vh]' : 'max-h-[44vh] aspect-[9/16]'}`} />
            {pair && <img src={`${pair.url}?v=${pair.at}`} alt="" title="Double-click to use your own picture" onDoubleClick={() => onOwn?.(pair.aspect === '16:9' ? '16:9' : '9:16')} className={`rounded border border-slate-700 object-contain ${pair.aspect === '16:9' ? 'max-w-[360px] max-h-[30vh]' : 'max-h-[44vh] aspect-[9/16]'}`} />}
          </div>
        )}
        <div className="w-full max-w-[760px] flex flex-col gap-1.5">
          <span className="text-[11px] text-slate-400">Words on the thumbnail — one line here is one line on the picture</span>
          <textarea value={text} onChange={e => setText(e.target.value)} rows={2} spellCheck={false}
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[14px] text-slate-100" />
          <span className="text-[11px] text-slate-400">Prompt — what to change in the picture (optional)</span>
          <textarea value={prompt} onChange={e => setPrompt(e.target.value)} rows={2}
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200"
            placeholder="e.g. he holds a Colgate toothpaste tube and smiles at it" />
          <div className="flex items-center gap-2">
            <button disabled={!!busy || !src || !text.trim()} onClick={() => void generate()} className={`${btn} border-fuchsia-500 bg-fuchsia-700/30 text-fuchsia-50`}
              title="Two Gemini image calls side by side, one per shape. The words are laid on by code, exactly as typed.">
              {busy === 'make' ? 'Making vertical + landscape…' : 'Generate vertical + landscape'}
            </button>
            {cur && (
              <button disabled={!!busy} onClick={() => void useSet()} className={`${btn} ml-auto border-emerald-600 text-emerald-100`}>
                {busy === 'use' ? 'Saving…' : pair ? 'Use this set' : `Use this ${cur.aspect === '16:9' ? 'landscape' : 'vertical'} (no pair)`}
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-1.5 min-h-0">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Photos of the people in the video</span>
        <div className="flex-1 min-h-0 overflow-auto grid grid-cols-2 auto-rows-max gap-1.5 content-start pr-1">
          {!refs ? <span className="col-span-2 text-[11px] text-slate-500">Loading…</span> : refs.refs.map(u => (
            <button key={u} onClick={() => setSrc({ kind: 'photo', url: u })}
              className={`flex flex-col gap-0.5 rounded border-2 text-left ${src?.kind === 'photo' && src.url === u ? 'border-amber-400' : 'border-transparent hover:border-slate-600'}`}>
              <img src={u} alt="" className="w-full aspect-video object-cover rounded" loading="lazy" />
              <span className="px-0.5 text-[9px] text-slate-500 truncate">{refs.people[u]?.name ?? ''}</span>
            </button>
          ))}
          {refs && !refs.refs.length && <span className="col-span-2 text-[11px] text-amber-300">{refs.blurred
            ? 'No photo shows a face: this video came from Facebook or Instagram, so its faces are pixelated on purpose. Upload your own photo above instead.'
            : 'No frame of this video shows a face. Upload your own photo above instead.'}</span>}
        </div>
      </div>
    </div>
  );
}
