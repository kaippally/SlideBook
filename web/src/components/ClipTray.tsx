import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { attempt, notify } from './Dialog';

// The clip collection: the report points ticked with Select, plus any vertical videos of your own inserted among
// them, in the order they will play, along the bottom of the report. Drag a card to move it; the + between cards
// inserts a video there. Draft ML / Draft EN make it all one draft — the wizard renders it (2026-12-03).

interface Item { id: string; tag: string; headline: string; t: string; tEnd: string; speaker: string; image: string }
interface Insert { id: string; name: string; dur: number; thumb: string }
interface Made { itemId: string; itemIds?: string[]; lang: string; state: string; title: string }

const TAG_HUE: [RegExp, string][] = [
  [/FALSE|DODGE|CONTRADICT|WRONG|ERROR|OMISSION/i, 'bg-red-600'], [/MISLEAD/i, 'bg-orange-600'], [/PARTLY|PARTIAL|UNEVEN|WEAK/i, 'bg-yellow-600'],
  [/FALLAC|BIAS/i, 'bg-violet-600'], [/TRUE|ANSWERED|STRONG|FAIR|RIGHT|CONCED/i, 'bg-green-600'],
];
const hue = (tag: string) => TAG_HUE.find(([re]) => re.test(tag))?.[1] ?? 'bg-sky-700';
const clock = (t: string) => t.replace(/^00:/, '');
const secs = (n: number) => `${Math.floor(n / 60)}:${String(Math.round(n % 60)).padStart(2, '0')}`;

export function ClipTray({ runId, order, onOrder, onRender }: {
  runId: number; order: string[]; onOrder: (ids: string[]) => void; onRender: (lang: 'English' | 'Malayalam') => void;
}) {
  const [items, setItems] = useState<Item[]>([]);
  const [ins, setIns] = useState<Insert[]>([]);
  const [made, setMade] = useState<Made[]>([]);
  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const [uploading, setUploading] = useState<number | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const at = useRef(0);
  useEffect(() => { void api<Item[]>(`/api/runs/${runId}/items`).then(setItems).catch(() => {}); }, [runId]);
  useEffect(() => { void api<Insert[]>('/api/short-inserts').then(setIns).catch(() => {}); }, []);
  // Which picked points are already in a short: a warning on the card, never a block.
  useEffect(() => { void api<Made[]>(`/api/runs/${runId}/shorts`).then(setMade).catch(() => {}); }, [runId, order.length]);
  const usedIn = (id: string) => made.filter(m => (m.itemIds?.length ? m.itemIds : [m.itemId]).includes(id));
  const byId = Object.fromEntries(items.map(i => [i.id, i]));
  const insById = Object.fromEntries(ins.map(i => [i.id, i]));
  const points = order.filter(id => !id.startsWith('v:')).length;

  // Drop the dragged card in front of position `to` (order.length = at the end).
  const drop = (to: number) => {
    if (drag === null) return;
    const next = order.slice();
    const [id] = next.splice(drag, 1);
    next.splice(to > drag ? to - 1 : to, 0, id);
    setDrag(null); setOver(null);
    onOrder(next);
  };
  const pickVideo = (pos: number) => { at.current = pos; file.current?.click(); };
  const upload = async (f: File) => {
    setUploading(at.current);
    const body = new FormData();
    body.append('file', f, f.name);
    const r = await attempt(api<Insert>('/api/short-inserts', { method: 'POST', body }), 'Insert the video');
    setUploading(null);
    if (!r) return;
    setIns(x => [r, ...x]);
    const next = order.slice();
    next.splice(at.current, 0, r.id);
    onOrder(next);
    notify(`Inserted “${r.name}” at position ${at.current + 1}`);
  };

  const slot = (pos: number) => (
    <button key={`slot-${pos}`} onClick={() => pickVideo(pos)} title="Insert a vertical video of your own here"
      onDragOver={e => { e.preventDefault(); setOver(pos); }} onDragLeave={() => setOver(o => (o === pos ? null : o))} onDrop={e => { e.preventDefault(); drop(pos); }}
      className={`shrink-0 rounded border border-dashed text-[13px] ${over === pos ? 'w-10 border-amber-400 bg-amber-400/20 text-amber-200' : 'w-5 border-slate-700 text-slate-600 hover:border-slate-400 hover:text-slate-200'}`}>
      {uploading === pos ? '…' : '+'}
    </button>
  );

  return (
    <div className="h-[132px] shrink-0 border-t border-slate-700 bg-[#0d1016] flex min-w-0">
      <div className="flex-1 min-w-0 flex items-stretch gap-1 p-2 overflow-x-auto">
        {order.map((id, i) => {
          const v = id.startsWith('v:') ? insById[id] : null;
          const it = byId[id];
          return [slot(i), (
            <div key={id} draggable onDragStart={e => { setDrag(i); e.dataTransfer.effectAllowed = 'move'; }} onDragEnd={() => { setDrag(null); setOver(null); }}
              onDragOver={e => { e.preventDefault(); setOver(i); }} onDrop={e => { e.preventDefault(); drop(i); }}
              title="Drag to move it"
              className={`group relative w-[168px] shrink-0 rounded border overflow-hidden flex flex-col cursor-grab active:cursor-grabbing ${drag === i ? 'opacity-40' : ''} ${v ? 'border-sky-500/70 bg-[#121a24]' : 'border-amber-500/70 bg-[#141922]'}`}>
              <div className="relative h-[62px] bg-black">
                {(v?.thumb || it?.image) && <img src={v?.thumb || it?.image} alt="" draggable={false} className="w-full h-full object-cover opacity-80" />}
                <span className="absolute top-1 left-1 px-1.5 rounded-full bg-amber-400 text-[10px] font-bold text-black">{i + 1}</span>
                {v && <span className="absolute bottom-1 left-1 px-1 rounded bg-sky-700 text-[9px] font-bold text-white">YOUR VIDEO</span>}
                {v && <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums text-sky-200">{secs(v.dur)}</span>}
                {it?.tag && <span className={`absolute bottom-1 left-1 px-1 rounded text-[9px] font-bold text-white ${hue(it.tag)}`}>{it.tag}</span>}
                {it?.t && <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums text-sky-200">{clock(it.t)}</span>}
                {!v && usedIn(id).length > 0 && (
                  <span className="absolute top-1 left-8 px-1 rounded bg-amber-500 text-[9px] font-bold text-black"
                    title={['Already used in:', ...usedIn(id).map(m => `${m.lang === 'Malayalam' ? 'ML' : 'EN'} · ${m.title}${m.state === 'done' ? '' : ` (${m.state || 'not rendered'})`}`)].join(String.fromCharCode(10))}>⚠ used ×{usedIn(id).length}</span>
                )}
                <button title="Take out of the collection" onClick={() => onOrder(order.filter(x => x !== id))}
                  className="absolute top-1 right-1 hidden group-hover:block px-1 rounded bg-black/80 text-[11px] text-rose-300">✕</button>
              </div>
              <div className="px-1.5 py-1 text-[11px] leading-tight text-slate-200 line-clamp-2 flex-1">{v ? v.name : it?.headline ?? id}</div>
            </div>
          )];
        })}
        {slot(order.length)}
        <div className="shrink-0 w-6" onDragOver={e => { e.preventDefault(); setOver(order.length); }} onDrop={e => { e.preventDefault(); drop(order.length); }} />
      </div>
      <input ref={file} type="file" accept="video/*" className="hidden" onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void upload(f); }} />
      <div className="w-[150px] shrink-0 border-l border-slate-800 p-2 flex flex-col gap-1.5 justify-center">
        <span className="text-[10px] text-center text-slate-500" title="Each part is rendered as its own chunk, then all are joined. A video runs as long as its content (6–15 minutes, less is a Short); the teaser for Instagram and YouTube Shorts is cut from it.">
          {points} point{points === 1 ? '' : 's'}{order.length > points ? ` + ${order.length - points} video${order.length - points === 1 ? '' : 's'}` : ''} · drag to reorder</span>
        <button disabled={!points} onClick={() => onRender('Malayalam')} className="px-2 py-1.5 rounded border border-fuchsia-500 text-[12px] font-semibold text-fuchsia-100 hover:bg-fuchsia-500/15 disabled:opacity-30">Draft ML</button>
        <button disabled={!points} onClick={() => onRender('English')} className="px-2 py-1.5 rounded border border-sky-500 text-[12px] font-semibold text-sky-100 hover:bg-sky-500/15 disabled:opacity-30">Draft EN</button>
        <button onClick={() => onOrder([])} className="text-[10px] text-slate-500 hover:text-slate-300">Clear</button>
      </div>
    </div>
  );
}
