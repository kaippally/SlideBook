"""A low-resolution preview of one point of a report short (Nishad, 2026-12-03, BUG-2123).

Preview on a point voices it exactly as the render will (so the render reuses the file), finds its pictures and map,
transcribes and frames only its clips, then renders that point alone at 540x960 — clips, card, pictures, map, and the
progress report on the last point — without outro, music or watermark. State lives on the short's report under
`previews[itemId]`: {state: working|done|error, step, url, at, error}. One preview per point; a new one replaces it."""
import logging
import threading
import time

import db
import shorts
from paths import MEDIA

log = logging.getLogger('previews')
_running = set()
_guard = threading.Lock()


def _set(vid, pid, iid, **fields):
    with db._lock:
        r = shorts.get_plan(db.get_video(vid), pid)['report']
        shorts.patch_report(vid, pid, previews={**(r.get('previews') or {}), iid: fields})


def state(vid, pid):
    out = shorts.get_plan(db.get_video(vid), pid)['report'].get('previews') or {}
    # A preview cut off by a restart is not still working.
    return {k: ({**x, 'state': 'error', 'error': 'Interrupted — press Preview again.'}
                if x.get('state') == 'working' and (vid, pid, k) not in _running else x) for k, x in out.items()}


def start(vid, pid, iid):
    import report_shorts as rs
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    if iid not in (r.get('itemIds') or [r['itemId']]):
        raise rs.ReportShortError('That point is not in this short.')
    with _guard:
        if (vid, pid, iid) in _running:
            return state(vid, pid)
        _running.add((vid, pid, iid))
    _set(vid, pid, iid, state='working', step='Starting', at=time.time())
    threading.Thread(target=_work, args=(vid, pid, iid), daemon=True, name=f'preview-{vid}-{pid}-{iid}').start()
    return state(vid, pid)


def _work(vid, pid, iid):
    import report_shorts as rs
    old = (state(vid, pid).get(iid) or {}).get('url')
    progress = lambda t: _set(vid, pid, iid, state='working', step=t, at=time.time())
    try:
        v = db.get_video(vid)
        if v['status'] != 'ready':
            raise rs.ReportShortError('The video is not downloaded yet.')
        p = shorts.get_plan(v, pid)
        r = p['report']
        ids = r.get('itemIds') or [r['itemId']]
        last = iid == ids[-1]
        progress('Writing the voice-over')
        refs = rs.references(vid, pid) if last else []
        srows = rs.score_rows(r) if rs.score_on(r, bool(p.get('renders'))) else []
        vo = rs.point_voice(r, iid, refs, srows, rs.narration_words(p, r.get('lang') or r.get('language')))
        progress('Finding the pictures and the map')
        rs.point_pictures(r, iid, vo)
        score = None
        if last and srows:
            progress('Writing the progress report')
            score = rs.score_voice(r, srows, {**rs.defaults(), **(r.get('opts') or {})})
        ranges = [sg['range'] for g in rs._groups(p) if g.get('itemId') == iid for sg in g.get('segments') or []]
        rs._stage_subs(v, pid, progress, only=ranges)
        rs._stage_framing(db.get_video(vid), pid, progress, only=ranges)
        out = rs.render(db.get_video(vid), pid, progress, preview={'itemId': iid, 'voice': vo, 'score': score})
        _set(vid, pid, iid, state='done', url=f'/media/{out.relative_to(MEDIA).as_posix()}', at=time.time(),
             dur=round(rs._seconds(out), 1))
        if old and old.startswith('/media/previews/'):
            (MEDIA / old[len('/media/'):]).unlink(missing_ok=True)
    except Exception as e:
        log.exception('preview of point %s (video %s, short %s) failed', iid, vid, pid)
        _set(vid, pid, iid, state='error', error=str(e)[-400:], at=time.time(), url=old or '')
    finally:
        with _guard:
            _running.discard((vid, pid, iid))
