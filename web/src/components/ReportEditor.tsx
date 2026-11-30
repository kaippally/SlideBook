import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { Dialog, attempt, notify } from './Dialog';

// The report editor (BUG-2033 — Nishad, 2026-12-01: "provide an edit interface to edit the report"): the report's
// title, subtitle, summary lines, conclusion, and every section's heading, intro and points (headline, text, verdict
// tag, speaker, time) as plain fields. Save writes it back over the run; the report page shows it at once, a point
// whose words changed is re-scripted the next time it is voiced, and the public copy waits for a new publish.

interface Item { headline: string; text: string; tag: string; speaker: string; t: string; tEnd: string }
interface Section { heading: string; intro: string; items: Item[] }
interface Rep { runId: number; title: string; subtitle: string; summary: string[]; conclusion: string; sections: Section[] }

const field = 'w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[12px] text-slate-100';
const label = 'text-[10px] font-bold uppercase tracking-wider text-slate-400';

export function ReportEditor({ runId, onClose, onSaved }: { runId: number; onClose: () => void; onSaved?: () => void }) {
  const [rep, setRep] = useState<Rep | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => { void api<Rep>(`/api/runs/${runId}/report-edit`).then(setRep).catch(e => notify(String(e?.message ?? e), 'error')); }, [runId]);

  const patchItem = (si: number, ii: number, p: Partial<Item>) =>
    setRep(r => r && { ...r, sections: r.sections.map((s, a) => (a !== si ? s : { ...s, items: s.items.map((it, b) => (b !== ii ? it : { ...it, ...p })) })) });
  const patchSection = (si: number, p: Partial<Section>) => setRep(r => r && { ...r, sections: r.sections.map((s, a) => (a !== si ? s : { ...s, ...p })) });
  const save = async () => {
    if (!rep) return;
    setSaving(true);
    const r = await attempt(api<Rep & { changed: string[] }>(`/api/runs/${runId}/report-edit`, { method: 'PUT', json: rep }), 'Save the report');
    setSaving(false);
    if (r) {
      notify(r.changed.length ? `Saved — ${r.changed.length} point${r.changed.length === 1 ? '' : 's'} reworded; they are re-scripted when voiced again` : 'Saved');
      onSaved?.();
      onClose();
    }
  };

  return (
    <Dialog title={`Edit report — run ${runId}`} onClose={onClose} onAccept={saving || !rep ? undefined : () => void save()} acceptLabel={saving ? 'Saving…' : 'Save'} width="w-[96vw] h-[92vh]">
      {!rep ? <p className="text-slate-500">Loading…</p> : (
        <div className="flex flex-col gap-3 text-[12px]">
          <p className="text-[10px] text-slate-500">Plain text. Every HH:MM:SS stays a link to that moment on the report page. A point whose headline or text changes is re-scripted the next time it is voiced; shorts already rendered keep their files; the public page shows the change after the next publish.</p>
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1"><span className={label}>Title</span><input value={rep.title} onChange={e => setRep({ ...rep, title: e.target.value })} className={field} /></label>
            <label className="flex flex-col gap-1"><span className={label}>Subtitle</span><input value={rep.subtitle} onChange={e => setRep({ ...rep, subtitle: e.target.value })} className={field} /></label>
          </div>
          <div className="flex flex-col gap-1">
            <div className="flex items-center gap-2"><span className={label}>Summary — one line each</span>
              <button className="ml-auto px-2 py-0.5 rounded border border-slate-700 text-[10px] text-slate-300" onClick={() => setRep({ ...rep, summary: [...rep.summary, ''] })}>＋ line</button></div>
            {rep.summary.map((s, i) => (
              <div key={i} className="flex gap-1">
                <input value={s} onChange={e => setRep({ ...rep, summary: rep.summary.map((x, k) => (k === i ? e.target.value : x)) })} className={field} />
                <button className="px-2 rounded border border-rose-900 text-rose-300 text-[10px]" onClick={() => setRep({ ...rep, summary: rep.summary.filter((_, k) => k !== i) })}>✕</button>
              </div>
            ))}
          </div>
          {rep.sections.map((s, si) => (
            <div key={si} className="flex flex-col gap-2 rounded border border-slate-800 p-2">
              <div className="grid grid-cols-[1fr_2fr] gap-2">
                <label className="flex flex-col gap-1"><span className={label}>Section {si + 1} heading</span><input value={s.heading} onChange={e => patchSection(si, { heading: e.target.value })} className={field} /></label>
                <label className="flex flex-col gap-1"><span className={label}>Intro</span><input value={s.intro} onChange={e => patchSection(si, { intro: e.target.value })} className={field} /></label>
              </div>
              {s.items.map((it, ii) => (
                <div key={ii} className="grid grid-cols-[90px_110px_90px_90px_1fr] gap-2 items-start rounded border border-slate-800/70 p-2">
                  <label className="flex flex-col gap-1"><span className={label}>Point {si}.{ii}</span><input value={it.tag} onChange={e => patchItem(si, ii, { tag: e.target.value })} className={`${field} uppercase`} placeholder="TAG" /></label>
                  <label className="flex flex-col gap-1"><span className={label}>Speaker</span><input value={it.speaker} onChange={e => patchItem(si, ii, { speaker: e.target.value })} className={field} /></label>
                  <label className="flex flex-col gap-1"><span className={label}>At</span><input value={it.t} onChange={e => patchItem(si, ii, { t: e.target.value })} className={`${field} tabular-nums`} placeholder="HH:MM:SS" /></label>
                  <label className="flex flex-col gap-1"><span className={label}>To</span><input value={it.tEnd} onChange={e => patchItem(si, ii, { tEnd: e.target.value })} className={`${field} tabular-nums`} placeholder="HH:MM:SS" /></label>
                  <div className="flex flex-col gap-1">
                    <input value={it.headline} onChange={e => patchItem(si, ii, { headline: e.target.value })} className={`${field} font-semibold`} placeholder="Headline" />
                    <textarea value={it.text} onChange={e => patchItem(si, ii, { text: e.target.value })} rows={4} className={field} placeholder="The point" />
                  </div>
                </div>
              ))}
            </div>
          ))}
          <label className="flex flex-col gap-1"><span className={label}>Conclusion</span><textarea value={rep.conclusion} onChange={e => setRep({ ...rep, conclusion: e.target.value })} rows={5} className={field} /></label>
        </div>
      )}
    </Dialog>
  );
}
