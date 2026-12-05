"""A low-resolution preview of one point of a report short (Nishad, 2026-12-03, BUG-2121).

Preview on a point voices it with Gemini (never ElevenLabs: Nishad's rule, 2026-12-05 — the render makes the
ElevenLabs voice), finds its pictures and map,
transcribes and frames only its clips, then renders that point alone at 540x960 — clips, card, pictures, map, and the
progress report on the last point — without outro, music or watermark. State lives on the short's report under
`previews[itemId]`: {state: working|done|error, step, url, at, error}. One preview per point; a new one replaces it.

A point Short (`short=True`, Nishad, 2026-12-05) is the same point as a Short of its own: ElevenLabs voice without the
closing or the like/subscribe line, full size, watermark, the ducked score fading out into the outro. Its state lives
under `pointShorts[itemId]`, its file in media/shorts."""
import logging
import threading
import time

import db
import shorts
from paths import MEDIA

log = logging.getLogger('previews')
_running = set()
_guard = threading.Lock()


def _key(short):
    return 'pointShorts' if short else 'previews'


def _set(vid, pid, iid, short=False, **fields):
    with db._lock:
        r = shorts.get_plan(db.get_video(vid), pid)['report']
        shorts.patch_report(vid, pid, **{_key(short): {**(r.get(_key(short)) or {}), iid: fields}})


def state(vid, pid, short=False):
    out = shorts.get_plan(db.get_video(vid), pid)['report'].get(_key(short)) or {}
    # A preview cut off by a restart is not still working.
    return {k: ({**x, 'state': 'error', 'error': 'Interrupted — press the button again.'}
                if x.get('state') == 'working' and (vid, pid, k, short) not in _running else x) for k, x in out.items()}


def short_usd(vid, pid, iid):
    """What the point's ElevenLabs voice costs at the price table's rate (its script's characters)."""
    import report_shorts as rs
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    sc = rs.script(r['runId'], iid, r.get('lang') or r.get('language'))
    chars = len(sc.get('heading') or '') + len(sc.get('body') or '')
    return round(chars * db.prices()['elevenlabs']['in'] / 1e6, 3)


def start(vid, pid, iid, short=False):
    import report_shorts as rs
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    if iid not in (r.get('itemIds') or [r['itemId']]):
        raise rs.ReportShortError('That point is not in this short.')
    with _guard:
        if (vid, pid, iid, short) in _running:
            return state(vid, pid, short)
        _running.add((vid, pid, iid, short))
    _set(vid, pid, iid, short, state='working', step='Starting', at=time.time())
    threading.Thread(target=_work, args=(vid, pid, iid, short), daemon=True, name=f'{_key(short)}-{vid}-{pid}-{iid}').start()
    return state(vid, pid, short)


def _work(vid, pid, iid, short=False):
    import tts
    if short:
        return _work_(vid, pid, iid, True)
    with tts.preview_voices():
        _work_(vid, pid, iid)


def _work_(vid, pid, iid, short=False):
    import report_shorts as rs
    old = (state(vid, pid, short).get(iid) or {}).get('url')
    progress = lambda t: _set(vid, pid, iid, short, state='working', step=t, at=time.time())
    try:
        v = db.get_video(vid)
        if v['status'] != 'ready':
            raise rs.ReportShortError('The video is not downloaded yet.')
        p = shorts.get_plan(v, pid)
        r = p['report']
        ids = r.get('itemIds') or [r['itemId']]
        last = iid == ids[-1]
        progress('Writing the voice-over')
        lang = r.get('lang') or r.get('language')
        if short:   # stands alone: no studies line, no like/subscribe, no progress report (Nishad, 2026-12-05)
            last, refs, srows = False, [], []
            vo = rs.voice(r['runId'], iid, rs.voice_opts(r, iid), lang, words=rs.narration_words(p, lang), others=rs.others_of(r, iid))
        else:
            refs = rs.references(vid, pid) if last else []
            srows = rs.score_rows(r) if rs.score_on(r, bool(p.get('renders'))) else []
            vo = rs.point_voice(r, iid, refs, srows, rs.narration_words(p, lang))
        progress('Finding the pictures and the map')
        rs.point_pictures(r, iid, vo)
        score = None
        if last and srows:
            progress('Writing the progress report')
            score = rs.score_voice(r, srows, {**rs.defaults(), **(r.get('opts') or {})})
        ranges = [sg['range'] for g in rs._groups(p) if g.get('itemId') == iid for sg in g.get('segments') or []]
        rs._stage_subs(v, pid, progress, only=ranges)
        rs._stage_framing(db.get_video(vid), pid, progress, only=ranges)
        out = rs.render(db.get_video(vid), pid, progress, preview={'itemId': iid, 'voice': vo, 'score': score, 'short': short})
        _set(vid, pid, iid, short, state='done', url=f'/media/{out.relative_to(MEDIA).as_posix()}', at=time.time(),
             dur=round(rs._seconds(out), 1))
        if old and old.startswith('/media/previews/' if not short else '/media/shorts/'):
            (MEDIA / old[len('/media/'):]).unlink(missing_ok=True)
        if short:
            _send(vid, pid, iid, r, out)
    except Exception as e:
        log.exception('preview of point %s (video %s, short %s) failed', iid, vid, pid)
        _set(vid, pid, iid, short, state='error', error=str(e)[-400:], at=time.time(), url=old or '')
    finally:
        with _guard:
            _running.discard((vid, pid, iid, short))


def _send(vid, pid, iid, r, out):
    """The finished point Short (its Telegram-sized copy) to the chat that asked for the debunk."""
    import relay
    import report_shorts as rs
    chat = (r.get('debunk') or {}).get('chatId')
    if not chat:
        return
    tg = shorts.telegram_file(out, rs._seconds(out))
    head = rs.script(r['runId'], iid, r.get('lang') or r.get('language')).get('heading') or f'Point {iid}'
    try:
        relay.post_sync({'type': 'slidebook-short-file', 'chatId': chat, 'videoId': vid, 'planId': pid, 'filePath': str(tg.resolve()),
                         'caption': f'🎬 Point Short · {head}\n{rs.cost_line(vid)}'})
    except Exception as e:
        log.warning('could not send point short %s to Telegram: %s', iid, e)
