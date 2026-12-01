import { useEffect } from 'react';

// What is typed but not saved inside the upload wizard, so Cancel / Esc can warn before it is lost (Nishad,
// 2026-12-01). Each editor registers a label while it holds unsaved text.
export const UNSAVED = new Map<string, string>();

export function useUnsaved(key: string, label: string, on: boolean) {
  useEffect(() => {
    if (on) UNSAVED.set(key, label);
    else UNSAVED.delete(key);
    return () => { UNSAVED.delete(key); };
  }, [key, label, on]);
}
