import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { askConfirm, attempt, notify } from './Dialog';
import { ReportEditor } from './ReportEditor';
import { openExternal } from '../lib/open';
import { Dialog } from './Dialog';
import { pairSets, SET_GRID } from '../lib/thumbSets';
import { ThumbSet } from './ThumbSet';

// A picture opens in ONE popup inside the window (Nishad, 2026-12-01): the Videos window is itself a browser popup
// and Edge swallows a popup's own target=_blank, so a plain link did nothing (BUG-2010). "Open in a tab" goes through
// the server, which has no blocker.
function Lightbox({ url, title, onClose }: { url: string; title: string; onClose: () => void }) {
  const abs = new URL(url, location.href).href;
  return (
    <Dialog title={title} onClose={onClose} onAccept={() => openExternal(abs)} acceptLabel="Open in a tab" width="w-[92vw] h-[92vh]">
      <div className="w-full h-full grid place-items-center"><img src={url} alt="" className="max-w-full max-h-[78vh] object-contain rounded" /></div>
    </Dialog>
  );
}

// The Videos window's Assets tab (BUG-2031): everything made for the current video — the production number (on every
// description), the reports, every thumbnail iteration, the voice-overs, the pictures, the clips that go into the
// final render and the rest. Read-only; a click opens the file.

interface Layers { base: boolean; baseUrl: string; text: string; style: string; merged: boolean; canRebuild: boolean; canText: boolean; pair?: string }
interface Item { layers?: Layers; inUse?: boolean; name: string; url: string; bytes: number; at: number; what?: string; aspect?: string; sid?: number; heading?: string; dur?: number; voice?: string; title?: string; run?: number; runId?: number; itemId?: string; lang?: string; body?: string; scriptHeading?: string; spoken?: string }
interface Report { runId: number; language: string; at: number; html: string; title: string }
interface Assets { production: number | null; videoId: number; title: string; url: string; reports: Report[]; thumbnails: Item[]; voices: Item[]; images: Item[]; clips: Item[]; other: Item[] }

const fmtBytes = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.round(n / 1e3)} kB`);
const fmtAt = (t: number) => new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ');
const fmtDur = (d?: number) => (d ? `${Math.floor(d / 60)}:${String(Math.round(d % 60)).padStart(2, '0')}` : '');

function Section({ title, count, children }: { title: string; count: number; children: React.ReactNode }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="border-b border-slate-800">
      <button onClick={() => setOpen(o => !o)} className="w-full flex items-center gap-2 px-2 py-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400 hover:text-slate-200">
        <span>{open ? '▼' : '▶'}</span><span>{title}</span><span className="text-slate-600 tabular-nums">{count}</span>
      </button>
      {open && <div className="px-2 pb-2 flex flex-col gap-1">{children}</div>}
    </div>
  );
}

function Row({ it, label }: { it: Item; label: string }) {
  const body = (
    <div className="flex items-center gap-2 text-[11px] text-slate-300">
      <span className="truncate flex-1" title={it.name}>{label}</span>
      {it.sid ? <span className="text-slate-500">S{it.sid}</span> : null}
      {it.dur ? <span className="text-slate-500 tabular-nums">{fmtDur(it.dur)}</span> : null}
      <span className="text-slate-600 tabular-nums">{fmtBytes(it.bytes)}</span>
      <span className="text-slate-600 tabular-nums">{fmtAt(it.at)}</span>
    </div>
  );
  return it.url ? <button onClick={() => openExternal(new URL(it.url, location.href).href)} className="w-full text-left hover:bg-slate-900 rounded px-1" title="Open in a tab">{body}</button> : <div className="px-1">{body}</div>;
}

// A voice-over's text, editable where it is listed (Nishad, 2026-12-01): the heading and body the voice reads, saved
// into the point's script, re-voiced on demand; the short needs a render afterwards (the wizard's last step).
function VoiceRow({ v, onChanged }: { v: Item; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [heading, setHeading] = useState(v.scriptHeading ?? v.heading ?? '');
  const [body, setBody] = useState(v.body ?? '');
  const [busy, setBusy] = useState<'' | 'save' | 'voice'>('');
  const dirty = heading !== (v.scriptHeading ?? v.heading ?? '') || body !== (v.body ?? '');
  const editable = !!(v.runId && v.itemId);
  const save = async () => {
    setBusy('save');
    const r = await attempt(api(`/api/runs/${v.runId}/items/${encodeURIComponent(v.itemId!)}/script`, { method: 'PUT', json: { heading, body, lang: v.lang } }), 'Save the script');
    setBusy('');
    if (r) { notify('Script saved — re-voice to hear it, then render the short'); onChanged(); }
  };
  const revoice = async () => {
    setBusy('voice');
    if (dirty) await attempt(api(`/api/runs/${v.runId}/items/${encodeURIComponent(v.itemId!)}/script`, { method: 'PUT', json: { heading, body, lang: v.lang } }), 'Save the script');
    const r = await attempt(api(`/api/runs/${v.runId}/items/${encodeURIComponent(v.itemId!)}/voice`, { method: 'POST', json: { lang: v.lang } }), 'Voice-over');
    setBusy('');
    if (r) { notify('Voice-over remade — render the short to put it in the video'); onChanged(); }
  };
  return (
    <div className="flex flex-col gap-0.5 rounded px-1 hover:bg-slate-900">
      <div className="flex items-center gap-2 text-slate-300">
        <button onClick={() => setOpen(o => !o)} className="text-slate-500 hover:text-slate-200" title="The text the voice reads">{open ? '▼' : '▶'}</button>
        <span className="truncate flex-1" title={v.heading}>{v.heading || v.name}</span>{v.sid ? <span className="text-slate-500">S{v.sid}</span> : null}<span className="text-slate-500 tabular-nums">{fmtDur(v.dur)}</span><span className="text-slate-600">{v.voice}</span>
      </div>
      <audio src={v.url} controls preload="none" className="w-full h-7" />
      {open && (
        <div className="flex flex-col gap-1 py-1">
          {editable ? <>
            <input value={heading} onChange={e => setHeading(e.target.value)} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[11px] text-slate-100" placeholder="Heading" />
            <textarea value={body} onChange={e => setBody(e.target.value)} rows={6} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[11px] text-slate-100" placeholder="What the voice reads" />
            <div className="flex gap-1">
              <button disabled={!!busy || !dirty} onClick={() => void save()} className="px-2 py-0.5 rounded border border-slate-700 text-[10px] text-slate-200 disabled:opacity-40">{busy === 'save' ? 'Saving…' : 'Save'}</button>
              <button disabled={!!busy} onClick={() => void revoice()} className="px-2 py-0.5 rounded border border-fuchsia-700 text-[10px] text-fuchsia-100 disabled:opacity-40">{busy === 'voice' ? 'Voicing…' : '🎙 Re-voice (ElevenLabs)'}</button>
            </div>
          </> : <span className="text-[10px] text-slate-500">This narration has no editable script (a stitched file or an older short).</span>}
          {v.spoken && <div className="text-[10px] text-slate-500"><span className="uppercase tracking-wider">As spoken:</span> <span className="text-slate-400">{v.spoken}</span></div>}
        </div>
      )}
    </div>
  );
}

// One thumbnail in two layers (Nishad, 2026-12-01, BUG-2043): the picture is drawn without words; the words are laid
// on by code, exactly as typed, so a Malayalam correction never redraws the picture.
const tbtn = 'flex-1 px-1 py-0.5 rounded border text-[9px] disabled:opacity-40';

// The words are typed ON the picture (Nishad, 2026-12-01): the bare picture with a text box laid over it where the
// title goes. The box is a guide to placement; Merge draws the real letters (libass, Malayalam shaped).
function ThumbText({ t, L, base, onClose, onDone }: { t: Item; L: Layers; base: string; onClose: () => void; onDone: () => void }) {
  const [text, setText] = useState(L.text);
  const [style, setStyle] = useState(L.style);
  const [busy, setBusy] = useState(false);
  const save = () => attempt(api<Layers>(`${base}/text`, { method: 'PUT', json: { text, style } }), 'Save the text');
  const merge = async () => {
    setBusy(true);
    const ok = (await save()) && (await attempt(api(`${base}/merge`, { method: 'POST' }), 'Merge'));
    setBusy(false);
    if (ok) { notify('Words laid on the picture.'); onDone(); }
  };
  const tall = t.aspect !== '16:9';
  const pic = L.baseUrl ? `${L.baseUrl}?v=${t.at}` : `${t.url}?v=${t.at}`;
  return (
    <Dialog title="Text & style — type on the picture" onClose={onClose} onAccept={busy || !L.canText ? undefined : () => void merge()} acceptLabel={busy ? 'Merging…' : 'Save & merge'} width={tall ? 'w-[560px]' : 'w-[900px]'}>
      <div className="flex flex-col gap-2">
        <div className={`relative mx-auto [container-type:inline-size] ${tall ? 'w-[340px] aspect-[9/16]' : 'w-full aspect-video'}`}>
          <img src={pic} alt="" className="absolute inset-0 w-full h-full object-cover rounded" />
          <textarea value={text} onChange={e => setText(e.target.value)} autoFocus spellCheck={false}
            className={`absolute left-[6%] right-[6%] top-[5%] h-[40%] resize-none bg-black/10 hover:bg-black/20 focus:bg-black/25 border border-dashed border-white/40 rounded outline-none text-center font-black leading-tight text-white [text-shadow:0_0_6px_#000,2px_2px_0_#000,-2px_2px_0_#000] ${tall ? 'text-[9.5cqw]' : 'text-[6.2cqw]'}`}
            placeholder="Type the words here" />
        </div>
        {!L.base && <span className="text-[11px] text-amber-300">The words are drawn into this picture. Press rebuild first to get it without words, then merge.</span>}
        <label className="flex flex-col gap-1 text-[11px] text-slate-400">How the words look
          <textarea value={style} onChange={e => setStyle(e.target.value)} rows={2} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100"
            placeholder="e.g. huge bold letters at the top, first line yellow, the rest white, thick black outline" />
        </label>
        <span className="text-[10px] text-slate-500">One line in the box = one line on the thumbnail. The box shows where; the merged picture shows the real letters and colours. Enter makes a new line.</span>
        <button onClick={() => void save().then(r => r && onDone())} className="self-start px-2 py-0.5 rounded border border-slate-700 text-[11px] text-slate-200">Save without merging</button>
      </div>
    </Dialog>
  );
}

// Rebuild asks which photos of the people in the video to draw from (Nishad, 2026-12-01): every frame the report
// carries, the ones used last time ticked. Up to 6 go to the image model.
interface Refs { refs: string[]; picks: string[]; people: Record<string, { name: string }> }
function ThumbRebuild({ base, onClose, onDone }: { base: string; onClose: () => void; onDone: () => void }) {
  const [r, setR] = useState<Refs | null>(null);
  const [sel, setSel] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { void attempt(api<Refs>(`${base}/refs`), 'Photos').then(x => { if (x) { setR(x); setSel(x.picks); } else onClose(); }); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (u: string) => setSel(s => (s.includes(u) ? s.filter(x => x !== u) : s.length >= 6 ? s : [...s, u]));
  const go = async () => {
    setBusy(true);
    const ok = await attempt(api(`${base}/rebuild`, { method: 'POST', json: { picks: sel } }), 'Rebuild the picture');
    setBusy(false);
    if (ok) { notify('New picture drawn, without words. Press merge to lay the words on.'); onDone(); }
  };
  return (
    <Dialog title="Rebuild — pick the reference photos" onClose={onClose} onAccept={busy || !sel.length ? undefined : () => void go()} acceptLabel={busy ? 'Drawing…' : `Rebuild with ${sel.length} photo${sel.length === 1 ? '' : 's'}`} width="w-[760px]">
      {!r ? <p className="text-slate-500">Loading the photos…</p> : (
        <div className="flex flex-col gap-2">
          <span className="text-[11px] text-slate-400">Click to pick (up to 6). The faces are drawn from these; changing them rewrites the picture prompt first. One Gemini image call.</span>
          <div className="grid grid-cols-4 gap-2">
            {r.refs.map(u => {
              const n = sel.indexOf(u);
              return (
                <button key={u} onClick={() => toggle(u)} className={`relative flex flex-col gap-0.5 text-left rounded border-2 ${n >= 0 ? 'border-amber-400' : 'border-transparent hover:border-slate-600'}`}>
                  <img src={u} alt="" className="w-full aspect-video object-cover rounded" loading="lazy" />
                  {n >= 0 && <span className="absolute top-1 left-1 px-1.5 rounded bg-amber-400 text-black text-[11px] font-bold">{n + 1}</span>}
                  <span className="px-1 text-[10px] text-slate-400 truncate">{r.people[u]?.name ?? ''}</span>
                </button>
              );
            })}
          </div>
          {!r.refs.length && <span className="text-amber-300 text-[11px]">This report carries no photos of the people in it.</span>}
        </div>
      )}
    </Dialog>
  );
}

function ThumbTile({ t, videoId, onView, onChanged }: { t: Item; videoId: number; onView: () => void; onChanged: () => void }) {
  const L = t.layers;
  const [busy, setBusy] = useState<'' | 'rebuild' | 'merge' | 'delete'>('');
  const [editing, setEditing] = useState(false);
  const base = `/api/videos/${videoId}/thumbs/${encodeURIComponent(t.name)}`;
  const run = async (what: typeof busy, p: () => Promise<unknown>, done: string) => {
    setBusy(what);
    const r = await attempt(p(), done);
    setBusy('');
    if (r) onChanged();
    return r;
  };
  const [picking, setPicking] = useState(false);
  const merge = () => run('merge', () => api(`${base}/merge`, { method: 'POST' }), 'Merge').then(r => r && notify('Words laid on the picture.'));
  const remove = async () => {
    const ok = await askConfirm('Delete this thumbnail?', `${t.name}${t.inUse ? ' — a short uses it as its cover or YouTube picture: it will be left without one.' : ''} This cannot be undone.`, { label: 'Delete', danger: true });
    if (ok) await run('delete', () => api(base, { method: 'DELETE' }), 'Delete the thumbnail');
  };
  const state = !L ? '' : !L.base ? 'words in the picture' : L.merged ? 'merged' : 'picture only';
  return (
    <div className="flex flex-col gap-0.5">
      <button onClick={onView} className="text-left" title={`${t.name} · ${fmtAt(t.at)}`}>
        <img src={`${t.url}?v=${t.at}`} alt="" className={`w-full ${t.aspect === '16:9' ? 'aspect-video' : 'aspect-[9/16]'} object-cover rounded border ${t.inUse ? 'border-emerald-600' : 'border-slate-800'} hover:border-amber-500`} loading="lazy" />
      </button>
      <span className="text-[9px] text-slate-500 tabular-nums">{t.aspect}{t.sid ? ` · S${t.sid}` : ''} · {fmtAt(t.at).slice(5)}{state && ` · ${state}`}{t.inUse ? ' · in use' : ''}</span>
      <div className="flex gap-0.5">
        <button disabled={!!busy || !L?.canRebuild} onClick={() => setPicking(true)} className={`${tbtn} border-fuchsia-800 text-fuchsia-100`} title={L?.canRebuild ? 'Draw the picture again, without words (one Gemini image call)' : 'Not drawn from a report point: nothing to redraw'}>{busy === 'rebuild' ? '…' : 'rebuild'}</button>
        <button disabled={!!busy || !L} onClick={() => setEditing(true)} className={`${tbtn} border-slate-700 text-slate-200`} title="Type the words on the picture, and say how they look">text & style</button>
        <button disabled={!!busy || !L?.canText} onClick={() => void merge()} className={`${tbtn} border-sky-800 text-sky-100`} title={L?.canText ? 'Lay the words on the picture, exactly as typed (no Gemini picture call)' : 'The words are drawn into this picture: press rebuild first'}>{busy === 'merge' ? '…' : 'merge'}</button>
        <button disabled={!!busy} onClick={() => void remove()} className={`${tbtn} border-rose-800 text-rose-200`} title="Delete this thumbnail">{busy === 'delete' ? '…' : 'delete'}</button>
      </div>
      {picking && <ThumbRebuild base={base} onClose={() => setPicking(false)} onDone={() => { setPicking(false); onChanged(); }} />}
      {editing && L && <ThumbText t={t} L={L} base={base} onClose={() => setEditing(false)} onDone={() => { setEditing(false); onChanged(); }} />}
    </div>
  );
}

export function AssetsPanel({ videoId }: { videoId: number }) {
  const [a, setA] = useState<Assets | null>(null);
  const [err, setErr] = useState('');
  const [editRun, setEditRun] = useState<number | null>(null);
  const [view, setView] = useState<{ url: string; title: string } | null>(null);
  const load = () => api<Assets>(`/api/videos/${videoId}/assets`).then(setA).catch(e => setErr(String(e?.message ?? e)));
  useEffect(() => { setA(null); setErr(''); void load(); }, [videoId]); // eslint-disable-line react-hooks/exhaustive-deps
  if (err) return <p className="p-3 text-[11px] text-rose-300">{err}</p>;
  if (!a) return <p className="p-3 text-[11px] text-slate-500">Loading…</p>;
  return (
    <div className="text-[11px]">
      <div className="px-2 py-2 border-b border-slate-800 flex flex-col gap-0.5">
        <span className="text-[13px] font-semibold text-amber-200">Production #{a.production ?? '—'}</span>
        <span className="text-slate-400 truncate" title={a.title}>{a.title}</span>
        <span className="text-[10px] text-slate-500">This number goes into the description of every video made from this source.</span>
      </div>
      <Section title="Reports" count={a.reports.length}>
        {a.reports.map(r => (
          <div key={r.runId} className="flex items-center gap-2 hover:bg-slate-900 rounded px-1 text-slate-300">
            <button onClick={() => openExternal(new URL(r.html, location.href).href)} className="truncate flex-1 text-left hover:underline" title="Open the report page in a tab">{r.title}</button><span className="text-slate-500">{r.language || ''}</span><span className="text-slate-600 tabular-nums">run {r.runId} · {fmtAt(r.at)}</span>
            <button onClick={() => setEditRun(r.runId)} className="px-1.5 py-0.5 rounded border border-slate-700 text-[10px] text-slate-200 hover:border-slate-500" title="Edit the report's title, summary, conclusion and every point">✎ Edit</button>
          </div>
        ))}
        {editRun !== null && <ReportEditor runId={editRun} onClose={() => setEditRun(null)} onSaved={() => void load()} />}
        {view && <Lightbox url={view.url} title={view.title} onClose={() => setView(null)} />}
      </Section>
      <Section title="Thumbnails — every iteration" count={a.thumbnails.length}>
        <div className={SET_GRID}>
          {pairSets(a.thumbnails, t => t.name, t => t.layers?.pair, t => t.aspect === '16:9').map(s => {
            const tile = (t: Item) => (
              <ThumbTile key={t.name} t={t} videoId={a.videoId} onChanged={() => void load()}
                onView={() => setView({ url: `${t.url}?v=${t.at}`, title: `${t.aspect}${t.sid ? ` · S${t.sid}` : ''} · ${fmtAt(t.at)} · ${t.name}` })} />
            );
            return <ThumbSet key={(s.wide ?? s.tall)!.name} wide={s.wide && tile(s.wide)} tall={s.tall && tile(s.tall)} />;
          })}
        </div>
      </Section>
      <Section title="Voice-overs" count={a.voices.length}>
        <span className="text-[10px] text-slate-500">▶ opens the text the voice reads: edit it, Save, Re-voice, then render the short.</span>
        {a.voices.map(v => <VoiceRow key={v.name} v={v} onChanged={() => void load()} />)}
      </Section>
      <Section title="Images" count={a.images.length}>
        <div className="grid grid-cols-4 gap-1.5">
          {a.images.map(im => (
            <button key={im.name} onClick={() => im.url && setView({ url: im.url, title: `${im.what ?? ''}${im.title ? ` · ${im.title}` : ''} · ${im.name}` })} className="flex flex-col gap-0.5 text-left" title={`${im.what ?? ''} ${im.title ?? ''}\n${im.name}`}>
              {im.url ? <img src={im.url} alt="" className="w-full aspect-square object-cover rounded border border-slate-800 hover:border-amber-500" loading="lazy" /> : <div className="w-full aspect-square rounded border border-slate-800 grid place-items-center text-slate-600">{im.what}</div>}
              <span className="text-[9px] text-slate-500 truncate">{im.what}{im.title ? ` · ${im.title}` : ''}</span>
            </button>
          ))}
        </div>
      </Section>
      <Section title="Video clips" count={a.clips.length}>
        {a.clips.map(c => <Row key={c.name} it={c} label={`${c.what ?? 'clip'}${c.title ? ` · ${c.title}` : ''} — ${c.name}`} />)}
      </Section>
      <Section title="Other" count={a.other.length}>
        {a.other.map(o => <Row key={o.name} it={o} label={`${o.what ?? ''} — ${o.name}`} />)}
      </Section>
    </div>
  );
}
