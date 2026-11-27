import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { fmtTime } from '../lib/bookModel';
import { Dialog, attempt, notify } from './Dialog';
import type { ShortLang } from './ShortDefaultsPanel';

// Who the short's 9:16 crop follows: each clip of the point shown as a frame with its faces boxed. Clicking a face
// pins the crop to that person from that moment on; a clip with no picks keeps the automatic "whoever is talking".

interface Pin { t: number; x: number; y: number }
interface Seg { range: [number, number]; at: number | null; pins: Pin[] }
interface Framing { videoId: number; made: boolean; ready: boolean; segments: Seg[] }
interface Face { x: number; y: number; w: number; h: number }

const NEAR = 0.6;
const btn = 'px-2 py-1 rounded border border-slate-700 text-[11px] text-slate-300 hover:border-slate-500 disabled:opacity-40';

export function FramingDialog({ runId, itemId, lang, onClose, onMake }: {
  runId: number; itemId: string; lang: ShortLang; onClose: () => void;
  onMake: (itemId: string, lang: ShortLang, force: boolean) => void;
}) {
  const [f, setF] = useState<Framing | null>(null);
  const [segs, setSegs] = useState<Seg[]>([]);
  const [idx, setIdx] = useState(0);
  const [t, setT] = useState(0);
  const [frame, setFrame] = useState<{ url: string; faces: Face[]; t: number } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void attempt(api<Framing>(`/api/runs/${runId}/items/${itemId}/framing?lang=${lang}`), 'Framing').then(r => {
      if (!r) return;
      setF(r); setSegs(r.segments);
      const s = r.segments[0];
      if (s) setT(s.pins[0]?.t ?? s.at ?? s.range[0] + 2);
    });
  }, [runId, itemId, lang]);

  useEffect(() => {
    if (!f?.ready) return;
    const h = window.setTimeout(() => {
      void api<{ url: string; faces: Face[] }>(`/api/videos/${f.videoId}/faces?t=${t.toFixed(2)}`)
        .then(r => setFrame({ ...r, t })).catch(e => notify(String(e), 'error'));
    }, 200);
    return () => window.clearTimeout(h);
  }, [f, t]);

  const seg = segs[idx];
  const setPins = (pins: Pin[]) => setSegs(s => s.map((x, i) => (i === idx ? { ...x, pins: pins.sort((a, b) => a.t - b.t) } : x)));
  const pinned = (fc: Face) => seg?.pins.some(p => Math.abs(p.t - (frame?.t ?? t)) < NEAR && Math.abs(p.x - (fc.x + fc.w / 2)) < fc.w / 2 && Math.abs(p.y - (fc.y + fc.h / 2)) < fc.h / 2);
  const pick = (fc: Face) => {
    if (!seg || !frame) return;
    setPins([...seg.pins.filter(p => Math.abs(p.t - frame.t) >= NEAR), { t: frame.t, x: fc.x + fc.w / 2, y: fc.y + fc.h / 2 }]);
  };
  const goSeg = (i: number) => { setIdx(i); const s = segs[i]; setT(s.pins[0]?.t ?? s.at ?? s.range[0] + 2); };

  const accept = async () => {
    if (!f || busy) return;
    setBusy(true);
    for (const s of segs) await attempt(api(`/api/videos/${f.videoId}/pins`, { method: 'PUT', json: { range: s.range, pins: s.pins } }), 'Save picks');
    if (f.made) {
      const r = await attempt(api(`/api/runs/${runId}/items/${itemId}/short`, { method: 'POST', json: { force: true, lang } }), 'Remake');
      if (r) notify('Remaking the short with the faces you picked');
    } else {
      onMake(itemId, lang, false);
    }
    setBusy(false);
    onClose();
  };

  return (
    <Dialog title="Who the crop follows" onClose={onClose} onAccept={() => void accept()} acceptLabel={f?.made ? 'Remake with these picks' : 'Save picks and make'} width="w-[760px]">
      {!f ? <p className="text-slate-500">Loading…</p>
        : !f.ready ? <p className="text-slate-400">The video is still downloading. Try again once it is ready.</p>
        : <div className="flex flex-col gap-2">
          {segs.length > 1 && (
            <div className="flex flex-wrap gap-1">
              {segs.map((s, i) => (
                <button key={i} onClick={() => goSeg(i)} className={`${btn} ${i === idx ? 'border-amber-500 text-amber-200' : ''}`}>
                  Clip {i + 1} · {fmtTime(s.range[0])}{s.pins.length ? ` · ${s.pins.length} pick${s.pins.length > 1 ? 's' : ''}` : ''}
                </button>
              ))}
            </div>
          )}
          <div className="relative w-full bg-black rounded overflow-hidden">
            {frame && <img src={frame.url} className="w-full block" draggable={false} />}
            {frame?.faces.map((fc, i) => (
              <button key={i} title="Follow this person from here on" onClick={() => pick(fc)}
                className={`absolute border-2 rounded ${pinned(fc) ? 'border-amber-400 bg-amber-400/20' : 'border-white/70 hover:border-amber-300 hover:bg-amber-300/10'}`}
                style={{ left: `${fc.x * 100}%`, top: `${fc.y * 100}%`, width: `${fc.w * 100}%`, height: `${fc.h * 100}%` }} />
            ))}
            {frame && !frame.faces.length && <span className="absolute bottom-2 left-2 text-[11px] text-slate-300 bg-black/60 px-1.5 rounded">No face in this frame: move the slider.</span>}
          </div>
          {seg && <>
            <div className="flex items-center gap-2 text-[11px] text-slate-400">
              <span className="tabular-nums w-12">{fmtTime(t)}</span>
              <input type="range" min={seg.range[0]} max={seg.range[1]} step={0.25} value={t} onChange={e => setT(Number(e.target.value))} className="flex-1" />
              <span className="tabular-nums w-12 text-right">{fmtTime(seg.range[1])}</span>
            </div>
            <div className="flex flex-wrap items-center gap-1 text-[11px]">
              {seg.pins.length === 0 ? <span className="text-slate-500">Automatic: the crop follows whoever is talking. Click a face to follow that person instead.</span>
                : seg.pins.map((p, i) => (
                  <span key={i} className="flex items-center gap-1 px-1.5 py-0.5 rounded border border-amber-600/70 text-amber-100">
                    <button onClick={() => setT(p.t)} title="Show this frame">From {fmtTime(p.t)}</button>
                    <button onClick={() => setPins(seg.pins.filter(q => q !== p))} title="Remove this pick" className="text-amber-300/80 hover:text-rose-300">✕</button>
                  </span>
                ))}
              {seg.pins.length > 0 && <button className={`${btn} ml-auto`} onClick={() => setPins([])}>Back to automatic</button>}
            </div>
          </>}
        </div>}
    </Dialog>
  );
}
