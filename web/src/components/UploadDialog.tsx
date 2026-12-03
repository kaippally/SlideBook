import { useEffect, useRef, useState } from 'react';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { api } from '../lib/api';
import { Dialog, askConfirm, attempt, notify } from './Dialog';
import { UNSAVED, useUnsaved } from '../lib/unsaved';
import { DescriptionPicker } from './DescriptionPicker';
import { ThumbStudio } from './ThumbStudio';
import { CardLook, type CardSample } from './CardLook';
import { VoicePick } from './VoicePick';
import { VoiceSettings } from './VoiceSettings';
import { pickImage } from '../lib/pickImage';
import { Missing, ThumbSet } from './ThumbSet';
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
interface Wiz { package: Pkg; thumbs: Record<'9:16' | '16:9', Thumb>; video?: string; renderedAt?: number; reviewed?: boolean; sends?: { youtube: string; instagram: string }; rendered: boolean; needsRender: boolean; plugChanged?: boolean; score?: { on: boolean; available: boolean; rows: [string, string, number][]; stale: boolean }; project?: number; sid?: number; lookChanged?: boolean; mapChanged?: boolean; sendsAt?: { youtube: number; instagram: number }; state: string; busy: boolean; error: string }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
const STEPS = ['Title', 'Thumbnails', 'Audio', 'Description', 'Render & upload'];

// A render is minutes of CPU and fresh voice credits: a short that is already built asks first (BUG-2113).
async function confirmRebuild(w: Wiz) {
  if (!w.rendered) return true;
  const name = [w.project && `P${w.project}`, w.sid && `S${w.sid}`].filter(Boolean).join(' · ') || 'This short';
  const when = w.renderedAt ? new Date(w.renderedAt * 1000).toLocaleString() : 'earlier';
  const why = [w.lookChanged && 'the look', w.mapChanged && 'the maps', w.plugChanged && 'the closing line', w.score?.stale && 'the progress report'].filter(Boolean);
  const text = `${name} was already rendered ${when}. ` + (why.length ? `Changed since: ${why.join(', ')}.` : w.needsRender ? 'Its voices or pictures changed since.' : 'Nothing has changed since: rendering again makes the same video.')
    + ' Rendering again remakes the voice-overs (voice credits) and the video (several minutes).';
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
  const [ownStep, setOwnStep] = useState(() => Math.min(4, Math.max(0, Number(getUiSetting(`videos:wizardStep:${planId}`)) || 0)));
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
  const [voiceOpen, setVoiceOpen] = useState(false);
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
  const toThumbs = async () => {
    if (!title.trim()) { notify('Choose a title first', 'error'); return; }
    setBusy('save');
    await attempt(savePkg(), 'Save');
    setDirty(false);
    setStep(1);
    // Nothing is drawn on the way in (Nishad, 2026-12-01): every picture is chosen in the studio, and a new one is drawn
    // only from reference photos picked on screen.
    setBusy('');
  };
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
  const toAudio = () => setStep(2);
  const toDesc = async () => { setStep(3); if (!desc.trim()) await describe(); };
  const toRender = async () => { setBusy('save'); await attempt(savePkg(), 'Save'); setDirty(false); setBusy(''); setStep(4); void load(); };
  const setScore = async (on: boolean) => {
    const w = await attempt(api<Wiz>(`${base}/scorecard`, { method: 'PUT', json: { on } }), 'Progress report');
    if (w) setWiz(w);
  };
  // "Keep this video's voice settings" (GAP-19): a Settings change otherwise re-voices every point at the next render.
  const [keepSettings, setKeepSettings] = useState(false);
  const [teaser, setTeaser] = useState<TeaserState | null>(null);
  const render = async () => {
    if (!wiz || !await confirmRebuild(wiz)) return;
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
  const next = [toThumbs, toAudio, toDesc, toRender, go][step]!;
  const nextLabel = ['Next: thumbnails', 'Next: audio', 'Next: description', 'Next: render & upload',
    sending ? 'Sending…' : [ytOwed && (yt.done ? 'Update YouTube' : 'Upload to YouTube'), igOwed && (ytOwed ? 'Instagram' : 'Upload to Instagram')].filter(Boolean).join(' + ') || 'Nothing to send'][step]!;
  const blocked = busy !== '' || sending || (step === 4 && !canUpload);
  const hideAccept = step === 4 && !canUpload && !sending;

  const extras = <>
        {/* Settings' "Voice — who reads the shorts", the same component, from inside the wizard (BUG-2090). */}
        <button onClick={() => setVoiceOpen(true)} className="px-3 py-1 rounded text-xs border border-slate-600 text-slate-200 hover:border-slate-400">🎙 Voice settings</button>
        {wiz?.busy && <button onClick={() => void abort()} title="Stop the render now; Render the video makes it again"
          className="px-3 py-1 rounded text-xs font-semibold border border-rose-500 bg-rose-700 text-white hover:bg-rose-600">■ Abort render · {wiz.state}</button>}
      </>;
  const content = <>
      {voiceOpen && <Dialog title="Voice — who reads the shorts" onClose={() => setVoiceOpen(false)} width="w-[640px]"><VoiceSettings onSaved={() => void load()} /></Dialog>}
      {!wiz ? <p className="text-slate-500">Loading…</p> : (
        <div className="flex flex-col gap-3 text-[12px] min-h-0">
          {!inline && <ol className="flex gap-1 text-[10px] uppercase tracking-wider">
            {STEPS.map((s, i) => (
              <li key={s} className={`px-2 py-0.5 rounded border ${i === step ? 'border-amber-500 text-amber-200' : i < step ? 'border-emerald-700 text-emerald-300 cursor-pointer' : 'border-slate-800 text-slate-500'}`}
                onClick={() => { if (i < step) setStep(i); }}>{i + 1}. {s}</li>
            ))}
          </ol>}

          {step === 0 && (
            <section className="flex flex-col gap-2 max-w-[760px]">
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">What is the title?</span>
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

          {step === 1 && (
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
              {!thumbsReady && <span className="text-[11px] text-amber-300">Both thumbnails are needed before the description: use one vertical and one landscape.</span>}
            </section>
          )}

          {step === 2 && <AudioStep base={base} wiz={wiz} onWiz={setWiz} />}

          {step === 3 && (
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

          {step === 4 && (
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
                {/* Only when a render is actually owed: a current render shows no button (Nishad, 2026-12-01). */}
                {!wiz.busy && wiz.needsRender && <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void render()}
                  title="Makes the voice-overs with the current closing line and pronunciations, then renders the video">{busy === 'render' ? 'Queuing…' : '🎬 Render the video'}</button>}
                {wiz.video && !wiz.busy && !wiz.needsRender && (
                  <div className="flex items-start gap-3 mt-1">
                    <video key={reviewKey} src={`${wiz.video}?v=${wiz.renderedAt ?? 0}`} controls preload="metadata" className="h-[56vh] max-h-[640px] aspect-[9/16] bg-black rounded" />
                    <div className="flex flex-col gap-2 text-[12px] max-w-[420px]">
                      <span className="text-slate-300">This is exactly what goes to YouTube: the full video and the landscape picture. The vertical picture is the teaser&apos;s cover. The upload button appears once you have passed them.</span>
                      {/* The set as it goes up (BUG-2061): the landscape (YouTube) over the vertical (the Reel's cover). */}
                      <div className="w-[220px]">
                        <ThumbSet
                          wide={<figure className="flex flex-col gap-1">{wiz.sends?.youtube ? <img src={`${wiz.sends.youtube}?v=${wiz.sendsAt?.youtube ?? 0}`} alt="" className="w-full aspect-video object-cover rounded border border-slate-700" />
                            : <Missing aspect="16:9" text="No thumbnail — YouTube picks a frame" />}<figcaption className="text-[10px] text-slate-400">YouTube thumbnail</figcaption></figure>}
                          tall={<figure className="flex flex-col gap-1">{wiz.sends?.instagram ? <img src={`${wiz.sends.instagram}?v=${wiz.sendsAt?.instagram ?? 0}`} alt="" className="w-full aspect-[9/16] object-cover rounded border border-slate-700" />
                            : <Missing aspect="9:16" text="No vertical thumbnail — Instagram picks a frame" />}<figcaption className="text-[10px] text-slate-400">Instagram cover</figcaption></figure>} />
                      </div>
                      {isReviewed
                        ? <span className="text-emerald-300">✓ Reviewed — ready to upload.</span>
                        : <button className={`${btn} border-emerald-600 text-emerald-100`} onClick={() => void pass()}>✓ I watched it — looks right</button>}
                    </div>
                  </div>
                )}
              </div>
              <span className="mt-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Channels — the full video to YouTube, the teaser to Instagram and to YouTube Shorts</span>
              <label className="flex items-center gap-2"><input type="checkbox" checked={toYt} onChange={e => setToYt(e.target.checked)} disabled={yt.done && !yt.pub.stale} />
                <span>YouTube — the full video, <b>Private</b> (always; you make it public on YouTube yourself) — with the landscape thumbnail</span></label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={toIg} onChange={e => setToIg(e.target.checked)} disabled={ig.done} />
                <span>Instagram Reels — <b>the teaser</b>, pointing to the full video — <b className="text-pink-300">Public the moment it is processed</b> — vertical cover
                  {!teaser?.reviewed && <span className="text-amber-300"> · cut and watch the teaser below first</span>}</span></label>
              {wiz.rendered && !wiz.needsRender && <TeaserBox base={base} youtubeDone={yt.done} onState={setTeaser} />}
              <div className="mt-1 flex flex-col gap-1 rounded border border-slate-800 p-2">
                <span className={`text-[11px] ${yt.done ? 'text-emerald-300' : 'text-slate-300'}`}>▶ {ytLabel}{yt.pub.url && <> · <a href={yt.pub.url} target="_blank" rel="noreferrer" className="underline">{yt.pub.url}</a></>}
                  {(!yt.done || yt.pub.stale) && canSend && <button disabled={sending} onClick={() => void sendOnly('yt')} className="ml-2 px-2 py-0.5 rounded text-[10px] font-bold border border-red-500 text-red-100 hover:bg-red-500/15">{yt.done ? 'Update YouTube' : 'Upload to YouTube'}</button>}
                  {/* YouTube cannot swap a video's file: a new render goes up by deleting the old video first (BUG-2081). */}
                  {yt.done && <button disabled={sending || yt.busy || !canSend} onClick={() => void redoYt()}
                    title={canSend ? 'Delete this video on YouTube and upload the current render in its place (Private)' : 'Render the new version and watch it first'}
                    className="ml-2 px-2 py-0.5 rounded text-[10px] font-bold border border-rose-500 text-rose-100 hover:bg-rose-500/15 disabled:opacity-40">Delete on YouTube &amp; upload again</button>}</span>
                {yt.error && !(yt.done && !yt.pub.stale) && (needsSignIn(yt.error) ? <YoutubeSignIn error={yt.error} retry={async () => { try { await api('/api/youtube/videos'); return true; } catch { return false; } }} auto onSignedIn={() => void (yt.done ? yt.update() : yt.start())} />
                  : <span className="text-[11px] text-rose-300">{yt.error}</span>)}
                {yt.pub.state === 'failed' && !yt.done && <span className="text-[11px] text-rose-300">{yt.pub.error}</span>}
                <span className={`text-[11px] ${ig.done ? 'text-pink-200' : 'text-slate-300'}`}>📸 {igLabel}{ig.ig.permalink && <> · <a href={ig.ig.permalink} target="_blank" rel="noreferrer" className="underline">{ig.ig.permalink}</a></>}
                  {/* The channel that still needs it gets its own button here too (BUG-2073), not only the one at the top. */}
                  {!ig.done && canSend && <button disabled={sending || ig.busy} onClick={() => void sendOnly('ig')} className="ml-2 px-2 py-0.5 rounded text-[10px] font-bold border border-pink-500 text-pink-100 hover:bg-pink-500/15 disabled:opacity-50 disabled:cursor-wait">{ig.busy ? '⏳ Instagram is processing…' : 'Post to Instagram'}</button>}</span>
                {ig.ig.note && !ig.done && <span className="text-[11px] text-amber-300">{ig.ig.note}</span>}
                {!ig.done && igError(ig.ig, ig.error) && (needsFacebookSignIn(igError(ig.ig, ig.error))
                  ? <YoutubeSignIn provider="facebook" error={igError(ig.ig, ig.error)} retry={instagramConnected} onSignedIn={() => void ig.postNow()} />
                  : <span className="text-[11px] text-rose-300">{igError(ig.ig, ig.error)}</span>)}
                {yt.done && ig.done && !yt.pub.stale && <span className="text-[11px] text-emerald-300">✓ Both channels are up and nothing changed — nothing to send.</span>}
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
</>;
  if (inline) return (
    <div className="flex flex-col h-full min-h-0 text-[12px]">
      <div className="flex items-center gap-2 px-3 py-1.5 border-b border-slate-800">
        <span className="text-[11px] text-slate-400">{[wiz?.project && `P${wiz.project}`, wiz?.sid && `S${wiz.sid}`].filter(Boolean).join(' · ')} · step {step + 1} of {STEPS.length} — {STEPS[step]}</span>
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
interface AudioPoint { itemId: string; reportHeading: string; reportText: string; heading: string; body: string; edited: boolean; state: 'report' | 'stale' | 'unknown' | 'current'; tone: string; picPrompt: string; pics: Array<{ url: string; title: string; mention: string; at: number | null }>; voice: string; dur?: number; countries?: string[]; map?: boolean; scene?: SceneBrief | null; autoTone?: string }
// What the scene plan shows on a point (BUG-2117): one Gemini call over the whole script chose it.
interface SceneBrief { scene: number; kind: SceneKind; suggested: string; value: number; intensity: number; look: string; reason: string; mention: string; edited: boolean; stale: boolean; url: string; clip: string; title: string; error: string }
type SceneKind = 'picture' | 'incident' | 'study' | 'chart' | 'text';
const SCENE_KINDS: Array<[SceneKind, string]> = [['text', 'Text scroll'], ['picture', 'Picture'], ['incident', 'Incident + headline'], ['study', 'Study paper cut'], ['chart', 'Animated chart']];

function AudioStep({ base, wiz, onWiz }: { base: string; wiz: Wiz; onWiz: (w: Wiz) => void }) {
  const [pts, setPts] = useState<AudioPoint[] | null>(null);
  const [sets, setSets] = useState<Array<{ key: string; label: string; was: unknown; now: unknown; changed: boolean }>>([]);
  const [tick, setTick] = useState<string[]>([]);
  const [cardSample, setCardSample] = useState<CardSample | null>(null);
  const [busy, setBusy] = useState(false);
  const [lang, setLang] = useState('');
  const [tones, setTones] = useState<{ list: string[]; def: string; works: boolean }>({ list: [], def: 'plain', works: true });
  const [welcome, setWelcome] = useState<{ heading: string; body: string } | null>(null);
  type AudioState = { points: AudioPoint[]; settings: typeof sets; lang: string; tones: string[]; defaultTone: string; toneWorks: boolean; welcome?: { heading: string; body: string } };
  const show = (a: AudioState) => { setPts(a.points); setWelcome(a.welcome ?? { heading: '', body: '' }); setSets(a.settings); setLang(a.lang); setTones({ list: a.tones, def: a.defaultTone, works: a.toneWorks }); setTick(a.points.filter(p => p.state === 'unknown' && !p.edited).map(p => p.itemId)); };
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
  const findVisuals = async () => {
    setPlanning('Finding every visual — searching, checking each picture, drawing the charts and paper cuts…');
    const a = await attempt(api<AudioState>(`${base}/audio/scenes/find`, { method: 'POST' }), 'Find the visuals');
    setPlanning('');
    if (a) show(a);
  };
  useEffect(() => { void planScenes(false); }, [base]); // eslint-disable-line react-hooks/exhaustive-deps
  const visual = (pts ?? []).filter(p => p.scene && p.scene.kind !== 'text').length;
  const remake = async (refresh: boolean) => {
    if (!await confirmRebuild(wiz)) return;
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
        <label className="ml-auto flex items-center gap-1 text-[11px] text-slate-300"><input type="checkbox" disabled={!pts?.length} checked={!!pts?.length && tick.length === pts.length}
          onChange={e => setTick(e.target.checked ? (pts ?? []).map(p => p.itemId) : [])} />Select all points</label>
        <button className={`${btn} border-fuchsia-600 text-fuchsia-100`} disabled={busy || wiz.busy || !tick.length} onClick={() => void remake(true)}>
          {`Take the ${tick.length} ticked point${tick.length === 1 ? '' : 's'} from the report and remake the audio`}
        </button>
        <button className={`${btn} border-slate-700 text-slate-300`} disabled={busy || wiz.busy} onClick={() => void remake(false)} title="New voices from the scripts as they are, with today's Settings, closing line and pronunciations; the video is rendered again">Remake with the scripts as they are</button>
      </div>
      <VoicePick onChanged={() => void load()} />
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
        <button className={`${btn} ml-auto border-sky-700 text-sky-100`} disabled={!!planning || !pts?.length} onClick={() => void findVisuals()} title="Searches each picture, has Gemini check it shows what the scene means, looks up the studies and the figures, and draws the paper cuts and charts. The render does this too.">Find all visuals now</button>
        <button className={`${btn} border-slate-700 text-slate-300`} disabled={!!planning} onClick={() => void planScenes(true)} title="One new look at the whole script: new visuals and new tones (your own changes to a scene are kept while its text is the same)">Plan again</button>
        {planning && <span className="w-full text-sky-300">{planning}</span>}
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
  const [voice, setVoice] = useState(p.voice);
  const [busy, setBusy] = useState<'' | 'save' | 'sample'>('');
  useEffect(() => { setHeading(p.heading); setBody(p.body); setVoice(p.voice); }, [p.heading, p.body, p.voice]);
  const dirty = heading !== p.heading || body !== p.body;
  useUnsaved(`point:${p.itemId}`, `the text of point ${n + 1}`, dirty);
  const [prompt, setPrompt] = useState(p.picPrompt);
  const [found, setFound] = useState<Array<{ query: string; mention: string; spoken: boolean | null; candidates: Array<{ url: string; title: string }> }> | null>(null);
  const [searching, setSearching] = useState(false);
  const findPics = async () => {
    setSearching(true);
    const r = await attempt(api<{ results: NonNullable<typeof found> }>(`${base}/audio/pictures/search`, { method: 'POST', json: { itemId: p.itemId, prompt } }), 'Pictures');
    setSearching(false);
    if (r) setFound(r.results);
  };
  const pickPic = async (url: string, title: string, mention: string) => {
    const r = await attempt(api(`${base}/audio/pictures`, { method: 'POST', json: { itemId: p.itemId, url, title, mention } }), 'Add the picture');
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
  const sample = async () => {
    if (dirty && !(await save())) return;
    setBusy('sample');
    const r = await attempt(api<{ url: string } & Omit<CardSample, 'audio'>>(`${base}/audio/sample`, { method: 'POST', json: { itemId: p.itemId } }), 'Sample');
    setBusy('');
    if (r) { lastSample.current = { words: r.words, nHeading: r.nHeading, tag: r.tag, color: r.color, map: r.map ?? null }; setVoice(r.url); window.setTimeout(() => void audioRef.current?.play(), 50); }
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
          <textarea value={body} onChange={e => setBody(e.target.value)} rows={Math.min(10, Math.max(3, Math.ceil(body.length / 90)))} className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-200" />
          <div className="flex gap-1.5">
            <button className={`${btn} border-slate-700 text-slate-200`} disabled={!!busy || !dirty} onClick={() => void save()}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
            <button className={`${btn} border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void sample()} title="Voices this point as the render will (ElevenLabs, billed when the text changed); the remake then reuses it">{busy === 'sample' ? 'Voicing…' : dirty ? '▶ Save & sample' : '▶ Sample'}</button>
            <Est parts={[['voice', 1]]} note="Nothing when the text is unchanged: the voice file is reused." />
            <TakeRecorder base={base} itemId={p.itemId} n={n} dirty={dirty} save={save} />
            <PointPreview base={base} itemId={p.itemId} n={n} dirty={dirty} save={save} />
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
          <textarea value={prompt} onChange={e => setPrompt(e.target.value)} rows={1}
            placeholder="e.g. the NIDDK logo when he says NIDDK; a photo of Dr Esposito" className="flex-1 resize-y bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <button className={`${btn} border-sky-700 text-sky-100`} disabled={searching || !prompt.trim()} onClick={() => void findPics()}>{searching ? 'Searching…' : 'Find pictures'}</button>
          <Est parts={[['pictureSearch', 1]]} />
        </div>
        {p.pics.length > 0 && (
          <div className="flex gap-2 flex-wrap">
            {p.pics.map(x => (
              <div key={x.url} className="flex items-center gap-1.5 rounded border border-emerald-800 p-1">
                <img src={x.url} alt="" className="h-12 w-16 object-cover rounded" />
                <div className="flex flex-col text-[10px]">
                  <span className="text-slate-200 max-w-[180px] truncate" title={x.title}>{x.title}</span>
                  {x.at !== null ? <span className="text-slate-400">at “{x.mention}” · {x.at.toFixed(1)} s into the card</span> : <span className="text-amber-300">“{x.mention}” is not spoken in this voice — not shown</span>}
                </div>
                <button onClick={() => void dropPic(x.url)} className="text-rose-300 hover:text-rose-100 px-1" title="Remove">✕</button>
              </div>
            ))}
          </div>
        )}
        {found && found.map((f, k) => (
          <div key={k} className="flex flex-col gap-1">
            <span className="text-[11px] text-slate-300">“{f.query}” — appears at the word <b>{f.mention || '?'}</b>{f.spoken === false && <span className="text-amber-300"> (not spoken in the current voice: edit the mention after picking, or re-voice)</span>}{!f.candidates.length && <span className="text-amber-300"> — nothing found, try other words</span>}</span>
            <div className="flex gap-1.5 overflow-x-auto pb-1">
              {f.candidates.map(c => (
                <button key={c.url} onClick={() => void pickPic(c.url, c.title, f.mention)} title={`${c.title} — click to put it on the card`}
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
// "keep this video's voice settings" (GAP-19). Every video is at least ten minutes (2026-12-03), so its planned length
// is shown against that floor.
interface PreflightState {
  plannedSec: number; floorSec: number; underFloor: boolean; voices: number; clipsToTranscribe: number; usd: number;
  points: Array<{ itemId: string; translate: boolean; lengthen: boolean; latinise: boolean; voice: boolean; pictures: boolean }>;
  keepSettings: boolean; voiceSettingsChanged: boolean; nothingChanged: boolean; blocking: string[];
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
        Planned length <b className="tabular-nums">{mmss(pf.plannedSec)}</b> · the floor is {mmss(pf.floorSec)}{pf.underFloor ? ' — it will run short' : ''}</span>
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
}

function TeaserBox({ base, youtubeDone, onState }: { base: string; youtubeDone: boolean; onState: (t: TeaserState | null) => void }) {
  const [t, setT] = useState<TeaserState | null>(null);
  const [busy, setBusy] = useState<'' | 'cut' | 'review' | 'yt'>('');
  const take = (x: TeaserState | null) => { setT(x); onState(x); };
  const load = () => api<TeaserState>(`${base}/teaser`).then(take).catch(() => {});
  useEffect(() => { void load(); }, [base, youtubeDone]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!t?.youtube?.state || !['uploading', 'verifying'].includes(t.youtube.state)) return;
    const id = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(id);
  }, [t?.youtube?.state]); // eslint-disable-line react-hooks/exhaustive-deps
  const act = async (what: 'cut' | 'review' | 'yt') => {
    setBusy(what);
    const path = what === 'cut' ? `${base}/teaser` : what === 'review' ? `${base}/teaser/review` : `${base}/teaser/youtube`;
    const r = await attempt(api<TeaserState>(path, { method: 'POST', json: what === 'review' ? { at: t?.at } : {} }),
      what === 'cut' ? 'Cut the teaser' : what === 'review' ? 'Mark the teaser watched' : 'Upload the teaser Short');
    setBusy('');
    if (r) take(r);
  };
  const ytState = t?.youtube?.state;
  return (
    <div className="mt-1 rounded border border-slate-800 p-2 flex flex-col gap-1.5 text-[11px]">
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">The teaser — up to 3:00, to Instagram and YouTube Shorts</span>
      <div className="flex items-start gap-3">
        {t?.url ? <video key={`${t.url}@${t.at}`} src={`${t.url}?v=${t.at}`} controls preload="metadata" className="h-[40vh] max-h-[460px] aspect-[9/16] bg-black rounded" />
          : <Missing aspect="9:16" text="No teaser yet" />}
        <div className="flex flex-col gap-1.5 max-w-[380px]">
          <span className="text-slate-400">The opening of the full video, then five seconds of “Watch the full video on YouTube”. It is cut from the newest render, so cut it again after a new render.</span>
          <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void act('cut')}>
            {busy === 'cut' ? 'Cutting…' : t?.url ? (t.current ? 'Cut it again' : 'Cut it from the new render') : '✂ Cut the teaser'}</button>
          {t?.url && t.current && (t.reviewed ? <span className="text-emerald-300">✓ Watched — Instagram can take it.</span>
            : <button className={`${btn} self-start border-emerald-600 text-emerald-100`} disabled={!!busy} onClick={() => void act('review')}>✓ I watched the teaser — looks right</button>)}
          {t?.url && t.current && (ytState === 'done' && t.youtube.url
            ? <span className="text-emerald-300">▶ Teaser Short on YouTube (Private): <a className="underline" href={t.youtube.url} target="_blank" rel="noreferrer">{t.youtube.url}</a></span>
            : ytState && ['uploading', 'verifying'].includes(ytState) ? <span className="text-sky-300 animate-pulse">⏳ Uploading the teaser Short…</span>
            : <button className={`${btn} self-start border-red-500 text-red-100`} disabled={!!busy || !t.fullOnYouTube} onClick={() => void act('yt')}
                title={t.fullOnYouTube ? 'Private, with the full video’s link at the top of its description and #Shorts' : 'Upload the full video to YouTube first: the Short links to it'}>
                {busy === 'yt' ? 'Sending…' : 'Upload the teaser as a YouTube Short (Private)'}</button>)}
          {ytState === 'failed' && <span className="text-rose-300">{t?.youtube.error}</span>}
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
  useEffect(() => setLook(s.look), [s.look]);
  const save = async (kind: SceneKind, query?: string) => {
    setBusy(true);
    const r = await attempt(api(`${base}/audio/scenes`, { method: 'PUT', json: { itemId, kind, query } }), 'Scene');
    setBusy(false);
    if (r) onSaved();
  };
  const what = { picture: 'Search for', incident: 'Event', study: 'Study as cited', chart: 'Figures to chart', text: '' }[s.kind];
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
        {s.url && <img src={s.url} alt="" className="h-16 w-10 object-cover rounded border border-slate-700" />}
        {s.clip && <video src={s.clip} muted loop autoPlay playsInline className="h-16 w-10 object-cover rounded border border-slate-700 bg-black" />}
        <span className="text-slate-400">{s.reason}{s.mention ? ` — at “${s.mention}”` : ''}</span>
        {s.title && <span className="text-slate-200 truncate max-w-[320px]" title={s.title}>· {s.title}</span>}
        {s.error && <span className="text-amber-300">· not found: {s.error}</span>}
        {!s.url && !s.clip && !s.error && <span className="text-slate-500">· found at the next render, or press Find all visuals now</span>}
      </div>}
    </div>
  );
}
