"""A camera take for one point of a report short: OBS records the operator reading the point off the teleprompter,
the file is attached to the point, transcribed, the words put back to the script's spelling, and a copy rendered
with the subtitles burned in, plus an SRT beside it. One take per point: a new one replaces the old (BUG-2098)."""
import difflib
import logging
import re
import shutil
import threading
import time
from pathlib import Path

import requests

import analysis
import db
import shorts
from paths import MEDIA, tool, run as paths_run

log = logging.getLogger('takes')
OBS_API = 'http://127.0.0.1:4015'
TAKES = MEDIA / 'takes'
NO_WINDOW = shorts.NO_WINDOW


class TakeError(analysis.AnalysisError):
    pass


def _obs(method, path, json=None):
    try:
        r = requests.request(method, OBS_API + path, json=json, timeout=15)
    except requests.RequestException:
        raise TakeError('ObsApi (:4015) is not answering — is the obs-api service up?')
    j = r.json() if r.content else {}
    if r.status_code == 503:
        raise TakeError('OBS is not running, or its WebSocket server is off. Open OBS and try again.')
    if not r.ok or j.get('success') is False:
        raise TakeError(f'OBS: {j.get("error") or r.status_code}')
    return j


def _report(vid, pid, iid):
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    ids = r.get('itemIds') or [r['itemId']]
    if iid not in ids:
        raise TakeError('That point is not in this short.')
    return r, ids.index(iid)


def _set(vid, pid, iid, replace=False, **fields):
    with db._lock:
        plans = db.get_video(vid)['plans']
        for p in plans:
            if p['id'] == pid:
                r = p['report']
                takes = dict(r.get('takes') or {})
                takes[iid] = fields if replace else {**(takes.get(iid) or {}), **fields}
                r['takes'] = takes
        db.update_video(vid, plans=plans)


def _url(path):
    return f'/media/{path.relative_to(MEDIA).as_posix()}'


def state(vid, pid):
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    return {'takes': r.get('takes') or {}, 'recording': r.get('recording') or None}


def obs_ready():
    st = _obs('GET', '/api/obs/status')
    if not st.get('connected'):
        raise TakeError('OBS is not running, or its WebSocket server is off. Open OBS and try again.')
    rec = _obs('GET', '/api/obs/record')
    if rec.get('active'):
        raise TakeError('OBS is already recording. Stop that recording first.')
    return {'ok': True}


def start(vid, pid, iid, heading=''):
    r, n = _report(vid, pid, iid)
    obs_ready()
    words = re.sub(r'[^\w\s-]+', ' ', str(heading or ''), flags=re.UNICODE).split()
    name = f'SlideBook V{vid} S{r.get("sid") or pid} P{n + 1} {" ".join(words)[:48]}'.strip()
    _obs('POST', '/api/obs/record', {'action': 'start', 'name': name})
    shorts.patch_report(vid, pid, recording={'itemId': iid, 'at': time.time(), 'name': name})
    return state(vid, pid)


def stop(vid, pid, iid, script=''):
    _report(vid, pid, iid)
    j = _obs('POST', '/api/obs/record', {'action': 'stop'})
    shorts.patch_report(vid, pid, recording=None)
    src = j.get('outputPath')
    if not src:
        raise TakeError('OBS stopped but did not say where the file went.')
    _drop_files(vid, pid, iid)
    _set(vid, pid, iid, replace=True, source=src, state='saving', at=time.time(), script=script)
    threading.Thread(target=_process, args=(vid, pid, iid, Path(src), script), daemon=True).start()
    return state(vid, pid)


def remove(vid, pid, iid):
    _report(vid, pid, iid)
    _drop_files(vid, pid, iid)
    with db._lock:
        plans = db.get_video(vid)['plans']
        for p in plans:
            if p['id'] == pid:
                p['report']['takes'] = {k: v for k, v in (p['report'].get('takes') or {}).items() if k != iid}
        db.update_video(vid, plans=plans)
    return state(vid, pid)


def resubtitle(vid, pid, iid):
    t = state(vid, pid)['takes'].get(iid)
    if not t or not t.get('video'):
        raise TakeError('This point has no take yet.')
    _set(vid, pid, iid, state='transcribing', error='')
    threading.Thread(target=_process, args=(vid, pid, iid, None, t.get('script') or ''), daemon=True).start()
    return state(vid, pid)


def _stem(vid, pid, iid):
    return f'v{vid}-p{pid}-{re.sub(r"[^A-Za-z0-9_-]", "", iid)[:40]}'


def _drop_files(vid, pid, iid):
    TAKES.mkdir(parents=True, exist_ok=True)
    stem = _stem(vid, pid, iid)
    for ext in ('.mp4', '.srt', '.subs.mp4'):
        (TAKES / f'{stem}{ext}').unlink(missing_ok=True)


def _process(vid, pid, iid, src, script):
    stem = _stem(vid, pid, iid)
    video = TAKES / f'{stem}.mp4'
    try:
        if src is not None:
            # OBS may still be closing the file when StopRecord answers; wait for its size to settle.
            last = -1
            for _ in range(40):
                size = src.stat().st_size if src.is_file() else -1
                if size > 0 and size == last:
                    break
                last = size
                time.sleep(0.5)
            if not src.is_file():
                raise TakeError(f'The recording is not at {src}.')
            out = paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(src), '-c', 'copy', '-movflags', '+faststart', str(video)],
                            capture_output=True, creationflags=NO_WINDOW)
            if out.returncode or not video.is_file():
                raise TakeError(f'The recording could not be copied in: {(out.stderr or b"").decode(errors="replace").strip()[-300:]}')
            _set(vid, pid, iid, video=_url(video), dur=analysis._media_seconds(video), state='transcribing')
        tr = analysis.gemini_transcribe(video)
        words = align(_timed_words(tr['lines']), script)
        if not words:
            raise TakeError('Nothing was heard in the take.')
        groups = _groups(words)
        srt = TAKES / f'{stem}.srt'
        srt.write_text(_srt(groups), encoding='utf-8')
        _set(vid, pid, iid, srt=_url(srt), lang=tr.get('langCode'), words=[[round(a, 2), round(b, 2), w] for a, b, w in words],
             state='subtitling')
        subbed = TAKES / f'{stem}.subs.mp4'
        _burn(video, groups, subbed)
        _set(vid, pid, iid, subbed=_url(subbed), state='done', error='')
    except Exception as e:
        log.exception('take %s failed', stem)
        _set(vid, pid, iid, state='error', error=str(e))


def _norm(w):
    return re.sub(r'[^\w]+', '', w.lower(), flags=re.UNICODE)


def _timed_words(lines):
    """Each transcript line's words, the line's time shared out by letters."""
    out = []
    for i, l in enumerate(lines):
        ws = str(l['text']).split()
        if not ws:
            continue
        t0 = float(l['t'])
        t1 = t0 + float(l.get('d') or 3)
        if i + 1 < len(lines) and t0 < float(lines[i + 1]['t']) < t1:
            t1 = float(lines[i + 1]['t'])
        total = sum(len(w) + 1 for w in ws)
        t = t0
        for w in ws:
            d = (t1 - t0) * (len(w) + 1) / total
            out.append((t, t + d, w))
            t += d
    return out


def align(heard, script):
    """The heard words with the script's spelling wherever they match it; a stretch said differently from the script
    keeps the script's words only when it is about as long (a misheard phrase), else what was said (an ad-lib)."""
    said = (script or '').split()
    if not said:
        return heard
    a, b = [_norm(w) for _, _, w in heard], [_norm(w) for w in said]
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == 'equal':
            out += [(heard[i][0], heard[i][1], said[j]) for i, j in zip(range(i1, i2), range(j1, j2))]
        elif op == 'replace' and (i2 - i1) and 0.5 <= (j2 - j1) / (i2 - i1) <= 2:
            t0, t1 = heard[i1][0], heard[i2 - 1][1]
            n = j2 - j1
            out += [(t0 + (t1 - t0) * k / n, t0 + (t1 - t0) * (k + 1) / n, said[j1 + k]) for k in range(n)]
        elif op in ('replace', 'delete'):
            out += heard[i1:i2]
    return out


def _groups(words, most=4, gap=0.6):
    """Caption phrases of up to `most` words, broken at a pause."""
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= most or w[0] - cur[-1][1] > gap):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def _srt_time(t):
    ms = int(round(max(0.0, t) * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def _srt(groups):
    return '\n'.join(f'{i}\n{_srt_time(g[0][0])} --> {_srt_time(g[-1][1])}\n{" ".join(w for _, _, w in g)}\n'
                     for i, g in enumerate(groups, 1))


def _burn(video, groups, out):
    import report_shorts as rs
    w, h = shorts._dims(video)
    opts = rs.defaults()
    size = round(int(opts['subSize']) * min(w, h) / 1080)
    y = float(opts['subY'])
    rows = rs._ass_head([rs._style('Sub', rs.SUB_FONT, size, rs.C(opts['highlight']), rs.C('#FFFFFF'), rs.C('#000000'), '&H80000000',
                                   1, max(3, round(size * 0.08)), 1)], (w, h))
    pos = f'{{\\pos({w // 2},{int(y * h)})}}'
    for g in groups:
        t0 = g[0][0]
        body = ' '.join(f'{{\\k{max(1, round((b - a) * 100))}}}{shorts._esc(x)}' for a, b, x in g)
        rows.append(f'Dialogue: 0,{shorts._ass_time(t0)},{shorts._ass_time(g[-1][1])},Sub,,0,0,0,,{pos}{body}')
    work = shorts.fresh_work(f'take-{out.stem[:40]}')
    try:
        f = shorts._font_file(rs.SUB_FONT)
        if f:
            shutil.copy2(f, work / f.name)
        (work / 'subs.ass').write_text('\n'.join(rows) + '\n', encoding='utf-8')
        r = paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(video), '-vf', 'ass=filename=subs.ass:fontsdir=.:shaping=complex',
                       '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart',
                       str(out)], capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
        if r.returncode or not out.is_file():
            raise TakeError(f'The subtitles could not be burned in: {(r.stderr or b"").decode(errors="replace").strip()[-300:]}')
    finally:
        shutil.rmtree(work, ignore_errors=True)
