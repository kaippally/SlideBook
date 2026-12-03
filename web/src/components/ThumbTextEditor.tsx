import { useEffect, useRef, useState } from 'react';
import { fabric } from 'fabric';
import { api } from '../lib/api';
import { applyTextStyleToObject, type TextStyleSnapshot } from '../lib/smText';
import { ensureFont, fontFamily } from '../titles/render/fonts';
import { attempt, notify } from './Dialog';

// The thumbnail's words, rendered OVER the picture so they stay editable (Nishad, 2026-12-03). Gemini makes the
// picture only; the text is a layer drawn here with StudioMate's Thumbnail Maker renderer and its saved styles, then
// saved at full size as the thumbnail. Drag the words to move them, pull a corner to size them.

export interface CanvasLayer { text?: string; style?: TextStyleSnapshot | null; styleName?: string; x?: number; y?: number; scale?: number; angle?: number; width?: number }
interface SavedStyle { id: string; name: string; style: TextStyleSnapshot }

const DEFAULT_STYLE: TextStyleSnapshot = {
  fontFamily: 'NotoSansMalayalam-Black', fill: '#FACC15', stroke: '#000000', strokeWidth: 6, textAlign: 'center',
  shadow: { color: 'rgba(0,0,0,0.8)', blur: 14, offsetX: 4, offsetY: 4 },
} as TextStyleSnapshot;

function swatch(s: TextStyleSnapshot) {
  const g = (s as any).gradient;
  return g ? `linear-gradient(90deg, ${g.stops.map((x: any) => x.color).join(', ')})` : (s.fill as string) || '#94a3b8';
}

export function ThumbTextEditor({ videoId, name, url, baseUrl, aspect, layer, text: initialText, title, onSaved }: {
  videoId: number; name: string; url: string; baseUrl: string; aspect: '9:16' | '16:9';
  layer: CanvasLayer | null; text: string;
  /** The title chosen in the wizard's Title step: the words start as it (Nishad, 2026-12-03). */
  title?: string;
  onSaved: (url: string) => void;
}) {
  const host = useRef<HTMLCanvasElement>(null);
  const cv = useRef<fabric.Canvas | null>(null);
  const box = useRef<fabric.Textbox | null>(null);
  const natural = useRef(1080);
  const [styles, setStyles] = useState<SavedStyle[]>([]);
  const [styleName, setStyleName] = useState(layer?.styleName || '');
  const [style, setStyle] = useState<TextStyleSnapshot>(layer?.style || DEFAULT_STYLE);
  const saved = layer?.text ?? initialText;
  const fromTitle = !!title?.trim() && title.trim() !== saved.trim();
  const [text, setText] = useState(fromTitle ? title!.trim() : saved);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(fromTitle);
  const W = aspect === '9:16' ? 360 : 640;
  const H = aspect === '9:16' ? 640 : 360;

  useEffect(() => { void api<SavedStyle[]>('/api/thumb-styles').then(setStyles).catch(() => setStyles([])); }, []);

  // The canvas, once per picture: the bare picture as background (cover), one text box on top.
  useEffect(() => {
    if (!host.current) return;
    const c = new fabric.Canvas(host.current, { width: W, height: H, preserveObjectStacking: true, selection: false });
    cv.current = c;
    fabric.Image.fromURL(`${baseUrl}?v=${Date.now()}`, img => {
      natural.current = img.width || W;
      const k = Math.max(W / (img.width || W), H / (img.height || H));
      img.set({ scaleX: k, scaleY: k, originX: 'center', originY: 'center', left: W / 2, top: H / 2 });
      c.setBackgroundImage(img, c.requestRenderAll.bind(c));
    }, { crossOrigin: 'anonymous' });
    const t = new fabric.Textbox(text || ' ', {
      // Anchored at its top edge, so a long title grows downwards from the upper third and never off the picture.
      left: (layer?.x ?? 0.5) * W, top: (layer?.y ?? 0.04) * H, originX: 'center', originY: 'top',
      width: (layer?.width ?? 0.9) * W, fontSize: Math.round(W * (aspect === '9:16' ? 0.08 : 0.07)), textAlign: 'center',
      scaleX: layer?.scale ?? 1, scaleY: layer?.scale ?? 1, angle: layer?.angle ?? 0, lockScalingFlip: true,
      objectCaching: false, editable: false,
    });
    t.setControlsVisibility({ mt: false, mb: false, ml: true, mr: true });
    c.add(t);
    c.setActiveObject(t);
    box.current = t;
    t.on('modified', () => setDirty(true));
    return () => { c.dispose(); cv.current = null; box.current = null; };
  }, [baseUrl, aspect]); // eslint-disable-line react-hooks/exhaustive-deps

  // The words and the look, applied by the Thumbnail Maker's own renderer; the face is loaded first.
  useEffect(() => {
    const t = box.current, c = cv.current;
    if (!t || !c) return;
    const fam = (style.fontFamily as string) || '';
    ensureFont(fam);
    t.set({ text: text || ' ' });
    const paint = () => { applyTextStyleToObject(t, { ...style, fontFamily: fontFamily(fam), textAlign: 'center' } as TextStyleSnapshot); c.requestRenderAll(); };
    paint();
    void (document as any).fonts?.ready?.then(() => window.setTimeout(paint, 60));
  }, [text, style]);

  const pick = (s: SavedStyle | null) => { setStyle(s ? s.style : DEFAULT_STYLE); setStyleName(s ? s.name : ''); setDirty(true); };

  const save = async () => {
    const c = cv.current, t = box.current;
    if (!c || !t) return;
    c.discardActiveObject();
    c.requestRenderAll();
    setSaving(true);
    const image = c.toDataURL({ format: 'jpeg', quality: 0.92, multiplier: natural.current / W });
    c.setActiveObject(t);
    const layerOut: CanvasLayer = { text, style, styleName, x: (t.left ?? 0) / W, y: (t.top ?? 0) / H, scale: t.scaleX ?? 1, angle: t.angle ?? 0, width: (t.width ?? W) / W };
    const r = await attempt(api<{ url: string; at: number }>(`/api/videos/${videoId}/thumbs/${name}/canvas`, { method: 'PUT', json: { image, layer: layerOut } }), 'Save the thumbnail');
    setSaving(false);
    if (r) { setDirty(false); notify('Thumbnail saved with its words.'); onSaved(`${r.url}?v=${r.at}`); }
  };

  return (
    <div className="flex items-start gap-3">
      <div className="flex flex-col gap-1">
        <div className="w-[642px] h-[642px] grid place-items-center"><canvas ref={host} className="rounded border border-slate-700" /></div>
        <span className="text-[10px] text-slate-500">Drag the words to move them · pull a corner to size them · the saved picture is {url ? 'replaced' : 'made'} at full size</span>
      </div>
      <div className="flex flex-col gap-1.5 w-[250px]">
        <span className="text-[11px] text-slate-400">Words — one line here is one line on the picture</span>
        {fromTitle && dirty && <span className="text-[10px] text-amber-300">Filled in from the chosen title — press Save to put it on the picture.</span>}
        <textarea value={text} onChange={e => { setText(e.target.value); setDirty(true); }} rows={3} spellCheck={false}
          className="w-full bg-[#0d1117] border border-slate-700 rounded px-2 py-1 text-[14px] text-slate-100" />
        <span className="text-[11px] text-slate-400">Style — your Thumbnail Maker styles</span>
        <div className="flex flex-col gap-1 max-h-[220px] overflow-auto">
          <button onClick={() => pick(null)} className={`flex items-center gap-2 px-1.5 py-1 rounded border text-[11px] text-left ${!styleName ? 'border-amber-400 text-amber-100' : 'border-slate-700 text-slate-300 hover:border-slate-500'}`}>
            <span className="w-6 h-4 rounded-sm shrink-0 bg-yellow-400" />Default</button>
          {styles.map(s => (
            <button key={s.id} onClick={() => pick(s)} className={`flex items-center gap-2 px-1.5 py-1 rounded border text-[11px] text-left ${styleName === s.name ? 'border-amber-400 text-amber-100' : 'border-slate-700 text-slate-300 hover:border-slate-500'}`}>
              <span className="w-6 h-4 rounded-sm shrink-0" style={{ background: swatch(s.style) }} />{s.name}</button>
          ))}
          {!styles.length && <span className="text-[10px] text-slate-500">No saved styles — save one in StudioMate&apos;s Thumbnail Maker (Text Styles) and it appears here.</span>}
        </div>
        <button disabled={saving || !dirty} onClick={() => void save()} className="px-3 py-1.5 rounded border text-[12px] font-semibold border-emerald-600 text-emerald-100 disabled:opacity-40">
          {saving ? 'Saving…' : dirty ? 'Save the thumbnail' : 'Saved'}</button>
      </div>
    </div>
  );
}
