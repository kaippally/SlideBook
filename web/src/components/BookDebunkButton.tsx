import { useState } from 'react';
import { api } from '../lib/api';
import { attempt, askConfirm, notify } from './Dialog';

// "Use this book's cut" (BUG-2063; an opt-in since 2026-12-03, GAP-06): a DRAFT laid out exactly as this book plays —
// each segment's clip, then its cards narrated, in book order. No AI is called to make it; the wizard voices and renders
// it. The usual path is Debunk on the Virality tab, which drafts from the report's points.
export function BookDebunkButton({ bookId }: { bookId: string }) {
  const [busy, setBusy] = useState(false);
  const make = async () => {
    if (!await askConfirm('Draft a video from this book?', 'The draft uses this book\'s clips and cards in book order — the cut tuned for the show. The usual path is 🎯 Debunk on the Virality tab, which drafts from the report.', { label: 'Use this book\'s cut' })) return;
    setBusy(true);
    const r = await attempt(api<{ cards: number; segments: number; clips: [number, number][]; videoId: number; planId: number }>(`/api/books/${bookId}/debunk`, { method: 'POST', json: {} }), 'Draft from the book');
    setBusy(false);
    if (!r) return;
    const span = r.clips.map(([a, b]) => `${a.toFixed(1)}–${b.toFixed(1)} s`).join(', ');
    notify(`Draft made as the book plays: ${r.segments} clip${r.segments === 1 ? '' : 's'} (${span}), then ${r.cards} card${r.cards === 1 ? '' : 's'}. It is in the Made tab; open it in the wizard.`);
    window.dispatchEvent(new CustomEvent('sb-tab', { detail: 'made' }));
  };
  return (
    <button onClick={() => void make()} disabled={busy}
      className="ml-2 px-2.5 py-1 rounded text-[10px] font-bold uppercase tracking-wide border border-blue-500 text-blue-100 hover:bg-blue-500/15 disabled:opacity-50"
      title="A draft laid out exactly as this book plays: each segment's clip, then its cards narrated. Nothing is voiced or rendered until the wizard.">
      {busy ? 'Making…' : 'Use this book\'s cut'}
    </button>
  );
}
