import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPILED = getattr(sys, 'frozen', False)

# Bundled, read-only assets travel inside the exe (PyInstaller unpacks them to _MEIPASS);
# everything the operator makes lives beside the exe so it survives a rebuild.
if COMPILED:
    BASE = Path(sys.executable).resolve().parent
    DIST = Path(sys._MEIPASS) / 'dist'
else:
    BASE = HERE.parent
    DIST = BASE / 'web' / 'dist'

DATA = BASE / 'data'
MEDIA = DATA / 'media'
FONTS = BASE / 'fonts' if (BASE / 'fonts').exists() else HERE / 'fonts'
TOOLS = BASE / 'tools'
SFX = BASE / 'sfx'
# The one help file, shared with StudioMate's Telegram Mini App. Beside the exe so an edit needs no rebuild.
HELP = BASE / 'HELP.md'
# The Kaipps Cafe logo every report carries at the top.
LOGO = BASE / 'branding' / 'KaippsCafe.svg'
# The same logo as a transparent PNG (rendered once from the SVG): the watermark on every report short.
LOGO_PNG = BASE / 'branding' / 'KaippsCafe.png'
USER_SFX = DATA / 'sfx'
# The face detector the report shorts frame the speaker with. Beside the exe, like branding/.
MODELS = BASE / 'models'
# StudioMate's outro library and music folder: the report shorts pick their outro and score from these.
STUDIOMATE = Path(r'C:\KC_Assets\StudioMate')
SHORT_ASSETS = DATA / 'short-assets'
# The reports' project folders (the K-Ai-Repo checkout StudioMate publishes from): each report short is kept there too.
REPORTS_REPO = Path(r'C:\KC_Assets\K-Ai-Repo')
DB_FILE = DATA / 'slidebook.db'
PORT = 8780

for d in (DATA, MEDIA / 'images', MEDIA / 'audio', DATA / 'work', USER_SFX):
    d.mkdir(parents=True, exist_ok=True)


def tool(name: str) -> str:
    """A bundled tool beside the exe if present, else whatever is on PATH."""
    p = TOOLS / f'{name}.exe'
    return str(p) if p.exists() else name


# ── abortable child processes ─────────────────────────────────────────────────
# A report short renders in a worker thread. `scoped` binds that work to a key for the thread; `run` (used in
# place of subprocess.run by the report-short code) records each ffmpeg it starts under the key, so `abort`
# can kill the one running now, and refuses to start another once the key is aborted.
import subprocess as _sp
import threading as _th

_ctx = _th.local()
_procs = {}
aborted = set()


class Aborted(Exception):
    pass


def scoped(key, fn, *args):
    _ctx.key = key
    try:
        return fn(*args)
    finally:
        _ctx.key = None


def check_abort():
    if getattr(_ctx, 'key', None) in aborted:
        raise Aborted('Aborted by you')


# ── the video encoder: the GPU (NVENC) when there is one (Nishad, 2026-12-04, BUG-2150) ─────────────────────────────────
# Every encode asks venc() for its codec arguments. On the RTX 3050 Ti a 35-minute short joined in 7.5 min instead of
# ~50 on the CPU. An NVENC encode that fails (a driver, the session limit) is run again on the CPU by run() below.
_NVENC = None


def nvenc():
    global _NVENC
    if _NVENC is None:
        try:
            _sp.run([tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'color=s=256x256:d=0.2', '-c:v', 'h264_nvenc', '-f', 'null', '-'],
                    check=True, capture_output=True, timeout=30, creationflags=getattr(_sp, 'CREATE_NO_WINDOW', 0))
            _NVENC = True
        except Exception:
            _NVENC = False
    return _NVENC


def venc(crf=None, preset='veryfast', spec='', bitrate=None):
    """Codec arguments for one video stream (`spec` e.g. ':0'): NVENC at a matching quality (`-cq` = crf + 2), or a fixed
    `bitrate` ('300k', with a max rate to match, for a size-capped copy); libx264 when the GPU has no NVENC."""
    if nvenc():
        rate = ['-rc', 'cbr', '-b:v', bitrate, '-maxrate', bitrate, '-bufsize', bitrate] if bitrate else ['-rc', 'vbr', '-cq', str((crf or 21) + 2), '-b:v', '0']
        return [f'-c:v{spec}', 'h264_nvenc', '-preset', 'p5' if preset in ('medium', 'slow') else 'p4', '-tune', 'hq', *rate]
    rate = ['-b:v', bitrate, '-maxrate', bitrate, '-bufsize', bitrate] if bitrate else ['-crf', str(crf or 21)]
    return [f'-c:v{spec}', 'libx264', '-preset', preset, *rate]


def _on_cpu(args):
    """The same command with its NVENC stream re-encoded by libx264 at the matching quality."""
    a = list(args)
    i = a.index('h264_nvenc')
    j = i + 1
    opts = {}
    while j + 1 < len(a) and a[j] in ('-preset', '-tune', '-rc', '-cq', '-b:v', '-maxrate', '-bufsize'):
        opts[a[j]] = a[j + 1]
        j += 2
    rate = ['-b:v', opts['-b:v'], '-maxrate', opts.get('-maxrate', opts['-b:v']), '-bufsize', opts.get('-bufsize', opts['-b:v'])] \
        if opts.get('-rc') == 'cbr' else ['-crf', str(int(opts.get('-cq', '23')) - 2)]
    return a[:i] + ['libx264', '-preset', 'medium' if opts.get('-preset') == 'p5' else 'veryfast', *rate] + a[j:]


def run(args, check=False, capture_output=False, input=None, timeout=None, text=False, **kw):
    r = _run(args, check=False, capture_output=capture_output, input=input, timeout=timeout, text=text, **kw)
    if r.returncode and 'h264_nvenc' in args:
        import logging
        logging.getLogger('slidebook').warning('NVENC encode failed, running it on the CPU: %s', str(r.stderr or '')[-300:])
        r = _run(_on_cpu(args), check=False, capture_output=capture_output, input=input, timeout=timeout, text=text, **kw)
    if check and r.returncode:
        raise _sp.CalledProcessError(r.returncode, r.args, r.stdout, r.stderr)
    return r


def _run(args, check=False, capture_output=False, input=None, timeout=None, text=False, **kw):
    check_abort()
    key = getattr(_ctx, 'key', None)
    if capture_output:
        kw['stdout'] = kw['stderr'] = _sp.PIPE
    if input is not None:
        kw['stdin'] = _sp.PIPE
    with _sp.Popen(args, text=text, **kw) as p:
        _procs.setdefault(key, set()).add(p)
        try:
            out, err = p.communicate(input, timeout=timeout)
        except BaseException:
            p.kill()
            raise
        finally:
            _procs[key].discard(p)
    check_abort()
    if check and p.returncode:
        raise _sp.CalledProcessError(p.returncode, args, out, err)
    return _sp.CompletedProcess(args, p.returncode, out, err)


def abort(key):
    aborted.add(key)
    for p in list(_procs.get(key, ())):
        p.kill()
