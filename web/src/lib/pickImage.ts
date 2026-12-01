import { notify } from '../components/Dialog';

/** The file dialog for one image from this machine, read as a data URL (at most 8 MB); null when nothing was picked.
 *  Double-clicking a thumbnail uses it to put your own picture in that shape (BUG-2068). */
export function pickImage(): Promise<string | null> {
  return new Promise(resolve => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.onchange = () => {
      const f = input.files?.[0];
      if (!f) { resolve(null); return; }
      if (f.size > 8 * 1024 * 1024) { notify('At most 8 MB', 'error'); resolve(null); return; }
      const rd = new FileReader();
      rd.onload = () => resolve(String(rd.result));
      rd.onerror = () => resolve(null);
      rd.readAsDataURL(f);
    };
    input.click();
  });
}
