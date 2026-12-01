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
interface Wiz { package: Pkg; thumbs: Record<'9:16' | '16:9', Thumb>; video?: string; renderedAt?: number; reviewed?: boolean; sends?: { youtube: string; instagram: string }; rendered: boolean; needsRender: boolean; plugChanged?: boolean; score?: { on: boolean; available: boolean; rows: [string, string, number][]; stale: boolean }; project?: number; sid?: number; thumbChanged?: boolean; lookChanged?: boolean; mapChanged?: boolean; sendsAt?: { youtube: number; instagram: number }; state: string; busy: boolean; error: string }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1.5 text-[12px] text-slate-100';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';
const STEPS = ['Title', 'Thumbnails', 'Audio', 'Description', 'Render & upload'];
const ASPECTS: Array<'9:16' | '16:9'> = ['9:16', '16:9'];

export function UploadDialog({ videoId, planId, onClose }: { videoId: number; planId: number; runId: number; itemId: string; onClose: () => void }) {
  const base = `/api/videos/${videoId}/plans/${planId}`;
  // The step you were on stays across a reload (BUG-2084).
  const [step, setStep] = useState(() => Math.min(4, Math.max(0, Number(getUiSetting(`videos:wizardStep:${planId}`)) || 0)));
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
  const render = async () => {
    setBusy('render');
    const w = await attempt(api<Wiz>(`${base}/rerender`, { method: 'POST' }), 'Render');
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
  const igOwed = toIg && !ig.done && !ig.busy;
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

  return (
    <Dialog title={`Upload — ${[wiz?.project && `P${wiz.project}`, wiz?.sid && `S${wiz.sid}`].filter(Boolean).join(' · ')}${wiz?.project || wiz?.sid ? ' — ' : ''}${STEPS[step]}`} onClose={() => void close()} onAccept={blocked || hideAccept ? undefined : () => void next()} acceptLabel={nextLabel} width="w-[96vw] h-[92vh]"
      actionsTop extra={<>
        {/* Settings' "Voice — who reads the shorts", the same component, from inside the wizard (BUG-2090). */}
        <button onClick={() => setVoiceOpen(true)} className="px-3 py-1 rounded text-xs border border-slate-600 text-slate-200 hover:border-slate-400">🎙 Voice settings</button>
        {wiz?.busy && <button onClick={() => void abort()} title="Stop the render now; Render the video makes it again"
          className="px-3 py-1 rounded text-xs font-semibold border border-rose-500 bg-rose-700 text-white hover:bg-rose-600">■ Abort render · {wiz.state}</button>}
      </>}>
      {voiceOpen && <Dialog title="Voice — who reads the shorts" onClose={() => setVoiceOpen(false)} width="w-[640px]"><VoiceSettings onSaved={() => void load()} /></Dialog>}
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
                  : wiz.needsRender ? <span className="text-amber-300">{wiz.thumbChanged ? 'The thumbnail was changed after this short was rendered — the video still opens on the old one. Render it again.' : wiz.lookChanged ? 'The look (text sizes, highlight, badge or ding) was changed after this short was rendered. Render it again to use it.' : wiz.mapChanged ? 'A map was switched on or off after this short was rendered. Render it again.' : wiz.score?.stale ? 'The progress report was switched, or its numbers changed, since this short was voiced — render it again.' : wiz.plugChanged ? 'The closing line was changed in Settings after this short was voiced — render it again to hear the new one.' : wiz.rendered ? 'This short was rendered before the closing line (like, share, subscribe) — it is rendered again before it goes up.' : 'This short has no render yet.'}</span>
                  : <span className="text-emerald-300">✓ Rendered with the current narration.</span>}
                <label className={`flex items-center gap-2 text-[12px] ${wiz.score?.available ? 'text-slate-200' : 'text-slate-500'}`}
                  title="Before the closing line: the original video's false claims, fallacies and the rest, counted from its fact-check book, read out sarcastically with a ding per number">
                  <input type="checkbox" disabled={!wiz.score?.available || wiz.busy || !!busy} checked={!!wiz.score?.available && !!wiz.score?.on} onChange={e => void setScore(e.target.checked)} />
                  Progress report before the closing line
                  {wiz.score?.available
                    ? <span className="text-slate-400 tabular-nums">({wiz.score.rows.map(r => `${r[1]} ${r[2]}`).join(' · ')})</span>
                    : <span className="text-slate-500">(no fact-check book for this video)</span>}
                </label>
                {/* Only when a render is actually owed: a current render shows no button (Nishad, 2026-12-01). */}
                {!wiz.busy && wiz.needsRender && <button className={`${btn} self-start border-fuchsia-600 text-fuchsia-100`} disabled={!!busy} onClick={() => void render()}
                  title="Makes the voice-overs with the current closing line and pronunciations, then renders the video">{busy === 'render' ? 'Queuing…' : '🎬 Render the video'}</button>}
                {wiz.video && !wiz.busy && !wiz.needsRender && (
                  <div className="flex items-start gap-3 mt-1">
                    <video key={reviewKey} src={`${wiz.video}?v=${wiz.renderedAt ?? 0}`} controls preload="metadata" className="h-[56vh] max-h-[640px] aspect-[9/16] bg-black rounded" />
                    <div className="flex flex-col gap-2 text-[12px] max-w-[420px]">
                      <span className="text-slate-300">This is exactly what goes up: the video and the two pictures below. The upload button appears once you have passed all three.</span>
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
              <span className="mt-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">Channels</span>
              <label className="flex items-center gap-2"><input type="checkbox" checked={toYt} onChange={e => setToYt(e.target.checked)} disabled={yt.done && !yt.pub.stale} />
                <span>YouTube — <b>Private</b> (always; you make it public on YouTube yourself) — with the landscape thumbnail</span></label>
              <label className="flex items-center gap-2"><input type="checkbox" checked={toIg} onChange={e => setToIg(e.target.checked)} disabled={ig.done} />
                <span>Instagram Reels — <b className="text-pink-300">Public the moment it is processed</b> — with the vertical thumbnail as its cover</span></label>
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
    </Dialog>
  );
}

// The Audio step (Nishad, 2026-12-01): the report's corrections carried into the voice. Each point shows the report as
// it stands next to what the voice reads now; ticked points are taken from the report again and the short is rendered
// with new voices (translation, condensing and English letters redone from the corrected text).
interface AudioPoint { itemId: string; reportHeading: string; reportText: string; heading: string; body: string; edited: boolean; state: 'report' | 'stale' | 'unknown' | 'current'; tone: string; picPrompt: string; pics: Array<{ url: string; title: string; mention: string; at: number | null }>; voice: string; dur?: number; countries?: string[]; map?: boolean }
const STATE: Record<AudioPoint['state'], [string, string]> = {
  stale: ['The report was corrected — the next remake rewrites this from the report', 'bg-amber-900/60 text-amber-200'],
  unknown: ['Written before changes were tracked — may be out of date', 'bg-slate-800 text-slate-300'],
  report: ['Read straight from the report', 'bg-emerald-900/50 text-emerald-200'],
  current: ['Matches the report', 'bg-emerald-900/50 text-emerald-200'],
};

function AudioStep({ base, wiz, onWiz }: { base: string; wiz: Wiz; onWiz: (w: Wiz) => void }) {
  const [pts, setPts] = useState<AudioPoint[] | null>(null);
  const [sets, setSets] = useState<Array<{ key: string; label: string; was: unknown; now: unknown; changed: boolean }>>([]);
  const [tick, setTick] = useState<string[]>([]);
  const [cardSample, setCardSample] = useState<CardSample | null>(null);
  const [busy, setBusy] = useState(false);
  const [lang, setLang] = useState('');
  const [tones, setTones] = useState<{ list: string[]; def: string; works: boolean }>({ list: [], def: 'plain', works: true });
  const load = () => api<{ points: AudioPoint[]; settings: typeof sets; lang: string; tones: string[]; defaultTone: string; toneWorks: boolean }>(`${base}/audio`).then(a => { setPts(a.points); setSets(a.settings); setLang(a.lang); setTones({ list: a.tones, def: a.defaultTone, works: a.toneWorks }); setTick(a.points.filter(p => p.state === 'unknown' && !p.edited).map(p => p.itemId)); }).catch(() => setPts([]));
  useEffect(() => { if (!wiz.busy) void load(); }, [base, wiz.busy]); // eslint-disable-line react-hooks/exhaustive-deps
  const remake = async (refresh: boolean) => {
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
        <span className="text-[10px] text-slate-500">Also picked up: the closing line, your pronunciations, the species pictures and the thumbnails you chose.</span>
      </div>
      <div className="rounded border border-slate-800 p-2 flex flex-col gap-1">
        <span className="text-[10px] uppercase tracking-wider text-slate-500">Closing line ({plugLang}) — said at the end of the last point of EVERY video, not just this one</span>
        <div className="flex gap-1.5 items-start">
          <textarea value={plugText} onChange={e => setPlugText(e.target.value)} rows={2} disabled={!plug} className="flex-1 bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100" />
          <button className={`${btn} border-amber-600 text-amber-100`} disabled={!plug || !plugText.trim() || plugText.trim() === (plug?.[plugLang] ?? '').trim()} onClick={() => void savePlug()}>Save for all videos</button>
        </div>
      </div>
      {wiz.busy && <span className="text-amber-300 text-[12px]">⏳ Remaking — {wiz.state}. The points refresh when it is done.</span>}
      {wiz.error && !wiz.busy && <span className="text-rose-300 text-[12px]">⚠️ {wiz.error}</span>}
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
  const [label, cls] = STATE[p.state];
  return (
    <div className={`rounded border p-2 flex flex-col gap-1.5 ${ticked ? 'border-amber-600' : 'border-slate-800'}`}>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-1.5 text-[12px] text-slate-200"><input type="checkbox" checked={ticked} onChange={onTick} />Point {n + 1}</label>
        <span className={`text-[10px] px-1.5 rounded ${cls}`}>{label}</span>
        {p.edited && <span className="text-[10px] px-1.5 rounded bg-sky-900/50 text-sky-200">edited by hand{ticked ? ' — will be replaced' : ' — kept'}</span>}
        {voice && <audio ref={audioRef} src={voice} controls preload="none" className="ml-auto h-7 w-[320px]"
          onPlay={() => lastSample.current && onSample({ ...lastSample.current, audio: audioRef.current })} />}
      </div>
      <div className="grid grid-cols-2 gap-3 text-[11px]">
        <div className="flex flex-col gap-0.5"><span className="text-[10px] uppercase tracking-wider text-slate-500">The report now</span><span className="font-semibold text-slate-100">{p.reportHeading}</span><span className="text-slate-300 whitespace-pre-wrap">{p.reportText}</span></div>
        <div className="flex flex-col gap-1">
          <div className="flex items-center gap-2">
            <span className="text-[10px] uppercase tracking-wider text-slate-500">What the voice reads — edit it, sample it</span>
            <label className="ml-auto flex items-center gap-1 text-[11px] text-slate-400" title={tones.works ? 'How this point is said. Sample to hear it.' : 'The current voice model ignores tone (Settings → Voice → a v3/v4 ElevenLabs model uses it)'}>Tone
              <select value={p.tone} disabled={!!busy} onChange={e => void setTone(e.target.value)} className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5 text-[11px] text-slate-100">
                <option value="">Settings ({tones.def})</option>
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
            {dirty && <span className="text-[10px] text-amber-300 self-center">not saved</span>}
          </div>
        </div>
      </div>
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
