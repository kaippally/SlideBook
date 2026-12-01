import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, attempt, notify } from './Dialog';
import { DescriptionPicker } from './DescriptionPicker';
import { igError, instagramConnected, useInstagram, usePublish } from './PublishPanel';
import { YoutubeSignIn, needsFacebookSignIn, needsSignIn } from './YoutubeSignIn';

// The upload WIZARD for a report short (BUG-2022 — Nishad, 2026-11-30: "always pose what the title has to be"):
//   1 Title — three suggestions, editable, or typed; nothing goes further without one.
//   2 Thumbnails — both drawn with that title on them (vertical = cover + Instagram, landscape = YouTube); the words
//     on either can be changed and it is redrawn, exactly as typed.
//   3 Description — written for the title, with the studies quoted, the sources the video cited, the disclaimer
//     and the hashtags; editable.
//   4 Render & upload — the short is rendered again if its narration predates the closing line, then ONE button
//     delivers it to YouTube (always Private) and, if ticked, Instagram Reels (public at once).
// Typing is autosaved into the package.

export interface Pkg { titles: string[]; title: string; description: string; hashtags: string[]; standard: string[]; lang: string; folder: string; file: string; video: string }
interface Thumb { url: string; title: string }
interface Wiz { package: Pkg; thumbs: Record<'9:16' | '16:9', Thumb>; rendered: boolean; needsRender: boolean; state: string; busy: boolean; error: string }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
const STEPS = ['Title', 'Thumbnails', 'Description', 'Render & upload'];
const ASPECTS: Array<'9:16' | '16:9'> = ['9:16', '16:9'];

export function UploadDialog({ videoId, planId, onClose }: { videoId: number; planId: number; runId: number; itemId: string; onClose: () => void }) {
  const base = `/api/videos/${videoId}/plans/${planId}`;
  const [step, setStep] = useState(0);
  const [wiz, setWiz] = useState<Wiz | null>(null);
  const [titles, setTitles] = useState<string[]>([]);
  const [title, setTitle] = useState('');
  const [desc, setDesc] = useState('');
  const [tags, setTags] = useState('');
  const [busy, setBusy] = useState<'' | 'titles' | 'thumbs' | 'desc' | 'render' | 'save'>('');
  const [dirty, setDirty] = useState(false);
  const [words, setWords] = useState<Record<string, string>>({});
  const [reuse, setReuse] = useState(false);
  const [toYt, setToYt] = useState(true);
  const [toIg, setToIg] = useState(true);
  const [sending, setSending] = useState(false);

  const load = async () => {
    const w = await api<Wiz>(`${base}/wizard`).catch(() => null);
    if (!w) return null;
    setWiz(w);
    setTitles(w.package.titles);
    setTitle(t => t || w.package.title);
    setDesc(d => (dirty ? d : w.package.description));
    setTags(t => (dirty ? t : w.package.hashtags.join(' ')));
    return w;
  };
  useEffect(() => { void load().then(w => { if (w && !w.package.titles.length) void suggest(); }); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  // The render in step 4 is followed until the queue is quiet.
  useEffect(() => {
    if (!wiz?.busy) return;
    const t = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(t);
  }, [wiz?.busy]); // eslint-disable-line react-hooks/exhaustive-deps

  const savePkg = () => api<Pkg>(`${base}/package`, { method: 'PUT', json: { title, titles, description: desc, hashtags: tags } });
  useEffect(() => {
    if (!dirty || busy) return;
    const t = window.setTimeout(() => { void savePkg().then(() => setDirty(false)).catch(() => {}); }, 900);
    return () => window.clearTimeout(t);
  }, [dirty, busy, title, titles, desc, tags]); // eslint-disable-line react-hooks/exhaustive-deps

  const suggest = async () => {
    setBusy('titles');
    const r = await attempt(api<Pkg>(`${base}/package/titles`, { method: 'POST' }), 'Titles');
    setBusy('');
    if (r) { setTitles(r.titles); setTitle(t => t || r.title); }
  };
  const toThumbs = async () => {
    if (!title.trim()) { notify('Choose a title first', 'error'); return; }
    setBusy('save');
    await attempt(savePkg(), 'Save');
    setDirty(false);
    setStep(1);
    const have = wiz && ASPECTS.every(a => wiz.thumbs[a].url && wiz.thumbs[a].title === title.trim());
    if (have) { setBusy(''); return; }
    setBusy('thumbs');
    const w = await attempt(api<Wiz>(`${base}/wizard-thumbs`, { method: 'POST', json: { title } }), 'Thumbnails');
    setBusy('');
    if (w) setWiz(w);
  };
  const reword = async (aspect: '9:16' | '16:9') => {
    const text = (words[aspect] ?? '').trim();
    if (!text) return;
    setBusy('thumbs');
    const r = await attempt(api(`${base}/thumb-text`, { method: 'POST', json: { aspect, text } }), 'Thumbnail');
    setBusy('');
    if (r) void load();
  };
  const describe = async () => {
    setBusy('desc');
    await attempt(savePkg(), 'Save');
    const r = await attempt(api<Pkg>(`${base}/package/description`, { method: 'POST', json: { title } }), 'Description');
    setBusy('');
    if (r) { setDesc(r.description); setTags(r.hashtags.join(' ')); setDirty(false); }
  };
  const toDesc = async () => { setStep(2); if (!desc.trim()) await describe(); };
  const toRender = async () => { setBusy('save'); await attempt(savePkg(), 'Save'); setDirty(false); setBusy(''); setStep(3); void load(); };
  const render = async () => {
    setBusy('render');
    const w = await attempt(api<Wiz>(`${base}/rerender`, { method: 'POST' }), 'Render');
    setBusy('');
    if (w) setWiz(w);
  };

  const yt = usePublish(videoId, planId, false);
  const ig = useInstagram(videoId, planId);
  const go = async () => {
    if (!toYt && !toIg) { notify('Tick at least one channel', 'error'); return; }
    setSending(true);
    const saved = await attempt(savePkg(), 'Save');
    if (saved) {
      setDirty(false);
      await Promise.all([
        toYt ? (yt.done ? (yt.pub.stale ? yt.update() : Promise.resolve()) : yt.start()) : Promise.resolve(),
        toIg && !ig.done ? ig.postNow() : Promise.resolve(),
      ]);
    }
    setSending(false);
  };

  const ytLabel = yt.done ? (yt.pub.stale ? 'YouTube: title or description changed — will be updated' : 'YouTube: already up, nothing to send') : yt.label;
  const igLabel = ig.done ? 'Instagram: already up' : ig.label;
  const thumbsReady = !!wiz && ASPECTS.every(a => wiz.thumbs[a].url);
  const canUpload = !!wiz && wiz.rendered && !wiz.needsRender && !wiz.busy;
  const next = [toThumbs, toDesc, toRender, go][step]!;
  const nextLabel = ['Next: thumbnails', 'Next: description', 'Next: render & upload',
    sending ? 'Sending…' : `Upload to ${[toYt && 'YouTube', toIg && 'Instagram'].filter(Boolean).join(' + ') || '…'}`][step]!;
  const blocked = busy !== '' || sending || (step === 3 && !canUpload);

  return (
    <Dialog title={`Upload — ${STEPS[step]}`} onClose={onClose} onAccept={blocked ? undefined : () => void next()} acceptLabel={nextLabel} width="w-[96vw] h-[92vh]">
      {!wiz ? <p className="text-slate-500">Loading…</p> : (
        <div className="flex flex-col gap-3 text-[12px] min-h-0">
          <ol className="flex gap-1 text-[10px] uppercase tracking-wider">
            {STEPS.map((s, i) => (
              <li key={s} className={`px-2 py-0.5 rounded border ${i === step ? 'border-amber-500 text-amber-200' : i < step ? 'border-emerald-700 text-emerald-300 cursor-pointer' : 'border-slate-800 text-slate-500'}`}
                onClick={() => { if (i < step) setStep(i); }}>{i + 1}. {s}</li>
            ))}
          </ol>

          {step === 0 && (
            <section className="flex flex-col gap-2 max-w-[760px]">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">What is the title?</span>
                <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void suggest()}>
                  {busy === 'titles' ? 'Gemini is writing…' : titles.length ? 'Three new titles' : 'Suggest three titles'}
                </button>
              </div>
              {titles.map((t, i) => (
                <label key={i} className={`flex items-start gap-2 rounded border p-1.5 ${t === title ? 'border-amber-500 bg-amber-950/20' : 'border-slate-800'}`}>
                  <input type="radio" checked={t === title} onChange={() => { setTitle(t); setDirty(true); }} className="mt-1.5" />
                  <input value={t} onChange={e => { const v = e.target.value; setTitles(ts => ts.map((x, k) => (k === i ? v : x))); if (t === title) setTitle(v); setDirty(true); }}
                    className="flex-1 bg-transparent text-[12px] text-slate-100 outline-none" />
                  <span className={`text-[10px] tabular-nums ${t.length > 70 ? 'text-amber-300' : 'text-slate-600'}`}>{t.length}</span>
                </label>
              ))}
              <input value={title} onChange={e => { setTitle(e.target.value); setDirty(true); }} placeholder="Or type the title" className={field} />
              <span className="text-[10px] text-slate-500">The title goes on both thumbnails and to YouTube with the source tag. Nothing uploads without one.</span>
            </section>
          )}

          {step === 1 && (
            <section className="flex flex-col gap-2">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Both thumbnails, with “{title}”</span>
                <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void (async () => { setBusy('thumbs'); const w = await attempt(api<Wiz>(`${base}/wizard-thumbs`, { method: 'POST', json: { title } }), 'Thumbnails'); setBusy(''); if (w) setWiz(w); })()}>
                  {busy === 'thumbs' ? 'Gemini is drawing…' : 'Draw both again with this title'}
                </button>
              </div>
              <div className="grid grid-cols-[300px_1fr] gap-4 items-start">
                {ASPECTS.map(a => {
                  const t = wiz.thumbs[a];
                  return (
                    <div key={a} className="flex flex-col gap-1.5">
                      <span className="text-[10px] text-slate-400">{a === '9:16' ? 'Vertical — the cover and the Instagram Reel' : 'Landscape — YouTube'}{t.title ? ` · “${t.title}”` : ''}</span>
                      <div className={`${a === '9:16' ? 'aspect-[9/16] w-[300px]' : 'aspect-video w-full max-w-[640px]'} rounded border border-slate-700 bg-black grid place-items-center overflow-hidden`}>
                        {t.url ? <img src={`${t.url}?v=${encodeURIComponent(t.url)}`} alt="" className="w-full h-full object-cover" /> : <span className="text-slate-500">{busy === 'thumbs' ? 'Drawing…' : 'Not drawn yet'}</span>}
                      </div>
                      <div className="flex gap-1">
                        <input value={words[a] ?? ''} onChange={e => setWords(w => ({ ...w, [a]: e.target.value }))} placeholder="Other words on it (at most 8), exactly as they must appear" className={field} />
                        <button className={`${btn} border-slate-700 text-slate-200 whitespace-nowrap`} disabled={!!busy || !(words[a] ?? '').trim()} onClick={() => void reword(a)}>Redraw</button>
                      </div>
                      <label className="flex items-center gap-2 text-[11px] text-slate-400">
                        <span className="whitespace-nowrap">Or upload yours:</span>
                        <input type="file" accept="image/*" disabled={!!busy} className="text-[11px]" onChange={e => {
                          const f = e.target.files?.[0]; if (!f) return;
                          if (f.size > 8 * 1024 * 1024) { notify('At most 8 MB', 'error'); return; }
                          const rd = new FileReader();
                          rd.onload = () => void (async () => {
                            setBusy('thumbs');
                            const w = await attempt(api<Wiz>(`${base}/thumb-upload`, { method: 'POST', json: { aspect: a, image: rd.result } }), 'Thumbnail');
                            setBusy('');
                            if (w) setWiz(w);
                          })();
                          rd.readAsDataURL(f); e.target.value = '';
                        }} />
                      </label>
                    </div>
                  );
                })}
              </div>
              {!thumbsReady && busy !== 'thumbs' && <span className="text-[11px] text-amber-300">Both thumbnails are needed before the description.</span>}
            </section>
          )}

          {step === 2 && (
            <section className="flex flex-col gap-2 max-w-[900px]">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Description — with the studies, the video&apos;s own sources, the disclaimer</span>
                <button className={`${btn} border-slate-700 text-slate-300`} disabled={!!busy} onClick={() => setReuse(true)}>Reuse…</button>
                <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void describe()}>
                  {busy === 'desc' ? 'Gemini is writing…' : desc ? 'Write again' : 'Write the description'}
                </button>
              </div>
              <textarea value={desc} onChange={e => { setDesc(e.target.value); setDirty(true); }} rows={16} className={`${field} font-mono text-[11px]`} placeholder="For the chosen title" />
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Hashtags</span>
              <textarea value={tags} onChange={e => { setTags(e.target.value); setDirty(true); }} rows={2} className={field} />
              <span className="text-[10px] text-slate-500">{wiz.package.standard.join(' ')} are always included.</span>
            </section>
          )}

          {step === 3 && (
            <section className="flex flex-col gap-2 max-w-[760px]">
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">The video</span>
              <div className="rounded border border-slate-800 p-2 flex flex-col gap-1">
                {wiz.busy ? <span className="text-amber-300">⏳ Rendering — {wiz.state}. This closes the wizard&apos;s last door when it is done.</span>
                  : wiz.error ? <span className="text-rose-300">⚠️ {wiz.error}</span>
                  : wiz.needsRender ? <span className="text-amber-300">{wiz.rendered ? 'This short was rendered before the closing line (like, share, subscribe) — it is rendered again before it goes up.' : 'This short has no render yet.'}</span>
                  : <span className="text-emerald-300">✓ Rendered with the current narration.</span>}
                {wiz.needsRender && !wiz.busy && <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void render()}>{busy === 'render' ? 'Queuing…' : '🎬 Render the video'}</button>}
              </div>
              <span className="mt-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Channels</span>
              <label className="flex items-center gap-2"><input type="checkbox" checked={toYt} onChange={e => setToYt(e.target.checked)} disabled={yt.done && !yt.pub.stale} />
                <span>YouTube — <b>Private</b> (always; you make it public on YouTube yourself) — with the landscape thumbnail</span></label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={toIg} onChange={e => setToIg(e.target.checked)} disabled={ig.done} />
                <span>Instagram Reels — <b className="text-pink-300">Public the moment it is processed</b> — with the vertical thumbnail as its cover</span></label>
              <div className="mt-1 flex flex-col gap-1 rounded border border-slate-800 p-2">
                <span className={`text-[11px] ${yt.done ? 'text-emerald-300' : 'text-slate-300'}`}>▶ {ytLabel}{yt.pub.url && <> · <a href={yt.pub.url} target="_blank" rel="noreferrer" className="underline">{yt.pub.url}</a></>}</span>
                {yt.error && (needsSignIn(yt.error) ? <YoutubeSignIn error={yt.error} retry={async () => { try { await api('/api/youtube/videos'); return true; } catch { return false; } }} auto onSignedIn={() => void (yt.done ? yt.update() : yt.start())} />
                  : <span className="text-[11px] text-rose-300">{yt.error}</span>)}
                {yt.pub.state === 'failed' && <span className="text-[11px] text-rose-300">{yt.pub.error}</span>}
                <span className={`text-[11px] ${ig.done ? 'text-pink-200' : 'text-slate-300'}`}>📸 {igLabel}{ig.ig.permalink && <> · <a href={ig.ig.permalink} target="_blank" rel="noreferrer" className="underline">{ig.ig.permalink}</a></>}</span>
                {igError(ig.ig, ig.error) && (needsFacebookSignIn(igError(ig.ig, ig.error))
                  ? <YoutubeSignIn provider="facebook" error={igError(ig.ig, ig.error)} retry={instagramConnected} onSignedIn={() => void ig.postNow()} />
                  : <span className="text-[11px] text-rose-300">{igError(ig.ig, ig.error)}</span>)}
              </div>
            </section>
          )}
        </div>
      )}
      {reuse && <DescriptionPicker onClose={() => setReuse(false)} onPick={(v, withTags) => {
        setDesc(v.description);
        if (withTags) setTags(t => [...new Set([...t.split(/\s+/).filter(Boolean), ...v.tags.map(x => '#' + x.replace(/\s+/g, ''))])].join(' '));
        setDirty(true);
      }} />}
    </Dialog>
  );
}
