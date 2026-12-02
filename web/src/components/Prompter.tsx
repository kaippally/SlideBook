import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../lib/api';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { follow, normWord } from '../lib/prompter';
import { askConfirm, attempt, notify } from './Dialog';

// The teleprompter pop-out for one point of a report short (BUG-2098). It reads the point's saved script, follows the
// reader's voice from the microphone chosen here, counts 3-2-1 with a beep and has OBS record the take; Stop attaches
// the file to the point. The window keeps its place and size between openings (openPrompter reads them back).

export const GEOM_KEY = 'prompter:geom';
export const TAKES_CHANNEL = 'slidebook-takes';
const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

interface Point { itemId: string; heading: string; body: string }
type SR = { lang: string; continuous: boolean; interimResults: boolean; onresult: ((e: any) => void) | null; onend: (() => void) | null;
  onerror: ((e: any) => void) | null; start: (track?: MediaStreamTrack) => void; stop: () => void };

const num = (k: string, d: number) => { const v = Number(getUiSetting(k)); return Number.isFinite(v) && getUiSetting(k) !== null ? v : d; };

function beep(ctx: AudioContext, freq: number, ms: number) {
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.value = freq;
  g.gain.setValueAtTime(0.25, ctx.currentTime);
  g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + ms / 1000);
  o.connect(g).connect(ctx.destination);
  o.start();
  o.stop(ctx.currentTime + ms / 1000);
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

export function Prompter() {
  const q = new URLSearchParams(location.search);
  const base = q.get('base') ?? '', itemId = q.get('item') ?? '', n = q.get('n') ?? '';
  const [pt, setPt] = useState<Point | null>(null);
  const [lang, setLang] = useState(() => getUiSetting('prompter:lang') ?? '');
  const [size, setSize] = useState(() => num('prompter:size', 56));
  const [lineAt, setLineAt] = useState(() => num('prompter:line', 0.3));
  const [width, setWidth] = useState(() => num('prompter:width', 90));
  const [mirror, setMirror] = useState(() => getUiSetting('prompter:mirror') === '1');
  const [mic, setMic] = useState(() => getUiSetting('prompter:mic') ?? '');
  const [mics, setMics] = useState<MediaDeviceInfo[]>([]);
  const [pos, setPos] = useState(0);
  const posRef = useRef(0);
  posRef.current = pos;
  const [listening, setListening] = useState(false);
  const [heard, setHeard] = useState('');
  const [count, setCount] = useState(0);
  const [rec, setRec] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now());
  const [busy, setBusy] = useState(false);

  useEffect(() => { document.title = `Teleprompter — point ${n}`; }, [n]);
  const load = useCallback(() => {
    void api<{ lang: string; points: Point[] }>(`${base}/audio`).then(a => {
      const p = a.points.find(x => x.itemId === itemId);
      setPt(p ?? null);
      setLang(l => l || (/^ml|malay/i.test(a.lang || '') ? 'ml-IN' : 'en-IN'));
    }).catch(e => notify(String(e.message ?? e), 'error'));
    void api<{ recording: { itemId: string; at: number } | null }>(`${base}/takes`).then(t => {
      if (t.recording?.itemId === itemId) setRec(t.recording.at * 1000);
    }).catch(() => {});
  }, [base, itemId]);
  useEffect(load, [load]);

  useEffect(() => { setUiSetting('prompter:size', String(size)); }, [size]);
  useEffect(() => { setUiSetting('prompter:line', String(lineAt)); }, [lineAt]);
  useEffect(() => { setUiSetting('prompter:width', String(width)); }, [width]);
  useEffect(() => { setUiSetting('prompter:mirror', mirror ? '1' : '0'); }, [mirror]);
  useEffect(() => { setUiSetting('prompter:mic', mic); }, [mic]);
  useEffect(() => { if (lang) setUiSetting('prompter:lang', lang); }, [lang]);

  // The window's place and size, saved as it moves; the opener hands them back to window.open next time.
  useEffect(() => {
    let last = '';
    const save = () => {
      const g = JSON.stringify({ x: window.screenX, y: window.screenY, w: window.innerWidth, h: window.innerHeight });
      if (g !== last) { last = g; setUiSetting(GEOM_KEY, g); }
    };
    const t = window.setInterval(save, 1000);
    window.addEventListener('beforeunload', save);
    return () => { window.clearInterval(t); window.removeEventListener('beforeunload', save); };
  }, []);

  // The microphones by name: the labels only appear once the page has been allowed one.
  useEffect(() => {
    void (async () => {
      try { (await navigator.mediaDevices.getUserMedia({ audio: true })).getTracks().forEach(t => t.stop()); } catch { /* refused: ids only */ }
      setMics((await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput' && d.deviceId !== 'communications'));
    })();
  }, []);

  const words = useMemo(() => {
    if (!pt) return [] as { w: string; head: boolean; br: boolean }[];
    const out: { w: string; head: boolean; br: boolean }[] = [];
    pt.heading.split(/\s+/).filter(Boolean).forEach((w, i, a) => out.push({ w, head: true, br: i === a.length - 1 }));
    pt.body.split(/\n/).forEach(line => line.split(/\s+/).filter(Boolean).forEach((w, i, a) => out.push({ w, head: false, br: i === a.length - 1 })));
    return out;
  }, [pt]);
  const normed = useMemo(() => words.map(x => normWord(x.w)), [words]);

  // ── voice following ──
  const srRef = useRef<SR | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const wantRef = useRef(false);
  const startSr = useCallback(() => {
    const Ctor = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;
    if (!Ctor) { notify('This browser has no speech recognition. Open the teleprompter in Edge.', 'error'); return; }
    const sr: SR = new Ctor();
    sr.lang = lang || 'en-IN';
    sr.continuous = true;
    sr.interimResults = true;
    sr.onresult = (e: any) => {
      let txt = '';
      for (let i = Math.max(0, e.results.length - 2); i < e.results.length; i++) txt += ' ' + e.results[i][0].transcript;
      setHeard(txt.trim().split(/\s+/).slice(-8).join(' '));
      const next = follow(normed, posRef.current, txt.split(/\s+/).map(normWord));
      if (next !== null && next !== posRef.current) setPos(next);
    };
    sr.onerror = (e: any) => { if (e.error === 'not-allowed' || e.error === 'audio-capture') { wantRef.current = false; setListening(false); notify(`The microphone could not be used (${e.error}).`, 'error'); } };
    // Recognition ends by itself after a silence: start it again while the reader still wants it.
    sr.onend = () => { if (wantRef.current) window.setTimeout(() => { if (wantRef.current) startSr(); }, 150); };
    const track = streamRef.current?.getAudioTracks()[0];
    try { sr.start(track); } catch { sr.start(); notify('This browser listens to the default microphone only — choose it in Windows, or use Edge.', 'error'); }
    srRef.current = sr;
  }, [lang, normed]);
  const listen = useCallback(async (on: boolean) => {
    wantRef.current = on;
    setListening(on);
    srRef.current?.stop();
    srRef.current = null;
    streamRef.current?.getTracks().forEach(t => t.stop());
    streamRef.current = null;
    if (!on) return;
    try {
      streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: mic ? { deviceId: { exact: mic } } : true });
    } catch (e: any) {
      notify(`That microphone could not be opened: ${e.message ?? e}`, 'error');
      wantRef.current = false;
      setListening(false);
      return;
    }
    startSr();
  }, [mic, startSr]);
  useEffect(() => { if (wantRef.current) void listen(true); }, [mic, lang]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { wantRef.current = false; srRef.current?.stop(); streamRef.current?.getTracks().forEach(t => t.stop()); }, []);

  // ── recording ──
  const script = pt ? `${pt.heading}\n${pt.body}` : '';
  const record = async () => {
    if (busy || rec !== null || count) return;
    setBusy(true);
    if (!(await attempt(api(`${base}/takes/obs`), 'OBS'))) { setBusy(false); return; }
    const ctx = new AudioContext();
    setPos(0);
    for (const k of [3, 2, 1]) {
      setCount(k);
      beep(ctx, 880, 180);
      await new Promise(r => window.setTimeout(r, 1000));
    }
    setCount(0);
    beep(ctx, 1320, 350);
    window.setTimeout(() => void ctx.close(), 600);
    const r = await attempt(api(`${base}/takes/start`, { method: 'POST', json: { itemId, heading: pt?.heading ?? '' } }), 'Record');
    setBusy(false);
    if (!r) return;
    setRec(Date.now());
    if (!wantRef.current) void listen(true);
    new BroadcastChannel(TAKES_CHANNEL).postMessage(itemId);
  };
  const stop = async () => {
    setBusy(true);
    const r = await attempt(api(`${base}/takes/stop`, { method: 'POST', json: { itemId, script } }), 'Stop');
    setBusy(false);
    if (!r) return false;
    setRec(null);
    void listen(false);
    notify('Take saved to this point — it is being transcribed and subtitled.');
    new BroadcastChannel(TAKES_CHANNEL).postMessage(itemId);
    return true;
  };
  useEffect(() => {
    if (rec === null) return;
    const t = window.setInterval(() => setNow(Date.now()), 500);
    // Closing the window mid-take must not leave OBS recording.
    const bye = () => navigator.sendBeacon(`${base}/takes/stop`, new Blob([JSON.stringify({ itemId, script })], { type: 'application/json' }));
    window.addEventListener('pagehide', bye);
    return () => { window.clearInterval(t); window.removeEventListener('pagehide', bye); };
  }, [rec, base, itemId, script]);

  // ── keys and wheel ──
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && /INPUT|SELECT|TEXTAREA/.test(t.tagName)) return;
      if (e.key === 'Escape') {
        if (document.querySelector('.fixed.inset-0')) return;
        e.preventDefault();
        void (async () => {
          if (rec !== null && !(await askConfirm('Stop the take?', 'OBS is recording this point. Stop it and close the teleprompter?', { label: 'Stop and close' }))) return;
          if (rec !== null && !(await stop())) return;
          window.close();
        })();
      } else if (e.key === 'ArrowDown' || e.key === 'PageDown') { e.preventDefault(); setPos(p => Math.min(words.length, p + 8)); }
      else if (e.key === 'ArrowUp' || e.key === 'PageUp') { e.preventDefault(); setPos(p => Math.max(0, p - 8)); }
      else if (e.key === 'Home') setPos(0);
    };
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  });
  const onWheel = (e: React.WheelEvent) => {
    if (e.ctrlKey) setSize(s => Math.max(20, Math.min(160, s + (e.deltaY < 0 ? 4 : -4))));
    else setPos(p => Math.max(0, Math.min(words.length, p + (e.deltaY > 0 ? 3 : -3))));
  };
  useEffect(() => {
    const block = (e: WheelEvent) => { if (e.ctrlKey) e.preventDefault(); };
    window.addEventListener('wheel', block, { passive: false });
    return () => window.removeEventListener('wheel', block);
  }, []);

  // ── smooth scroll to the reading line ──
  const stage = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const refs = useRef<(HTMLSpanElement | null)[]>([]);
  const [y, setY] = useState(0);
  const yRef = useRef(0);
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      const el = refs.current[Math.min(pos, words.length - 1)];
      const h = stage.current?.clientHeight ?? 0;
      const target = el ? el.offsetTop + (pos >= words.length ? el.offsetHeight : 0) - h * lineAt : 0;
      const d = target - yRef.current;
      if (Math.abs(d) > 0.5) {
        yRef.current += d * 0.12;
        setY(yRef.current);
        raf = requestAnimationFrame(tick);
      }
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [pos, words.length, lineAt, size, width]);

  const live = rec !== null;
  return (
    <div className={`h-screen flex flex-col bg-black text-slate-100 ${live ? 'ring-4 ring-inset ring-red-600' : ''}`}>
      <div className="flex flex-wrap items-center gap-2 px-2 py-1.5 border-b border-slate-800 bg-[#0d1117] text-[11px]">
        {live
          ? <button className={`${btn} border-red-500 bg-red-700 text-white font-semibold`} disabled={busy} onClick={() => void stop()}>■ Stop · {clock((now - rec!) / 1000)}</button>
          : <button className={`${btn} border-red-600 text-red-200 font-semibold`} disabled={busy || !pt || !!count} onClick={() => void record()}>● Record</button>}
        <button className={`${btn} ${listening ? 'border-emerald-500 text-emerald-200' : 'border-slate-700 text-slate-300'}`} onClick={() => void listen(!listening)}
          title="Follow the voice without recording (a rehearsal). Record turns it on by itself.">{listening ? '🎙 Following' : '🎙 Follow voice'}</button>
        <select value={mic} onChange={e => setMic(e.target.value)} title="The microphone the teleprompter listens to"
          className="max-w-[220px] bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
          <option value="">Default microphone</option>
          {mics.map(m => <option key={m.deviceId} value={m.deviceId}>{m.label || m.deviceId.slice(0, 8)}</option>)}
        </select>
        <select value={lang} onChange={e => setLang(e.target.value)} title="The language it listens for" className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
          <option value="ml-IN">Malayalam</option><option value="en-IN">English (India)</option><option value="en-US">English (US)</option>
        </select>
        <label className="flex items-center gap-1 text-slate-400" title="Text size (Ctrl+wheel)">Size<input type="range" min={20} max={160} value={size} onChange={e => setSize(+e.target.value)} className="w-20" /></label>
        <label className="flex items-center gap-1 text-slate-400" title="Width of the text">Width<input type="range" min={40} max={100} value={width} onChange={e => setWidth(+e.target.value)} className="w-16" /></label>
        <label className="flex items-center gap-1 text-slate-400" title="Where the reading line sits">Line<input type="range" min={10} max={70} value={Math.round(lineAt * 100)} onChange={e => setLineAt(+e.target.value / 100)} className="w-16" /></label>
        <label className="flex items-center gap-1 text-slate-400"><input type="checkbox" checked={mirror} onChange={e => setMirror(e.target.checked)} />Mirror</label>
        <span className="ml-auto truncate max-w-[30%] text-slate-500" title="What it heard last">{heard}</span>
      </div>
      <div ref={stage} onWheel={onWheel} className="relative flex-1 overflow-hidden">
        <div className="pointer-events-none absolute left-0 right-0 z-10 border-t-2 border-amber-400/60" style={{ top: `${lineAt * 100}%` }}>
          <span className="absolute -top-3 left-1 text-amber-400 text-lg">▶</span>
        </div>
        <div className={mirror ? '-scale-x-100' : ''}>
          <div ref={inner} className="mx-auto leading-snug will-change-transform" style={{ width: `${width}%`, fontSize: size, transform: `translateY(${-y}px)` }}>
            {words.map((x, i) => (
              <span key={i}>
                <span ref={el => { refs.current[i] = el; }} onClick={() => setPos(i)}
                  className={`cursor-pointer ${x.head ? 'font-bold' : ''} ${i < pos ? 'text-slate-600' : i < pos + 4 ? 'text-white' : 'text-slate-300'}`}>{x.w}</span>
                {x.br ? <br /> : ' '}
              </span>
            ))}
            <div className="h-screen" />
          </div>
        </div>
        {count > 0 && <div className="absolute inset-0 z-20 grid place-items-center bg-black/70 text-[30vh] font-bold text-red-500">{count}</div>}
        {!pt && <div className="absolute inset-0 grid place-items-center text-slate-500 text-sm">Loading the point…</div>}
      </div>
    </div>
  );
}

/** Opens (or brings forward) the teleprompter for one point where it was last left. */
export function openPrompter(base: string, itemId: string, n: number) {
  let g: { x: number; y: number; w: number; h: number } | null = null;
  try { g = JSON.parse(getUiSetting(GEOM_KEY) ?? 'null'); } catch { /* none yet */ }
  const feat = g ? `left=${g.x},top=${g.y},width=${g.w},height=${g.h}` : 'width=1100,height=700';
  const win = window.open(`/prompter?base=${encodeURIComponent(base)}&item=${encodeURIComponent(itemId)}&n=${n}`, 'SlideBookPrompter', feat);
  win?.focus();
}
