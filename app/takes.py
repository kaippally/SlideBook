"""A camera take for one point of a report short (BUG-2098, BUG-2099).

Workflow: OBS records the operator reading the point off the teleprompter → Stop copies the file in and makes a 540p
cache → **Review** (pressed) cuts the take at its pauses and has Gemini hear every clip against the numbered script:
fillers, false starts, repeats and asides are dropped and the best attempt of each line kept, with a verdict (a line
never said well = re-record the point) → the operator checks the edit in an instant preview on the cache and changes
any pick → **Approve** cuts the final edit from the original and burns in the subtitles heard from the cut edit's own audio
(never the script), plus an SRT. One take per point: a new recording replaces the old."""
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import requests

import analysis
import db
import shorts
from paths import MEDIA, tool, venc, run as paths_run

log = logging.getLogger('takes')
OBS_API = 'http://127.0.0.1:4015'
TAKES = MEDIA / 'takes'
NO_WINDOW = shorts.NO_WINDOW
RATE = 16000
HOP = 0.01          # envelope frame, seconds
GAP = 0.30          # a quieter stretch shorter than this is inside a phrase, not a pause
SHORTEST = 0.15     # a sound shorter than this is a click, not speech
PAD_IN, PAD_OUT = 0.10, 0.18
KINDS = ('script', 'filler', 'aside')
REVIEW_SCHEMA = {'type': 'OBJECT', 'required': ['clips', 'notes'], 'properties': {
    'clips': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'required': ['clip', 'text', 'sentences', 'kind', 'reason'], 'properties': {
        'clip': {'type': 'INTEGER'}, 'text': {'type': 'STRING'}, 'sentences': {'type': 'ARRAY', 'items': {'type': 'INTEGER'}},
        'kind': {'type': 'STRING', 'enum': list(KINDS)},
        'from': {'type': 'NUMBER', 'nullable': True}, 'to': {'type': 'NUMBER', 'nullable': True}, 'reason': {'type': 'STRING'}}}},
    'notes': {'type': 'STRING'}}}
HEARD_SCHEMA = {'type': 'OBJECT', 'required': ['clips'], 'properties': {
    'clips': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'required': ['clip', 'text'], 'properties': {
        'clip': {'type': 'INTEGER'}, 'text': {'type': 'STRING'}}}}}}
EXTS = ('.mp4', '.proxy.mp4', '.edit.mp4', '.subs.mp4', '.srt')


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
    if iid == 'welcome':   # Point 0 (report_shorts.WELCOME): the welcome recorded before the first clip
        return r, -1
    if iid not in ids:
        raise TakeError('That point is not in this short.')
    return r, ids.index(iid)


def _take(vid, pid, iid):
    t = (shorts.get_plan(db.get_video(vid), pid)['report'].get('takes') or {}).get(iid)
    if not t:
        raise TakeError('This point has no take yet.')
    return t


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


def _stem(vid, pid, iid):
    return f'v{vid}-p{pid}-{re.sub(r"[^A-Za-z0-9_-]", "", iid)[:40]}'


def _file(vid, pid, iid, ext):
    return TAKES / f'{_stem(vid, pid, iid)}{ext}'


def state(vid, pid):
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    return {'takes': r.get('takes') or {}, 'recording': r.get('recording') or None}


# ── recording ─────────────────────────────────────────────────────────────────

def obs_ready():
    st = _obs('GET', '/api/obs/status')
    if not st.get('connected'):
        raise TakeError('OBS is not running, or its WebSocket server is off. Open OBS and try again.')
    if _obs('GET', '/api/obs/record').get('active'):
        raise TakeError('OBS is already recording. Stop that recording first.')
    return {'ok': True}


_REC_LOCK = threading.Lock()


def start(vid, pid, iid, heading=''):
    """Once per take, whichever window asks (BUG-2132): a second start for the take already recording is a no-op."""
    with _REC_LOCK:
        return _start(vid, pid, iid, heading)


def _start(vid, pid, iid, heading):
    r, n = _report(vid, pid, iid)
    if (r.get('recording') or {}).get('itemId') == iid:
        return state(vid, pid)
    obs_ready()
    # Only what Windows forbids in a file name goes; Malayalam vowel signs are not \w and must stay.
    head = re.sub(r'[\\/:*?"<>|%\x00-\x1f]+', ' ', str(heading or '')).split()
    name = f'SlideBook V{vid} S{r.get("sid") or pid} P{n + 1} {" ".join(head)[:48]}'.strip()
    _obs('POST', '/api/obs/record', {'action': 'start', 'name': name})
    shorts.patch_report(vid, pid, recording={'itemId': iid, 'at': time.time(), 'name': name})
    return state(vid, pid)


def stop(vid, pid, iid, script=''):
    """Once: a stop for a take that is not recording (a second window, the teleprompter's close beacon) is a no-op."""
    with _REC_LOCK:
        return _stop(vid, pid, iid, script)


def _stop(vid, pid, iid, script):
    r, _ = _report(vid, pid, iid)
    if (r.get('recording') or {}).get('itemId') != iid:
        return state(vid, pid)
    j = _obs('POST', '/api/obs/record', {'action': 'stop'})
    shorts.patch_report(vid, pid, recording=None)
    src = j.get('outputPath')
    if not src:
        raise TakeError('OBS stopped but did not say where the file went.')
    _drop_files(vid, pid, iid)
    _set(vid, pid, iid, replace=True, source=src, state='saving', at=time.time(), script=script)
    _spawn(_save, vid, pid, iid)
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


def _drop_files(vid, pid, iid):
    TAKES.mkdir(parents=True, exist_ok=True)
    for ext in EXTS:
        _file(vid, pid, iid, ext).unlink(missing_ok=True)


def _spawn(fn, *args):
    def work():
        try:
            fn(*args)
        except Exception as e:
            log.exception('take step %s failed', fn.__name__)
            _set(*args[:3], state='error', error=str(e))
    threading.Thread(target=work, daemon=True).start()


def _save(vid, pid, iid):
    """The take copied in from OBS's folder, and its 540p cache made for the review."""
    src, video = Path(_take(vid, pid, iid)['source']), _file(vid, pid, iid, '.mp4')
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
    _ff(['-i', str(src), '-c', 'copy', '-movflags', '+faststart', str(video)], 'The recording could not be copied in')
    _set(vid, pid, iid, video=_url(video), dur=analysis._media_seconds(video), state='caching')
    _cache(vid, pid, iid)
    _autocut_after_save(vid, pid, iid)


_CACHE_LOCKS, _CACHE_GUARD = {}, threading.Lock()


def _cache(vid, pid, iid):
    """One review cache per take at a time: Autocut pressed while the save was still making it ran a second ffmpeg onto
    the same file, the two interleaved, and the review heard silence (BUG-2132). The file is written under a temporary
    name and renamed when whole, and a caller that waited for the lock finds it made and stops."""
    video, proxy = _file(vid, pid, iid, '.mp4'), _file(vid, pid, iid, '.proxy.mp4')
    with _CACHE_GUARD:
        lock = _CACHE_LOCKS.setdefault((vid, pid, iid), threading.Lock())
    with lock:
        if _take(vid, pid, iid).get('proxy') and proxy.is_file():
            return
        tmp = proxy.with_name(proxy.name.replace('.proxy.mp4', '.proxy-part.mp4'))
        # Small, quick to decode, a keyframe every half second so the preview's jumps land at once.
        _ff(['-i', str(video), '-vf', 'scale=-2:540', *venc(28), '-g', '15',
             '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', str(tmp)], 'The review cache could not be made')
        tmp.replace(proxy)
        _set(vid, pid, iid, proxy=_url(proxy), state='ready', error='')


def _ff(args, what, cwd=None):
    r = paths_run([tool('ffmpeg'), '-y', '-v', 'error', *args], capture_output=True, cwd=cwd, creationflags=NO_WINDOW)
    if r.returncode:
        raise TakeError(f'{what}: {(r.stderr or b"").decode(errors="replace").strip()[-300:]}')


# ── review ────────────────────────────────────────────────────────────────────

def review(vid, pid, iid):
    """Autocut once per take, whichever window asks (BUG-2132): while one runs, another press is a no-op; pressed while
    the take is still being saved or cached, it is remembered and starts when the cache is made."""
    with db._lock:
        t = _take(vid, pid, iid)
        if t.get('state') in ('reviewing',) or (t.get('state') in ('saving', 'caching') and t.get('autocut')):
            return state(vid, pid)
        if t.get('state') in ('saving', 'caching'):
            _set(vid, pid, iid, autocut=True)
            return state(vid, pid)
        if not t.get('video'):
            raise TakeError('The take is still being saved.')
        _set(vid, pid, iid, state='reviewing' if t.get('proxy') else 'caching', autocut=True, error='')
    _spawn(_review, vid, pid, iid)
    return state(vid, pid)


def _autocut_after_save(vid, pid, iid):
    with db._lock:
        if not _take(vid, pid, iid).get('autocut'):
            return
        _set(vid, pid, iid, state='reviewing')
    _review(vid, pid, iid)


def _review(vid, pid, iid):
    if not _take(vid, pid, iid).get('proxy'):   # a take saved before the cache existed
        _cache(vid, pid, iid)
        _set(vid, pid, iid, state='reviewing')
    t = _take(vid, pid, iid)
    proxy = _file(vid, pid, iid, '.proxy.mp4')
    env = envelope(proxy)
    sents = sentences(t.get('script') or '')
    clips, ai = hear(proxy, islands(env), sents)
    clips = [{**c, **_snap(env, c)} for c in clips]
    _set(vid, pid, iid, clips=clips, sentences=sents, ai=ai, verdict=verdict(clips, sents, ai),
         segs=[[a, b] for a, b, _ in segments(clips, t.get('dur'))], state='reviewed', autocut=False, error='')


def set_use(vid, pid, iid, use):
    """Whether the render plays this point's approved take in place of its card and AI voice."""
    t = _take(vid, pid, iid)
    if use and not t.get('subbed'):
        raise TakeError('Approve the take first: the render uses its final, subtitled cut.')
    _set(vid, pid, iid, use=use)
    return state(vid, pid)


def used(r, iid):
    """The approved take file the render plays for this point, or None for the card and AI voice."""
    t = (r.get('takes') or {}).get(iid) or {}
    f = MEDIA / t['subbed'][len('/media/'):] if t.get('use') and t.get('subbed') else None
    return f if f and f.is_file() else None


def set_keep(vid, pid, iid, keep):
    """The operator's own picks ({clipId: bool}). Only the plan changes; the preview plays it at once, Approve renders it."""
    t = _take(vid, pid, iid)
    if not t.get('clips'):
        raise TakeError('The take has not been reviewed yet.')
    clips = [{**c, 'keep': bool(keep[str(c['id'])]) if str(c['id']) in keep else c['keep']} for c in t['clips']]
    _set(vid, pid, iid, clips=clips, verdict=verdict(clips, t.get('sentences') or [], t.get('ai') or {}),
         segs=[[a, b] for a, b, _ in segments(clips, t.get('dur'))], state='reviewed' if t.get('state') == 'done' else t.get('state'))
    return state(vid, pid)


def envelope(video):
    """The take's loudness in dB, one value per 10 ms."""
    import numpy as np
    out = subprocess.run([tool('ffmpeg'), '-v', 'error', '-i', str(video), '-vn', '-ac', '1', '-ar', str(RATE), '-f', 's16le', '-'],
                         capture_output=True, check=True, creationflags=NO_WINDOW)
    pcm = np.frombuffer(out.stdout, dtype=np.int16).astype(np.float32) / 32768
    n = int(RATE * HOP)
    frames = pcm[:len(pcm) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-6)


def islands(env):
    """The spoken stretches as (start, end) seconds: louder than a threshold set between the room's floor and the
    voice, with breaths inside a phrase bridged and clicks dropped."""
    import numpy as np
    if not len(env):
        return []
    floor, voice = np.percentile(env, 10), np.percentile(env, 95)
    loud = env > floor + 0.3 * (voice - floor)
    runs, i = [], 0
    while i < len(loud):
        if loud[i]:
            j = i
            while j < len(loud) and loud[j]:
                j += 1
            runs.append([i * HOP, j * HOP])
            i = j
        else:
            i += 1
    merged = []
    for a, b in runs:
        if merged and a - merged[-1][1] < GAP:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(round(a, 2), round(b, 2)) for a, b in merged if b - a >= SHORTEST]


def _quietest(env, t, reach=0.25):
    lo, hi = max(0, int((t - reach) / HOP)), min(len(env), int((t + reach) / HOP) + 1)
    return round((lo + int(env[lo:hi].argmin())) * HOP, 2) if hi > lo else t


def _snap(env, c):
    """A cut Gemini placed inside a clip ("from"/"to", seconds into it) moved onto the quietest moment near it."""
    return {k: round(_quietest(env, c['a'] + c[k]) - c['a'], 2) for k in ('from', 'to') if c.get(k)}


def sentences(script):
    """The script as numbered lines: the heading, then each sentence of the body."""
    head, _, body = str(script or '').partition('\n')
    out = [head.strip()] if head.strip() else []
    out += [p.strip() for p in re.split(r'\n+|(?<=[.?!])\s+', body) if p.strip()]
    return out


def hear(video, spans, sents):
    """Every spoken clip heard against the script in one Gemini request, the clips as separate numbered audio parts,
    each labelled with the pause before it. → (clips, Gemini's notes)."""
    if not spans:
        raise TakeError('Nothing was heard in the take.')
    work = shorts.fresh_work(f'review-{video.stem[:40]}')
    try:
        parts = []
        for k, (a, b) in enumerate(spans, 1):
            pause = a - spans[k - 2][1] if k > 1 else a
            parts += [f'Clip {k} ({b - a:.1f} s long, after a {pause:.1f} s pause):', _audio_part(video, a, b, work / f'c{k:03d}.m4a')]
        numbered = '\n'.join(f'S{i}: {s}' for i, s in enumerate(sents, 1)) or '(no script)'
        prompt = (
            'You are the editor of a presenter\'s camera take. The script below is only his guide: he decides what to say, and he '
            'often leaves it to improvise — an example, an analogy, a joke, a whole argument of his own. Everything he says TO THE '
            'VIEWERS is content, scripted or not (Nishad, 2026-12-04: "I decide what to say"). '
            'When he makes a mistake he pauses about a second and says THE SAME THING again from its beginning, as many times as it '
            'takes, and only then moves on. So a passage is typically: attempt, pause, attempt, pause, final attempt. '
            'The take was cut at its pauses into the numbered audio clips above, in the order they were spoken; one attempt can span '
            'several clips when he pauses inside a line.\n\nSCRIPT, numbered by line:\n'
            f'{numbered}\n\nFor EVERY clip give:\n'
            '- "text": what is said. Where it follows the script, copy the script\'s own words and spelling exactly (Malayalam in '
            'Malayalam letters, English words in English letters, as the script writes them). Where it departs from the script, '
            'write what was said in the same style — never in romanised Malayalam.\n'
            '- "sentences": the script line numbers the clip speaks, wholly or partly ([] for none).\n'
            '- "kind": "script" (anything said to the viewers — read from the script OR improvised; an improvised passage is '
            '"script", never "aside"), "filler" (um, uh, ah, hmm, a breath, a sigh, a hesitation word, throat clearing, '
            'a curse at himself), "aside" (ONLY speech not meant for the viewers: talking to someone off camera, muttering to '
            'himself about the take, counting in).\n'
            '- "from" / "to" (optional, seconds into the clip): when one clip holds a filler or a slip and a clean reading with no '
            'pause between them, where the clean part starts and/or ends. Leave them out otherwise.\n'
            '- "reason": a few English words, e.g. "stumbles on biomarker", "clean", "filler".\n\n'
            'Then "notes": one or two plain English sentences to the presenter about the take.\n\n'
            'Respond ONLY with JSON: {"clips":[{"clip":1,"text":"","sentences":[1],"kind":"script",'
            '"from":null,"to":null,"reason":""}],"notes":""}')
        client = analysis.gemini_client()   # held: a client nobody references is closed mid-request
        j = None
        for _ in range(2):   # a schema keeps the reply JSON; a second ask covers the odd malformed one
            r = client.models.generate_content(model=analysis.DEFAULT_MODEL, contents=[*parts, prompt],
                                               config={'temperature': 0.2, 'response_mime_type': 'application/json', 'response_schema': REVIEW_SCHEMA})
            try:
                j = json.loads(analysis._strip(r.text))
                break
            except ValueError:
                log.warning('take review: unreadable reply, asking again: %r', (r.text or '')[:300])
        if j is None:
            raise TakeError('Gemini returned an unreadable review twice. Press Autocut again.')
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return parse_review(j, spans, sents)


def _audio_part(video, a, b, f):
    from google.genai import types
    _ff(['-ss', f'{a:.2f}', '-to', f'{b + 0.05:.2f}', '-i', str(video), '-vn', '-ac', '1', '-ar', str(RATE), '-c:a', 'aac',
         '-b:a', '64k', str(f)], 'A clip could not be cut for listening')
    return types.Part.from_bytes(data=f.read_bytes(), mime_type='audio/mp4')


def heard_words(edit, first=''):
    """The cut edit heard again (BUG-2101): what was actually said, so the subtitles follow the voice. The script is never
    sent (Nishad, 2026-12-04: "my video will not be exactly as per the script"), so nothing of it can leak into the
    subtitles. Each phrase between pauses is timed to the voice; its words share that time by letters."""
    import usage
    spans = islands(envelope(edit))
    if not spans:
        return []
    work = shorts.fresh_work(f'hear-{edit.stem[:40]}')
    try:
        parts = []
        for k, (a, b) in enumerate(spans, 1):
            parts += [f'Clip {k}:', _audio_part(edit, a, b, work / f'h{k:03d}.m4a')]
        prompt = ("These numbered audio clips are a presenter's finished take, in order. For EVERY clip write exactly what is "
                  'said, word for word, nothing added, nothing dropped and nothing corrected. Malayalam in Malayalam letters; English '
                  'words he says in English letters (as an English word is normally spelled); never romanised Malayalam. Leave out '
                  f'fillers (um, uh, ah).{usage.prompt_block()}'
                  + (f'\n\nA FIRST LISTEN to the same recording before it was cut (it can be wrong, and it is not a script: '
                     f'write what you hear): {first}' if first else '')
                  + '\n\nRespond ONLY with JSON: {"clips":[{"clip":1,"text":""}]}')
        client = analysis.gemini_client()   # held: a client nobody references is closed mid-request
        r = client.models.generate_content(model=analysis.DEFAULT_MODEL, contents=[*parts, prompt],
                                           config={'temperature': 0.1, 'response_mime_type': 'application/json', 'response_schema': HEARD_SCHEMA})
        j = json.loads(analysis._strip(r.text))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    said = {int(c.get('clip') or 0): str(c.get('text') or '') for c in j.get('clips') or [] if isinstance(c, dict)}
    return [w for k, (a, b) in enumerate(spans, 1) for w in _spread(a, b, said.get(k, '').split())]


def _spread(t0, t1, ws):
    """Words laid over t0..t1, each given time in proportion to its letters."""
    total, out, t = sum(len(w) + 1 for w in ws), [], t0
    for w in ws:
        d = (t1 - t0) * (len(w) + 1) / total
        out.append((t, t + d, w))
        t += d
    return out


def parse_review(j, spans, sents):
    by = {int(c.get('clip') or 0): c for c in j.get('clips') or [] if isinstance(c, dict)}
    clips = []
    for k, (a, b) in enumerate(spans, 1):
        c = by.get(k) or {}
        kind = c.get('kind') if c.get('kind') in KINDS else ('script' if c else 'aside')
        frm, to = _num(c.get('from')), _num(c.get('to'))
        clips.append({'id': k, 'a': a, 'b': b, 'text': str(c.get('text') or '').strip(), 'kind': kind,
                      'sentences': [int(s) for s in c.get('sentences') or [] if str(s).isdigit()],
                      'from': frm if frm and 0 < frm < b - a else None, 'to': to if to and 0 < to < b - a else None,
                      'reason': str(c.get('reason') or ('not reviewed' if not c else ''))[:120]})
    return last_attempts(clips, sents), {'notes': str(j.get('notes') or '')[:600]}


def _norm(w):
    return re.sub(r'[^\wഀ-ൿ]+', '', w.lower())


def _like(a, b):
    import difflib
    return 1.0 if a == b else difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0


SAME_WORD = 0.6
SAID_AGAIN = 0.85


def _again(a, b):
    """The same word said twice — near-identical, or the first a cut-off start of the second. Stricter than SAME_WORD:
    Malayalam words sharing a case ending (വവ്വാലുകളുടെയും / പക്ഷികളുടെയും) score 0.64 and are not a repeat."""
    return _like(a, b) >= SAID_AGAIN or (len(a) >= 3 and b.startswith(a))


def script_words(sents):
    """Every word of the script in order: (as written, normalised, line number)."""
    return [(w, _norm(w), i) for i, s in enumerate(sents, 1) for w in s.split() if _norm(w)]


def place(c, words):
    """Where the clip sits in the script: each of its words mapped to a script word index (None where it said something
    the script does not have), found by matching it against the lines Gemini named and their neighbours. Each word that
    matches also takes the script's spelling."""
    import difflib
    lines = set(c['sentences'])
    near = [i for i, (_, _, ln) in enumerate(words) if any(abs(ln - x) <= 1 for x in lines)] if lines else []
    toks = str(c['text']).split()
    if not near or not toks:
        return None
    ref = [words[i][1] for i in near]
    said = []
    for t in toks:
        n = _norm(t)
        best = max(ref, key=lambda r: _like(n, r)) if n else ''
        said.append(best if n and _like(n, best) >= SAME_WORD else n or '·')
    pos = [None] * len(toks)
    for blk in difflib.SequenceMatcher(None, said, ref, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            pos[blk.a + k] = near[blk.b + k]
    if not any(x is not None for x in pos):
        return None
    return pos


def last_attempts(clips, sents):
    """The presenter's way of working: a fumbled phrase is said again, and the LAST reading stays. Every clip is placed
    in the script by its words; a clip that starts at or before where the kept reading had got to is a new attempt,
    and the kept reading is dropped from that word on — trimmed when the new attempt starts midway through a clip. A
    line read in several phrases keeps all of them; a phrase doubled inside one clip keeps its second reading; fillers
    and asides never stay. He improvises (Nishad, 2026-12-04: "my video will not be exactly as per the script"): a clean
    clip the script does not have STAYS, unless the next spoken clip starts the same words again (then the later one does)."""
    words = script_words(sents)
    kept, tries = [], {}
    spoken = [c for c in clips if c['kind'] == 'script']
    for c in clips:
        c['keep'], c['pos'] = False, None
        if c['kind'] != 'script':
            continue
        pos = place(c, words)
        if not pos:
            nxt = next((d for d in spoken if d['a'] > c['a']), None)
            if nxt and _restarts(c, nxt):
                c['reason'] = 'false start'
                continue
            c['keep'], c['reason'] = True, 'improvised'
            continue
        toks = c['text'].split()
        # One word ("ആ", "so") is a hesitation, never a new reading: it must not throw away the line before it.
        if len([t for t in toks if _norm(t)]) < 2 and kept and _first_pos(pos) <= _last(kept[-1]):
            c['reason'] = 'hesitation'
            continue
        c['pos'] = pos
        c['script'] = ' '.join(words[x][0] if x is not None else t for t, x in zip(toks, pos))
        # A phrase said twice in one breath: its opening words come round again, or the clip goes back in the script
        # partway through — keep from the second reading.
        nw = [_norm(t) for t in toks]
        again = next((k for k in range(1, min(8, len(nw) // 2) + 1) if all(_again(nw[i], nw[k + i]) for i in range(k))), None)
        if again is None:
            idx = [(i, x) for i, x in enumerate(pos) if x is not None]
            again = next((j for (i, x), (j, y) in zip(idx, idx[1:]) if y <= x), None)
        if again and not c.get('from') and any(x is not None for x in pos[again:]):
            c['from'], c['w0'] = _at(c, again), again
        start = next(x for x in pos[c.get('w0') or 0:] if x is not None)
        line = words[start][2]
        redo = False
        while kept and _first(kept[-1]) >= start:
            kept.pop()['keep'] = False
            redo = True
        if kept and _last(kept[-1]) >= start:
            k = kept[-1]
            cut = next(i for i, x in enumerate(k['pos']) if x is not None and x >= start and i >= (k.get('w0') or 0))
            k['to'], k['w1'] = _at(k, cut), cut
            redo = True
        tries[line] = tries.get(line, 1) + (1 if redo else 0)
        c['keep'] = True
        kept.append(c)
    for c in kept:
        n = tries.get(words[_first(c)][2], 1)
        if n > 1:
            c['reason'] = f'last of {n} attempts'
    return clips


def _first_pos(pos):
    return next(x for x in pos if x is not None)


def _restarts(c, nxt):
    """The next clip says this clip's opening words again: this one was a false start or a fumbled reading."""
    a, b = [_norm(w) for w in c['text'].split()], [_norm(w) for w in nxt['text'].split()]
    a, b = [w for w in a if w], [w for w in b if w]
    k = min(len(a), 3)
    return bool(k) and len(b) >= k and all(_again(a[i], b[i]) for i in range(k))


def _first(c):
    return next(x for x in c['pos'][c.get('w0') or 0:c.get('w1') or None] if x is not None)


def _last(c):
    return max(x for x in c['pos'][c.get('w0') or 0:c.get('w1') or None] if x is not None)


def _at(c, i):
    """Seconds into the clip where word i starts, the clip's time shared out by letters."""
    ws = str(c['text']).split()
    total = sum(len(w) + 1 for w in ws) or 1
    return round((c['b'] - c['a']) * sum(len(w) + 1 for w in ws[:i]) / total, 2)


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def verdict(clips, sents, ai):
    """Never a judgement against the script: Nishad decides what to say (2026-12-04, "forget about the missing lines").
    Only Gemini's notes on the take are passed on."""
    return {'retake': False, 'missing': [], 'lines': [], 'notes': ai.get('notes') or ''}


def segments(clips, dur):
    """The kept clips as (start, end, clip) in the source, padded into the pauses around them but never past the middle
    of a pause, so two kept neighbours never overlap."""
    clips = sorted(clips, key=lambda c: c['a'])
    out = []
    for i, c in enumerate(clips):
        if not c['keep']:
            continue
        a = c['a'] + (c.get('from') or 0)
        b = c['a'] + c['to'] if c.get('to') else c['b']
        lo = (clips[i - 1]['b'] + c['a']) / 2 if i else 0
        hi = (c['b'] + clips[i + 1]['a']) / 2 if i + 1 < len(clips) else (dur or c['b'] + PAD_OUT)
        out.append((round(max(lo, a - PAD_IN), 3), round(min(hi, b + PAD_OUT), 3), c))
    return out


# ── approve: the final edit ───────────────────────────────────────────────────

def approve(vid, pid, iid):
    t = _take(vid, pid, iid)
    if not t.get('clips'):
        raise TakeError('Review the take first.')
    if not any(c['keep'] for c in t['clips']):
        raise TakeError('Keep at least one clip.')
    _set(vid, pid, iid, state='editing', error='')
    _spawn(_final, vid, pid, iid)
    return state(vid, pid)


def _final(vid, pid, iid):
    t = _take(vid, pid, iid)
    video, edit = _file(vid, pid, iid, '.mp4'), _file(vid, pid, iid, '.edit.mp4')
    segs = segments(t['clips'], t.get('dur'))
    _cut(video, segs, edit)
    _set(vid, pid, iid, edit=_url(edit), editDur=round(sum(b - a for a, b, _ in segs), 2), state='hearing')
    try:
        words, heard = heard_words(edit, ' '.join(c['text'] for _, _, c in segs)), True
    except Exception:
        log.exception('take: hearing the edit failed; subtitling from the review instead')
        words, heard = [], False
    if not words:
        words, heard = edit_words(segs), False
    _set(vid, pid, iid, heard=heard, state='subtitling')
    groups = _groups(words)
    srt, subbed = _file(vid, pid, iid, '.srt'), _file(vid, pid, iid, '.subs.mp4')
    srt.write_text(_srt(groups), encoding='utf-8')
    _burn(edit, groups, subbed)
    # An approved take is meant to be played: it is used unless the operator unticked it before (BUG-2156: S76's welcome
    # was approved and subtitled, never ticked, and left out of the render).
    use = _take(vid, pid, iid).get('use')
    _set(vid, pid, iid, said=' '.join(w for _, _, w in words), srt=_url(srt), subbed=_url(subbed), approved=[[a, b] for a, b, _ in segs],
         state='done', error='', use=True if use is None else use)


def reburn(vid, pid, iid):
    """The approved take's subtitles burned again from its saved captions (the .srt) — no AI call — after a change to how
    they are laid out (BUG-2168). Each caption's time is shared out over its words by letters."""
    edit, srt, subbed = _file(vid, pid, iid, '.edit.mp4'), _file(vid, pid, iid, '.srt'), _file(vid, pid, iid, '.subs.mp4')
    if not (edit.is_file() and srt.is_file()):
        raise TakeError('This take has no approved edit to subtitle.')
    groups = []
    for block in srt.read_text(encoding='utf-8').strip().split('\n\n'):
        lines = block.strip().split('\n')
        if len(lines) < 3 or '-->' not in lines[1]:
            continue
        a, b = (_srt_secs(x.strip()) for x in lines[1].split('-->'))
        ws = ' '.join(lines[2:]).split()
        total = sum(len(x) for x in ws) or 1
        at, g = a, []
        for x in ws:
            d = (b - a) * len(x) / total
            g.append((round(at, 3), round(at + d, 3), x))
            at += d
        if g:
            groups.append(g)
    tmp = subbed.with_name(subbed.stem + '.new.mp4')
    _burn(edit, groups, tmp)
    tmp.replace(subbed)
    return state(vid, pid)


def _srt_secs(s):
    h, m, rest = s.replace(',', '.').split(':')
    return int(h) * 3600 + int(m) * 60 + float(rest)


def edit_words(segs):
    """The kept clips' words on the edit's clock, as the review HEARD them (never the script), each clip's time shared out
    by letters. Only when hearing the cut edit fails."""
    words, at = [], 0.0
    for a, b, c in segs:
        ws = c['text'].split()[c.get('w0') or 0:c.get('w1') or None]
        s0 = max(0.0, c['a'] + (c.get('from') or 0) - a)
        s1 = min(b - a, (c['a'] + c['to'] if c.get('to') else c['b']) - a)
        words += _spread(at + s0, at + s1, ws)
        at += b - a
    return words


def _cut(video, segs, out):
    fade = 0.02
    chains, labels = [], []
    for i, (a, b, _) in enumerate(segs):
        chains.append(f'[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];'
                      f'[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,afade=t=in:d={fade},'
                      f'afade=t=out:st={max(0, b - a - fade):.3f}:d={fade}[a{i}];')
        labels.append(f'[v{i}][a{i}]')
    work = shorts.fresh_work(f'cut-{out.stem[:40]}')
    try:
        (work / 'graph.txt').write_text(''.join(chains) + ''.join(labels) + f'concat=n={len(segs)}:v=1:a=1[v][a]', encoding='utf-8')
        _ff(['-i', str(video), '-filter_complex_script', 'graph.txt', '-map', '[v]', '-map', '[a]', *venc(18),
             '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(out)],
            'The edit could not be cut', cwd=str(work))
    finally:
        shutil.rmtree(work, ignore_errors=True)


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
    """The take's subtitles in EXACTLY the clip subtitles' look and layout (Nishad, 2026-12-04, BUG-2168): the same
    builder, report_shorts.seg_ass — its font, size, height, highlight, its width-measured lines, two lines at a time —
    so a camera take and a clip can never look different. The caption groups are joined into one running text."""
    import report_shorts as rs
    opts = rs.defaults()
    # Captions that run on without a pause are one passage, so the builder can fill two lines from it (single-word captions
    # came out one word at a time).
    words = [w for g in groups for w in g]
    passages, cur = [], []
    for w in words:
        if cur and w[0] - cur[-1][1] > 0.6:
            passages.append(cur)
            cur = []
        cur.append(w)
    if cur:
        passages.append(cur)
    lines = [{'t': p[0][0], 'd': p[-1][1] - p[0][0], 'text': ' '.join(x for _, _, x in p)} for p in passages]
    dur = analysis._media_seconds(video) or (lines[-1]['t'] + lines[-1]['d'] if lines else 0)
    work = shorts.fresh_work(f'take-{out.stem[:40]}')
    try:
        f = shorts._font_file(rs.SUB_FONT)
        if f:
            shutil.copy2(f, work / f.name)
        rs.seg_ass(work / 'subs.ass', lines, 0.0, dur, opts)
        _ff(['-i', str(video), '-vf', 'ass=filename=subs.ass:fontsdir=.:shaping=complex', *venc(20),
             '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart', str(out)],
            'The subtitles could not be burned in', cwd=str(work))
    finally:
        shutil.rmtree(work, ignore_errors=True)
