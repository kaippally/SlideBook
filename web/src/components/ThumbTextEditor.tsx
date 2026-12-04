import { useEffect, useState } from 'react';
import { fabric } from 'fabric';
import { api } from '../lib/api';
import { getUiSetting, setUiSetting } from '../lib/uiSettings';
import { applyTextStyleToObject, type TextStyleSnapshot } from '../lib/smText';
import { ensureFont, fontFamily } from '../titles/render/fonts';

// The thumbnail's words are laid on by code when the picture is made (Nishad, 2026-12-04): the title and a subtitle in
// one of StudioMate's Thumbnail Maker text styles, at a fixed place in the upper part — no text box to drag. The style
// chosen is kept for every video.

export interface CanvasLayer { text?: string; subtitle?: string; style?: TextStyleSnapshot | null; styleName?: string }
export interface SavedStyle { id: string; name: string; style: TextStyleSnapshot }

export const DEFAULT_STYLE: TextStyleSnapshot = {
  fontFamily: 'NotoSansMalayalam-Black', fill: '#FACC15', stroke: '#000000', strokeWidth: 6, textAlign: 'center',
  shadow: { color: 'rgba(0,0,0,0.8)', blur: 14, offsetX: 4, offsetY: 4 },
} as TextStyleSnapshot;

const STYLE_KEY = 'thumbs:textStyle';

function swatch(s: TextStyleSnapshot) {
  const g = (s as any).gradient;
  return g ? `linear-gradient(90deg, ${g.stops.map((x: any) => x.color).join(', ')})` : (s.fill as string) || '#94a3b8';
}

/** The saved Thumbnail Maker styles and the one in use, kept across videos. */
export function useTextStyle() {
  const [styles, setStyles] = useState<SavedStyle[]>([]);
  const [styleName, setName] = useState(() => getUiSetting(STYLE_KEY) || '');
  useEffect(() => { void api<SavedStyle[]>('/api/thumb-styles').then(setStyles).catch(() => setStyles([])); }, []);
  const setStyleName = (n: string) => { setName(n); setUiSetting(STYLE_KEY, n); };
  const style = styles.find(s => s.name === styleName)?.style ?? DEFAULT_STYLE;
  return { styles, styleName, setStyleName, style };
}

export function TextStylePicker({ styles, styleName, onPick }: { styles: SavedStyle[]; styleName: string; onPick: (name: string) => void }) {
  const row = (on: boolean) => `flex items-center gap-2 px-1.5 py-1 rounded border text-[11px] text-left ${on ? 'border-amber-400 text-amber-100' : 'border-slate-700 text-slate-300 hover:border-slate-500'}`;
  return (
    <div className="flex flex-wrap gap-1">
      <button onClick={() => onPick('')} className={row(!styles.some(s => s.name === styleName))}><span className="w-6 h-4 rounded-sm shrink-0 bg-yellow-400" />Default</button>
      {styles.map(s => (
        <button key={s.id} onClick={() => onPick(s.name)} className={row(styleName === s.name)}>
          <span className="w-6 h-4 rounded-sm shrink-0" style={{ background: swatch(s.style) }} />{s.name}</button>
      ))}
      {!styles.length && <span className="text-[10px] text-slate-500">No saved styles — save one in StudioMate&apos;s Thumbnail Maker (Text Styles) and it appears here.</span>}
    </div>
  );
}

const loadImage = (url: string) => new Promise<fabric.Image>((ok, bad) =>
  fabric.Image.fromURL(`${url}?v=${Date.now()}`, img => (img.width ? ok(img) : bad(new Error('The picture did not load.'))), { crossOrigin: 'anonymous' }));

/** Splits a title into 2-4 lines of about even length (a line typed by hand is kept as it is). */
function lines(title: string) {
  const typed = title.split('\n').map(x => x.trim()).filter(Boolean);
  if (typed.length > 1) return typed;
  const words = (typed[0] || '').split(/\s+/).filter(Boolean);
  const n = Math.min(4, Math.max(1, Math.ceil(words.length / 2)));
  const out: string[] = [];
  for (let k = 0; k < n; k++) out.push(words.slice(Math.round(k * words.length / n), Math.round((k + 1) * words.length / n)).join(' '));
  return out.filter(Boolean);
}

/** The bare picture with the words laid on, saved at full size as the thumbnail. The look follows a channel thumbnail
 *  (Nishad, 2026-12-04): a landscape puts the words in a column on the left (the person is drawn on the right), a
 *  vertical across the top; each line is sized to fill the column, the lines alternate the style's colour and white,
 *  and the subtitle sits in a framed pill under them. */
export async function burnWords(videoId: number, name: string, baseUrl: string, aspect: '9:16' | '16:9', title: string, subtitle: string,
  style: TextStyleSnapshot, styleName: string) {
  const img = await loadImage(baseUrl);
  const W = img.width!, H = img.height!;
  const fam = (style.fontFamily as string) || '';
  ensureFont(fam);
  // The face must be LOADED before a line is measured: measured in the fallback font, the Malayalam line came out wider
  // than its column and was cut off at the picture's edge (2026-12-04).
  try { await (document as any).fonts?.load(`100px ${fontFamily(fam)}`, `${title} ${subtitle}`); } catch { /* measured as it is */ }
  await (document as any).fonts?.ready;
  const c = new fabric.StaticCanvas(null, { width: W, height: H });
  c.setBackgroundImage(img, () => {});
  const wide = aspect === '16:9';
  const colW = wide ? W * 0.52 : W * 0.9;
  const cx = wide ? W * 0.04 + colW / 2 : W / 2;
  const maxSize = wide ? H * 0.17 : W * 0.15;
  const look = { ...style, fontFamily: fontFamily(fam), textAlign: 'center' } as TextStyleSnapshot;
  const accent = (look.fill as string) || '#FACC15';
  const stroke = Math.max(4, W / 160);
  const line = (text: string, top: number, fill: string, cap: number) => {
    const t = new fabric.Text(text, { left: cx, top, originX: 'center', originY: 'top', fontSize: 100, objectCaching: false });
    applyTextStyleToObject(t, look);
    t.set({ fontSize: 100, strokeWidth: 0 });
    let size = Math.min(cap, 100 * colW / Math.max(1, t.width ?? 1));
    t.set({ fontSize: Math.round(size), fill, stroke: (look.stroke as string) || '#000000', strokeWidth: stroke, paintFirst: 'stroke', scaleX: 1, scaleY: 1 } as any);
    t.initDimensions();
    // Whatever the style adds (spacing, stroke), the line never leaves its column.
    while (t.getScaledWidth() > colW && size > 12) { size *= 0.94; t.set({ fontSize: Math.round(size) }); t.initDimensions(); }
    c.add(t);
    return t;
  };
  let top = wide ? H * 0.08 : H * 0.04;
  lines(title).forEach((x, k) => {
    const t = line(x, top, k % 2 ? '#FFFFFF' : accent, maxSize);
    top += t.getScaledHeight() * 0.92;
  });
  if (subtitle.trim()) {
    top += H * 0.015;
    const t = line(subtitle.trim(), top, '#FFFFFF', maxSize * 0.55);
    t.set({ strokeWidth: stroke * 0.5 });
    const pad = (t.getScaledHeight() || 0) * 0.18;
    const pill = new fabric.Rect({
      left: cx, top: top - pad, originX: 'center', originY: 'top', width: (t.getScaledWidth() || 0) + pad * 4, height: (t.getScaledHeight() || 0) + pad * 2,
      rx: pad * 1.5, ry: pad * 1.5, fill: 'rgba(10,20,10,0.78)', stroke: accent, strokeWidth: Math.max(3, W / 300),
    });
    c.insertAt(pill, c.getObjects().indexOf(t), false);
  }
  c.renderAll();
  const image = c.toDataURL({ format: 'jpeg', quality: 0.92 });
  c.dispose();
  const layer: CanvasLayer = { text: title, subtitle, style, styleName };
  return api<{ url: string; at: number }>(`/api/videos/${videoId}/thumbs/${name}/canvas`, { method: 'PUT', json: { image, layer } });
}
