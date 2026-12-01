import { useState } from 'react';
import { api } from '../lib/api';
import { setUiSetting } from '../lib/uiSettings';
import { openWindow } from '../lib/windows';
import { attempt, notify } from './Dialog';

// The Slides tab's One-click debunk (BUG-2063): a DRAFT debunk short laid out exactly as this book plays — each
// segment's clip, then its cards narrated, in book order. No AI is called to make it; the upload wizard voices and
// renders it. The Shorts tab opens on it.
export function BookDebunkButton({ bookId }: { bookId: string }) {
  const [busy, setBusy] = useState(false);
  const make = async () => {
    setBusy(true);
    const r = await attempt(api<{ cards: number; segments: number; clips: [number, number][] }>(`/api/books/${bookId}/debunk`, { method: 'POST', json: {} }), 'One-click debunk');
    setBusy(false);
    if (!r) return;
    const span = r.clips.map(([a, b]) => `${a.toFixed(1)}–${b.toFixed(1)} s`).join(', ');
    notify(`Debunk draft made as the book plays: ${r.segments} clip${r.segments === 1 ? '' : 's'} (${span}), then ${r.cards} card${r.cards === 1 ? '' : 's'}. Run the wizard on it in the Shorts tab.`);
    setUiSetting('videos:leftTab', 'shorts');
    openWindow('/videos', 'SlideBook Videos', 1400, 900);
  };
  return (
    <button onClick={() => void make()} disabled={busy}
      className="ml-2 px-2.5 py-1 rounded text-[10px] font-bold uppercase tracking-wide border border-blue-500 bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-50"
      title="A draft debunk short laid out exactly as this book plays: each segment's clip, then its cards narrated. Nothing is voiced or rendered until the wizard.">
      {busy ? 'Making…' : '🎯 One-click debunk'}
    </button>
  );
}
