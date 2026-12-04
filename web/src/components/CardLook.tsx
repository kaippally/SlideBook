import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { ensureFont } from '../titles/render/fonts';
import { attempt, notify } from './Dialog';

// The look of every report short, set by eye (Nishad, 2026-12-01, BUG-2060): the subtitle size, height and highlight
// and each verdict category's badge colour, with one badge size — drawn on a 9:16 frame at the render's own
// proportions (1080 wide, the same fonts). Every change is saved at once as the default for all future videos.

interface Look { subSize: number; subY: number; highlight: string; badgeSize: number; scoreDing: string; scoreDingDb: number; cardHead: number; cardBody: number }
interface Sound { file: string; name: string; url: string }
/** A point's sample as it plays: its words with their times, its verdict and colour, and the audio element (BUG-2071). */
export interface CardSample { words: { w: string; s: number; e: number }[]; nHeading: number; tag: string; color: string; audio: HTMLAudioElement | null;
  /** The map tour (WebM preview) on the voice's clock, when the point's map is on (BUG-2091). */
  map?: { url: string; from: number; to: number } | null;
  /** The pictures, charts and study papers on the voice's clock (BUG-2163): played live, nothing rendered. */
  visuals?: Visual[] }
export type Visual = { type: 'picture'; url: string; from: number; to: number } | { type: 'card'; kind: string; data: unknown; from: number; to: number };

/** One scene card (chart / study paper) drawn by the same HTML page the render captures, at the voice's moment. */
function LiveCard({ kind, data, t }: { kind: string; data: unknown; t: number }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const [ready, setReady] = useState(false);
  const win = () => ref.current?.contentWindow as (Window & { setup?: (k: string, d: unknown, s: boolean) => Promise<unknown>; renderAt?: (t: number) => void }) | null | undefined;
  useEffect(() => { if (ready) win()?.renderAt?.(Math.max(0, t)); }, [t, ready]);
  return <iframe ref={ref} src="/cards/card.html" title="card" className="absolute inset-0 w-full h-full border-0 pointer-events-none"
    onLoad={() => void win()?.setup?.(kind, data, true)?.then(() => setReady(true))} />;
}
const BODY_FONT = 'NotoSansMalayalam_Condensed-Regular';
interface Group { key: string; label: string; color: string; default: string }

const SUB_FONT = 'NotoSansMalayalam-Bold';
const HEAD_FONT = 'NotoSansMalayalam-Bold';
const FRAME_W = 300;
const K = FRAME_W / 1080;
const SAMPLE = {
  Malayalam: { sub: 'ഇതാണ് subtitle-ന്റെ വലുപ്പം', head: 'ഒറ്റ പാനീയം, ബന്ധമില്ലാത്ത രണ്ട് ഗുണങ്ങൾ' },
  English: { sub: 'This is how big the subtitles are', head: 'One drink, two unrelated benefits' },
};

export function CardLook({ lang, picture, sample: playing, first }: { lang: string; picture: string; sample?: CardSample | null;
  /** The open short's first point: its headline and opening words stand in the still preview, not a fixed example. */
  first?: { heading: string; body: string } | null }) {
  // The sample's clock, read every frame while it plays, so each word lights as it is said.
  const [t, setT] = useState(-1);
  const [on, setOn] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const a = playing?.audio;
    if (!a) return;
    let raf = 0;
    const tick = () => {
      setT(a.currentTime); setOn(!a.paused && !a.ended);
      // The map follows the voice: seeks to its place in the tour, plays and pauses with it.
      const v = mapRef.current, m = playing?.map;
      if (v && m) {
        const want = a.currentTime - m.from;
        if (want >= 0 && a.currentTime < m.to) {
          if (Math.abs(v.currentTime - want) > 0.2) v.currentTime = want;
          if (a.paused && !v.paused) v.pause(); else if (!a.paused && v.paused) void v.play().catch(() => {});
        } else if (!v.paused) v.pause();
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);
  // Only the card's own text box scrolls to keep the spoken word centred: scrollIntoView also scrolled every panel
  // around it, so the whole Audio step jumped four times a second while a sample played (Nishad, 2026-12-04, BUG-2162).
  useEffect(() => {
    const box = bodyRef.current, now = box?.querySelector<HTMLElement>('[data-now]');
    if (!box || !now) return;
    const top = now.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
    box.scrollTop = top - box.clientHeight / 2 + now.offsetHeight / 2;
  }, [Math.floor(t * 4)]);
  const [look, setLook] = useState<Look | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [pick, setPick] = useState('FALLACY');
  const [sounds, setSounds] = useState<Sound[]>([]);
  // ▶ plays the chosen ding at the chosen level (the browser cannot go above full volume, so a boost plays at full).
  const listen = (file: string, db: number) => {
    const s = sounds.find(x => x.file === file);
    if (!s) return;
    const a = new Audio(s.url);
    a.volume = Math.min(1, Math.pow(10, db / 20));
    void a.play();
  };
  const timer = useRef<number>();
  const fixed = SAMPLE[lang === 'English' ? 'English' : 'Malayalam'];
  const opening = (first?.body || '').split(/\s+/).filter(Boolean).slice(0, 5).join(' ');
  const sample = { head: first?.heading?.trim() || fixed.head, sub: opening || fixed.sub };
  useEffect(() => {
    ensureFont(SUB_FONT); ensureFont(HEAD_FONT); ensureFont(BODY_FONT);
    void api<{ defaults: Look }>('/api/short-defaults').then(r => setLook({ subSize: r.defaults.subSize, subY: r.defaults.subY, highlight: r.defaults.highlight, badgeSize: r.defaults.badgeSize ?? 40, scoreDing: r.defaults.scoreDing ?? 'ding.mp3', scoreDingDb: r.defaults.scoreDingDb ?? 0, cardHead: r.defaults.cardHead ?? 70, cardBody: r.defaults.cardBody ?? 56 })).catch(() => {});
    void api<Group[]>('/api/tag-colors').then(setGroups).catch(() => {});
    void api<Sound[]>('/api/soundfx').then(setSounds).catch(() => {});
  }, []);
  const saveSoon = (fn: () => Promise<unknown>) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void attempt(fn(), 'Save the look').then(r => { if (r) notify('Saved as the default for every future video.'); }), 500);
  };
  const patch = (p: Partial<Look>) => {
    if (!look) return;
    const next = { ...look, ...p };
    setLook(next);
    saveSoon(() => api('/api/short-defaults', { method: 'PUT', json: p }));
  };
  const setColor = (key: string, color: string) => {
    const next = groups.map(g => g.key === key ? { ...g, color } : g);
    setGroups(next);
    setPick(key);
    saveSoon(() => api('/api/tag-colors', { method: 'PUT', json: { colors: Object.fromEntries(next.map(g => [g.key, g.color])) } }));
  };
  if (!look) return null;
  const g = groups.find(x => x.key === pick) ?? groups[0];
  const words = sample.sub.split(' ');
  const outline = Math.max(3, Math.round(look.subSize * 0.08)) * K;
  const stroke = `${outline}px #000`;
  const badge = look.badgeSize * K;
  const btn = 'px-2 py-0.5 rounded border text-[10px]';
  return (
    <aside className="shrink-0 w-[330px] sticky top-0 flex flex-col gap-2 text-[11px]">
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">The look — default for every future video</span>
      <div className="relative rounded overflow-hidden border border-slate-700 bg-slate-900" style={{ width: FRAME_W, height: FRAME_W * 16 / 9 }}>
        {/* Blurred and darkened like the render's card background, so the words being judged stand on what they will. */}
        {picture && <div className="absolute -inset-4 bg-cover bg-center blur-md brightness-[0.55] saturate-[0.7]" style={{ backgroundImage: `url(${picture})` }} />}
        {playing && (on || t > 0) && (() => {
          // The card as the render draws it: badge, headline, bar, then the body — spoken words white, the word being
          // said in the highlight, the rest dim — scrolling to keep the spoken line in view.
          const lit = (w: { s: number; e: number }) => (t >= w.e ? '#FFFFFF' : t >= w.s ? look.highlight : null);
          const head = playing.words.slice(0, playing.nHeading), body = playing.words.slice(playing.nHeading);
          return (
            <div className="absolute inset-0 flex flex-col items-center px-3 text-center" style={{ paddingTop: 250 * K - badge / 2 }}>
              {playing.tag && <span className="text-white font-bold uppercase leading-none" style={{ fontFamily: HEAD_FONT, fontSize: badge, background: playing.color, padding: `${badge * 0.35}px ${badge * 0.45}px` }}>{playing.tag}</span>}
              <span className="font-bold leading-tight" style={{ fontFamily: HEAD_FONT, fontSize: look.cardHead * K, marginTop: 30 * K, textShadow: '0 0 3px #000' }}>
                {head.map((w, i) => <span key={i} style={{ color: lit(w) ?? '#FFFFFF' }}>{w.w} </span>)}</span>
              <span className="block shrink-0 my-1" style={{ width: 140 * K, height: 8 * K, background: playing.color }} />
              <div ref={bodyRef} className="flex-1 min-h-0 overflow-hidden leading-snug" style={{ fontFamily: BODY_FONT, fontSize: look.cardBody * K, marginBottom: 100 * K }}>
                {body.map((w, i) => { const c = lit(w); return <span key={i} {...(c === look.highlight ? { 'data-now': '' } : {})} style={{ color: c ?? '#94A3B8' }}>{w.w} </span>; })}
              </div>
            </div>
          );
        })()}
        {/* The map fills the card while it plays, as in the render (BUG-2091). */}
        {playing?.map && (on || t > 0) && t >= playing.map.from && t < playing.map.to && (
          <video ref={mapRef} key={playing.map.url} src={playing.map.url} muted playsInline preload="auto"
            className="absolute inset-0 w-full h-full object-cover" />
        )}
        {/* The pictures, charts and papers at their moments, over the card and the map, as the render lays them (BUG-2163). */}
        {playing?.visuals && (on || t > 0) && playing.visuals.filter(v => t >= v.from && t < v.to).map(v => v.type === 'picture'
          ? <img key={`p${v.from}`} src={v.url} alt="" className="absolute inset-0 w-full h-full object-cover" />
          : <LiveCard key={`c${v.from}`} kind={v.kind} data={v.data} t={t - v.from} />)}
        {g && !(playing && (on || t > 0)) && (
          <div className="absolute inset-x-0 flex flex-col items-center gap-2 px-3 text-center" style={{ top: 250 * K - badge / 2 }}>
            <span className="text-white font-bold uppercase leading-none"
              style={{ fontFamily: HEAD_FONT, fontSize: badge, background: g.color, padding: `${badge * 0.35}px ${badge * 0.45}px` }}>{g.label.split(' / ')[0]}</span>
            <span className="text-white font-bold leading-tight" style={{ fontFamily: HEAD_FONT, fontSize: look.cardHead * K, marginTop: 30 * K, textShadow: '0 0 3px #000' }}>{sample.head}</span>
            <span className="block" style={{ width: 140 * K, height: 8 * K, background: g.color }} />
          </div>
        )}
        {!(playing && (on || t > 0)) && <div className="absolute inset-x-0 px-2 text-center font-bold leading-tight -translate-y-1/2"
          style={{ top: `${look.subY * 100}%`, fontFamily: SUB_FONT, fontSize: look.subSize * K, WebkitTextStroke: stroke, paintOrder: 'stroke fill' }}>
          {words.map((w, i) => <span key={i} style={{ color: i < 2 ? look.highlight : '#FFFFFF' }}>{w}{i < words.length - 1 ? ' ' : ''}</span>)}
        </div>}
      </div>
      <label className="flex items-center gap-2">Clip subtitles {look.subSize}px
        <input type="range" min={36} max={110} value={look.subSize} onChange={e => patch({ subSize: Number(e.target.value) })} className="flex-1" /></label>
      <label className="flex items-center gap-2">Height {Math.round(look.subY * 100)}%
        <input type="range" min={0.5} max={0.92} step={0.01} value={look.subY} onChange={e => patch({ subY: Number(e.target.value) })} className="flex-1" /></label>
      <label className="flex items-center gap-2">Spoken word
        <input type="color" value={look.highlight} onChange={e => patch({ highlight: e.target.value })} className="h-6 w-10 bg-transparent" /></label>
      <label className="flex items-center gap-2">Narration text {look.cardBody}px
        <input type="range" min={36} max={84} value={look.cardBody} onChange={e => patch({ cardBody: Number(e.target.value) })} className="flex-1" /></label>
      <label className="flex items-center gap-2">Card headline {look.cardHead}px
        <input type="range" min={48} max={100} value={look.cardHead} onChange={e => patch({ cardHead: Number(e.target.value) })} className="flex-1" /></label>
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mt-1">Report card ding — one per number</span>
      <div className="flex items-center gap-2">
        <select value={look.scoreDing} onChange={e => { patch({ scoreDing: e.target.value }); if (e.target.value) listen(e.target.value, look.scoreDingDb); }}
          className="flex-1 min-w-0 bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
          <option value="">No sound</option>
          {sounds.map(x => <option key={x.file} value={x.file}>{x.name}</option>)}
        </select>
        <button disabled={!look.scoreDing} onClick={() => listen(look.scoreDing, look.scoreDingDb)} className={`${btn} border-slate-600 text-slate-200 disabled:opacity-40`}>▶</button>
      </div>
      <label className="flex items-center gap-2">Volume {look.scoreDingDb > 0 ? '+' : ''}{look.scoreDingDb} dB
        <input type="range" min={-24} max={6} step={1} value={look.scoreDingDb} disabled={!look.scoreDing}
          onChange={e => patch({ scoreDingDb: Number(e.target.value) })} onMouseUp={() => listen(look.scoreDing, look.scoreDingDb)} className="flex-1" /></label>
      <label className="flex items-center gap-2">Badge {look.badgeSize}px
        <input type="range" min={24} max={80} value={look.badgeSize} onChange={e => patch({ badgeSize: Number(e.target.value) })} className="flex-1" /></label>
      <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mt-1">Category colours — click one to preview it</span>
      <div className="flex flex-col gap-1">
        {groups.map(x => (
          <div key={x.key} className={`flex items-center gap-2 rounded px-1 ${x.key === pick ? 'bg-slate-800' : ''}`}>
            <input type="color" value={x.color} onChange={e => setColor(x.key, e.target.value)} className="h-6 w-8 bg-transparent shrink-0" />
            <button onClick={() => setPick(x.key)} className="flex-1 text-left text-slate-200 hover:text-white">{x.label}</button>
            {x.color.toLowerCase() !== x.default.toLowerCase() && <button onClick={() => setColor(x.key, x.default)} className={`${btn} border-slate-700 text-slate-400`}>reset</button>}
          </div>
        ))}
      </div>
      <span className="text-[10px] text-slate-500">Takes effect at each short&apos;s next render; the colours also colour the report pages.</span>
    </aside>
  );
}
