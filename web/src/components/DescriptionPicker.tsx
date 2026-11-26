import { useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { Dialog } from './Dialog';
import { YoutubeSignIn, needsSignIn } from './YoutubeSignIn';

// Pick the description of a video already on the channel, to reuse (it replaces the current description; its tags can
// be added to the hashtags). The list comes from YouTube through StudioMate's signed-in Google account.

interface YtVideo { id: string; title: string; description: string; tags: string[]; publishedAt: string; privacyStatus: string; thumbnail: string }

export function DescriptionPicker({ onPick, onClose }: { onPick: (v: YtVideo, withTags: boolean) => void; onClose: () => void }) {
  const [items, setItems] = useState<YtVideo[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState<YtVideo | null>(null);
  const [withTags, setWithTags] = useState(true);
  const load = async (page?: string): Promise<boolean> => {
    setLoading(true);
    try {
      const r = await api<{ items: YtVideo[]; nextPageToken: string | null }>(`/api/youtube/videos${page ? `?pageToken=${page}` : ''}`);
      setItems(x => (page ? [...x, ...r.items] : r.items)); setNext(r.nextPageToken); setError('');
      setLoading(false);
      return true;
    } catch (e) { setError(String((e as Error).message || e)); }
    setLoading(false);
    return false;
  };
  useEffect(() => { void load(); }, []);
  const shown = useMemo(() => {
    const n = q.trim().toLowerCase();
    return items.filter(v => v.description.trim() && (!n || `${v.title} ${v.description}`.toLowerCase().includes(n)));
  }, [items, q]);
  return (
    <Dialog title="Reuse a description from the channel" onClose={onClose} width="w-[880px]" acceptLabel="Use this description"
      onAccept={sel ? () => { onPick(sel, withTags); onClose(); } : undefined}>
      {error ? (needsSignIn(error) ? <YoutubeSignIn error={error} retry={() => load()} /> : <p className="text-rose-300">{error}</p>) : (
        <div className="flex gap-3 h-[60vh]">
          <div className="w-[360px] shrink-0 flex flex-col gap-1.5 min-h-0">
            <div className="relative">
              <input autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder="Search titles and descriptions" className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px]" />
              {q && <button onClick={() => setQ('')} className="absolute right-1.5 top-1 text-[11px] text-slate-500 hover:text-white">✕</button>}
            </div>
            <div className="flex-1 overflow-auto rounded border border-slate-800">
              {shown.map(v => (
                <button key={v.id} onClick={() => setSel(v)} className={`w-full flex gap-2 p-1.5 text-left border-b border-slate-900 ${sel?.id === v.id ? 'bg-amber-900/30' : 'hover:bg-slate-800'}`}>
                  {v.thumbnail && <img src={v.thumbnail} alt="" className="w-20 h-11 object-cover rounded shrink-0" />}
                  <span className="min-w-0">
                    <span className="block text-[11px] text-slate-200 line-clamp-2">{v.title}</span>
                    <span className="block text-[10px] text-slate-500">{v.publishedAt.slice(0, 10)} · {v.privacyStatus}</span>
                  </span>
                </button>
              ))}
              {loading && <p className="p-2 text-[11px] text-slate-500">Loading from YouTube…</p>}
              {!loading && next && <button onClick={() => void load(next)} className="w-full p-2 text-[11px] text-sky-300 hover:bg-slate-800">Load older videos</button>}
              {!loading && !shown.length && <p className="p-2 text-[11px] text-slate-500">No videos with a description{q ? ' match' : ''}.</p>}
            </div>
          </div>
          <div className="flex-1 min-w-0 flex flex-col gap-1.5">
            {sel ? <>
              <b className="text-slate-100 text-[13px]">{sel.title}</b>
              <pre className="flex-1 overflow-auto whitespace-pre-wrap text-[12px] text-slate-300 bg-[#0d1117] border border-slate-800 rounded p-2 font-sans">{sel.description}</pre>
              {sel.tags.length > 0 && <label className="flex items-center gap-2 text-[11px] text-slate-400"><input type="checkbox" checked={withTags} onChange={e => setWithTags(e.target.checked)} />Add its {sel.tags.length} tags to the hashtags</label>}
            </> : <p className="text-[11px] text-slate-500">Pick a video to see its description.</p>}
          </div>
        </div>
      )}
    </Dialog>
  );
}
