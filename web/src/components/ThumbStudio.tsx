import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { askConfirm, attempt, notify } from './Dialog';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { pairSets, SET_GRID } from '../lib/thumbSets';
import { ThumbSet } from './ThumbSet';
import { pickImage } from '../lib/pickImage';
import { type CanvasLayer } from './ThumbTextEditor';
import { Est } from './AiCost';

// The upload wizard's thumbnail step — the wizard owns thumbnails (Nishad, 2026-12-03). Pick a picture — a thumbnail
// already made on the left, or a photo of the people in the video on the right — type the words and, if wanted, a
// prompt, and ONE button makes the vertical AND the landscape picture together. Gemini makes the PICTURE only; the
// title and subtitle are laid on by code at once in the chosen Thumbnail Maker style (burnWords, 2026-12-04 — no text
// box on the picture). "Use this set" makes both the short's thumbnails.

type Aspect = '9:16' | '16:9';
interface Made { name: string; url: string; at: number; aspect?: string; layers?: { text: string; change?: string; style?: string; pair?: string; baseUrl?: string; canvas?: CanvasLayer | null; aspect?: string } }
interface Refs { refs: string[]; people: Record<string, { name: string }>; blurred?: boolean }
interface InUse { url: string }
type Source = { kind: 'thumb'; name: string } | { kind: 'photo'; url: string } | null;

interface HostState { photo: string; photos?: string[]; description: string }
interface Characters { photos: string[]; notes: Record<string, string>; added?: string }

const xBtn = 'absolute -top-1.5 -right-1.5 w-4 h-4 rounded-full bg-slate-800 border border-slate-600 text-[10px] leading-none text-rose-300 hover:bg-rose-900';

/** Saved reference pictures, click one to use it, × takes it out of the saved set. */
function RefStrip({ photos, inUse, busy, onPick, onRemove }: { photos: string[]; inUse: string; busy: boolean; onPick: (u: string) => void; onRemove: (u: string) => void }) {
  if (!photos.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {photos.map(u => (
        <div key={u} className="relative">
          <button disabled={busy} onClick={() => onPick(u)} title={u === inUse ? 'In use' : 'Use this picture'}
            className={`w-12 h-12 rounded overflow-hidden border-2 ${u === inUse ? 'border-amber-400' : 'border-transparent hover:border-slate-500'}`}>
            <img src={u} alt="" className="w-full h-full object-cover" />
          </button>
          <button disabled={busy} onClick={() => onRemove(u)} title="Take it out of the saved pictures" className={xBtn}>×</button>
        </div>
      ))}
    </div>
  );
}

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
  // The title chosen in step 5 is what the thumbnail says (Nishad, 2026-12-03): it fills the words, and follows a change.
  useEffect(() => { if (title.trim()) setText(title); }, [title]);
  const subKey = `thumbs:subtitle:${videoId}`;
  const [subtitle, setSubtitle] = useState(() => getUiSetting(subKey) || '');
  useEffect(() => { setUiSetting(subKey, subtitle); }, [subKey, subtitle]);
  // How Gemini letters the title, typed once and kept for every video (Nishad, 2026-12-04: a prompt segment, not a pick).
  const [textStyle, setTextStyleRaw] = useState(() => getUiSetting('thumbs:textStylePrompt') ?? 'Bold, high-contrast thumbnail lettering with a thick dark outline');
  const setTextStyle = (v: string) => { setTextStyleRaw(v); setUiSetting('thumbs:textStylePrompt', v); };
  // The prompt is the operator's, kept per video as typed; picking another picture never blanks it (2026-12-01).
  const promptKey = `thumbs:prompt:${videoId}`;
  const [prompt, setPrompt] = useState(() => getUiSetting(promptKey) || '');
  useEffect(() => { setUiSetting(promptKey, prompt); }, [promptKey, prompt]);
  const [busy, setBusy] = useState<'' | 'make' | 'use' | 'host' | 'char'>('');
  // The host's picture and description are saved once for every video and joined to the prompt (BUG-2106).
  const [host, setHost] = useState<HostState | null>(null);
  const [hostDesc, setHostDesc] = useState('');
  const [hostOn, setHostOn] = useState(() => getUiSetting('thumbs:host:on') !== 'off');
  useEffect(() => { setUiSetting('thumbs:host:on', hostOn ? 'on' : 'off'); }, [hostOn]);
  useEffect(() => { void api<HostState>('/api/thumb-host').then(h => { setHost(h); setHostDesc(h.description); }).catch(() => {}); }, []);
  const saveHost = async (json: { image?: string; description?: string; clearPhoto?: boolean; pick?: string; remove?: string }) => {
    setBusy('host');
    const h = await attempt(api<HostState>('/api/thumb-host', { method: 'PUT', json }), 'Host');
    setBusy('');
    if (h) { setHost(h); setHostDesc(h.description); }
  };
  const pickHost = async () => { const image = await pickImage(); if (image) await saveHost({ image }); };
  // The main character: uploaded pictures are kept for every later video, each with its description; which one this
  // video uses is kept per video. A photo picked on the right is this video's only and never joins the saved set.
  const [chars, setChars] = useState<Characters>({ photos: [], notes: {} });
  const charKey = `thumbs:character:${videoId}`;
  const [charUrl, setCharUrl] = useState(() => getUiSetting(charKey) || '');
  useEffect(() => { setCharUrl(getUiSetting(charKey) || ''); }, [charKey]);
  useEffect(() => { setUiSetting(charKey, charUrl); }, [charKey, charUrl]);
  const [charNote, setCharNote] = useState('');
  useEffect(() => { setCharNote(chars.notes[charUrl] || ''); }, [charUrl, chars]);
  useEffect(() => { void api<Characters>('/api/thumb-characters').then(setChars).catch(() => {}); }, []);
  const saveChars = async (json: { image?: string; noteUrl?: string; note?: string; remove?: string }) => {
    setBusy('char');
    const c = await attempt(api<Characters>('/api/thumb-characters', { method: 'PUT', json }), 'Main character');
    setBusy('');
    if (!c) return;
    setChars(c);
    if (c.added) setCharUrl(c.added);
    if (json.remove && json.remove === charUrl) setCharUrl('');
  };
  const pickChar = async () => { const image = await pickImage(); if (image) await saveChars({ image }); };
  const charInUse = chars.photos.includes(charUrl) ? charUrl : '';

  const loadMade = () => api<{ thumbnails: Made[] }>(`/api/videos/${videoId}/assets`).then(a => { setMade(a.thumbnails); return a.thumbnails; }).catch(() => [] as Made[]);
  const pickThumb = (m: Made | undefined) => {
    if (!m) return;
    setSrc({ kind: 'thumb', name: m.name });
    // A prompt typed into the old studio's style box lives in `style`; it comes back when the box is empty.
    const was = m.layers?.change || m.layers?.style || '';
    if (was) setPrompt(p => (m.layers?.change ? m.layers.change : p.trim() ? p : was));
  };
  useEffect(() => { void loadMade().then(all => pickThumb(all.find(m => m.url === inUse['9:16'].url) ?? all[0])); }, [videoId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void api<Refs>(`${plan}/thumb-refs?aspect=9:16`).then(setRefs).catch(() => setRefs({ refs: [], people: {} })); }, [plan]);

  // Several people photos at once (BUG-2138): picked in order; with no thumbnail as the base, the first is the base
  // picture and the rest are put into it, else all of them are put into the thumbnail on the left.
  const [picks, setPicks] = useState<string[]>([]);
  const togglePick = (u: string) => {
    const next = picks.includes(u) ? picks.filter(x => x !== u) : [...picks, u];
    setPicks(next);
    if (src?.kind !== 'thumb' || !picks.length) setSrc(next.length ? { kind: 'photo', url: next[0] } : src?.kind === 'photo' ? null : src);
  };
  const extras = src?.kind === 'photo' ? picks.filter(u => u !== src.url) : picks;
  const cur = src?.kind === 'thumb' ? made?.find(m => m.name === src.name) : undefined;
  const pair = cur?.layers?.pair ? made?.find(m => m.name === cur.layers!.pair) : undefined;
  const shown = src?.kind === 'photo' ? src.url : cur?.url;
  const wide = src?.kind === 'thumb' && cur?.aspect === '16:9';

  const generate = async () => {
    if (!src) return;
    setBusy('make');
    const r = await attempt(api<{ names: Record<Aspect, string> }>(`${plan}/thumb-generate`, {
      method: 'POST', json: { ...(src.kind === 'thumb' ? { name: src.name } : { photo: src.url }), text, subtitle, textStyle, prompt, host: hostOn, character: charInUse, photos: extras },
    }), 'Generate thumbnails');
    setBusy('');
    if (!r) return;
    const all = await loadMade();
    pickThumb(all.find(m => m.name === r.names['9:16']));
    // The server already made them the short's set (BUG-2054); this refreshes the wizard's copy of it.
    for (const a of ['9:16', '16:9'] as Aspect[]) if (r.names[a]) await onUse(a, `/media/thumbs/${r.names[a]}`);
    notify('Vertical and landscape made — they are this short\'s thumbnails now.');
  };
  // Which set goes up is said plainly, and an older set than the newest asks first (P50, 2026-12-04: an older set was put
  // back in use with a bare "Use this set" and went to YouTube).
  const madeAt = (m: Made) => new Date(m.at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const inUseAs = (m: Made) => (['9:16', '16:9'] as Aspect[]).filter(a => inUse[a].url === m.url);
  const curInUse = !!cur && inUseAs(cur).length > 0;
  const useSet = async () => {
    if (!cur) return;
    const newest = (made ?? []).reduce((a, m) => Math.max(a, m.at), 0);
    if (cur.at < newest - 5 && !(await askConfirm('Use an older set?', `This set was made at ${madeAt(cur)}; your newest is from ${new Date(newest * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}. Use the ${madeAt(cur)} set for this video?`, { label: `Use the ${madeAt(cur)} set` }))) return;
    setBusy('use');
    for (const m of [cur, pair].filter((x): x is Made => !!x)) await onUse((m.aspect as Aspect) || '9:16', m.url);
    setBusy('');
  };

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

      {/* The pictures keep their own height and the column scrolls: shrunk to fit, they were drawn over the form (2026-12-04). */}
      <div className="flex flex-col gap-2 min-h-0 items-center overflow-y-auto pr-1">
        {!shown ? <span className="text-slate-500 text-[12px] mt-10">Pick a thumbnail on the left or a photo on the right.</span> : (
          <div className="flex items-start justify-center gap-3 shrink-0 h-[38vh]">
            <img src={shown} alt="" title="Double-click to use your own picture" onDoubleClick={() => onOwn?.(wide ? '16:9' : '9:16')} className={`h-full w-auto rounded border border-slate-700 object-contain ${wide || src?.kind === 'photo' ? 'max-w-[560px]' : ''}`} />
            {pair && <img src={`${pair.url}?v=${pair.at}`} alt="" title="Double-click to use your own picture" onDoubleClick={() => onOwn?.(pair.aspect === '16:9' ? '16:9' : '9:16')} className={`w-auto rounded border border-slate-700 object-contain ${pair.aspect === '16:9' ? 'max-w-[360px] h-[60%]' : 'h-full'}`} />}
          </div>
        )}
        <div className="w-full max-w-[760px] flex flex-col gap-1.5 shrink-0">
          <div className="flex items-start gap-2 rounded border border-slate-700 p-1.5">
            <div className="relative shrink-0">
              <button disabled={!!busy} onClick={() => void pickChar()} title="Upload a picture of the main character (kept for later videos)"
                className="w-16 h-16 rounded border border-dashed border-slate-600 overflow-hidden flex items-center justify-center text-[10px] text-center text-slate-500 hover:border-slate-400">
                {charInUse ? <img src={charInUse} alt="" className="w-full h-full object-cover" /> : busy === 'char' ? 'saving…' : '+ main character'}
              </button>
              {charInUse && <button disabled={!!busy} onClick={() => setCharUrl('')} title="None in this video (it stays in the saved pictures)" className={xBtn}>×</button>}
            </div>
            <div className="flex-1 flex flex-col gap-1">
              <span className="text-[11px] text-slate-400">Main character — uploads are saved for later videos; the one picked here is for this video. Photos on the right are never saved.</span>
              <textarea value={charNote} disabled={!charInUse} onChange={e => setCharNote(e.target.value)}
                onBlur={() => { if (charInUse && charNote !== (chars.notes[charInUse] || '')) void saveChars({ noteUrl: charInUse, note: charNote }); }}
                rows={2} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200 disabled:opacity-50"
                placeholder={charInUse ? 'Who this is and how they should look, e.g. Maitreyan, white beard, gesturing as he speaks' : 'Upload or pick a main character picture first'} />
              <RefStrip photos={chars.photos} inUse={charInUse} busy={!!busy} onPick={setCharUrl} onRemove={u => void saveChars({ remove: u })} />
            </div>
          </div>
          <span className="text-[11px] text-slate-400">Title on the picture — filled in from the chosen title; a line typed here is a line on the picture, else it is split evenly</span>
          <textarea value={text} onChange={e => setText(e.target.value)} rows={2} spellCheck={false}
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[14px] text-slate-100" />
          <span className="text-[11px] text-slate-400">Subtitle — a shorter line under the title, in a framed box (optional)</span>
          <input value={subtitle} onChange={e => setSubtitle(e.target.value)} spellCheck={false}
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[13px] text-slate-100" />
          <span className="text-[11px] text-slate-400">Text style — how Gemini letters the title and subtitle, kept for every video</span>
          <textarea value={textStyle} onChange={e => setTextStyle(e.target.value)} rows={2}
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200"
            placeholder="e.g. gritty metallic letters at a slight angle, yellow and white, thick black outline" />
          <span className="text-[11px] text-slate-400">Prompt — what to change in the picture (optional)</span>
          <textarea value={prompt} onChange={e => setPrompt(e.target.value)} rows={2}
            className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200"
            placeholder="e.g. he holds a Colgate toothpaste tube and smiles at it" />
          <div className="flex items-start gap-2 rounded border border-slate-700 p-1.5">
            <div className="relative shrink-0">
              <button disabled={!!busy} onClick={() => void pickHost()} title={host?.photo ? 'Choose another host picture' : 'Choose the host picture'}
                className="w-16 h-16 rounded border border-dashed border-slate-600 overflow-hidden flex items-center justify-center text-[10px] text-slate-500 hover:border-slate-400">
                {host?.photo ? <img src={host.photo} alt="" className="w-full h-full object-cover" /> : busy === 'host' ? 'saving…' : '+ host photo'}
              </button>
              {host?.photo && <button disabled={!!busy} onClick={() => void saveHost({ clearPhoto: true })} title="None in use (it stays in the saved pictures)" className={xBtn}>×</button>}
            </div>
            <div className="flex-1 flex flex-col gap-1">
              <div className="flex items-center gap-2">
                <span className="text-[11px] text-slate-400">Host — saved for every video, added to the prompt</span>
                <label className="ml-auto flex items-center gap-1 text-[11px] text-slate-300">
                  <input type="checkbox" checked={hostOn} onChange={e => setHostOn(e.target.checked)} /> Put the host in this thumbnail
                </label>
              </div>
              <textarea value={hostDesc} onChange={e => setHostDesc(e.target.value)} onBlur={() => { if (host && hostDesc !== host.description) void saveHost({ description: hostDesc }); }}
                rows={2} className={`w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200 ${hostOn ? '' : 'opacity-50'}`}
                placeholder="e.g. a bald man in his fifties with a grey beard and black glasses, pointing at the claim with a sceptical smile" />
              {/* Every host picture ever uploaded stays here for reuse (BUG-2123): click one to use it. */}
              <RefStrip photos={host?.photos ?? []} inUse={host?.photo ?? ''} busy={!!busy} onPick={u => void saveHost({ pick: u })} onRemove={u => void saveHost({ remove: u })} />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button disabled={!!busy || !src || !text.trim()} onClick={() => void generate()} className={`${btn} border-fuchsia-500 bg-fuchsia-700/30 text-fuchsia-50`}
              title="Two Gemini image calls side by side, one per shape — the picture with the title and subtitle lettered in your text style.">
              {busy === 'make' ? 'Making vertical + landscape…' : 'Generate vertical + landscape'}
            </button>
            <Est parts={[['thumbPicture', 2]]} note="Two pictures, one per shape. Changing the words afterwards costs nothing." />

            {cur && (curInUse ? <span className="ml-auto text-[11px] text-emerald-300">✓ The {madeAt(cur)} set is this video's thumbnails</span> : (
              <button disabled={!!busy} onClick={() => void useSet()} className={`${btn} ml-auto border-emerald-600 text-emerald-100`}>
                {busy === 'use' ? 'Saving…' : pair ? `Use the ${madeAt(cur)} set` : `Use this ${cur.aspect === '16:9' ? 'landscape' : 'vertical'} (${madeAt(cur)}, no pair)`}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-1.5 min-h-0">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Photos of the people in the video</span>
        <span className="text-[10px] text-slate-500">{picks.length ? `${picks.length} picked — ${src?.kind === 'photo' ? '1 is the base picture, the rest are put in it' : 'all are put into the picture on the left'}` : 'Click several to put them all in the thumbnail'}</span>
        <div className="flex-1 min-h-0 overflow-auto grid grid-cols-2 auto-rows-max gap-1.5 content-start pr-1">
          {!refs ? <span className="col-span-2 text-[11px] text-slate-500">Loading…</span> : refs.refs.map(u => {
            const k = picks.indexOf(u);
            return (
              <button key={u} onClick={() => togglePick(u)}
                title={k === 0 && src?.kind === 'photo' ? 'The base picture — click to drop it' : k >= 0 ? 'In the thumbnail too — click to drop it' : 'Click to add this person (several can be picked)'}
                className={`relative flex flex-col gap-0.5 rounded border-2 text-left ${k >= 0 ? 'border-amber-400' : 'border-transparent hover:border-slate-600'}`}>
                <img src={u} alt="" className="w-full aspect-video object-cover rounded" loading="lazy" />
                {k >= 0 && <span className="absolute top-1 left-1 min-w-[18px] h-[18px] px-1 rounded-full bg-amber-400 text-black text-[11px] font-bold grid place-items-center">{k + 1}</span>}
                <span className="px-0.5 text-[9px] text-slate-500 truncate">{refs.people[u]?.name ?? ''}</span>
              </button>
            );
          })}
          {refs && !refs.refs.length && <span className="col-span-2 text-[11px] text-amber-300">'No frame of this video shows a face. Upload your own photo above instead.'</span>}
        </div>
      </div>
    </div>
  );
}
