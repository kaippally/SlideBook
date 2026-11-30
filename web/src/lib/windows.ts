// A second window of SlideBook (the Videos window, the OBS output) is a browser popup: the desktop shell is gone
// (BUG-2007) and SlideBook runs in a browser tab. A named popup is reused on the next call instead of opened again.
export function openWindow(path: string, title: string, w = 1280, h = 760) {
  const win = window.open(path, title.replace(/\W/g, ''), `width=${w},height=${h}`);
  win?.focus();
}
