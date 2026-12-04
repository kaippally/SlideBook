import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../lib/api';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { follow, normWord } from '../lib/prompter';
import { askConfirm } from './Dialog';
import { TAKE_LABEL, useTake } from './TakeRecorder';

// The teleprompter pop-out for one point of a report short (BUG-2098). It reads the point's saved script, follows the
// reader's voice from the microphone chosen here (a meter shows that microphone is heard), counts 3-2-1 with a beep and
// has OBS record the take; Stop attaches the file to the point, and the banner then offers Review and shows its verdict.
// The window keeps its place and size between openings (openPrompter reads them back).

const btn = 'px-2.5 py-1 rounded border text-[11px] disabled:opacity-40';

interface Point { itemId: string; heading: string; body: string }
type SR = { lang: string; continuous: boolean; interimResults: boolean; onresult: ((e: any) => void) | null; onend: (() => void) | null;
  onerror: ((e: any) => void) | null; onstart: (() => void) | null; start: (track?: MediaStreamTrack) => void; stop: () => void };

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
const SR_WHY: Record<string, string> = { network: 'speech service unreachable', 'not-allowed': 'microphone blocked', 'audio-capture': 'no microphone',
  'language-not-supported': 'language not supported here', 'service-not-allowed': 'speech service refused', 'no-speech': 'heard no speech' };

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
  const [srState, setSrState] = useState('');
  const [heard, setHeard] = useState('');
  const [count, setCount] = useState(0);
  const [recAt, setRecAt] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now());
  const [busy, setBusy] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [note, setNote] = useState('');
  const { take, call } = useTake(base, itemId, false, m => setNote(m));

  useEffect(() => { document.title = `Teleprompter — point ${n}`; }, [n]);
  // Opened in a browser whose speech recognition does not work (an old wizard tab's window.open in Avast): reopen in
  // Edge through the server and close this copy.
  useEffect(() => {
    if (q.get('edge')) return;   // the server opened this window in a browser whose signature it checked
    void api('/api/prompter/open', { method: 'POST', json: { base, item: itemId, n } }).then(() => window.close())
      .catch(e => setSrState(`⚠ could not open the teleprompter in Edge or Chrome: ${e.message ?? e}`));
  }, [base, itemId, n]);
  useEffect(() => {
    void api<{ lang: string; points: Point[]; welcome?: Point }>(`${base}/audio`).then(a => {
      setPt([...(a.welcome ? [a.welcome] : []), ...a.points].find(x => x.itemId === itemId) ?? null);
      setLang(l => l || (/^ml|malay/i.test(a.lang || '') ? 'ml-IN' : 'en-IN'));
    }).catch(e => setNote(String(e.message ?? e)));
    void api<{ recording: { itemId: string; at: number } | null }>(`${base}/takes`).then(t => {
      if (t.recording?.itemId === itemId) setRecAt(t.recording.at * 1000);
    }).catch(() => {});
  }, [base, itemId]);

  useEffect(() => { setUiSetting('prompter:size', String(size)); }, [size]);
  useEffect(() => { setUiSetting('prompter:line', String(lineAt)); }, [lineAt]);
  useEffect(() => { setUiSetting('prompter:width', String(width)); }, [width]);
  useEffect(() => { setUiSetting('prompter:mirror', mirror ? '1' : '0'); }, [mirror]);
  useEffect(() => { setUiSetting('prompter:mic', mic); }, [mic]);
  useEffect(() => { if (lang) setUiSetting('prompter:lang', lang); }, [lang]);

  // The window's place and size, saved on the server as it moves: the server opens the next Edge window there.
  useEffect(() => {
    let last = '';
    const save = () => {
      const g = { x: window.screenX, y: window.screenY, w: window.outerWidth, h: window.outerHeight };
      if (JSON.stringify(g) !== last) { last = JSON.stringify(g); void api('/api/prompter/geom', { method: 'PUT', json: g }).catch(() => {}); }
    };
    const t = window.setInterval(save, 1000);
    window.addEventListener('beforeunload', save);
    return () => { window.clearInterval(t); window.removeEventListener('beforeunload', save); };
  }, []);

  // The heartbeat that makes this the ONE teleprompter (BUG-2132): Record video on any page reuses this window, and a
  // different point asked for elsewhere is switched to here — never while recording.
  const recRef = useRef(false);
  recRef.current = recAt !== null && !stopped;
  useEffect(() => {
    const beat = () => void api<{ want: { base: string; item: string; n: string } | null }>('/api/prompter/alive', { method: 'PUT', json: { base, item: itemId, n, recording: recRef.current } })
      .then(r => {
        if (!r.want || recRef.current) return;
        const u = new URL(location.href);
        u.searchParams.set('base', r.want.base); u.searchParams.set('item', r.want.item); u.searchParams.set('n', r.want.n);
        location.replace(u.toString());
      }).catch(() => {});
    beat();
    const t = window.setInterval(beat, 2000);
    return () => window.clearInterval(t);
  }, [base, itemId, n]);

  // The microphones by name: the labels only appear once the page has been allowed one.
  useEffect(() => {
    void (async () => {
      try { (await navigator.mediaDevices.getUserMedia({ audio: true })).getTracks().forEach(t => t.stop()); } catch { /* refused: ids only */ }
      setMics((await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput' && d.deviceId !== 'communications'));
    })();
  }, []);

  // The voice meter: the chosen microphone's level, always on while the window is open, so a dead or wrong
  // microphone shows before the take, whether or not the voice is being followed.
  const meter = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let stream: MediaStream | null = null, ctx: AudioContext | null = null, raf = 0, gone = false;
    void (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: mic ? { deviceId: { exact: mic } } : true });
      } catch { if (meter.current) meter.current.style.width = '0%'; return; }
      if (gone) { stream.getTracks().forEach(t => t.stop()); return; }
      ctx = new AudioContext();
      const an = ctx.createAnalyser();
      an.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Float32Array(an.fftSize);
      let shown = 0;
      const tick = () => {
        an.getFloatTimeDomainData(buf);
        let sum = 0;
        for (const x of buf) sum += x * x;
        const db = 20 * Math.log10(Math.sqrt(sum / buf.length) + 1e-6);
        const lvl = Math.max(0, Math.min(1, (db + 60) / 50));
        shown = lvl > shown ? lvl : shown * 0.92;
        if (meter.current) meter.current.style.width = `${Math.round(shown * 100)}%`;
        raf = requestAnimationFrame(tick);
      };
      tick();
    })();
    return () => { gone = true; cancelAnimationFrame(raf); stream?.getTracks().forEach(t => t.stop()); void ctx?.close(); };
  }, [mic]);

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
    if (!Ctor) { setSrState('no speech recognition in this browser — use Edge'); return; }
    const sr: SR = new Ctor();
    sr.lang = lang || 'en-IN';
    sr.continuous = true;
    sr.interimResults = true;
    sr.onstart = () => setSrState('listening');
    sr.onresult = (e: any) => {
      let txt = '';
      for (let i = Math.max(0, e.results.length - 2); i < e.results.length; i++) txt += ' ' + e.results[i][0].transcript;
      setHeard(txt.trim().split(/\s+/).slice(-8).join(' '));
      const next = follow(normed, posRef.current, txt.split(/\s+/).map(normWord));
      if (next !== null && next !== posRef.current) setPos(next);
    };
    sr.onerror = (e: any) => {
      setSrState(`⚠ ${SR_WHY[e.error] ?? e.error}`);
      if (['not-allowed', 'audio-capture', 'service-not-allowed', 'language-not-supported'].includes(e.error)) { wantRef.current = false; setListening(false); }
    };
    // Recognition ends by itself after a silence: start it again while the reader still wants it.
    sr.onend = () => { if (wantRef.current) window.setTimeout(() => { if (wantRef.current) startSr(); }, 150); };
    const track = streamRef.current?.getAudioTracks()[0];
    try { sr.start(track); } catch {
      try { sr.start(); setSrState('listening (default microphone — this browser cannot pick one)'); } catch (e: any) { setSrState(`⚠ ${e.message ?? e}`); }
    }
    srRef.current = sr;
  }, [lang, normed]);
  const listen = useCallback(async (on: boolean) => {
    wantRef.current = on;
    setListening(on);
    setSrState(on ? 'starting…' : '');
    srRef.current?.stop();
    srRef.current = null;
    streamRef.current?.getTracks().forEach(t => t.stop());
    streamRef.current = null;
    if (!on) return;
    try {
      streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: mic ? { deviceId: { exact: mic } } : true });
    } catch (e: any) {
      setSrState(`⚠ microphone could not be opened: ${e.message ?? e}`);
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
    if (busy || recAt !== null || count) return;
    setBusy(true);
    setNote('');
    try { await api(`${base}/takes/obs`); } catch (e: any) { setNote(String(e.message ?? e)); setBusy(false); return; }
    setStopped(false);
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
    const r = await call('/start', 'Record', { itemId, heading: pt?.heading ?? '' });
    setBusy(false);
    if (!r) return;
    setRecAt(Date.now());
    if (!wantRef.current) void listen(true);
  };
  const stop = async () => {
    setNote('');
    setBusy(true);
    const r = await call('/stop', 'Stop', { itemId, script });
    setBusy(false);
    if (!r) return false;
    setRecAt(null);
    setStopped(true);
    void listen(false);
    return true;
  };
  useEffect(() => {
    if (recAt === null) return;
    const t = window.setInterval(() => setNow(Date.now()), 500);
    // Closing the window mid-take must not leave OBS recording.
    const bye = () => navigator.sendBeacon(`${base}/takes/stop`, new Blob([JSON.stringify({ itemId, script })], { type: 'application/json' }));
    window.addEventListener('pagehide', bye);
    return () => { window.clearInterval(t); window.removeEventListener('pagehide', bye); };
  }, [recAt, base, itemId, script]);

  // ── keys and wheel ──
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && /INPUT|SELECT|TEXTAREA/.test(t.tagName)) return;
      if (e.key === 'Escape') {
        if (document.querySelector('.fixed.inset-0')) return;
        e.preventDefault();
        void (async () => {
          if (recAt !== null && !(await askConfirm('Stop the take?', 'OBS is recording this point. Stop it and close the teleprompter?', { label: 'Stop and close' }))) return;
          if (recAt !== null && !(await stop())) return;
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

  const live = recAt !== null;
  const working = !!take && take.state in TAKE_LABEL;
  const v = take?.verdict;
  // One message line in the fixed bottom panel — the latest that matters — so nothing ever moves or resizes the text.
  const msg: [string, string] = note ? [`⚠ ${note}`, 'text-rose-300']
    : srState.startsWith('⚠') ? [`Voice following: ${srState.slice(2)}`, 'text-rose-300']
    : stopped && take && !live ? (take.state === 'error' ? [`⚠ ${take.error}`, 'text-rose-300']
      : working ? [`⏳ ${TAKE_LABEL[take.state]}…`, 'text-amber-300']
      : v ? [v.retake ? `⚠ Re-record — ${v.lines.length ? v.lines.join(' · ') : 'the take is too broken to cut'}${v.notes ? ` — ${v.notes}` : ''}` : `✓ Usable — check it with Preview and approve it in the wizard${v.notes ? ` — ${v.notes}` : ''}`, v.retake ? 'text-rose-300' : 'text-emerald-300']
      : [`Take saved (${Math.round(take.dur ?? 0)} s). ✂ Autocut cuts it.`, 'text-slate-300'])
    : srState ? [`🎙 ${srState}${heard ? ` — heard: ${heard}` : ''}`, 'text-emerald-300']
    : ['', ''];
  return (
    <div className={`h-screen flex flex-col overflow-hidden bg-black text-slate-100 ${live ? 'ring-4 ring-inset ring-red-600' : ''}`}>
      <div ref={stage} onWheel={onWheel} className="relative flex-1 min-h-0 overflow-hidden">
        <div className="pointer-events-none absolute left-0 right-0 z-10 border-t-2 border-amber-400/60" style={{ top: `${lineAt * 100}%` }}>
          <span className="absolute -top-3 left-1 text-amber-400 text-lg">▶</span>
        </div>
        <div className={mirror ? '-scale-x-100' : ''}>
          <div className="mx-auto leading-snug will-change-transform" style={{ width: `${width}%`, fontSize: size, transform: `translateY(${-y}px)` }}>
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
      {/* The bottom panel: fixed height, one row of controls (scrolls sideways, never wraps) and one message line. */}
      <div className="h-[76px] shrink-0 flex flex-col border-t border-slate-800 bg-[#0d1117] text-[11px]">
        <div className="h-11 shrink-0 flex items-center gap-2 px-2 overflow-x-auto overflow-y-hidden whitespace-nowrap">
          {live
            ? <button className={`${btn} border-red-500 bg-red-700 text-white font-semibold`} disabled={busy} onClick={() => void stop()}>■ Stop · {clock((now - recAt!) / 1000)}</button>
            : <button className={`${btn} border-red-600 text-red-200 font-semibold`} disabled={busy || !pt || !!count} onClick={() => void record()}>{v?.retake ? '● Record again' : '● Record'}</button>}
          {stopped && take?.proxy && !working && !live && (
            <button className={`${btn} border-sky-700 text-sky-100`} onClick={() => void call('/review', 'Autocut', { itemId })}>{v ? '✂ Autocut again' : '✂ Autocut'}</button>
          )}
          <button className={`${btn} ${listening ? 'border-emerald-500 text-emerald-200' : 'border-slate-700 text-slate-300'}`} onClick={() => void listen(!listening)}
            title="Follow the voice without recording (a rehearsal). Record turns it on by itself.">{listening ? '🎙 Following' : '🎙 Follow voice'}</button>
          <select value={mic} onChange={e => setMic(e.target.value)} title="The microphone the teleprompter listens to"
            className="max-w-[200px] bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
            <option value="">Default microphone</option>
            {mics.map(m => <option key={m.deviceId} value={m.deviceId}>{m.label || m.deviceId.slice(0, 8)}</option>)}
          </select>
          <div className="w-24 h-2.5 shrink-0 rounded bg-slate-800 overflow-hidden" title="The chosen microphone's level — it should move when you speak">
            <div ref={meter} className="h-full w-0 bg-emerald-500" />
          </div>
          <select value={lang} onChange={e => setLang(e.target.value)} title="The language it listens for" className="bg-[#0d1117] border border-slate-700 rounded px-1 py-0.5">
            <option value="ml-IN">Malayalam</option><option value="en-IN">English (India)</option><option value="en-US">English (US)</option>
          </select>
          <label className="flex items-center gap-1 text-slate-400" title="Text size (Ctrl+wheel)">Size<input type="range" min={20} max={160} value={size} onChange={e => setSize(+e.target.value)} className="w-20" /></label>
          <label className="flex items-center gap-1 text-slate-400" title="Width of the text">Width<input type="range" min={40} max={100} value={width} onChange={e => setWidth(+e.target.value)} className="w-16" /></label>
          <label className="flex items-center gap-1 text-slate-400" title="Where the reading line sits">Line<input type="range" min={10} max={70} value={Math.round(lineAt * 100)} onChange={e => setLineAt(+e.target.value / 100)} className="w-16" /></label>
          <label className="flex items-center gap-1 text-slate-400"><input type="checkbox" checked={mirror} onChange={e => setMirror(e.target.checked)} />Mirror</label>
        </div>
        <div className={`h-8 shrink-0 flex items-center px-2 border-t border-slate-900 truncate text-[12px] ${msg[1]}`} title={msg[0]}>{msg[0]}</div>
      </div>
    </div>
  );
}
