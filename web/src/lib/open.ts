import { api } from './api';

// Every link to the outside world (YouTube, Instagram, the source video) is opened by the SERVER in the default
// browser. The UI runs in a browser popup (the Videos window) since the desktop shell went, and a popup's own
// target=_blank links are what Edge's popup blocker swallows (BUG-2010). The server has no blocker; window.open is
// only the fallback when the server cannot be reached.
export function openExternal(url: string) {
  api('/api/open', { method: 'POST', json: { url } }).catch(() => { window.open(url, '_blank', 'noopener'); });
}

let installed = false;
/** One capture-phase listener per page: any <a href="http…"> that leaves this origin goes through openExternal. */
export function installExternalLinks() {
  if (installed) return;
  installed = true;
  document.addEventListener('click', e => {
    const a = (e.target as HTMLElement | null)?.closest?.('a[href]') as HTMLAnchorElement | null;
    if (!a || e.defaultPrevented || e.button !== 0) return;
    const href = a.getAttribute('href') || '';
    if (!/^https?:\/\//i.test(href)) return;
    if (new URL(href, location.href).origin === location.origin) return;
    e.preventDefault();
    openExternal(href);
  }, true);
}
