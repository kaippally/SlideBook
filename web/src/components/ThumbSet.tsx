import type { ReactNode } from 'react';

// One thumbnail set as a column: the landscape on top, the vertical under it (BUG-2061). The slots take whatever the
// place shows for each shape — a picture, a tile with buttons — and a missing shape gets a placeholder of its size.

export function ThumbSet({ wide, tall, selected }: { wide?: ReactNode; tall?: ReactNode; selected?: boolean }) {
  return (
    <div className={`flex flex-col gap-1 min-w-0 rounded border-2 p-0.5 ${selected ? 'border-amber-400' : 'border-transparent'}`}>
      {wide ?? <Missing aspect="16:9" />}
      {tall ?? <Missing aspect="9:16" />}
    </div>
  );
}

export function Missing({ aspect, text }: { aspect: '16:9' | '9:16'; text?: string }) {
  return (
    <div className={`w-full ${aspect === '16:9' ? 'aspect-video' : 'aspect-[9/16]'} rounded border border-dashed border-slate-700 grid place-items-center p-1 text-center text-[9px] text-slate-500`}>
      {text ?? (aspect === '16:9' ? 'no landscape' : 'no vertical')}
    </div>
  );
}
