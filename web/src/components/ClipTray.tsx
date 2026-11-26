import { useEffect, useState } from 'react';
import { api } from '../lib/api';

// The clip collection: the report points ticked with Select, in the order they will play, along the bottom of the
// report. Render ML / Render EN make them one short (through the thumbnail dialog).

interface Item { id: string; tag: string; headline: string; t: string; tEnd: string; speaker: string; image: string }
interface Made { itemId: string; itemIds?: string[]; lang: string; state: string; title: string }

const TAG_HUE: [RegExp, string][] = [
  [/FALSE|DODGE|CONTRADICT|WRONG|ERROR|OMISSION/i, 'bg-red-600'], [/MISLEAD/i, 'bg-orange-600'], [/PARTLY|PARTIAL|UNEVEN|WEAK/i, 'bg-yellow-600'],
  [/FALLAC|BIAS/i, 'bg-violet-600'], [/TRUE|ANSWERED|STRONG|FAIR|RIGHT|CONCED/i, 'bg-green-600'],
];
const hue = (tag: string) => TAG_HUE.find(([re]) => re.test(tag))?.[1] ?? 'bg-sky-700';
const clock = (t: string) => t.replace(/^00:/, '');

export function ClipTray({ runId, order, onOrder, onRender }: {
  runId: number; order: string[]; onOrder: (ids: string[]) => void; onRender: (lang: 'English' | 'Malayalam') => void;
}) {
  const [items, setItems] = useState<Item[]>([]);
  const [made, setMade] = useState<Made[]>([]);
  useEffect(() => { void api<Item[]>(`/api/runs/${runId}/items`).then(setItems).catch(() => {}); }, [runId]);
  // Which picked points are already in a short: a warning on the card, never a block.
  useEffect(() => { void api<Made[]>(`/api/runs/${runId}/shorts`).then(setMade).catch(() => {}); }, [runId, order.length]);
  const usedIn = (id: string) => made.filter(m => (m.itemIds?.length ? m.itemIds : [m.itemId]).includes(id));
  const byId = Object.fromEntries(items.map(i => [i.id, i]));
  const move = (i: number, d: -1 | 1) => {
    const next = order.slice();
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onOrder(next);
  };
  return (
    <div className="h-[132px] shrink-0 border-t border-slate-700 bg-[#0d1016] flex min-w-0">
      <div className="flex-1 min-w-0 flex items-stretch gap-2 p-2 overflow-x-auto">
        {order.map((id, i) => {
          const it = byId[id];
          return (
            <div key={id} className="group relative w-[168px] shrink-0 rounded border border-amber-500/70 bg-[#141922] overflow-hidden flex flex-col">
              <div className="relative h-[62px] bg-black">
                {it?.image && <img src={it.image} alt="" className="w-full h-full object-cover opacity-80" />}
                <span className="absolute top-1 left-1 px-1.5 rounded-full bg-amber-400 text-[10px] font-bold text-black">{i + 1}</span>
                {it?.tag && <span className={`absolute bottom-1 left-1 px-1 rounded text-[9px] font-bold text-white ${hue(it.tag)}`}>{it.tag}</span>}
                {it?.t && <span className="absolute bottom-1 right-1 px-1 rounded bg-black/80 text-[10px] tabular-nums text-sky-200">{clock(it.t)}</span>}
                {usedIn(id).length > 0 && (
                  <span className="absolute top-1 left-8 px-1 rounded bg-amber-500 text-[9px] font-bold text-black"
                    title={['Already used in:', ...usedIn(id).map(m => `${m.lang === 'Malayalam' ? 'ML' : 'EN'} · ${m.title}${m.state === 'done' ? '' : ` (${m.state || 'not rendered'})`}`)].join(String.fromCharCode(10))}>⚠ used ×{usedIn(id).length}</span>
                )}
                <button title="Take out of the collection" onClick={() => onOrder(order.filter(x => x !== id))}
                  className="absolute top-1 right-1 hidden group-hover:block px-1 rounded bg-black/80 text-[11px] text-rose-300">✕</button>
              </div>
              <div className="px-1.5 py-1 text-[11px] leading-tight text-slate-200 line-clamp-2 flex-1">{it?.headline ?? id}</div>
              <div className="flex justify-between px-1 pb-0.5 text-[11px] text-slate-500">
                <button disabled={i === 0} onClick={() => move(i, -1)} className="px-1 hover:text-white disabled:opacity-20" title="Play earlier">◀</button>
                <button disabled={i === order.length - 1} onClick={() => move(i, 1)} className="px-1 hover:text-white disabled:opacity-20" title="Play later">▶</button>
              </div>
            </div>
          );
        })}
      </div>
      <div className="w-[150px] shrink-0 border-l border-slate-800 p-2 flex flex-col gap-1.5 justify-center">
        <span className="text-[10px] text-center text-slate-500" title="Each point is rendered as its own chunk, then all are joined. Several points usually run past 3:00, so the result is a vertical video rather than a Short.">{order.length} point{order.length === 1 ? '' : 's'} · rendered in chunks, then joined</span>
        <button onClick={() => onRender('Malayalam')} className="px-2 py-1.5 rounded border border-fuchsia-500 text-[12px] font-semibold text-fuchsia-100 hover:bg-fuchsia-500/15 disabled:opacity-30">Render ML</button>
        <button onClick={() => onRender('English')} className="px-2 py-1.5 rounded border border-sky-500 text-[12px] font-semibold text-sky-100 hover:bg-sky-500/15 disabled:opacity-30">Render EN</button>
        <button onClick={() => onOrder([])} className="text-[10px] text-slate-500 hover:text-slate-300">Clear</button>
      </div>
    </div>
  );
}
