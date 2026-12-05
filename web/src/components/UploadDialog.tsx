import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { api } from '../lib/api';
import { Dialog, askConfirm, attempt, notify } from './Dialog';
import { UNSAVED, useUnsaved } from '../lib/unsaved';
import { DescriptionPicker } from './DescriptionPicker';
import { ThumbStudio } from './ThumbStudio';
import { CardLook, type CardSample } from './CardLook';
import { pickImage } from '../lib/pickImage';
import { Missing } from './ThumbSet';
import { igError, instagramConnected, useInstagram, usePublish } from './PublishPanel';
import { YoutubeSignIn, needsFacebookSignIn, needsSignIn } from './YoutubeSignIn';
import { TakeRecorder } from './TakeRecorder';
import { PointPreview, WelcomePoint } from './PointPreview';
import { CostBox, Est } from './AiCost';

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
interface Thumb { url: string; title: string; layered?: boolean; text?: string }
interface Wiz { renders?: Array<{ at: number; length: number; usd: number | null; videoUsd?: number; estimated?: boolean }>; blur?: boolean; blurDefault?: boolean; blurChanged?: boolean; clipSubs?: boolean; clipSubsChanged?: boolean; package: Pkg; thumbs: Record<'9:16' | '16:9', Thumb>; video?: string; renderedAt?: number; reviewed?: boolean; sends?: { youtube: string; instagram: string }; rendered: boolean; needsRender: boolean; plugChanged?: boolean; score?: { on: boolean; available: boolean; rows: [string, string, number][]; stale: boolean }; project?: number; sid?: number; lookChanged?: boolean; mapChanged?: boolean; unreviewed?: number; reviewing?: boolean; sendsAt?: { youtube: number; instagram: number }; state: string; busy: boolean; error: string }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
// Title, thumbnails and description come after the render (Nishad, 2026-12-04): written from the video as it turned out.
// 'Audio' is called Screenplay since 2026-12-04: it holds the whole script, its scenes, pictures and the pixelation switch.
const STEPS = ['Screenplay', 'Render', 'Title', 'Thumbnails', 'Description', 'Upload'];

// A render is minutes of CPU and fresh voice credits: a short that is already built asks first (BUG-2113), saying exactly
// what is made again and what is reused (Nishad, 2026-12-04), from the same pre-flight the Render step shows.
async function confirmRebuild(w: Wiz, base: string) {
  // Points not yet OK'd in the Mini App review: a warning asked once, never a block (BUG-2131).
  if (w.unreviewed && !await askConfirm('Not reviewed yet', `${w.unreviewed} point${w.unreviewed === 1 ? ' is' : 's are'} not OK'd in the Mini App review. Render anyway?`, { label: 'Render anyway' })) return false;
  if (!w.rendered) return true;
  const name = [w.project && `P${w.project}`, w.sid && `S${w.sid}`].filter(Boolean).join(' · ') || 'This short';
  const when = w.renderedAt ? new Date(w.renderedAt * 1000).toLocaleString() : 'earlier';
  let pf: PreflightState | null = null;
  try { pf = await api<PreflightState>(`${base}/preflight`); } catch { /* the plain message below */ }
  const lines: string[] = [];
  const again = new Set<number>();
  if (w.lookChanged) lines.push('• Every part — the look (text sizes, highlight, badge or ding) changed.');
  if (w.blurChanged) lines.push('• Every clip — the pixelation was switched.');
  if (w.clipSubsChanged) lines.push('• Every clip — the subtitles were switched.');
  (pf?.points ?? []).forEach((p, i) => {
    const what = [p.voice && 'new voice', p.translate && 'translated', p.lengthen && 'shortened to fit', p.pictures && 'scene planned again'].filter(Boolean);
    if (what.length) { again.add(i); lines.push(`• Point ${i + 1}${p.heading ? ` “${p.heading.slice(0, 40)}”` : ''} — ${what.join(', ')}; its card is made again.`); }
  });
  if (w.plugChanged) lines.push('• The last point — new voice (the closing line changed).');
  if (w.mapChanged) lines.push('• The points whose map was switched — their cards.');
  if (w.score?.stale) lines.push('• The progress report — voiced again (switched, or its numbers changed in the book).');
  const kept = (pf?.points ?? []).map((_, i) => i).filter(i => !again.has(i) && !w.lookChanged).map(i => i + 1);
  const text = `${name} was rendered ${when}.\n\n` + (lines.length ? `Made again:\n${lines.join('\n')}` : 'Nothing changed: rendering again makes the same video.')
    + (kept.length ? `\n\nReused as they are: point${kept.length > 1 ? 's' : ''} ${kept.join(', ')}.` : '')
    + `\n\nThen all the parts are joined with the music and the logo (a few minutes, no AI cost).${pf ? ` About $${pf.usd.toFixed(2)} of AI.` : ''}`;
  return askConfirm('Already built', text, { label: 'Render again', danger: !w.needsRender });
}
const ASPECTS: Array<'9:16' | '16:9'> = ['9:16', '16:9'];

export const WIZARD_STEPS = STEPS;

export function UploadDialog({ videoId, planId, onClose, inline, step: stepProp, onStep }: {
  videoId: number; planId: number; runId: number; itemId: string; onClose: () => void;
  /** The single window (2026-12-03): the wizard's steps are its tabs, so it draws inline and the window owns the step. */
  inline?: boolean; step?: number; onStep?: (n: number) => void;
}) {
  const base = `/api/videos/${videoId}/plans/${planId}`;
  // The step you were on stays across a reload (BUG-2084).
  const [ownStep, setOwnStep] = useState(() => Math.min(STEPS.length - 1, Math.max(0, Number(getUiSetting(`videos:wizardStep:${planId}`)) || 0)));
  const step = inline && stepProp !== undefined ? stepProp : ownStep;
  const setStep = (n: number) => { if (inline && onStep) onStep(n); else setOwnStep(n); };
  useEffect(() => { setUiSetting(`videos:wizardStep:${planId}`, String(step)); }, [step, planId]);
  const [wiz, setWiz] = useState<Wiz | null>(null);
  const [titles, setTitles] = useState<string[]>([]);
  const [title, setTitle] = useState('');
  const [desc, setDesc] = useState('');
  const [tags, setTags] = useState('');
  const [busy, setBusy] = useState<'' | 'titles' | 'thumbs' | 'desc' | 'render' | 'save'>('');
  const [dirty, setDirty] = useState(false);
  const [studioKey, setStudioKey] = useState(0);
  // Gemini or your own pictures; it opens on 'own' when the short's thumbnails are already your own uploads.
  const [thumbMode, setThumbMode] = useState<'gemini' | 'own' | null>(null);
  useEffect(() => {
    if (!wiz || thumbMode) return;
    const own = [wiz.sends?.youtube, wiz.sends?.instagram].some(u => (u || '').includes('/own-'));
    setThumbMode(own ? 'own' : 'gemini');
  }, [wiz]); // eslint-disable-line react-hooks/exhaustive-deps
  const [reuse, setReuse] = useState(false);
  const [toYt, setToYt] = useState(true);
  const [toIg, setToIg] = useState(true);
  // The render that was watched and passed; a new render needs a new look before the upload button comes back (BUG-2046).
  const [reviewed, setReviewed] = useState('');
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
  const toTitle = () => { setStep(2); if (!titles.length) void suggest(); };
  // Your own picture for one shape, from this machine — the "Choose a file…" buttons and a double-click on a picture.
  const uploadOwn = async (aspect: '9:16' | '16:9') => {
    const image = await pickImage();
    if (!image) return;
    setBusy('thumbs');
    const w = await attempt(api<Wiz>(`${base}/thumb-upload`, { method: 'POST', json: { aspect, image } }), 'Thumbnail');
    setBusy('');
    if (w) { setWiz(w); setStudioKey(k => k + 1); }
  };
  // Stop the running render at once (BUG-2072): the ffmpeg is killed, the short ends as failed and can be rendered again.
  const abort = async () => {
    if (await attempt(api(`/api/videos/${videoId}/plans/${planId}/queue/abort`, { method: 'POST' }), 'Abort')) { notify('Render stopped.'); void load(); }
  };
  const use = async (aspect: '9:16' | '16:9', url: string) => {
    setBusy('thumbs');
    const w = await attempt(api<Wiz>(`${base}/thumb-use`, { method: 'POST', json: { aspect, url } }), 'Thumbnail');
    setBusy('');
    if (w) setWiz(w);
  };
  const describe = async () => {
    setBusy('desc');
    await attempt(savePkg(), 'Save');
    const r = await attempt(api<Pkg>(`${base}/package/description`, { method: 'POST', json: { title } }), 'Description');
    setBusy('');
    if (r) { setDesc(r.description); setTags(r.hashtags.join(' ')); setDirty(false); }
  };
  const toRender = () => { setStep(1); void load(); };
  // Nothing is drawn on the way in (Nishad, 2026-12-01): every picture is chosen in the studio.
  const toThumbs = async () => {
    if (!title.trim()) { notify('Choose a title first', 'error'); return; }
    setBusy('save'); await attempt(savePkg(), 'Save'); setDirty(false); setBusy(''); setStep(3);
  };
  const toDesc = async () => { setStep(4); if (!desc.trim()) await describe(); };
  const toUpload = async () => { setBusy('save'); await attempt(savePkg(), 'Save'); setDirty(false); setBusy(''); setStep(5); void load(); };
  const setScore = async (on: boolean) => {
    const w = await attempt(api<Wiz>(`${base}/scorecard`, { method: 'PUT', json: { on } }), 'Progress report');
    if (w) setWiz(w);
  };
  // "Keep this video's voice settings" (GAP-19): a Settings change otherwise re-voices every point at the next render.
  const [keepSettings, setKeepSettings] = useState(false);
  const [teaser, setTeaser] = useState<TeaserState | null>(null);
  const render = async () => {
    if (!wiz || !await confirmRebuild(wiz, base)) return;
    setBusy('render');
    const w = await attempt(api<Wiz>(`${base}/rerender`, { method: 'POST', json: { keepSettings } }), 'Render');
    setBusy('');
    if (w) setWiz(w);
  };

  useEffect(() => { UNSAVED.clear(); }, []);
  const close = async () => {
    if (dirty) await attempt(savePkg(), 'Save');   // the title and description autosave anyway; finish it now
    const items = [...UNSAVED.values()];
    if (items.length && !(await askConfirm('Close without saving?', `Not saved: ${items.join(' · ')}. Closing the wizard loses it.`, { label: 'Close without saving', danger: true }))) return;
    onClose();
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

  const ytLabel = yt.done ? (yt.pub.stale ? 'YouTube: thumbnail, title or description changed — will be updated' : 'YouTube: already up, nothing to send') : yt.label;
  const igLabel = ig.done ? 'Instagram: already up' : ig.label;
  const thumbsReady = !!wiz && ASPECTS.every(a => wiz.thumbs[a].url);
  const reviewKey = wiz?.video ? `${wiz.video}@${wiz.renderedAt ?? 0}|${wiz.sends?.youtube ?? ''}|${wiz.sends?.instagram ?? ''}` : '';
  // The server holds the review too (BUG-2048): it refuses an Instagram post for a render nobody passed here.
  const isReviewed = !!reviewKey && (reviewed === reviewKey || !!wiz?.reviewed);
  const pass = async () => {
    if (!wiz?.video) return;
    if (await attempt(api(`/api/videos/${videoId}/plans/${planId}/review`, { method: 'POST', json: { video: wiz.video, renderedAt: wiz.renderedAt ?? 0 } }), 'Mark as reviewed')) setReviewed(reviewKey);
  };
  // Only what is actually owed is offered (Nishad, 2026-12-01): a channel ticked and not up yet, or YouTube's title /
  // description changed since it went up. Both up and unchanged = no button at all.
  const ytOwed = toYt && (!yt.done || !!yt.pub.stale);
  // A Reel on its way (sending, uploading, processing, publishing) is not owed again until Instagram answers (BUG-2080).
  // Instagram gets the TEASER only, never the full video (2026-12-03), and only once it was watched.
  const igOwed = toIg && !ig.done && !ig.busy && !!teaser?.reviewed;
  const canSend = !!wiz && wiz.rendered && !wiz.needsRender && !wiz.busy && isReviewed;
  const canUpload = canSend && (ytOwed || igOwed);
  const redoYt = async () => {
    if (!(await askConfirm('Delete the YouTube video and upload again?',
      `${yt.pub.url || 'The video'} is deleted from the channel — its views, comments and link go with it — and the current render is uploaded in its place as Private. This cannot be undone.`,
      { label: 'Delete and upload again', danger: true }))) return;
    setSending(true);
    const saved = await attempt(savePkg(), 'Save');
    if (saved) { setDirty(false); await yt.redo(); }
    setSending(false);
  };
  // One channel alone, from its own status line.
  const sendOnly = async (which: 'yt' | 'ig') => {
    setSending(true);
    const saved = await attempt(savePkg(), 'Save');
    if (saved) {
      setDirty(false);
      if (which === 'yt') await (yt.done ? yt.update() : yt.start()); else await ig.postNow();
    }
    setSending(false);
  };
  const renderedOk = !!wiz && wiz.rendered && !wiz.needsRender && !wiz.busy;
  const next = [toRender, toTitle, toThumbs, toDesc, toUpload, go][step]!;
  const nextLabel = ['Next: render', renderedOk ? 'Next: title' : 'Render first', 'Next: thumbnails', 'Next: description', 'Next: upload',
    sending ? 'Sending…' : [ytOwed && (yt.done ? 'Update YouTube' : 'Upload to YouTube'), igOwed && (ytOwed ? 'Instagram' : 'Upload to Instagram')].filter(Boolean).join(' + ') || 'Nothing to send'][step]!;
  const blocked = busy !== '' || sending || (step === 1 && !renderedOk) || (step === 5 && !canUpload);
  const hideAccept = step === 5 && !canUpload && !sending;

  const extras = <>
        {/* Settings' "Voice — who reads the shorts", the same component, from inside the wizard (BUG-2090). */}
        {wiz?.busy && <button onClick={() => void abort()} title="Stop the render now; Render the video makes it again"
          className="px-3 py-1 rounded text-xs font-semibold border border-rose-500 bg-rose-700 text-white hover:bg-rose-600">■ Abort render · {wiz.state}</button>}
      </>;
  const content = <>
      {!wiz ? <p className="text-slate-500">Loading…</p> : (
        <div className="flex flex-col gap-3 text-[12px] min-h-0">
          {!inline && <ol className="flex gap-1 text-[10px] uppercase tracking-wider">
            {STEPS.map((s, i) => (
              <li key={s} className={`px-2 py-0.5 rounded border ${i === step ? 'border-amber-500 text-amber-200' : i < step ? 'border-emerald-700 text-emerald-300 cursor-pointer' : 'border-slate-800 text-slate-500'}`}
                onClick={() => { if (i < step) setStep(i); }}>{i + 1}. {s}</li>
            ))}
          </ol>}

          {step === 2 && (
            <section className="flex flex-col gap-2 max-w-[760px]">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">What is the title? — written from the rendered video</span>
                <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void suggest()}>
                  {busy === 'titles' ? 'Gemini is writing…' : titles.length ? 'Three new titles' : 'Suggest three titles'}
                </button>
                <Est parts={[['titles', 1]]} />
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

          {step === 3 && (
            <section className="flex flex-col gap-2 min-h-0">
              <div className="flex items-center gap-3 text-[11px] text-slate-400">
                {/* The two ways to the thumbnails, chosen outright (BUG-2069): Gemini draws them, or your own two files are used as they are. */}
                <div className="flex rounded overflow-hidden border border-slate-700">
                  {(['gemini', 'own'] as const).map(m => (
                    <button key={m} onClick={() => setThumbMode(m)}
                      className={`px-3 py-1 text-[11px] font-semibold ${thumbMode === m ? 'bg-amber-500/25 text-amber-100' : 'text-slate-400 hover:text-slate-200'}`}>
                      {m === 'gemini' ? 'Generate with Gemini' : 'Use my own pictures'}</button>
                  ))}
                </div>
                <span>Cover (vertical): {wiz.thumbs['9:16'].url ? <span className="text-emerald-300">chosen</span> : <span className="text-amber-300">not chosen</span>}</span>
                <span>YouTube (landscape): {wiz.thumbs['16:9'].url ? <span className="text-emerald-300">chosen</span> : <span className="text-amber-300">not chosen</span>}</span>
              </div>
              {thumbMode === 'own' ? (
                <div className="flex flex-col gap-2">
                  <span className="text-[11px] text-slate-400">Your two pictures are used exactly as they are: no Gemini call, nothing generated. Click or double-click a box to choose its file; the vertical is the Instagram cover, the landscape goes to YouTube.</span>
                  <div className="flex items-start gap-4">
                    {(['16:9', '9:16'] as const).map(a => {
                      const url = a === '16:9' ? wiz.sends?.youtube : wiz.sends?.instagram;
                      return (
                        <button key={a} disabled={!!busy} onClick={() => void uploadOwn(a)} title="Choose a file from this computer"
                          className={`flex flex-col gap-1 items-start ${a === '16:9' ? 'w-[420px]' : 'w-[240px]'}`}>
                          {url ? <img src={`${url}?v=${(a === '16:9' ? wiz.sendsAt?.youtube : wiz.sendsAt?.instagram) ?? studioKey}`} alt="" className={`w-full ${a === '16:9' ? 'aspect-video' : 'aspect-[9/16]'} object-cover rounded border border-slate-700 hover:border-amber-400`} />
                            : <Missing aspect={a} text="Choose a file…" />}
                          <span className="text-[11px] text-slate-300">{a === '16:9' ? 'Landscape — YouTube' : 'Vertical — Instagram cover'} · {busy === 'thumbs' ? 'uploading…' : 'choose a file…'}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : <>
                <span className="text-[10px] text-slate-500">Double-click any landscape or vertical picture to put your own picture there.</span>
                <ThumbStudio key={studioKey} videoId={videoId} planId={planId} title={title} inUse={wiz.thumbs} onUse={use} onOwn={a => void uploadOwn(a)} />
              </>}
              {!thumbsReady && <span className="text-[11px] text-amber-300">Both thumbnails are needed before the upload: use one vertical and one landscape.</span>}
            </section>
          )}

          {step === 0 && <AudioStep base={base} wiz={wiz} onWiz={setWiz} />}

          {step === 4 && (
            <section className="flex flex-col gap-2 max-w-[900px]">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Description — with the studies, the video&apos;s own sources, the disclaimer</span>
                <button className={`${btn} border-slate-700 text-slate-300`} disabled={!!busy} onClick={() => setReuse(true)}>Reuse…</button>
                <button className={`${btn} ml-auto border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void describe()}>
                  {busy === 'desc' ? 'Gemini is writing…' : desc ? 'Write again' : 'Write the description'}
                </button>
                <Est parts={[['description', 1]]} note="The description, the study lookup, the named sources and their links." />
              </div>
              <textarea value={desc} onChange={e => { setDesc(e.target.value); setDirty(true); }} rows={16} className={`${field} font-mono text-[11px]`} placeholder="For the chosen title" />
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Hashtags</span>
              <textarea value={tags} onChange={e => { setTags(e.target.value); setDirty(true); }} rows={2} className={field} />
              <span className="text-[10px] text-slate-500">{wiz.package.standard.join(' ')} are always included.</span>
            </section>
          )}

          {step === 1 && (
            <section className="flex flex-col gap-2 max-w-[760px]">
              <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">The video</span>
              <div className="rounded border border-slate-800 p-2 flex flex-col gap-1">
                {wiz.busy ? <span className="text-amber-300">⏳ Rendering — {wiz.state}. This closes the wizard&apos;s last door when it is done.</span>
                  : wiz.error ? <span className="text-rose-300">⚠️ {wiz.error}</span>
                  : wiz.needsRender ? <span className="text-amber-300">{wiz.lookChanged ? 'The look (text sizes, highlight, badge or ding) was changed after this short was rendered. Render it again to use it.' : wiz.mapChanged ? 'A map was switched on or off after this short was rendered. Render it again.' : wiz.score?.stale ? 'The progress report was switched, or its numbers changed, since this short was voiced — render it again.' : wiz.plugChanged ? 'The closing line was changed in Settings after this short was voiced — render it again to hear the new one.' : wiz.rendered ? 'This short was rendered before the closing line (like, share, subscribe) — it is rendered again before it goes up.' : 'This short has no render yet.'}</span>
                  : <span className="text-emerald-300">✓ Rendered with the current narration.</span>}
                <label className={`flex items-center gap-2 text-[12px] ${wiz.score?.available ? 'text-slate-200' : 'text-slate-500'}`}
                  title="Before the closing line: the original video's false claims, fallacies and the rest, counted from its fact-check book, read out sarcastically with a ding per number">
                  <input type="checkbox" disabled={!wiz.score?.available || wiz.busy || !!busy} checked={!!wiz.score?.available && !!wiz.score?.on} onChange={e => void setScore(e.target.checked)} />
                  Progress report before the closing line
                  {wiz.score?.available
                    ? <span className="text-slate-400 tabular-nums">({wiz.score.rows.map(r => `${r[1]} ${r[2]}`).join(' · ')})</span>
                    : <span className="text-slate-500">(no fact-check book for this video)</span>}
                </label>
                {/* What the render will do and cost, before anything is spent (GAP-18). */}
                {!wiz.busy && <Preflight base={base} keep={keepSettings} onKeep={setKeepSettings} stamp={`${wiz.renderedAt ?? 0}|${wiz.state}`} />}
                <CostBox videoId={videoId} planId={planId} />
                <RenderLog base={base} live={!!wiz.busy} />
                {/* Every render and re-render with what it cost (Nishad, 2026-12-04). */}
                {(wiz.renders ?? []).length > 0 && <div className="rounded border border-slate-800 p-1.5 text-[11px] flex flex-col gap-0.5">
                  <span className="text-[10px] uppercase tracking-wider text-slate-500">Renders of this draft — {wiz.renders!.length} · AI total ${wiz.renders!.reduce((a, x) => a + (x.usd || 0), 0).toFixed(3)}</span>
                  {wiz.renders!.map((x, i) => (
                    <span key={i} className="tabular-nums text-slate-300">{new Date(x.at * 1000).toLocaleString()} · {Math.floor((x.length || 0) / 60)}:{String(Math.round((x.length || 0) % 60)).padStart(2, '0')}
                      {' · '}<b className="text-emerald-300">${(x.usd ?? 0).toFixed(3)}</b>{x.estimated ? <span className="text-slate-500"> (spent on this draft since the render before — recorded before costs were kept)</span> : ''}
                      {x.videoUsd != null && <span className="text-slate-500"> · whole video by then ${x.videoUsd.toFixed(2)}</span>}{i === 0 ? <span className="text-sky-300"> · current</span> : ''}</span>
                  ))}
                </div>}
                {/* Only when a render is actually owed: a current render shows no button (Nishad, 2026-12-01). */}
                {!wiz.busy && wiz.needsRender && <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void render()}
                  title="Makes the voice-overs with the current closing line and pronunciations, then renders the video">{busy === 'render' ? 'Queuing…' : '🎬 Render the video'}</button>}
                {wiz.video && !wiz.busy && !wiz.needsRender && (
                  <div className="flex items-start gap-3 mt-1">
                    <video key={reviewKey} src={`${wiz.video}?v=${wiz.renderedAt ?? 0}`} controls preload="metadata" className="h-[56vh] max-h-[640px] aspect-[9/16] bg-black rounded" />
                    <div className="flex flex-col gap-2 text-[12px] max-w-[420px]">
                      <span className="text-slate-300">This is exactly what goes to YouTube. Watch it through; the title, the thumbnails and the description are written after, from this video.</span>
                      {isReviewed
                        ? <span className="text-emerald-300">✓ Reviewed — ready to upload.</span>
                        : <button className={`${btn} border-emerald-600 text-emerald-100`} onClick={() => void pass()}>✓ I watched it — looks right</button>}
                    </div>
                  </div>
                )}
              </div>
            </section>
          )}

          {step === 5 && (
            <section className="flex flex-col gap-3">
              {!isReviewed && <span className="text-amber-300">Watch the video in the Render step and press &quot;I watched it&quot; first.</span>}
              {/* Two channels, two cards (Nishad, 2026-12-05): the full video to YouTube; the teaser to Instagram and YouTube Shorts. */}
              <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] gap-3 items-start">
                <div className="rounded-lg border border-slate-800 bg-slate-950/40 p-3 flex flex-col gap-2">
                  <label className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-slate-300">
                    <input type="checkbox" checked={toYt} onChange={e => setToYt(e.target.checked)} disabled={yt.done && !yt.pub.stale} />
                    Full video → YouTube <span className="ml-1 rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-slate-300">Private — you make it public</span></label>
                  <div className="flex items-start gap-3">
                    <div className="flex min-w-0 flex-col gap-1">
                      <span className="text-[12px] font-semibold text-slate-100 line-clamp-2">{title || 'No title yet'}</span>
                      <span className={`text-[11px] ${yt.done ? 'text-emerald-300' : 'text-slate-400'}`}>{ytLabel}</span>
                      {yt.pub.url && <a href={yt.pub.url} target="_blank" rel="noreferrer" className="text-[11px] text-sky-300 underline">{yt.pub.url}</a>}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {(!yt.done || yt.pub.stale) && canSend && <button disabled={sending} onClick={() => void sendOnly('yt')} className={`${btn} border-red-500 text-red-100`}>{yt.done ? 'Update YouTube' : 'Upload to YouTube'}</button>}
                    {/* YouTube cannot swap a video's file: a new render goes up by deleting the old video first (BUG-2081). */}
                    {yt.done && <button disabled={sending || yt.busy || !canSend} onClick={() => void redoYt()}
                      title={canSend ? 'Delete this video on YouTube and upload the current render in its place (Private)' : 'Render the new version and watch it first'}
                      className={`${btn} border-rose-500 text-rose-100`}>Delete on YouTube &amp; upload again</button>}
                  </div>
                  {yt.error && !(yt.done && !yt.pub.stale) && (needsSignIn(yt.error) ? <YoutubeSignIn error={yt.error} retry={async () => { try { await api('/api/youtube/videos'); return true; } catch { return false; } }} auto onSignedIn={() => void (yt.done ? yt.update() : yt.start())} />
                    : <span className="text-[11px] text-rose-300">{yt.error}</span>)}
                  {yt.pub.state === 'failed' && !yt.done && <span className="text-[11px] text-rose-300">{yt.pub.error}</span>}
                </div>
                {wiz.rendered && !wiz.needsRender
                  ? <TeaserCard base={base} planId={planId} youtubeDone={yt.done} onState={setTeaser}
                      instagram={<>
                        <label className="flex items-center gap-2 text-[11px]"><input type="checkbox" checked={toIg} onChange={e => setToIg(e.target.checked)} disabled={ig.done} />
                          <span>Instagram Reel — <b className="text-pink-300">Public the moment it is processed</b></span></label>
                        <span className={`text-[11px] ${ig.done ? 'text-pink-200' : 'text-slate-400'}`}>📸 {igLabel}{ig.ig.permalink && <> · <a href={ig.ig.permalink} target="_blank" rel="noreferrer" className="underline">{ig.ig.permalink}</a></>}</span>
                        {!ig.done && canSend && <button disabled={sending || ig.busy || !teaser?.reviewed} onClick={() => void sendOnly('ig')} title={teaser?.reviewed ? 'Post the teaser as a Reel — public' : 'Watch the teaser first'}
                          className={`${btn} self-start border-pink-500 text-pink-100`}>{ig.busy ? '⏳ Instagram is processing…' : 'Post to Instagram'}</button>}
                        {ig.ig.note && !ig.done && <span className="text-[11px] text-amber-300">{ig.ig.note}</span>}
                        {!ig.done && igError(ig.ig, ig.error) && (needsFacebookSignIn(igError(ig.ig, ig.error))
                          ? <YoutubeSignIn provider="facebook" error={igError(ig.ig, ig.error)} retry={instagramConnected} onSignedIn={() => void ig.postNow()} />
                          : <span className="text-[11px] text-rose-300">{igError(ig.ig, ig.error)}</span>)}
                      </>} />
                  : <div className="rounded-lg border border-slate-800 p-3 text-[11px] text-slate-500">The teaser is made from the render — render the video first.</div>}
              </div>
              <LessonsBox base={base} />
            </section>
          )}
        </div>
      )}
      {reuse && <DescriptionPicker onClose={() => setReuse(false)} onPick={(v, withTags) => {
        setDesc(v.description);
        if (withTags) setTags(t => [...new Set([...t.split(/\s+/).filter(Boolean), ...v.tags.map(x => '#' + x.replace(/\s+/g, ''))])].join(' '));
        setDirty(true);
      }} />}
</>;
  if (inline) return (
    <div className="flex flex-col h-full min-h-0 text-[12px]">
      <div className="flex items-center gap-2 px-3 py-1.5 border-b border-slate-800">
        <span className="text-[11px] text-slate-400">{[wiz?.project && `P${wiz.project}`, wiz?.sid && `S${wiz.sid}`].filter(Boolean).join(' · ')} · Tab {step + 5} · {STEPS[step]}</span>
        {extras}
        <button disabled={blocked || hideAccept} onClick={() => void next()}
          className="ml-auto px-3 py-1 rounded text-xs font-semibold border border-amber-500 bg-amber-600/30 text-amber-50 disabled:opacity-40">{nextLabel}</button>
      </div>
      <div className="flex-1 min-h-0 overflow-auto p-3">{content}</div>
    </div>
  );
  return (
        <Dialog title={`Upload — ${[wiz?.project && `P${wiz.project}`, wiz?.sid && `S${wiz.sid}`].filter(Boolean).join(' · ')}${wiz?.project || wiz?.sid ? ' — ' : ''}${STEPS[step]}`} onClose={() => void close()} onAccept={blocked || hideAccept ? undefined : () => void next()} acceptLabel={nextLabel} width="w-[96vw] h-[92vh]"
      actionsTop extra={extras}>
      {content}
    </Dialog>
  );
}

// The Audio step (Nishad, 2026-12-01): the report's corrections carried into the voice. Each point shows the report as
// it stands next to what the voice reads now; ticked points are taken from the report again and the short is rendered
// with new voices (translation, condensing and English letters redone from the corrected text).
interface AudioPoint { itemId: string; reportHeading: string; reportText: string; heading: string; body: string; edited: boolean; state: 'report' | 'stale' | 'unknown' | 'current'; good?: boolean; tone: string; picPrompt: string; pics: Array<{ url: string; title: string; mention: string; at: number | null }>; voice: string; dur?: number; countries?: string[]; map?: boolean; scene?: SceneBrief | null; autoTone?: string; voiceReady?: boolean }
// What the scene plan shows on a point (BUG-2117): one Gemini call over the whole script chose it.
interface SceneBrief { scene: number; kind: SceneKind; suggested: string; value: number; intensity: number; look: string; reason: string; mention: string; edited: boolean; stale: boolean; url: string; clip: string; clipPreview?: string; title: string; error: string; beats?: Array<{ kind: string; mention: string; what: string; url: string; clip: string; clipPreview: string; title: string; page: string; error: string; i: number; paper?: { tag: string; title: string; text: string } | null }> }
const BEAT_LABEL: Record<string, string> = { document: '📜 Law / document', news: '📰 News report', picture: '🖼 Picture', study: '📄 Study', chart: '📊 Chart', timeline: '🕰 Timeline', datamap: '🗺 Data map' };
// The kinds ＋ Add offers: the searched ones, and a law paper the operator types himself (no AI, BUG-2165).
const ADD_KIND: Record<string, string> = { paper: '📜 Law paper (you type it)', ...BEAT_LABEL };
type SceneKind = 'picture' | 'incident' | 'study' | 'chart' | 'timeline' | 'text';
const SCENE_KINDS: Array<[SceneKind, string]> = [['text', 'Text scroll'], ['picture', 'Picture'], ['incident', 'Incident + headline'], ['study', 'Study paper cut'], ['chart', 'Animated chart'], ['timeline', 'Timeline']];

function AudioStep({ base, wiz, onWiz }: { base: string; wiz: Wiz; onWiz: (w: Wiz) => void }) {
  // One sound at a time (Nishad, 2026-12-04, BUG-2166): a voice or preview that starts pauses every other one playing. A
  // muted video (the map tour that follows the voice) is never paused by this.
  useEffect(() => {
    const onPlay = (e: Event) => {
      const me = e.target as HTMLMediaElement;
      if (!(me instanceof HTMLMediaElement) || me.muted) return;
      document.querySelectorAll<HTMLMediaElement>('audio, video').forEach(m => { if (m !== me && !m.muted && !m.paused) m.pause(); });
    };
    document.addEventListener('play', onPlay, true);
    return () => document.removeEventListener('play', onPlay, true);
  }, []);
  const [pts, setPts] = useState<AudioPoint[] | null>(null);
  const [sets, setSets] = useState<Array<{ key: string; label: string; was: unknown; now: unknown; changed: boolean }>>([]);
  const tickKey = `audio:tick:${base}`;
  const [tick, setTickRaw] = useState<string[]>([]);
  const setTick: typeof setTickRaw = v => setTickRaw(prev => { const n = typeof v === 'function' ? v(prev) : v; setUiSetting(tickKey, n.join(',') || ' '); return n; });
  const [cardSample, setCardSample] = useState<CardSample | null>(null);
  const [busy, setBusy] = useState(false);
  const [lang, setLang] = useState('');
  const [tones, setTones] = useState<{ list: string[]; def: string; works: boolean }>({ list: [], def: 'plain', works: true });
  const [welcome, setWelcome] = useState<{ heading: string; body: string } | null>(null);
  type AudioState = { points: AudioPoint[]; settings: typeof sets; lang: string; tones: string[]; defaultTone: string; toneWorks: boolean; welcome?: { heading: string; body: string } };
  const show = (a: AudioState) => { setPts(a.points); setWelcome(a.welcome ?? { heading: '', body: '' }); setSets(a.settings); setLang(a.lang); setTones({ list: a.tones, def: a.defaultTone, works: a.toneWorks });
    // The ticks are kept per short (Nishad, 2026-12-04: every setting here persists for the project); the first time, the
    // points the report changed are ticked.
    const kept = getUiSetting(tickKey);
    const ids = a.points.map(p => p.itemId);
    setTick(kept != null && kept !== '' ? kept.split(',').filter(x => ids.includes(x)) : a.points.filter(p => p.state === 'unknown' && !p.edited).map(p => p.itemId)); };
  const load = () => api<AudioState>(`${base}/audio`).then(show).catch(() => setPts([]));
  useEffect(() => { if (!wiz.busy) void load(); }, [base, wiz.busy]); // eslint-disable-line react-hooks/exhaustive-deps
  // The scene plan, made once on opening (BUG-2117): what each scene shows, from one look at the whole script.
  const [planning, setPlanning] = useState('');
  const planScenes = async (force: boolean) => {
    setPlanning(force ? 'Planning the scenes again…' : 'Planning what each scene shows…');
    const a = await attempt(api<AudioState>(`${base}/audio/scenes`, { method: 'POST', json: { force } }), 'Scene plan');
    setPlanning('');
    if (a) show(a);
  };
  // Find all visuals keeps its log on the server, so it is still there after a tab change (Nishad, 2026-12-04).
  const [findLog, setFindLog] = useState<{ running: boolean; lines: Array<[number, string]> }>({ running: false, lines: [] });
  const [logOpen, setLogOpenRaw] = useState(() => getUiSetting(`audio:findLogOpen:${base}`) === '1');
  const setLogOpen: typeof setLogOpenRaw = v => setLogOpenRaw(prev => { const n = typeof v === 'function' ? v(prev) : v; setUiSetting(`audio:findLogOpen:${base}`, n ? '1' : '0'); return n; });
  const readLog = () => api<typeof findLog>(`${base}/audio/scenes/log`).then(l => { setFindLog(prev => { if (prev.running && !l.running) void load(); return l; }); return l; }).catch(() => null);
  useEffect(() => { void readLog(); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!findLog.running) return;
    const id = window.setInterval(() => void readLog(), 2000);
    return () => window.clearInterval(id);
  }, [findLog.running]); // eslint-disable-line react-hooks/exhaustive-deps
  const findVisuals = async () => {
    setFindLog({ running: true, lines: [] });
    setLogOpen(true);
    const a = await attempt(api<AudioState>(`${base}/audio/scenes/find`, { method: 'POST' }), 'Find the visuals');
    void readLog();
    if (a) show(a);
  };
  useEffect(() => { void planScenes(false); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  const visual = (pts ?? []).filter(p => p.scene && p.scene.kind !== 'text').length;
  const remake = async (refresh: boolean) => {
    if (!await confirmRebuild(wiz, base)) return;
    setBusy(true);
    if (refresh && tick.length) await attempt(api(`${base}/audio/refresh`, { method: 'POST', json: { ids: tick, includeEdited: true } }), 'Take from the report');
    const w = await attempt(api<Wiz>(`${base}/rerender`, { method: 'POST' }), 'Render');
    setBusy(false);
    if (w) { onWiz(w); notify('Remaking the voices and the video — this takes a few minutes.'); }
  };
  const toggle = (id: string) => setTick(t => (t.includes(id) ? t.filter(x => x !== id) : [...t, id]));
  // The closing line is ONE program-wide setting (Settings → Closing line): saved here, every short's last point ends
  // with it from its next remake on. Both languages are sent because the settings call replaces the pair.
  const [plug, setPlug] = useState<{ English: string; Malayalam: string } | null>(null);
  const [plugText, setPlugText] = useState('');
  const plugLang = (lang === 'English' ? 'English' : 'Malayalam') as 'English' | 'Malayalam';
  useEffect(() => { void api<{ plug: { English: string; Malayalam: string } }>('/api/settings').then(st => { setPlug(st.plug); setPlugText(st.plug[plugLang] ?? ''); }).catch(() => {}); }, [plugLang]);
  useUnsaved('plug', 'the closing line', !!plug && plugText.trim() !== (plug[plugLang] ?? '').trim());
  const savePlug = async () => {
    if (!plug) return;
    const next = { ...plug, [plugLang]: plugText.trim() };
    const r = await attempt(api('/api/settings', { method: 'PUT', json: { plug: next } }), 'Closing line');
    if (r) { setPlug(next); notify('Closing line saved for every video. Sample the last point to hear it.'); void load(); }
  };
  return (
    <div className="flex gap-4 items-start">
    <section className="flex-1 min-w-0 flex flex-col gap-2 max-w-[1200px]">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">The voice-over — from the report as it stands now</span>
        <PlayAll points={pts ?? []} />
        {/* Only the titles voiced again (BUG-2143): the ticked points, or every point; bodies are reused. */}
        <button className={`${btn} border-sky-700 text-sky-100`} disabled={busy || wiz.busy || !pts?.length}
          title="A new Gemini reading of each title; the body voices are kept. The next render rebuilds only those cards."
          onClick={() => void (async () => { if (!await askConfirm('Read the titles again?', `This makes a NEW reading of ${tick.length || 'every'} title${tick.length === 1 ? '' : 's'} (Gemini) and the next render uses them instead of the ones in the video.`, { label: 'New title takes' })) return; setBusy(true); const r = await attempt(api(`${base}/audio/titles`, { method: 'POST', json: { ids: tick } }), 'Title voices'); setBusy(false); if (r) { notify(`Titles voiced again: ${tick.length || 'every'} point${tick.length === 1 ? '' : 's'}. Render to put them in the video.`); void load(); } })()}>
          {`↻ New title take${tick.length === 1 ? '' : 's'} for ${tick.length ? `the ${tick.length} ticked` : 'every'} point${tick.length === 1 ? '' : 's'}`}</button>
        <label className="ml-auto flex items-center gap-1 text-[11px] text-slate-300"><input type="checkbox" disabled={!pts?.length} checked={!!pts?.length && tick.length === pts.length}
          onChange={e => setTick(e.target.checked ? (pts ?? []).map(p => p.itemId) : [])} />Select all points</label>
        <button className={`${btn} border-fuchsia-600 text-fuchsia-100`} disabled={busy || wiz.busy || !tick.length} onClick={() => void remake(true)}>
          {`Take the ${tick.length} ticked point${tick.length === 1 ? '' : 's'} from the report and remake the audio`}
        </button>
        <button className={`${btn} border-slate-700 text-slate-300`} disabled={busy || wiz.busy} onClick={() => void remake(false)} title="New voices from the scripts as they are, with today's Settings, closing line and pronunciations; the video is rendered again">Remake with the scripts as they are</button>
      </div>
      {/* The short's pixelation switch (BUG-1999), back on screen (Nishad, 2026-12-04). */}
      <label className="flex items-center gap-2 rounded border border-slate-800 p-2 text-[12px] text-slate-200"
        title="Faces, phone numbers, social handles, links, e-mail and address lines in the source clips are pixelated. Takes effect at the next render (the clips are made again).">
        <input type="checkbox" checked={!!wiz.blur} disabled={busy || wiz.busy}
          onChange={e => void attempt(api<Wiz>(`${base}/blur`, { method: 'PUT', json: { on: e.target.checked } }), 'Pixelate').then(w => { if (w) onWiz(w); })} />
        Pixelate faces and personal details in the clips
        <span className="text-[11px] text-slate-500">{wiz.blurDefault ? '(on by default: the video is from Facebook or Instagram)' : '(off by default for this source)'}{wiz.blurChanged ? ' · changed since the last render — render again' : ''}</span>
      </label>
      <label className="flex items-center gap-2 rounded border border-slate-800 p-2 text-[12px] text-slate-200"
        title="The spoken words written on the original video's clips. Off: the clips play with no subtitles; the narration's scrolling text stays. Takes effect at the next render (the clips are made again).">
        <input type="checkbox" checked={wiz.clipSubs !== false} disabled={busy || wiz.busy}
          onChange={e => void attempt(api<Wiz>(`${base}/clip-subs`, { method: 'PUT', json: { on: e.target.checked } }), 'Subtitles').then(w => { if (w) onWiz(w); })} />
        Subtitles on the original video&apos;s clips
        <span className="text-[11px] text-slate-500">(the narration&apos;s scrolling text stays either way){wiz.clipSubsChanged ? ' · changed since the last render — render again' : ''}</span>
      </label>
      <div className="rounded border border-slate-800 p-2 flex flex-col gap-1">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">Taken from today&apos;s Settings on every remake{sets.some(x => x.changed) ? ' — changed since this short was made:' : ' — nothing changed since this short was made'}</span>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(230px,1fr))] gap-x-4 gap-y-0.5 text-[11px]">
          {sets.map(x => (
            <span key={x.key} className={x.changed ? 'text-amber-200' : 'text-slate-500'}>{x.label}: {x.changed ? <>{String(x.was)} → <b>{String(x.now)}</b></> : String(x.now)}</span>
          ))}
        </div>
        <span className="text-[10px] text-slate-500">Also picked up: the closing line, your pronunciations, the scene plan's visuals and the thumbnails you chose.</span>
      </div>
      <div className="rounded border border-slate-800 p-2 flex flex-col gap-1">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">Closing line ({plugLang}) — said at the end of the last point of EVERY video, not just this one</span>
        <div className="flex gap-1.5 items-start">
          <textarea value={plugText} onChange={e => setPlugText(e.target.value)} rows={2} disabled={!plug} className="flex-1 bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <button className={`${btn} border-amber-600 text-amber-100`} disabled={!plug || !plugText.trim() || plugText.trim() === (plug?.[plugLang] ?? '').trim()} onClick={() => void savePlug()}>Save for all videos</button>
        </div>
      </div>
      <div className="rounded border border-slate-800 p-2 flex items-center gap-2 flex-wrap text-[11px]">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">Scene plan</span>
        <span className="text-slate-300">{visual} of {pts?.length ?? 0} scenes show a visual, the rest are text scroll. Each point&apos;s tone follows how harsh it is, unless you pick one.</span>
        <button className={`${btn} ml-auto border-sky-700 text-sky-100`} disabled={!!planning || findLog.running || !pts?.length} onClick={() => void findVisuals()} title="Searches each picture, has Gemini check it shows what the scene means, looks up the studies and the figures, and draws the paper cuts and charts. The render does this too.">{findLog.running ? 'Finding visuals…' : 'Find all visuals now'}</button>
        <button className={`${btn} border-slate-700 text-slate-300`} disabled={!!planning} onClick={() => void planScenes(true)} title="One new look at the whole script: new visuals and new tones (your own changes to a scene are kept while its text is the same)">Plan again</button>
        {planning && <span className="w-full text-sky-300">{planning}</span>}
        {findLog.lines.length > 0 && (
          <div className="w-full flex flex-col gap-0.5">
            <button onClick={() => setLogOpen(o => !o)} className="self-start text-[11px] text-sky-300 hover:text-sky-200">
              {logOpen ? '▾' : '▸'} {findLog.running ? '⏳ ' : ''}Find visuals log · {findLog.lines[findLog.lines.length - 1][1]}</button>
            {logOpen && <div className="max-h-[220px] overflow-auto rounded border border-slate-800 bg-[#0d1117] p-1.5 font-mono text-[10px] leading-snug">
              {findLog.lines.map(([t, m], k) => (
                <div key={k} className={/failed/i.test(m) ? 'text-rose-300' : /nothing found/.test(m) ? 'text-amber-300' : 'text-slate-300'}>
                  <span className="text-slate-500 tabular-nums">{new Date(t * 1000).toLocaleTimeString()}</span> {m}</div>
              ))}
            </div>}
          </div>
        )}
      </div>
      {wiz.busy && <span className="text-amber-300 text-[12px]">⏳ Remaking — {wiz.state}. The points refresh when it is done.</span>}
      {wiz.error && !wiz.busy && <span className="text-rose-300 text-[12px]">⚠️ {wiz.error}</span>}
      {welcome && <WelcomePoint base={base} heading={welcome.heading} body={welcome.body} onSaved={() => void load()} />}
      {!pts ? <span className="text-slate-500">Loading…</span> : pts.map((p, n) => (
        <AudioPointCard key={p.itemId} p={p} n={n} base={base} lang={lang} tones={tones} ticked={tick.includes(p.itemId)}
          onTick={() => toggle(p.itemId)} onSaved={() => void load()} onSample={setCardSample} />
      ))}
    </section>
    <CardLook lang={lang} picture={wiz.sends?.instagram ? `${wiz.sends.instagram}?v=${wiz.sendsAt?.instagram ?? 0}` : (wiz.thumbs?.['9:16']?.url || '')} sample={cardSample} first={pts?.[0] ?? null} />
    </div>
  );
}

// One point of the Audio step: the report now on the left; on the right the text the voice reads, editable — Save keeps
// it (marked edited by hand), Sample voices it exactly as the render will, so the remake reuses that same file.
function AudioPointCard({ p, n, base, lang, tones, ticked, onTick, onSaved, onSample }: {
  p: AudioPoint; n: number; base: string; lang: string; tones: { list: string[]; def: string; works: boolean }; ticked: boolean; onTick: () => void; onSaved: () => void;
  /** The card as the sample plays it, for the look preview on the right (BUG-2071). */
  onSample: (s: CardSample) => void;
}) {
  const lastSample = useRef<Omit<CardSample, 'audio'> | null>(null);
  const [heading, setHeading] = useState(p.heading);
  const [body, setBody] = useState(p.body);
  const marks = useMemo(() => visualMarks(body, p.pics, p.scene), [body, p.pics, p.scene]);
  const [voice, setVoice] = useState(p.voice);
  const [busy, setBusy] = useState<'' | 'save' | 'sample' | 'title'>('');
  // A fresh copy from the server replaces only what was not changed here since the last one: an autosave coming back
  // while the operator types on must not take his newest words away.
  const seen = useRef({ heading: p.heading, body: p.body });
  useEffect(() => {
    setHeading(h => (h === seen.current.heading ? p.heading : h));
    setBody(b => (b === seen.current.body ? p.body : b));
    setVoice(p.voice);
    seen.current = { heading: p.heading, body: p.body };
  }, [p.heading, p.body, p.voice]);
  const dirty = heading !== p.heading || body !== p.body;
  useUnsaved(`point:${p.itemId}`, `the text of point ${n + 1}`, dirty);
  // What to show on this card, kept as typed per short and point until a search saves it on the server.
  const promptKey = `audio:picPrompt:${base}:${p.itemId}`;
  const [prompt, setPromptRaw] = useState(() => getUiSetting(promptKey) ?? p.picPrompt);
  const setPrompt = (v: string) => { setPromptRaw(v); setUiSetting(promptKey, v); };
  const [found, setFound] = useState<Array<{ query: string; mention: string; credit?: string; spoken: boolean | null; candidates: Array<{ url: string; title: string }> }> | null>(null);
  const [searching, setSearching] = useState(false);
  // A picture opened large (Nishad, 2026-12-04): a click on any picture shows it whole; a search result is put on the card from there.
  const [zoom, setZoom] = useState<{ url: string; title: string; pick?: () => void } | null>(null);
  const findPics = async () => {
    setSearching(true);
    const r = await attempt(api<{ results: NonNullable<typeof found> }>(`${base}/audio/pictures/search`, { method: 'POST', json: { itemId: p.itemId, prompt } }), 'Pictures');
    setSearching(false);
    if (r) setFound(r.results);
  };
  // A picture from the clipboard (Nishad, 2026-12-04): the button reads it, or Ctrl+V in the box; Gemini places it.
  const pasteBlob = async (blob: Blob) => {
    setSearching(true);
    const image = await new Promise<string>(ok => { const fr = new FileReader(); fr.onload = () => ok(String(fr.result)); fr.readAsDataURL(blob); });
    const r = await attempt(api<NonNullable<typeof found>[number]>(`${base}/audio/pictures/paste`, { method: 'POST', json: { itemId: p.itemId, image } }), 'Paste the picture');
    setSearching(false);
    // A pasted picture is the operator's own choice: it goes on the card at once at the word Gemini found. Left as a
    // suggestion, it was lost on the next page reload (BUG-2134, six pastes in V108 S76). No word → a suggestion to place.
    const c = r?.candidates[0];
    if (r && c && r.mention && body.toLowerCase().includes(r.mention.toLowerCase())) await pickPic(c.url, c.title, r.mention, r.credit);
    else if (r) setFound(f => [r, ...(f ?? [])]);
  };
  const pasteClip = async () => {
    try {
      for (const item of await navigator.clipboard.read()) {
        const type = item.types.find(t => t.startsWith('image/'));
        if (type) { await pasteBlob(await item.getType(type)); return; }
      }
      notify('The clipboard holds no picture — copy an image first.', 'error');
    } catch { notify('The browser would not read the clipboard — click in the box and press Ctrl+V instead.', 'error'); }
  };
  const onPasteBox = (e: React.ClipboardEvent) => {
    const f = Array.from(e.clipboardData.files).find(x => x.type.startsWith('image/'));
    if (f) { e.preventDefault(); void pasteBlob(f); }
  };
  const pickPic = async (url: string, title: string, mention: string, credit?: string) => {
    const r = await attempt(api(`${base}/audio/pictures`, { method: 'POST', json: { itemId: p.itemId, url, title, mention, credit } }), 'Add the picture');
    if (r) { notify('Picture added — it goes on the card at the next remake.'); onSaved(); }
  };
  const dropPic = async (url: string) => {
    const r = await attempt(api(`${base}/audio/pictures`, { method: 'DELETE', json: { itemId: p.itemId, url } }), 'Remove the picture');
    if (r) onSaved();
  };
  const audioRef = useRef<HTMLAudioElement>(null);
  const setMap = async (on: boolean) => {
    if (await attempt(api(`${base}/audio/map`, { method: 'PUT', json: { itemId: p.itemId, on } }), 'Map')) onSaved();
  };
  const setTone = async (tone: string) => {
    const r = await attempt(api(`${base}/audio/tone`, { method: 'PUT', json: { itemId: p.itemId, tone } }), 'Tone');
    if (r) onSaved();
  };
  const save = async () => {
    setBusy('save');
    const r = await attempt(api(`${base}/audio/script`, { method: 'PUT', json: { itemId: p.itemId, heading, body, lang } }), 'Save the text');
    setBusy('');
    if (r) onSaved();
    return r;
  };
  // The text saves itself (Nishad, 2026-12-04: corrections typed here were lost when he went to Render without pressing
  // Save): 1.5 s after the last keystroke, and at once when the card goes away (a tab change, a reload of the step).
  useEffect(() => {
    if (!dirty) return;
    const t = window.setTimeout(() => void save(), 1500);
    return () => window.clearTimeout(t);
  }, [heading, body]); // eslint-disable-line react-hooks/exhaustive-deps
  const latest = useRef({ heading, body, dirty });
  latest.current = { heading, body, dirty };
  useEffect(() => () => {
    const l = latest.current;
    if (l.dirty) void api(`${base}/audio/script`, { method: 'PUT', json: { itemId: p.itemId, heading: l.heading, body: l.body, lang } }).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const sample = async () => {
    if (dirty && !(await save())) return;
    type S = { url: string } & Omit<CardSample, 'audio'>;
    // Green: the voice made for this text is played back as it was kept — nothing worked out again, it starts at once.
    // Fuchsia (or no kept sample): the voice is made, once (BUG-2164).
    const kept = !dirty && p.voiceReady ? await api<S>(`${base}/audio/sample?itemId=${encodeURIComponent(p.itemId)}`).catch(() => null) : null;
    if (!kept) setBusy('sample');
    const r = kept ?? await attempt(api<S>(`${base}/audio/sample`, { method: 'POST', json: { itemId: p.itemId } }), 'Sample');
    setBusy('');
    if (r) { lastSample.current = { words: r.words, nHeading: r.nHeading, tag: r.tag, color: r.color, map: r.map ?? null, visuals: r.visuals ?? [] }; setVoice(r.url); window.setTimeout(() => void audioRef.current?.play(), 50); if (!kept) onSaved(); }
  };
  return (
    <div className={`rounded border p-2 flex flex-col gap-1.5 ${ticked ? 'border-amber-600' : 'border-slate-800'}`}>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-1.5 text-[12px] text-slate-200"><input type="checkbox" checked={ticked} onChange={onTick} />Point {n + 1}</label>
        {voice && <audio ref={audioRef} src={voice} controls preload="none" className="ml-auto h-7 w-[320px]"
          onPlay={() => lastSample.current && onSample({ ...lastSample.current, audio: audioRef.current })} />}
      </div>
      <div className="text-[11px]">
        <div className="flex flex-col gap-1">
          <div className="flex items-center gap-2">
            <span className="text-[10px] uppercase tracking-wider text-slate-500">What the voice reads — edit it, sample it</span>
            <label className="ml-auto flex items-center gap-1 text-[11px] text-slate-400" title={tones.works ? 'How this point is said. Sample to hear it.' : 'The current voice model ignores tone (Settings → Voice → a v3/v4 ElevenLabs model uses it)'}>Tone
              <select value={p.tone} disabled={!!busy} onChange={e => void setTone(e.target.value)} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-[11px] text-slate-100">
                <option value="">{p.autoTone ? `Auto by intensity (${p.autoTone})` : `Settings (${tones.def})`}</option>
                {tones.list.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
              {!tones.works && <span className="text-amber-300">ignored by this model</span>}
            </label>
          </div>
          <input value={heading} onChange={e => setHeading(e.target.value)} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] font-semibold text-slate-100" />
          <MarkedTextarea value={body} onChange={setBody} rows={Math.min(10, Math.max(3, Math.ceil(body.length / 90)))} marks={marks}
            className="w-full border border-slate-700 rounded px-2 py-1 text-[12px] leading-[1.5] text-slate-200" />
          {marks.length > 0 && <div className="flex gap-3 text-[10px] text-slate-400">
            {MARK_LABEL.filter(([k]) => marks.some(m => m.kind === k)).map(([k, label]) => <span key={k} className="flex items-center gap-1"><span className={`inline-block w-3 h-2.5 rounded-sm ${MARK_BG[k]}`} />{label}</span>)}
          </div>}
          <div className="flex gap-1.5">
            <button className={`${btn} border-slate-700 text-slate-200`} disabled={!!busy || !dirty} onClick={() => void save()}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
            {/* Green: the voice for this text is already made, playing it is free. Fuchsia: a new voice is made (billed) (BUG-2164). */}
            <button className={`${btn} ${p.voiceReady && !dirty ? 'border-emerald-600 bg-emerald-900/30 text-emerald-100' : 'border-fuchsia-600 text-fuchsia-100'}`} disabled={!!busy} onClick={() => void sample()}
              title={p.voiceReady && !dirty ? 'Already voiced for this text and tone — plays at once, nothing is billed' : 'Makes a new voice for this text (ElevenLabs, billed); the render then reuses it'}>
              {busy === 'sample' ? 'Voicing…' : dirty ? '▶ Save & make voice' : p.voiceReady ? '▶ Play (voiced)' : '▶ Make voice'}</button>
            {p.voiceReady && !dirty ? <span className="self-center text-[10px] text-emerald-300">free</span>
              : <Est parts={[['voice', 1]]} note="A new voice for this text; the render reuses it." />}
            <button className={`${btn} border-sky-700 text-sky-100`} disabled={!!busy || dirty} title="A new Gemini reading of this point's title; its body voice is kept (BUG-2143)"
              onClick={() => void (async () => { if (!await askConfirm('Read the title again?', 'This makes a NEW reading of this title (Gemini, under a cent) and the next render uses it instead of the one in the video. To hear the current one, press ▶ Play (voiced).', { label: 'New title take' })) return; setBusy('title'); const r = await attempt(api(`${base}/audio/titles`, { method: 'POST', json: { ids: [p.itemId] } }), 'Title voice'); setBusy(''); if (r) { onSaved(); notify('Title voiced again — press Sample to hear it.'); } })()}>
              {busy === 'title' ? 'Voicing…' : '↻ New title take'}</button>
            <TakeRecorder base={base} itemId={p.itemId} n={n} dirty={dirty} save={save} />
            <PointPreview base={base} itemId={p.itemId} n={n} dirty={dirty} save={save} />
            <PointPreview base={base} itemId={p.itemId} n={n} dirty={dirty} save={save} short />
            {/* A point marked Good becomes a worked example for future narrations in this language (lessons.py, 2026-12-04). */}
            <button className={`${btn} ${p.good ? 'border-amber-400 bg-amber-500/20 text-amber-100' : 'border-slate-700 text-slate-300'}`} disabled={!!busy || dirty}
              title={p.good ? 'Marked Good: its text is an example for future videos. Click to unmark.' : 'Mark this narration Good: future videos in this language are written to match it (save first)'}
              onClick={() => void attempt(api(`${base}/good`, { method: 'PUT', json: { itemId: p.itemId, good: !p.good } }), 'Good').then(r => { if (r) onSaved(); })}>
              {p.good ? '★ Good' : '☆ Mark Good'}</button>
            {dirty &&<span className="text-[10px] text-amber-300 self-center">not saved</span>}
          </div>
        </div>
      </div>
      {p.scene && <SceneRow s={p.scene} base={base} itemId={p.itemId} onSaved={onSaved} />}
      {/* Countries named in the text: a map tour that zooms to each one as it is said (BUG-2090). */}
      {(p.countries?.length ?? 0) > 0 && (
        <label className="flex items-center gap-2 border-t border-slate-800 pt-1.5 text-[11px] text-slate-300">
          <input type="checkbox" checked={!!p.map} onChange={e => void setMap(e.target.checked)} />
          🗺 Show map
          <span className="text-slate-500">— zooms to each country as it is said: {p.countries!.join(', ')}</span>
        </label>
      )}
      <div className="flex flex-col gap-1 border-t border-slate-800 pt-1.5">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">Pictures on this card — say what to show and when</span>
        <div className="flex gap-1.5">
          <textarea value={prompt} onChange={e => setPrompt(e.target.value)} onPaste={onPasteBox} rows={1}
            placeholder="e.g. the NIDDK logo when he says NIDDK; a photo of Dr Esposito — or paste a picture here (Ctrl+V)" className="flex-1 resize-y bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <button className={`${btn} border-sky-700 text-sky-100`} disabled={searching} onClick={() => void findPics()}
            title={prompt.trim() ? 'Search for what you typed' : "Nothing typed: Gemini reads this point's narration and picks what to show"}>{searching ? 'Searching…' : prompt.trim() ? 'Find pictures' : 'Suggest from the text'}</button>
          <Est parts={[['pictureSearch', 1]]} />
          <button className={`${btn} border-slate-600 text-slate-200`} disabled={searching} onClick={() => void pasteClip()}
            title="Paste a picture you copied (from a browser, Gemini, a screenshot): Gemini places it at the right word and reads any credit on it">📋 Paste image</button>
        </div>
        {p.pics.length > 0 && (
          <div className="flex gap-2 flex-wrap">
            {p.pics.map(x => (
              <div key={x.url} className="flex items-center gap-1.5 rounded border border-emerald-800 p-1">
                <img src={x.url} alt="" onClick={() => setZoom({ url: x.url, title: x.title })} title="Click to see it large" className="h-12 w-16 object-cover rounded cursor-zoom-in hover:ring-1 hover:ring-sky-400" />
                <div className="flex flex-col gap-0.5 text-[10px]">
                  <span className="text-slate-200 max-w-[180px] truncate" title={x.title}>{x.title}</span>
                  {/* The word it appears at, editable on every picture (Nishad, 2026-12-04). */}
                  <WordField value={x.mention} body={body} onCommit={w => void pickPic(x.url, x.title, w)} />
                  {x.at !== null ? <span className="text-slate-400">at “{x.mention}” · {x.at.toFixed(1)} s into the card</span>
                    // A picture is timed from the made voice's words: no voice yet is not "not spoken" (P50, 2026-12-04).
                    : !p.voice ? <span className="text-slate-400">appears at “{x.mention}” once the voice is made (Remake or render)</span>
                    : body.toLowerCase().includes(x.mention.toLowerCase()) ? <span className="text-amber-300">“{x.mention}” is in the text but not in the voice made before the last edit — remake the audio</span>
                    : <span className="text-amber-300">“{x.mention}” is not spoken in this voice — not shown</span>}
                </div>
                <button onClick={() => void dropPic(x.url)} className="text-rose-300 hover:text-rose-100 px-1" title="Remove">✕</button>
              </div>
            ))}
          </div>
        )}
        {zoom && <Dialog title={zoom.title || 'Picture'} onClose={() => setZoom(null)} width="w-auto"
          onAccept={zoom.pick ? () => { zoom.pick!(); setZoom(null); } : undefined} acceptLabel="Put it on the card">
          <img src={zoom.url} alt="" className="max-h-[75vh] max-w-[80vw] rounded" />
        </Dialog>}
        {found && found.map((f, k) => (
          <div key={k} className="flex flex-col gap-1">
            <span className="flex items-center gap-1.5 flex-wrap text-[11px] text-slate-300">“{f.query}” — appears at the word
              <WordField value={f.mention} body={body} onCommit={w => setFound(all => (all ?? []).map((x, i) => (i === k ? { ...x, mention: w, spoken: null } : x)))} />
              {f.spoken === false && <span className="text-amber-300"> (not spoken in the current voice: edit the mention after picking, or re-voice)</span>}{!f.candidates.length && <span className="text-amber-300"> — nothing found, try other words</span>}</span>
            {f.query.startsWith('Pasted') && <label className="flex items-center gap-1.5 text-[11px] text-slate-400">Credit (shown small at the bottom)
              <input value={f.credit ?? ''} onChange={e => { const v = e.target.value; setFound(all => (all ?? []).map((x, i) => (i === k ? { ...x, credit: v } : x))); }}
                placeholder="e.g. Fanny K for Octonation" className="flex-1 bg-[#0d1117] border border-slate-700 rounded px-2 py-0.5 text-[11px] text-slate-100" /></label>}
            <div className="flex gap-1.5 overflow-x-auto pb-1">
              {f.candidates.map(c => (
                <button key={c.url} onClick={() => setZoom({ url: c.url, title: c.title, pick: () => { if (!f.mention.trim()) { notify('Type the word it appears at first.', 'error'); return; } void pickPic(c.url, c.title, f.mention, f.credit); } })} title={`${c.title} — click to see it large and put it on the card`}
                  className={`shrink-0 rounded border-2 ${p.pics.some(x => x.url === c.url) ? 'border-amber-400' : 'border-slate-800 hover:border-slate-500'}`}>
                  <img src={c.url} alt="" className="h-20 w-28 object-cover rounded" loading="lazy" />
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// The pre-flight (GAP-18): what the next render will redo and roughly what it costs, before anything is spent, and
// "keep this video's voice settings" (GAP-19). A full video runs 6–15 minutes (2026-12-04) and nothing is padded, so its planned length
// is shown against that range.
interface PreflightState {
  plannedSec: number; floorSec: number; maxSec?: number; underFloor: boolean; voices: number; clipsToTranscribe: number; usd: number;
  points: Array<{ itemId: string; heading?: string; translate: boolean; lengthen: boolean; latinise: boolean; voice: boolean; pictures: boolean }>;
  keepSettings: boolean; voiceSettingsChanged: boolean; nothingChanged: boolean; blurChanged?: boolean; blocking: string[];
}
const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;

function Preflight({ base, keep, onKeep, stamp }: { base: string; keep: boolean; onKeep: (v: boolean) => void; stamp: string }) {
  const [pf, setPf] = useState<PreflightState | null>(null);
  useEffect(() => {
    let live = true;
    void api<PreflightState>(`${base}/preflight?keepSettings=${keep ? 1 : 0}`).then(r => { if (live) setPf(r); }).catch(() => {});
    return () => { live = false; };
  }, [base, keep, stamp]);
  if (!pf) return null;
  const n = (k: 'lengthen' | 'translate' | 'latinise' | 'pictures') => pf.points.filter(p => p[k]).length;
  return (
    <div className="rounded border border-slate-800 bg-slate-900/40 p-2 flex flex-col gap-1 text-[11px]">
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Before rendering</span>
      <span className={pf.underFloor ? 'text-amber-300' : 'text-slate-300'}>
        Planned length <b className="tabular-nums">{mmss(pf.plannedSec)}</b> · a full video runs {mmss(pf.floorSec)}–{mmss(pf.maxSec ?? 900)}{pf.underFloor ? (pf.plannedSec < 180 ? ' — not enough for a full video: it can go up as a Short' : ' — shorter than a full video; nothing is padded') : ''}</span>
      {pf.blurChanged && <span className="text-amber-300">The pixelation was switched since the last render: every clip is encoded again (no AI cost).</span>}
      {pf.nothingChanged ? <span className="text-emerald-300">Nothing changed since the last render: no voice, no transcription, no new encode.</span> : (
        <span className="text-slate-300">
          Redone: {pf.voices} of {pf.points.length} voice-overs{n('lengthen') ? ` · ${n('lengthen')} lengthened by Gemini` : ''}{n('translate') ? ` · ${n('translate')} translated` : ''}
          {n('latinise') ? ` · ${n('latinise')} English words fixed` : ''}{n('pictures') ? ` · pictures found for ${n('pictures')}` : ''}{pf.clipsToTranscribe ? ` · ${pf.clipsToTranscribe} clips transcribed` : ''}
          {' · about '}<b className="tabular-nums">${pf.usd.toFixed(2)}</b></span>
      )}
      {(pf.voiceSettingsChanged || keep) && (
        <label className="flex items-center gap-2 text-slate-300" title="Settings changed since this video was made. Keep its own voice, pace, tone and look instead of re-voicing every point.">
          <input type="checkbox" checked={keep} onChange={e => onKeep(e.target.checked)} /> Keep this video&apos;s own voice settings
        </label>
      )}
      {pf.blocking.map(b => <span key={b} className="text-rose-300">⛔ {b}</span>)}
    </div>
  );
}

// The teaser (2026-12-03): up to 3:00 cut from the reviewed render, ending on "Watch the full video on YouTube". It goes to
// Instagram as a Reel and to YouTube as a Short (Private), both pointing to the full video. Never the full video there.
export interface TeaserState {
  url: string; length: number; at: number; current: boolean; reviewed: boolean; fullOnYouTube: string;
  youtube: { state?: string; url?: string; error?: string; progress?: number };
  build?: { pct?: number };
}

function TeaserCard({ base, planId, youtubeDone, onState, instagram }: {
  base: string; planId: number; youtubeDone: boolean; onState: (t: TeaserState | null) => void; instagram: ReactNode;
}) {
  const [t, setT] = useState<TeaserState | null>(null);
  const [busy, setBusy] = useState<'' | 'build' | 'review' | 'yt'>('');
  const take = (x: TeaserState | null) => { setT(x); onState(x); };
  const load = () => api<TeaserState>(`${base}/teaser`).then(take).catch(() => {});
  useEffect(() => { void load(); }, [base, youtubeDone]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!t?.youtube?.state || !['uploading', 'verifying'].includes(t.youtube.state)) return;
    const id = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(id);
  }, [t?.youtube?.state]); // eslint-disable-line react-hooks/exhaustive-deps
  const [pct, setPct] = useState<number | null>(null);
  // While it builds, the server's progress is read every second for the bar (Nishad, 2026-12-05).
  useEffect(() => {
    if (busy !== 'build') return;
    const id = window.setInterval(() => void api<TeaserState>(`${base}/teaser`).then(x => setPct(x.build?.pct ?? null)).catch(() => {}), 1000);
    return () => window.clearInterval(id);
  }, [busy, base]);
  const act = async (what: 'build' | 'review' | 'yt') => {
    setBusy(what); if (what === 'build') setPct(0);
    const path = what === 'build' ? `${base}/teaser/motion` : what === 'review' ? `${base}/teaser/review` : `${base}/teaser/youtube`;
    const r = await attempt(api<TeaserState>(path, { method: 'POST', json: what === 'review' ? { at: t?.at } : {} }),
      what === 'build' ? 'Build the teaser' : what === 'review' ? 'Mark the teaser watched' : 'Upload the teaser Short');
    setBusy('');
    if (r) take(r);
  };
  // The Animator (/cards/motion.html): set each asset's IN and the shared OUT; Build makes the teaser from them.
  const animator = () => window.open(`/cards/motion.html?pid=${planId}`, `animator-${planId}`, 'width=1400,height=900');
  const ytState = t?.youtube?.state;
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-950/40 p-3 flex flex-col gap-2">
      <span className="text-[11px] font-bold uppercase tracking-wider text-slate-300">Teaser → Instagram Reel + YouTube Short{t?.length ? <span className="ml-2 font-normal normal-case text-slate-500 tabular-nums">{Math.round(t.length)} s</span> : null}</span>
      <div className="flex items-start gap-3">
        {t?.url ? <video key={`${t.url}@${t.at}`} src={`${t.url}?v=${t.at}`} controls preload="metadata" className="h-[52vh] max-h-[560px] aspect-[9/16] bg-black rounded" />
          : <Missing aspect="9:16" text="No teaser yet — set the motion in the Animator, then Build" />}
        <div className="flex min-w-0 flex-col gap-2">
          <div className="flex flex-wrap gap-2">
            <button className={`${btn} border-sky-600 text-sky-100`} onClick={animator}>🎞 Animator</button>
            <button className={`${btn} border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void act('build')}
              title="Builds the teaser from the Animator's motion and the vertical thumbnail chosen in Tab 8 — no AI">{busy === 'build' ? 'Building…' : t?.url ? (t.current ? 'Build again' : 'Build from the new render') : 'Build the teaser'}</button>
          </div>
          {busy === 'build' && <div className="flex flex-col gap-1">
            <div className="h-2 w-full overflow-hidden rounded bg-slate-800"><div className="h-full rounded bg-fuchsia-500 transition-all duration-500" style={{ width: `${pct ?? 0}%` }} /></div>
            <span className="text-[10px] tabular-nums text-fuchsia-200">{pct ?? 0}% · {(pct ?? 0) < 20 ? 'loading the clips and pictures' : (pct ?? 0) < 90 ? 'drawing on the GPU' : 'mixing the sound'}</span>
          </div>}
          {t?.url && t.current && (t.reviewed ? <span className="text-[11px] text-emerald-300">✓ Watched</span>
            : <button className={`${btn} self-start border-emerald-600 text-emerald-100`} disabled={!!busy} onClick={() => void act('review')}>✓ I watched the teaser</button>)}
          <div className="mt-1 flex flex-col gap-1.5 border-t border-slate-800 pt-2">
            {t?.url && t.current && (ytState === 'done' && t.youtube.url
              ? <span className="text-[11px] text-emerald-300">▶ YouTube Short (Private): <a className="underline" href={t.youtube.url} target="_blank" rel="noreferrer">{t.youtube.url}</a></span>
              : ytState && ['uploading', 'verifying'].includes(ytState) ? <span className="text-[11px] text-sky-300 animate-pulse">⏳ Uploading the Short…</span>
              : <button className={`${btn} self-start border-red-500 text-red-100`} disabled={!!busy || !t.fullOnYouTube} onClick={() => void act('yt')}
                  title={t.fullOnYouTube ? 'Private, with the full video’s link at the top of its description and #Shorts' : 'Upload the full video to YouTube first: the Short links to it'}>
                  {busy === 'yt' ? 'Sending…' : 'Upload as a YouTube Short (Private)'}</button>)}
            {ytState === 'failed' && <span className="text-[11px] text-rose-300">{t?.youtube.error}</span>}
            {instagram}
          </div>
        </div>
      </div>
    </div>
  );
}


// Every point's voice-over, one after the other (Nishad, 2026-12-03): the narration heard as the video will run it,
// without a render. Points with no voice yet are skipped and named.
function PlayAll({ points }: { points: Array<{ itemId: string; voice: string; heading: string }> }) {
  const list = points.filter(p => p.voice);
  const [at, setAt] = useState<number | null>(null);
  const ref = useRef<HTMLAudioElement>(null);
  useEffect(() => { setAt(null); }, [points.map(p => p.voice).join('|')]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const a = ref.current;
    if (!a || at === null) return;
    a.src = list[at].voice;
    void a.play().catch(() => setAt(null));
  }, [at]); // eslint-disable-line react-hooks/exhaustive-deps
  const next = () => setAt(n => (n !== null && n + 1 < list.length ? n + 1 : null));
  const missing = points.length - list.length;
  return (
    <span className="flex items-center gap-2 text-[11px]">
      <audio ref={ref} onEnded={next} onError={next} className="hidden" />
      {at === null
        ? <button className={`${btn} border-sky-600 text-sky-100`} disabled={!list.length} onClick={() => setAt(0)}
            title="Every point's voice-over in order, as the video runs them">▶ Play all{list.length ? ` (${list.length})` : ''}</button>
        : <>
            <button className={`${btn} border-rose-600 text-rose-100`} onClick={() => { ref.current?.pause(); setAt(null); }}>■ Stop</button>
            <span className="text-sky-200">Point {points.indexOf(list[at]) + 1} of {points.length}{list[at].heading ? ` — ${list[at].heading.slice(0, 50)}` : ''}</span>
            <button className="text-slate-400 hover:text-slate-200" onClick={next} title="Skip to the next point">⏭</button>
          </>}
      {missing > 0 && at === null && <span className="text-slate-500">{missing} point{missing === 1 ? '' : 's'} not voiced yet</span>}
    </span>
  );
}

// The scene's visual in the plan (BUG-2117): its kind and what is looked for are changed here (found again at once);
// why Gemini chose it and what was found are shown beside it.
function SceneRow({ s, base, itemId, onSaved }: { s: SceneBrief; base: string; itemId: string; onSaved: () => void }) {
  const [look, setLook] = useState(s.look);
  const [busy, setBusy] = useState(false);
  const [big, setBig] = useState(false);
  const [beat, setBeat] = useState('');
  const [beatBusy, setBeatBusy] = useState(false);
  const [paperFor, setPaperFor] = useState<{ i: number | null; tag: string; title: string; text: string; mention: string } | null>(null);
  const [addKind, setAddKind] = useState('picture');
  const [addWhat, setAddWhat] = useState('');
  const [addWord, setAddWord] = useState('');
  const beatAct = async (json: Record<string, unknown>) => {
    setBeatBusy(true);
    const r = await attempt(api(`${base}/audio/beats`, { method: 'PUT', json: { itemId, ...json } }), 'Visual');
    setBeatBusy(false);
    if (r) onSaved();
    return !!r;
  };
  useEffect(() => setLook(s.look), [s.look]);
  const save = async (kind: SceneKind, query?: string) => {
    setBusy(true);
    const r = await attempt(api(`${base}/audio/scenes`, { method: 'PUT', json: { itemId, kind, query } }), 'Scene');
    setBusy(false);
    if (r) onSaved();
  };
  const what = { picture: 'Search for', incident: 'Event', study: 'Study as cited', chart: 'Figures to chart', timeline: 'Dates to line up', text: '' }[s.kind];
  return (
    <div className="flex flex-col gap-1 border-t border-slate-800 pt-1.5 text-[11px]">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">Scene {s.scene} shows</span>
        <select value={s.kind} disabled={busy} onChange={e => void save(e.target.value as SceneKind)} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-[11px] text-slate-100">
          {SCENE_KINDS.map(([k, label]) => <option key={k} value={k}>{label}{k === s.suggested && k !== 'text' ? ' (suggested)' : ''}</option>)}
        </select>
        {s.kind !== 'text' && <>
          <span className="text-slate-500">{what}</span>
          <input value={look} onChange={e => setLook(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') void save(s.kind, look); }}
            className="flex-1 min-w-[200px] bg-[#0d1117] border border-slate-700 rounded px-2 py-0.5 text-[11px] text-slate-100" />
          <button className={`${btn} border-sky-700 text-sky-100`} disabled={busy || look.trim() === s.look} onClick={() => void save(s.kind, look)}>{busy ? 'Finding…' : 'Find'}</button>
        </>}
        <span className="text-slate-500">value {s.value}/10 · intensity {s.intensity}/3{s.edited ? ' · changed by you' : ''}{s.stale ? ' · text changed since: planned again at the next render' : ''}</span>
      </div>
      {s.kind !== 'text' && <div className="flex items-center gap-2">
        {s.url && <img src={s.url} alt="" onClick={() => setBig(true)} title="Click to see it large" className="h-16 w-10 object-cover rounded border border-slate-700 cursor-zoom-in hover:border-sky-400" />}
        {/* The chart or paper-cut animation, played large on a click (Nishad, 2026-12-04); the strip starts mid-way so it is not a black frame. */}
        {s.clip && <button onClick={() => setBig(true)} title="Play the animation" className="relative h-16 w-10 rounded border border-slate-700 overflow-hidden bg-black hover:border-sky-400">
          <video src={`${s.clipPreview || s.clip}#t=1.5`} muted playsInline preload="metadata" className="w-full h-full object-cover" />
          <span className="absolute inset-0 grid place-items-center text-white text-[14px] drop-shadow">▶</span></button>}
        {big && <Dialog title={s.title || `Scene ${s.scene}`} onClose={() => setBig(false)} width="w-auto">
          {s.clip ? <video src={s.clipPreview || s.clip} controls autoPlay loop className="max-h-[78vh] max-w-[80vw] bg-black rounded" />
            : <img src={s.url} alt="" className="max-h-[78vh] max-w-[80vw] rounded" />}
        </Dialog>}
        <span className="text-slate-400">{s.reason}{s.mention ? ` — at “${s.mention}”` : ''}</span>
        {s.title && <span className="text-slate-200 truncate max-w-[320px]" title={s.title}>· {s.title}</span>}
        {s.error && <span className="text-amber-300">· not found: {s.error}</span>}
        {!s.url && !s.clip && !s.error && <span className="text-slate-500">· found at the next render, or press Find all visuals now</span>}
      </div>}
      {/* Every other showable thing the point names, each shown at its word (BUG-2136); ✕ / ↻ / ＋ (BUG-2155). */}
      <div className="flex gap-2 flex-wrap items-start">
        {(s.beats ?? []).map(b => (
          <div key={b.i} className="relative flex items-center gap-1.5 rounded border border-slate-700 p-1 pr-6 max-w-[280px]" title={b.page || b.what}>
            <button disabled={beatBusy} onClick={() => void beatAct({ action: 'remove', index: b.i })} title="Remove this visual"
              className="absolute top-0.5 right-0.5 w-4 h-4 rounded text-[10px] leading-none text-rose-300 hover:bg-rose-900/50">✕</button>
            {(b.error || (!b.url && !b.clip)) && !b.paper && <button disabled={beatBusy} onClick={() => void beatAct({ action: 'retry', index: b.i })} title="Search again"
              className="absolute bottom-0.5 right-0.5 w-4 h-4 rounded text-[10px] leading-none text-sky-300 hover:bg-sky-900/50">↻</button>}
            {b.kind === 'document' && <button disabled={beatBusy} onClick={() => setPaperFor({ i: b.i, tag: b.paper?.tag ?? 'CONSTITUTION OF INDIA', title: b.paper?.title ?? b.what, text: b.paper?.text ?? '', mention: b.mention })}
              title="Show it as a paper cut with the text you type (no AI)" className="absolute bottom-0.5 left-0.5 px-1 rounded text-[9px] leading-none text-amber-200 bg-black/60 hover:bg-amber-900/60">✎ Paper</button>}
            {b.url ? <img src={b.url} alt="" onClick={() => setBeat(b.url)} className="h-12 w-12 object-cover rounded cursor-zoom-in" />
              : b.clipPreview ? <video src={`${b.clipPreview}#t=1.5`} muted preload="metadata" className="h-12 w-8 object-cover rounded bg-black" />
              : <span className="h-12 w-12 grid place-items-center rounded bg-slate-800 text-slate-500">{b.error ? '⚠' : '…'}</span>}
            <div className="flex flex-col text-[10px] min-w-0">
              <span className="text-slate-300">{BEAT_LABEL[b.kind] ?? b.kind} · at “{b.mention}”</span>
              <span className="text-slate-500 truncate">{b.error ? `not found: ${b.error}` : b.title || b.what}</span>
            </div>
          </div>
        ))}
        <div className="flex items-center gap-1 rounded border border-dashed border-slate-700 p-1 text-[10px]">
          <select value={addKind} onChange={e => setAddKind(e.target.value)} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-[10px] text-slate-100">
            {Object.entries(ADD_KIND).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <input value={addWhat} onChange={e => setAddWhat(e.target.value)} placeholder={addKind === 'document' ? 'e.g. Constitution of India, Article 21A' : addKind === 'news' ? 'the event and the country' : 'what to show'}
            className="w-44 bg-[#0d1117] border border-slate-700 rounded px-1.5 py-0.5 text-[10px] text-slate-100" />
          <input value={addWord} onChange={e => setAddWord(e.target.value)} placeholder="at the word" className="w-24 bg-[#0d1117] border border-slate-700 rounded px-1.5 py-0.5 text-[10px] text-slate-100" />
          <button disabled={beatBusy || (addKind !== 'paper' && !addWhat.trim()) || !addWord.trim()}
            onClick={() => addKind === 'paper' ? setPaperFor({ i: null, tag: 'CONSTITUTION OF INDIA', title: addWhat, text: '', mention: addWord })
              : void beatAct({ action: 'add', kind: addKind, what: addWhat, mention: addWord }).then(ok => { if (ok) { setAddWhat(''); setAddWord(''); } })}
            className={`${btn} border-emerald-700 text-emerald-100`}>{beatBusy ? 'Finding…' : '＋ Add'}</button>
        </div>
      </div>
      {beat && <Dialog title="Visual" onClose={() => setBeat('')} width="w-auto"><img src={beat} alt="" className="max-h-[78vh] max-w-[80vw] rounded" /></Dialog>}
      {paperFor && <Dialog title={`Law paper at “${paperFor.mention}”`} onClose={() => setPaperFor(null)} acceptLabel={beatBusy ? 'Drawing…' : 'Draw the paper'}
        onAccept={() => void beatAct({ action: 'paper', index: paperFor.i, mention: paperFor.mention, paper: { tag: paperFor.tag, title: paperFor.title, text: paperFor.text } }).then(ok => { if (ok) setPaperFor(null); })}>
        <div className="flex flex-col gap-1.5 w-[520px] text-[11px]">
          <span className="text-slate-400">Heading — where it is from</span>
          <input value={paperFor.tag} onChange={e => setPaperFor({ ...paperFor, tag: e.target.value })} className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <span className="text-slate-400">Title — the article or section</span>
          <input value={paperFor.title} onChange={e => setPaperFor({ ...paperFor, title: e.target.value })} placeholder="e.g. Article 21A — Right to education" className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <span className="text-slate-400">Text — quoted on the paper (any script)</span>
          <textarea value={paperFor.text} onChange={e => setPaperFor({ ...paperFor, text: e.target.value })} rows={5} className="bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <span className="text-slate-500">Drawn at once as a paper cut — no AI, nothing billed.</span>
        </div>
      </Dialog>}
    </div>
  );
}

// What SlideBook learns from this video (lessons.py, Nishad 2026-12-04): mark the whole video Good, and turn the edits made
// on it into proposed rules — only the ones accepted here are used in future prompts.
interface Lessons { guidance: Array<{ rule: string; why: string }>; proposals: Array<{ id: string; rule: string; why: string }>; pending: number; good: string[]; videoGood: boolean; goldCount: number; pictures: number }
function LessonsBox({ base }: { base: string }) {
  const [l, setL] = useState<Lessons | null>(null);
  const [busy, setBusy] = useState('');
  const [edit, setEdit] = useState<Record<string, string>>({});
  const load = () => api<Lessons>(`${base}/lessons`).then(setL).catch(() => {});
  useEffect(() => { void load(); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!l) return null;
  const run = async (what: string, p: Promise<unknown>) => { setBusy(what); await attempt(p, 'Lessons'); setBusy(''); void load(); };
  return (
    <div className="mt-2 rounded border border-slate-800 p-2 flex flex-col gap-1.5 text-[11px]">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">What SlideBook learns from this video</span>
        <button className={`${btn} ${l.videoGood ? 'border-amber-400 bg-amber-500/20 text-amber-100' : 'border-slate-700 text-slate-300'}`} disabled={!!busy}
          onClick={() => void run('good', api(`${base}/good`, { method: 'PUT', json: { itemId: '', good: !l.videoGood } }))}
          title="Every point and the title become examples for future videos in this language">{l.videoGood ? '★ This video is a Good example' : '☆ Mark the whole video Good'}</button>
        <button className={`${btn} border-sky-700 text-sky-100`} disabled={!!busy || !l.pending}
          onClick={() => void run('distil', api(`${base}/lessons/distil`, { method: 'POST' }))}
          title="One Claude call reads the changes you made to this video and proposes general rules; nothing is used until you accept it">
          {busy === 'distil' ? 'Reading your edits…' : `Learn from my edits (${l.pending})`}</button>
        <span className="ml-auto text-slate-500">{l.guidance.length} rules · {l.goldCount} good examples · {l.pictures} remembered pictures</span>
      </div>
      {l.proposals.length > 0 && <div className="flex flex-col gap-1">
        <span className="text-slate-400">Proposed rules — accept, reword or reject each:</span>
        {l.proposals.map(x => (
          <div key={x.id} className="flex items-start gap-1.5">
            <div className="flex-1 flex flex-col">
              <input value={edit[x.id] ?? x.rule} onChange={e => setEdit(m => ({ ...m, [x.id]: e.target.value }))}
                className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-0.5 text-[11px] text-slate-100" />
              <span className="text-[10px] text-slate-500">{x.why}</span>
            </div>
            <button className={`${btn} border-emerald-600 text-emerald-100`} disabled={!!busy} onClick={() => void run('decide', api(`/api/lessons/proposals/${x.id}`, { method: 'PUT', json: { accept: true, rule: edit[x.id] ?? x.rule } }))}>Accept</button>
            <button className={`${btn} border-rose-700 text-rose-200`} disabled={!!busy} onClick={() => void run('decide', api(`/api/lessons/proposals/${x.id}`, { method: 'PUT', json: { accept: false } }))}>Reject</button>
          </div>
        ))}
      </div>}
      {l.guidance.length > 0 && <details>
        <summary className="cursor-pointer text-slate-400">Rules in use ({l.guidance.length}) — every narration, title and description follows them</summary>
        <div className="flex flex-col gap-0.5 mt-1">
          {l.guidance.map((g, i) => (
            <div key={i} className="flex items-start gap-1.5 text-slate-300">
              <span className="flex-1">• {g.rule}</span>
              <button className="text-rose-400 hover:text-rose-300" disabled={!!busy} title="Stop using this rule" onClick={() => void run('drop', api(`/api/lessons/guidance/${i}`, { method: 'DELETE' }))}>✕</button>
            </div>
          ))}
        </div>
      </details>}
    </div>
  );
}

/** The narration word a picture appears at: typed or corrected here, saved on Enter or when the field is left. Warns when
 *  the word is not in the body. */
function WordField({ value, body, onCommit }: { value: string; body: string; onCommit: (w: string) => void }) {
  const [w, setW] = useState(value);
  useEffect(() => setW(value), [value]);
  const commit = () => { const t = w.trim().split(/\s+/)[0] || ''; if (t && t !== value) onCommit(t); };
  const missing = !!w.trim() && !body.toLowerCase().includes(w.trim().toLowerCase());
  return (
    <span className="inline-flex items-center gap-1">
      <input value={w} onChange={e => setW(e.target.value)} onBlur={commit} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); commit(); } }}
        placeholder="word" title="The word of the narration (body) at which the picture appears"
        className={`w-28 bg-[#0d1117] border rounded px-1.5 py-0.5 text-[11px] text-slate-100 ${missing || !w.trim() ? 'border-amber-500' : 'border-slate-700'}`} />
      {missing && <span className="text-amber-300 text-[10px]">not in the text</span>}
    </span>
  );
}

type MarkKind = 'study' | 'picture' | 'chart';
const MARK_BG: Record<MarkKind, string> = { study: 'bg-violet-500/40', picture: 'bg-emerald-500/40', chart: 'bg-orange-500/45' };
const MARK_LABEL: Array<[MarkKind, string]> = [['study', 'Study paper'], ['picture', 'Picture'], ['chart', 'Animated chart']];

/** Where each visual lands in the script: the first time its word is said, coloured by kind (Nishad, 2026-12-04, BUG-2130).
 *  An incident is a picture with a headline, so it takes the picture colour. Overlaps keep the earlier mark. */
function visualMarks(body: string, pics: AudioPoint['pics'], scene: SceneBrief | null | undefined) {
  const want: Array<[string, MarkKind]> = pics.map(x => [x.mention, 'picture']);
  if (scene && scene.kind !== 'text' && scene.mention) want.push([scene.mention, scene.kind === 'study' || scene.kind === 'chart' ? scene.kind : 'picture']);
  const low = body.toLowerCase(), marks: Array<{ s: number; e: number; kind: MarkKind }> = [];
  for (const [w, kind] of want) {
    const t = w.trim().toLowerCase(), s = t ? low.indexOf(t) : -1;
    if (s >= 0 && !marks.some(m => s < m.e && s + t.length > m.s)) marks.push({ s, e: s + t.length, kind });
  }
  return marks.sort((a, b) => a.s - b.s);
}

/** A textarea with coloured marks drawn behind its text: a backdrop with the same font, padding and wrapping, scrolled with it. */
function MarkedTextarea({ value, onChange, rows, marks, className }: { value: string; onChange: (v: string) => void; rows: number; marks: Array<{ s: number; e: number; kind: MarkKind }>; className: string }) {
  const back = useRef<HTMLDivElement>(null);
  const parts: ReactNode[] = [];
  let at = 0;
  marks.forEach((m, i) => {
    parts.push(value.slice(at, m.s), <mark key={i} className={`${MARK_BG[m.kind]} text-transparent rounded-sm`}>{value.slice(m.s, m.e)}</mark>);
    at = m.e;
  });
  parts.push(value.slice(at), '\n');
  return (
    <div className="relative rounded bg-[#0d1117]">
      <div ref={back} aria-hidden className={`${className} absolute inset-0 overflow-y-auto whitespace-pre-wrap break-words text-transparent border-transparent pointer-events-none`}>{parts}</div>
      <textarea value={value} onChange={e => onChange(e.target.value)} rows={rows} onScroll={e => { if (back.current) back.current.scrollTop = e.currentTarget.scrollTop; }}
        className={`${className} relative block bg-transparent`} />
    </div>
  );
}

// The render step by step (Nishad, 2026-12-04: "there is no way of knowing what is going on behind the scene"): every
// stage and step of this draft and every AI call with its price and how the price was worked out, newest last.
interface LogRow { id: number; at: number; kind: 'ai' | 'stage' | 'step'; label: string; model: string; ok: number; error: string; ms: number; usd?: number; how?: string }
function RenderLog({ base, live }: { base: string; live: boolean }) {
  const key = `render:logOpen:${base}`;
  const [open, setOpen] = useState(() => getUiSetting(key) !== '0');
  const [log, setLog] = useState<{ rows: LogRow[]; usd: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let on = true;
    const load = () => api<{ rows: LogRow[]; usd: number }>(`${base}/render-log`).then(l => { if (on) setLog(l); }).catch(() => {});
    void load();
    // Always re-read (BUG-2145): a render started or stopped elsewhere — another window, the bot, the shell — left this
    // page believing nothing ran, and the log froze on an aborted run's last line.
    const t = window.setInterval(load, live ? 2000 : 4000);
    return () => { on = false; window.clearInterval(t); };
  }, [base, live]);
  useEffect(() => { if (open && box.current) box.current.scrollTop = box.current.scrollHeight; }, [log?.rows.length, open]);
  if (!log || !log.rows.length) return null;
  const last = log.rows[log.rows.length - 1];
  const t = (s: number) => new Date(s * 1000).toLocaleTimeString();
  return (
    <div className="rounded border border-slate-800 p-1.5 flex flex-col gap-1 text-[11px]">
      <button onClick={() => { setOpen(!open); setUiSetting(key, open ? '0' : '1'); }} className="self-start text-left text-sky-300 hover:text-sky-200">
        {open ? '▾' : '▸'} {live ? '⏳ ' : ''}Render log · {log.rows.length} entries · AI <b className="tabular-nums">${log.usd.toFixed(3)}</b> · <span className="text-slate-400">{last.label}</span>
      </button>
      {open && <div ref={box} className="max-h-[300px] overflow-auto rounded bg-[#0d1117] p-1.5 font-mono text-[10px] leading-snug">
        {log.rows.map(r => (
          <div key={r.id} className={!r.ok ? 'text-rose-300' : r.kind === 'stage' ? 'text-amber-200 font-bold' : r.kind === 'ai' ? 'text-sky-200' : 'text-slate-300'}>
            <span className="text-slate-500 tabular-nums">{t(r.at)}</span> {r.kind === 'ai' ? '◆' : r.kind === 'stage' ? '■' : '·'} {r.label}
            {r.kind === 'ai' && <> <span className="text-slate-500">{r.model}{r.ms ? ` · ${(r.ms / 1000).toFixed(1)} s` : ''}</span> <b className="tabular-nums text-emerald-300">${(r.usd ?? 0).toFixed(4)}</b>
              {r.how && <span className="text-slate-500"> = {r.how}</span>}</>}
            {r.error && <span> — {r.error}</span>}
          </div>
        ))}
      </div>}
    </div>
  );
}
