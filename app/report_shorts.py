"""One click on a report point → a finished vertical Short: the point's moment of the video (2 s either side) with
the speaker tracked into the middle of a 9:16 crop and subtitles below, then the analysis read by an AI voice over a
dark, blurred still of the speaker with its words lighting up as they are spoken and scrolling smoothly, then the
outro, all over a ducked background score. The short is a plan on the Videos library's copy of the video, so it
waits in the same render queue and is previewed in the Videos window like every other short."""
import asyncio
import hashlib
import json
import logging
import re
import shutil
import subprocess
import time

import analysis
import db
import facetrack
import report_html
import shorts
import tts
import videos
from paths import DATA, MEDIA, SHORT_ASSETS, STUDIOMATE, tool

log = logging.getLogger('slidebook.reportshorts')
NO_WINDOW = videos.NO_WINDOW
W, H = shorts.W, shorts.H
LEAD = 0.4       # the voice starts this long after the analysis appears
TAIL = 0.6       # and the analysis stays this long after it ends
AUDIO_EXT = ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.opus')
VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.webm', '.m4v')
SM_MUSIC = STUDIOMATE / 'data' / 'Music'
SM_OUTROS = STUDIOMATE / 'data' / 'uploads' / 'outros'

shorts.LABELS.update({'voice': 'Making the voice-over', 'subtitles': 'Transcribing the clip', 'framing': 'Finding the speaker', 'reportrender': 'Rendering the report short'})

DEFAULTS = {'outro': 'violet', 'music': 'evening', 'musicGain': -20, 'duck': True, 'musicUnderOutro': False,
            'voice': 'Charon', 'pace': 'normal', 'padBefore': 2.0, 'padAfter': 2.0,
            'subSize': 62, 'subY': 0.80, 'highlight': '#FFD21F', 'track': True, 'fullRes': True}

SEED = {
    'outros': [{'id': 'violet', 'name': 'Violet', 'path': str(SM_OUTROS / 'outro-2e138739ff7d.mp4')},
               {'id': 'outro', 'name': 'Outro', 'path': str(SM_OUTROS / 'outro-bb001e82631b.mp4')}],
    'music': [{'id': 'evening', 'name': 'Evening Rain Drops Gentle 6.1', 'path': str(SM_MUSIC / 'Evening Rain Drops  Gentle 6.1.mp3')},
              {'id': 'piano23', 'name': 'KC INTRO Piano 2.3', 'path': str(SM_MUSIC / 'KC INTRO ___ Piano  2.3.mp3')},
              {'id': 'piano24', 'name': 'KC INTRO Piano 2.4', 'path': str(SM_MUSIC / 'KC INTRO ___ Piano  2.4.mp3')}],
}


class ReportShortError(analysis.AnalysisError):
    pass


# ── defaults and the outro / music lists ──────────────────────────────────────

def defaults():
    return {**DEFAULTS, **(db.get_setting('shortDefaults') or {})}


def set_defaults(body):
    cur = defaults()
    for k, d in DEFAULTS.items():
        if k not in body:
            continue
        x = body[k]
        if isinstance(d, bool):
            cur[k] = bool(x)
        elif isinstance(d, (int, float)) and isinstance(x, (int, float)) and not isinstance(x, bool):
            cur[k] = type(d)(x)
        elif isinstance(d, str) and isinstance(x, str):
            cur[k] = x[:200]
    db.set_setting('shortDefaults', cur)
    return cur


def assets():
    a = db.get_setting('shortAssets') or json.loads(json.dumps(SEED))
    for kind in ('outros', 'music'):
        for x in a.get(kind) or []:
            x['exists'] = _exists(x['path'])
    return a


def _exists(p):
    from pathlib import Path
    return Path(p).is_file()


def _save_assets(a):
    db.set_setting('shortAssets', {k: [{f: x[f] for f in ('id', 'name', 'path')} for x in a.get(k) or []] for k in ('outros', 'music')})


def asset(kind, aid):
    from pathlib import Path
    x = next((x for x in assets().get(kind) or [] if x['id'] == aid), None)
    return Path(x['path']) if x and _exists(x['path']) else None


def library(kind):
    """Every file that could be added: StudioMate's music folder (or its outro library) and SlideBook's own drops."""
    exts = AUDIO_EXT if kind == 'music' else VIDEO_EXT
    dirs = [SM_MUSIC, SHORT_ASSETS / 'music'] if kind == 'music' else [SM_OUTROS, SHORT_ASSETS / 'outros']
    have = {x['path'].lower() for x in assets().get(kind) or []}
    out = []
    for d in dirs:
        if d.is_dir():
            for f in sorted(d.iterdir(), key=lambda f: f.name.lower()):
                if f.is_file() and f.suffix.lower() in exts and not f.name.startswith('.'):
                    out.append({'name': f.stem, 'path': str(f), 'added': str(f).lower() in have})
    return out


def add_asset(kind, path, name=''):
    from pathlib import Path
    p = Path(path)
    allowed = [SM_MUSIC, SHORT_ASSETS / 'music'] if kind == 'music' else [SM_OUTROS, SHORT_ASSETS / 'outros']
    if not p.is_file() or not any(d.resolve() in p.resolve().parents for d in allowed if d.exists()):
        raise ReportShortError('That file is not in the library.')
    a = assets()
    hit = next((x for x in a[kind] if x['path'].lower() == str(p).lower()), None)
    if hit:
        return hit
    x = {'id': f'{kind[0]}{int(time.time() * 1000)}', 'name': (name or p.stem)[:80], 'path': str(p)}
    a[kind].append(x)
    _save_assets(a)
    return x


def store_upload(kind, filename, data):
    """A dropped file: music goes into StudioMate's music folder (so its Music tab has it too), an outro into SlideBook's own."""
    from pathlib import Path
    name = Path(filename or 'file').name
    exts = AUDIO_EXT if kind == 'music' else VIDEO_EXT
    if Path(name).suffix.lower() not in exts:
        raise ReportShortError(f'Drop a {", ".join(exts)} file.')
    d = SM_MUSIC if kind == 'music' and SM_MUSIC.is_dir() else SHORT_ASSETS / kind
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    n = 2
    while f.exists():
        f = d / f'{Path(name).stem} ({n}){Path(name).suffix}'
        n += 1
    f.write_bytes(data)
    return add_asset(kind, str(f))


def remove_asset(kind, aid):
    a = assets()
    a[kind] = [x for x in a[kind] if x['id'] != aid]
    _save_assets(a)


# ── a report point ────────────────────────────────────────────────────────────

# A timestamp with whatever is hyphenated onto it ("00:41:27-ൽ", "1:03-ന്"), and the colon that introduces a quote after it.
TIME_RE = re.compile(r'(?:\b(?:at|around|from|by|in)\s+)?[\[(]?\b\d{1,2}:\d{2}(?::\d{2})?\b(?:\s*[–-]\s*\d{1,2}:\d{2}(?::\d{2})?)?(?:-[^\s,.;:)\]]*)?[\])]?\s*:?', re.I)


def _clean(s):
    s = TIME_RE.sub(' ', str(s or ''))
    s = re.sub(r'\(\s*\)|\[\s*\]', '', s)
    s = re.sub(r'\s+([,.;:!?])', r'\1', ' '.join(s.split()))
    s = re.sub(r'^[\s,.;:–-]+', '', s)
    return s[:1].upper() + s[1:]


def report_item(run_id, iid):
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'])
    try:
        si, ii = (int(x) for x in str(iid).split('.'))
        it = rep['sections'][si]['items'][ii]
    except (ValueError, IndexError, KeyError):
        raise ReportShortError('That point is not in the report.')
    return run, rep, it


def items(run_id):
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'])
    return [{'id': f'{si}.{ii}', 'tag': it.get('tag') or '', 'headline': it.get('headline') or '', 't': it.get('t') or ''}
            for si, s in enumerate(rep.get('sections') or []) for ii, it in enumerate(s.get('items') or [])]


LANGS = ('English', 'Malayalam')


def _scripts(run_id):
    return db.get_setting(f'rs:{run_id}') or {}


def native(run):
    return (run.get('usage') or {}).get('language') or 'English'


def _lang(run, lang):
    return lang if lang in LANGS else native(run)


def _key(run, iid, lang):
    # The report's own language keeps the bare point id (scripts saved before there were two languages).
    return str(iid) if lang == native(run) else f'{iid}|{lang}'


def _translate(sc, lang):
    raw = shorts._ask(f'Translate this fact-check card into {lang} for a narrator to read aloud on a YouTube Short for a Kerala '
                      'audience. Natural spoken language in the speakers\' own usage; keep names, numbers and the verdict exact; '
                      'common English technical terms may stay in English. No timestamps. '
                      f'Respond ONLY with JSON {{"heading":"...","body":"..."}}.\n\nHeading: {sc["heading"]}\n\nBody: {sc["body"]}', 0.3)
    h, b = ' '.join(str(raw.get('heading') or '').split()), ' '.join(str(raw.get('body') or '').split())
    if not b:
        raise ReportShortError(f'Gemini did not translate the point into {lang}.')
    return {'heading': h or sc['heading'], 'body': b}


def script(run_id, iid, lang=None, make=False):
    """{heading, body, lang}: what the analysis card shows and the voice reads, in either language. The report's own
    language starts from the point itself; the other is translated once by Gemini (only when `make`) and kept. An
    edit by hand is kept per language."""
    run, rep, it = report_item(run_id, iid)
    lang = _lang(run, lang)
    have = _scripts(run_id).get(_key(run, iid, lang))
    if have:
        return {**have, 'lang': lang}
    base = {'heading': _clean(it.get('headline')), 'body': _clean(it.get('text')), 'edited': False}
    if lang == native(run):
        return {**base, 'lang': lang}
    if not make:
        return {'heading': '', 'body': '', 'edited': False, 'lang': lang, 'untranslated': True}
    sc = {**_translate(base, lang), 'edited': False}
    _save(run_id, run, iid, lang, sc)
    return {**sc, 'lang': lang}


def _save(run_id, run, iid, lang, sc):
    s = _scripts(run_id)
    s[_key(run, iid, lang)] = {k: sc[k] for k in ('heading', 'body', 'edited')}
    db.set_setting(f'rs:{run_id}', s)


def set_script(run_id, iid, heading, body, lang=None, edited=True):
    run, _, _ = report_item(run_id, iid)
    lang = _lang(run, lang)
    sc = {'heading': ' '.join(str(heading or '').split())[:300], 'body': ' '.join(str(body or '').split())[:3000], 'edited': edited}
    _save(run_id, run, iid, lang, sc)
    return {**sc, 'lang': lang}


def _condense(body, language):
    raw = shorts._ask(f'Shorten this analysis to at most 75 words in {language}, keeping its verdict, its key facts and its '
                      f'tone; plain sentences for a narrator, no timestamps, no lists. Respond ONLY with JSON {{"text":"..."}}.\n\n{body}', 0.3)
    return ' '.join(str(raw.get('text') or '').split()) or body


def spoken(sc):
    h = sc['heading'].strip()
    if h and h[-1] not in '.!?:;।':
        h += '.'
    return ' '.join(x for x in (h, sc['body'].strip()) if x)


def voice(run_id, iid, opts=None, lang=None):
    """The point's voice-over in one language (made once per text/voice/pace). A long point is condensed first, and the
    condensed text is kept as the point's script so the card shows exactly what is read."""
    opts = opts or defaults()
    sc = script(run_id, iid, lang, make=True)
    if not sc.get('edited') and len(sc['body'].split()) > 85:
        sc = set_script(run_id, iid, sc['heading'], _condense(sc['body'], sc['lang']), sc['lang'], edited=False)
    v = tts.speak(spoken(sc), opts.get('voice'), opts.get('pace'))
    return {**v, 'heading': sc['heading'], 'body': sc['body'], 'lang': sc['lang'], 'nHeading': len(sc['heading'].split())}


# ── the library video and the plan ────────────────────────────────────────────

def _secs(v):
    return float(report_html._secs(v)) if v else None


def _thumb(vid, path, duration):
    try:
        db.update_video(vid, thumb=videos._thumb_from_file(path, duration))
    except Exception as e:
        log.info('thumbnail for report video %s failed: %s', vid, e)


def video_for(run):
    """The Videos library's copy of the report's video: the record's own download and transcript are reused, so
    nothing is fetched or transcribed again and the report's times line up exactly."""
    rec = db.get_record(run['record_id'])
    if not rec:
        raise ReportShortError('The report has lost its transcript record.')
    v = db.video_by_url(rec['url'])
    if not v:
        v, _ = db.add_video(rec['url'], 'report')
    src = MEDIA / rec['video'][len('/media/'):] if (rec.get('video') or '').startswith('/media/') else None
    if v['transcriptState'] != 'ready' and rec.get('lines'):
        db.update_video(v['id'], transcript={'lines': [{'t': l['t'], 'd': l.get('d'), 'text': l['text']} for l in rec['lines']],
                                             'langCode': rec.get('lang') or '', 'via': 'record', 'generated': False})
    if v['status'] in ('pending', 'failed') and src and src.exists():
        db.update_video(v['id'], video=rec['video'], title=v['title'] or rec['title'][:200], duration=rec['duration'] or 0,
                        status='ready', step='', error='')
        if not v.get('thumb'):
            _thumb(v['id'], src, rec['duration'])
    return db.get_video(v['id']), rec


def _span(t, te, rec, opts, duration):
    """A moment of the video with the padding either side. Without an end, it runs to the end of the record line it
    starts in, and on through the next lines until it has at least 4 s of speech (never more than 20 s)."""
    if te is None or te <= t:
        lines = rec.get('lines') or []
        i = max((k for k, l in enumerate(lines) if l['t'] <= t + 0.5), default=None)
        te = t + 6
        if i is not None:
            te = lines[i]['t'] + float(lines[i].get('d') or 4)
            while te - t < 4 and i + 1 < len(lines):
                i += 1
                te = lines[i]['t'] + float(lines[i].get('d') or 4)
        te = min(max(te, t + 3), t + 20)
    start = max(0.0, t - float(opts['padBefore']))
    end = te + float(opts['padAfter'])
    if duration:
        end = min(end, duration)
    return [round(start, 3), round(end, 3)]


def _contradiction(run, it):
    """The other moment a contradiction points to: the analysis's own pair (its `earlierT`) when the point matches
    one, else the furthest-away timestamp the point's text quotes. None when the point is not a contradiction."""
    if not re.search(r'CONTRADICT', it.get('tag') or '', re.I):
        return None
    t = _secs(it.get('t'))
    te = _secs(it.get('tEnd')) or t
    base = db.get_run(run['base_run']) if run.get('base_run') else None
    if base:
        try:
            cons = json.loads(base['result']).get('contradictions') or []
        except ValueError:
            cons = []
        near = [c for c in cons if _secs(c.get('t')) is not None and _secs(c.get('earlierT')) is not None
                and t - 30 <= _secs(c['t']) <= te + 30]
        if near:
            return _secs(min(near, key=lambda c: abs(_secs(c['t']) - t))['earlierT'])
    times = [_secs(x) for x in report_html.INLINE_TIME.findall(f'{it.get("headline") or ""} {it.get("text") or ""}')]
    far = [x for x in times if x < t - 20 or x > te + 20]
    return max(far, key=lambda x: abs(x - t)) if far else None


def segments(run, it, rec, opts, duration):
    """[{range, at}]: one moment for most points; for a contradiction, the earlier statement and then the later one,
    each labelled with its time."""
    t = _secs(it.get('t'))
    if t is None:
        raise ReportShortError('This point has no time in the video.')
    main = {'range': _span(t, _secs(it.get('tEnd')), rec, opts, duration), 'at': t}
    other = _contradiction(run, it)
    if other is None:
        return [{**main, 'at': None}]
    pair = sorted([main, {'range': _span(other, None, rec, opts, duration), 'at': other}], key=lambda x: x['at'])
    if pair[0]['range'][1] > pair[1]['range'][0]:
        return [{**main, 'at': None}]
    return pair


def _segs(p):
    return p.get('segments') or [{'range': p['range'], 'at': None}]


def find_plan(run_id, iid, lang):
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            if r.get('runId') == int(run_id) and r.get('itemId') == str(iid) and (r.get('lang') or r.get('language')) == lang:
                return v, p
    return None, None


def make(run_id, iid, force=False, lang=None):
    """The point as a short in one language, in the render queue. A point already made returns its short unless
    `force`; one taken out of the queue before it rendered goes back in."""
    run, rep, it = report_item(run_id, iid)
    lang = _lang(run, lang)
    v0, p0 = find_plan(run_id, iid, lang)
    if p0 and not force:
        if not p0.get('renders') and not p0.get('queue'):
            shorts.save_plan(v0['id'], p0['id'], queue={'state': 'waiting', 'error': '', 'at': time.time()})
            return db.get_video(v0['id']), shorts.get_plan(db.get_video(v0['id']), p0['id']), True
        return v0, p0, False
    opts = defaults()
    v, rec = video_for(run)
    segs = segments(run, it, rec, opts, v['duration'] or rec.get('duration') or 0)
    start, end = segs[0]['range'][0], segs[-1]['range'][1]
    if p0:
        for x in p0.get('renders') or []:
            if x['url'].startswith('/media/shorts/'):
                (MEDIA / x['url'][len('/media/'):]).unlink(missing_ok=True)
        db.update_video(v0['id'], plans=[p for p in db.get_video(v0['id'])['plans'] if p['id'] != p0['id']])
        v = db.get_video(v['id'])
    lines = ((db.get_video(v['id'], full=True).get('transcript') or {}).get('lines')) or []
    idx = [i for i, l in enumerate(lines) if start - 0.5 <= float(l['t']) < end] or [0]
    pid = int(time.time() * 1000)
    plan = {'id': pid, 'title': (_clean(it.get('headline')) or rep.get('title') or 'Report short')[:90], 'hook': '', 'idea': it.get('tag') or '',
            'span': [idx[0], idx[-1]], 'keep': [[idx[0], idx[-1]]], 'virality': shorts._clean_virality({}), 'sfx': [],
            'layout': shorts.default_layout((rec.get('lang') or ''), ''), 'renders': [], 'thumbPrompt': '', 'subs': {}, 'edited': True,
            'at': time.time(), 'length': round(sum(x['range'][1] - x['range'][0] for x in segs), 2), 'range': [start, end], 'segments': segs,
            'report': {'runId': int(run_id), 'itemId': str(iid), 'tag': it.get('tag') or '', 'speaker': it.get('speaker') or '',
                       'language': native(run), 'lang': lang, 'recordId': rec['id'], 'opts': opts},
            'queue': {'state': 'waiting', 'error': '', 'at': time.time()}}
    db.update_video(v['id'], plans=[plan] + db.get_video(v['id'])['plans'])
    return db.get_video(v['id']), plan, True


def status(run_id):
    out = []
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            if r.get('runId') == int(run_id):
                rr = (p.get('renders') or [None])[0]
                out.append({'itemId': r.get('itemId'), 'lang': r.get('lang') or r.get('language'), 'videoId': v['id'], 'planId': p['id'],
                            'state': (p.get('queue') or {}).get('state') or ('done' if rr else ''),
                            'error': (p.get('queue') or {}).get('error') or '', 'url': rr['url'] if rr else ''})
    return out


# ── the queue stages ──────────────────────────────────────────────────────────

def _stage_voice(v, pid, progress):
    p = shorts.get_plan(v, pid)
    r = p['report']
    progress('Writing the voice-over')
    vo = voice(r['runId'], r['itemId'], r.get('opts'), r.get('lang') or r.get('language'))
    shorts.save_plan(v['id'], pid, report={**r, 'voice': vo})


def _cached(lst, rng):
    return next((x for x in lst or [] if x.get('range') == rng), None)


def _stage_framing(v, pid, progress):
    p = shorts.get_plan(v, pid)
    track = p['report'].get('opts', {}).get('track', True)
    src = videos._file(v)
    vw, vh = shorts._dims(src)
    out = []
    for sg in _segs(p):
        rng = sg['range']
        have = _cached(p.get('tracks'), rng)
        if have and (have.get('path') or not track):
            out.append(have)
            continue
        path = []
        if track:
            progress('Finding the speaker')
            path = facetrack.track(src, rng[0], rng[1] - rng[0], vw, vh)
        out.append({'range': rng, 'path': path, 'noFace': track and not path})
    shorts.save_plan(v['id'], pid, tracks=out)


def _clip_lines(v, pid, rng):
    work = DATA / 'work' / f'rsubs-{v["id"]}-{pid}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        clip = work / 'clip.m4a'
        subprocess.run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{rng[0]:.3f}', '-t', f'{rng[1] - rng[0]:.3f}', '-i', str(videos._file(v)),
                        '-vn', '-ac', '1', '-c:a', 'aac', '-b:a', '96k', str(clip)], check=True, capture_output=True, creationflags=NO_WINDOW)
        tr = analysis.gemini_transcribe(clip)
        return [{'t': round(float(l['t']) + rng[0], 3), 'd': l.get('d'), 'text': l['text']} for l in tr.get('lines') or [] if l.get('text')], ''
    except Exception as e:
        log.info('clip transcript failed for video %s short %s: %s', v['id'], pid, e)
        return [], str(e)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _stage_subs(v, pid, progress):
    """Each clip's own transcript for its subtitles: the record's lines can drift or skip a stretch of speech, a fresh
    listen to just these seconds does not. Falls back to the record's lines if Gemini fails."""
    p = shorts.get_plan(v, pid)
    out = []
    for sg in _segs(p):
        have = _cached(p.get('clipSubsList'), sg['range'])
        if have:
            out.append(have)
            continue
        progress('Transcribing the clip for its subtitles')
        lines, err = _clip_lines(v, pid, sg['range'])
        out.append({'range': sg['range'], 'lines': lines, 'error': err})
    shorts.save_plan(v['id'], pid, clipSubsList=out)


async def work(vid, pid):
    """One report short through its stages: voice → framing → rendering → done (or failed, with the reason)."""
    v = db.get_video(vid)
    if v['status'] != 'ready':
        if v['status'] == 'failed':
            shorts.set_queue(vid, pid, 'failed', f'The video download failed: {v["error"]}')
        else:
            await asyncio.sleep(3)
        await videos.publish(vid)
        return
    for state, kind, fn in (('voice', 'voice', _stage_voice), ('subtitles', 'subtitles', _stage_subs), ('framing', 'framing', _stage_framing),
                            ('rendering', 'reportrender', render)):
        shorts.set_queue(vid, pid, state)
        err = await shorts.run(db.get_video(vid), kind, fn, pid)
        if err and not err.startswith('Already rendered'):
            shorts.set_queue(vid, pid, 'failed', f'{shorts.LABELS[kind]}: {err}')
            await videos.publish(vid)
            return
    shorts.set_queue(vid, pid, 'done')
    await videos.publish(vid)


# ── render ────────────────────────────────────────────────────────────────────

def _has_audio(path):
    out = subprocess.run([tool('ffprobe'), '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    return bool(out.stdout.strip())


def _seconds(path):
    return analysis._media_seconds(path) or tts._duration(path)


def _ass_head(styles):
    return ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {W}', f'PlayResY: {H}', 'WrapStyle: 2', 'ScaledBorderAndShadow: yes', '',
            '[V4+ Styles]',
            'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, '
            'StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
            *styles, '', '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']


def _style(name, font, size, prim, sec, outc, back, border, outline, shadow, align=5):
    fam, bold = shorts._font_name(font)
    return f'Style: {name},{fam},{size},{prim},{sec},{outc},{back},{-1 if bold else 0},0,0,0,100,100,0,0,{border},{outline},{shadow},{align},60,60,0,1'


SUB_FONT = 'NotoSansMalayalam-Bold'
HEAD_FONT = 'NotoSansMalayalam-Bold'
BODY_FONT = 'NotoSansMalayalam_Condensed-Regular'
C = shorts._ass_color


def _phrases(text, t0, t1, size, most=4, width=920):
    """shorts.phrases, but a phrase also ends before it would run wider than the frame (long Malayalam words)."""
    from PIL import ImageFont
    f = shorts._font_file(SUB_FONT)
    face = ImageFont.truetype(str(f), size) if f else None
    ws = text.split()
    if not ws or t1 <= t0:
        return []
    groups, cur = [], []
    for w in ws:
        if cur and (len(cur) >= most or (face and face.getlength(' '.join(cur + [w])) > width)):
            groups.append(cur)
            cur = []
        cur.append(w)
    groups.append(cur)
    total = sum(len(w) + 1 for w in ws)
    out, t = [], t0
    for g in groups:
        d = (t1 - t0) * sum(len(w) + 1 for w in g) / total
        out.append((t, t + d, g))
        t += d
    return out


def seg_ass(path, rec_lines, start, end, opts, stamp=''):
    """The clip's subtitles: the record's lines inside the range, a few words at a time, the spoken word lit. With
    `stamp`, the moment's time in the video sits in a box just above them for the whole clip."""
    size, y = int(opts['subSize']), float(opts['subY'])
    rows = _ass_head([_style('Sub', SUB_FONT, size, C(opts['highlight']), C('#FFFFFF'), C('#000000'), '&H80000000', 1, max(3, round(size * 0.08)), 1),
                      _style('Stamp', HEAD_FONT, 42, C('#FFFFFF'), C('#FFFFFF'), C('#000000', 0x40), C('#000000', 0x40), 3, 12, 0)])
    pos = f'{{\\pos({W // 2},{int(y * H)})}}'
    if stamp:
        rows.append(f'Dialogue: 1,{shorts._ass_time(0)},{shorts._ass_time(end - start)},Stamp,,0,0,0,,'
                    f'{{\\pos({W // 2},{int(y * H - size * 1.6)})}}{shorts._esc(stamp)}')
    for i, l in enumerate(rec_lines):
        t0 = float(l['t'])
        t1 = t0 + float(l.get('d') or 3)
        if i + 1 < len(rec_lines):
            t1 = min(t1, float(rec_lines[i + 1]['t'])) if float(rec_lines[i + 1]['t']) > t0 else t1
        a, b = max(t0, start), min(t1, end)
        if b - a < 0.2:
            continue
        for p0, p1, words in _phrases(l['text'], a - start, b - start, size):
            n = sum(len(w) + 1 for w in words)
            body = ' '.join(f'{{\\k{max(1, round((p1 - p0) * 100 * (len(w) + 1) / n))}}}{shorts._esc(w)}' for w in words)
            rows.append(f'Dialogue: 0,{shorts._ass_time(p0)},{shorts._ass_time(p1)},Sub,,0,0,0,,{pos}{body}')
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def _wrap(words, font, size, width):
    from PIL import ImageFont
    f = shorts._font_file(font)
    face = ImageFont.truetype(str(f), size) if f else None
    lines, cur = [], []
    for i, w in enumerate(words):
        trial = ' '.join(x for _, x in cur + [(i, w)])
        if cur and face and face.getlength(trial) > width:
            lines.append(cur)
            cur = []
        cur.append((i, w))
    if cur:
        lines.append(cur)
    return lines


def _ms(x):
    return max(0, int(round(x * 1000)))


def _lit(words, times, a, cols):
    """Each word coloured by where it stands at time a, with instant colour changes when it is spoken (times are on
    the card's clock, the tags on the event's)."""
    upcoming, now, said = cols
    out = []
    for i, w in words:
        s, e = times[i]
        if e <= a:
            tag = f'\\1c{said}'
        elif s <= a:
            tag = f'\\1c{now}\\t({_ms(e - a)},{_ms(e - a) + 1},\\1c{said})'
        else:
            tag = f'\\1c{upcoming}\\t({_ms(s - a)},{_ms(s - a) + 1},\\1c{now})\\t({_ms(e - a)},{_ms(e - a) + 1},\\1c{said})'
        out.append(f'{{{tag}}}{shorts._esc(w)}')
    return ' '.join(out)


def card_ass(path, vo, tag, speaker, dur, opts):
    """The analysis: verdict badge, the headline in bold and the body in condensed type, every word lit as the voice
    reaches it, the body scrolling smoothly to keep the spoken line in view."""
    words = [w['w'] for w in vo['words']]
    times = [(w['s'] + LEAD, w['e'] + LEAD) for w in vo['words']]
    nh = vo.get('nHeading', 0)
    hl = C(opts['highlight'])
    accent = report_html._color(tag).lstrip('#')
    acc = C('#' + accent)
    rows = _ass_head([
        _style('Badge', HEAD_FONT, 40, C('#FFFFFF'), C('#FFFFFF'), acc, acc, 3, 14, 0),
        _style('Who', BODY_FONT, 40, C('#CBD5E1'), C('#CBD5E1'), C('#000000'), '&H80000000', 1, 0, 0),
        _style('Head', HEAD_FONT, 70, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 2, 2),
        _style('Body', BODY_FONT, 56, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 1, 1),
        _style('Bar', HEAD_FONT, 10, acc, acc, acc, acc, 1, 0, 0, 7),
    ])
    end = shorts._ass_time(dur)
    y = 250
    if tag:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Badge,,0,0,0,,{{\\pos({W // 2},{y})\\fad(250,0)}}{shorts._esc(tag.upper())}')
        y += 80
    if speaker:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Who,,0,0,0,,{{\\pos({W // 2},{y})\\fad(250,0)}}{shorts._esc(speaker)}')
        y += 60
    head_lh, body_lh, width = 88, 80, 930
    cols = (C('#FFFFFF'), hl, C('#FFFFFF'))
    y += 30
    for line in _wrap(words[:nh], HEAD_FONT, 70, width):
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Head,,0,0,0,,{{\\pos({W // 2},{y + head_lh // 2})\\fad(250,0)}}{_lit(line, times, 0, cols)}')
        y += head_lh
    rows.append(f'Dialogue: 1,0:00:00.00,{end},Bar,,0,0,0,,{{\\pos({W // 2 - 70},{y + 22})\\p1\\fad(250,0)}}m 0 0 l 140 0 140 8 0 8{{\\p0}}')
    top, bottom = y + 40, 1820
    view = bottom - top
    body = [[(i + nh, w) for i, w in line] for line in _wrap(words[nh:], BODY_FONT, 56, width)]
    if not body:
        path.write_text('\n'.join(rows) + '\n', encoding='utf-8')
        return
    fade = body_lh * 1.2
    first = top + fade                    # the first line starts fully visible, below the top fade
    max_off = max(0.0, first + (len(body) - 1) * body_lh - (bottom - fade))   # the last line ends fully visible
    focus = top + view * 0.32
    keys = [(0.0, 0.0)]
    for k, line in enumerate(body[1:], 1):
        at = max(keys[-1][0] + 0.05, times[line[0][0]][0] - 0.3)
        keys.append((at, max(0.0, min(max_off, first + k * body_lh - focus))))
    keys.append((max(dur, keys[-1][0] + 0.05), keys[-1][1]))
    body_cols = (C('#94A3B8'), hl, C('#FFFFFF'))

    def alpha(yc):
        d = min(yc - top, bottom - yc)
        return 0 if d >= fade else 255 if d <= 0 else int(255 * (1 - d / fade))

    for (a, oa), (b, ob) in zip(keys, keys[1:]):
        for k, line in enumerate(body):
            ya = first + k * body_lh - oa
            yb = first + k * body_lh - ob
            if max(ya, yb) < top - body_lh or min(ya, yb) > bottom + body_lh:
                continue
            fx = f'\\an5\\move({W // 2},{ya:.0f},{W // 2},{yb:.0f})\\clip(0,{top},{W},{bottom})\\alpha&H{alpha(ya):02X}&\\t(\\alpha&H{alpha(yb):02X}&)'
            if a == 0:
                fx += '\\fad(300,0)'
            rows.append(f'Dialogue: 0,{shorts._ass_time(a)},{shorts._ass_time(b)},Body,,0,0,0,,{{{fx}}}{_lit(line, times, a, body_cols)}')
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def title_ass(path, tag, heading, dur, opts):
    """The blackout between a contradiction's two moments: its verdict badge and its title, fading in and out."""
    acc = C(report_html._color(tag))
    rows = _ass_head([_style('Badge', HEAD_FONT, 44, C('#FFFFFF'), C('#FFFFFF'), acc, acc, 3, 14, 0),
                      _style('Head', HEAD_FONT, 72, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 2, 2)])
    lines = _wrap(heading.split(), HEAD_FONT, 72, 930)
    lh = 92
    y = H // 2 - (len(lines) * lh) // 2 + 40
    end = shorts._ass_time(dur)
    fx = f'\\fad(300,300)'
    if tag:
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Badge,,0,0,0,,{{\\pos({W // 2},{y - 90}){fx}}}{shorts._esc(tag.upper())}')
    for line in lines:
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Head,,0,0,0,,{{\\pos({W // 2},{y + lh // 2}){fx}}}{shorts._esc(" ".join(w for _, w in line))}')
        y += lh
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def _fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')).hexdigest()


def _stat(p):
    return [str(p), p.stat().st_size, int(p.stat().st_mtime)] if p and p.exists() else None


TITLE_HOLD = 2.6    # the blackout carrying a contradiction's title
GAP_HOLD = 0.8      # the plain blackout before the analysis


def render(v, pid, progress):
    """The short as a run of parts joined end to end: each moment of the video (tracked crop, subtitles, and for a
    contradiction its time), the blackouts between a contradiction's moments, the analysis card, the outro; the
    score runs under everything but the outro."""
    p = shorts.get_plan(v, pid)
    r = p['report']
    opts = {**DEFAULTS, **(r.get('opts') or {})}
    vo = r.get('voice')
    if not vo:
        raise ReportShortError('The voice-over is missing.')
    voice_f = MEDIA / vo['url'][len('/media/'):]
    segs = _segs(p)
    pair = len(segs) > 1
    rec = db.get_record(r['recordId']) or {}
    src = videos._file(v)
    if opts.get('fullRes'):
        try:
            src = shorts.full_source(v, progress)
        except Exception as e:
            log.info('full-resolution source unavailable for video %s, using the preview copy: %s', v['id'], e)
    vw, vh = shorts._dims(src)
    cw = shorts._even(min(vw, vh * 9 / 16))
    ch = shorts._even(min(vh, cw * 16 / 9))
    cy = int((vh - ch) / 2)
    paths = [((_cached(p.get('tracks'), sg['range']) or (p.get('track') if len(segs) == 1 else None) or {}).get('path') or []) for sg in segs]
    subs = [((_cached(p.get('clipSubsList'), sg['range']) or (p.get('clipSubs') if len(segs) == 1 else None) or {}).get('lines')
             or rec.get('lines') or []) for sg in segs]
    outro = asset('outros', opts.get('outro'))
    music = asset('music', opts.get('music'))
    card = LEAD + vo['dur'] + TAIL
    odur = _seconds(outro) if outro else 0.0
    clips = sum(sg['range'][1] - sg['range'][0] for sg in segs)
    holds = (TITLE_HOLD + GAP_HOLD) if pair else 0.0
    main = clips + holds + card
    total = main + odur
    if total > shorts.LIMIT:
        raise ReportShortError(f'This short would run {total:.0f} s: shorten the script or the range (a Short is under 3:00).')

    work = DATA / 'work' / f'rshort-{v["id"]}-{pid}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for stem in {SUB_FONT, HEAD_FONT, BODY_FONT}:
        f = shorts._font_file(stem)
        if f:
            shutil.copy2(f, work / f.name)
    for i, sg in enumerate(segs):
        seg_ass(work / f'seg{i}.ass', subs[i], sg['range'][0], sg['range'][1], opts,
                report_html._clock(sg['at']) if pair and sg.get('at') is not None else '')
    card_ass(work / 'card.ass', vo, r.get('tag') or '', r.get('speaker') or '', card, opts)
    if pair:
        title_ass(work / 'title.ass', r.get('tag') or '', vo.get('heading') or p['title'], TITLE_HOLD, opts)
    fp = _fingerprint({'src': _stat(src), 'segs': [sg['range'] for sg in segs], 'crop': [cw, ch], 'tracks': paths, 'voice': _stat(voice_f),
                       'ass': sorted((f.name, f.read_text(encoding='utf-8')) for f in work.glob('*.ass')),
                       'outro': _stat(outro), 'music': _stat(music), 'opts': opts, 'v': 2})
    same = next((x for x in p.get('renders') or [] if x.get('hash') == fp and (MEDIA / x['url'][len('/media/'):]).exists()), None)
    if same:
        shutil.rmtree(work, ignore_errors=True)
        raise ReportShortError(f'Already rendered exactly like this on {time.strftime("%d %b %H:%M", time.localtime(same["at"]))}.')

    progress('Rendering the report short')
    last = segs[-1]['range']
    still = work / 'last.png'
    subprocess.run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{max(0.0, last[1] - 0.08):.3f}', '-i', str(src), '-frames:v', '1', str(still)],
                   check=True, capture_output=True, creationflags=NO_WINDOW)
    norm = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    inputs, g, parts = [], [], []

    def add(*args):
        inputs.extend(args)
        return sum(1 for x in inputs if x == '-i') - 1

    def blackout(name, dur, ass=''):
        k = len(parts)
        g.append(f'color=c=black:s={W}x{H}:r=30:d={dur:.3f},format=yuv420p' + (f',ass=filename={ass}:fontsdir=.:shaping=complex' if ass else '') + f'[v{k}]')
        g.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f}[a{k}]')
        parts.append(name)

    for i, sg in enumerate(segs):
        s0, s1 = sg['range']
        sd = s1 - s0
        k = add('-ss', f'{s0:.3f}', '-t', f'{sd:.3f}', '-i', str(src))
        n = len(parts)
        g.append(f"[{k}:v]crop=w={cw}:h={ch}:x='{facetrack.crop_x_expr(paths[i], vw, cw)}':y={cy},scale={W}:{H},setsar=1,fps=30,format=yuv420p,"
                 f"ass=filename=seg{i}.ass:fontsdir=.:shaping=complex[v{n}]")
        g.append(f'[{k}:a]{norm},afade=t=in:d=0.12,afade=t=out:st={max(0.0, sd - 0.35):.3f}:d=0.35[a{n}]')
        parts.append(f'seg{i}')
        if pair:
            blackout('title' if i == 0 else 'gap', TITLE_HOLD if i == 0 else GAP_HOLD, 'title.ass' if i == 0 else '')
    k = add('-loop', '1', '-framerate', '30', '-t', f'{card:.3f}', '-i', str(still))
    kv = add('-i', str(voice_f))
    n = len(parts)
    g.append(f'[{k}:v]crop={cw}:{ch}:{int(facetrack.left_at(paths[-1], last[1] - last[0], vw, cw))}:{cy},scale={W}:{H},setsar=1,gblur=sigma=30,'
             f'eq=brightness=-0.30:saturation=0.7,fps=30,format=yuv420p,ass=filename=card.ass:fontsdir=.:shaping=complex,fade=t=in:d=0.3[v{n}]')
    g.append(f'[{kv}:a]{norm},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={card:.3f},atrim=duration={card:.3f}[a{n}]')
    parts.append('card')
    if outro:
        k = add('-i', str(outro))
        n = len(parts)
        g.append(f'[{k}:v]split[ob][of];[ob]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,'
                 f'eq=brightness=-0.15[obg];[of]scale={W}:{H}:force_original_aspect_ratio=decrease[ofg];'
                 f'[obg][ofg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p[v{n}]')
        g.append(f'[{k}:a]{norm},apad=whole_dur={odur:.3f},atrim=duration={odur:.3f}[a{n}]' if _has_audio(outro)
                 else f'anullsrc=r=48000:cl=stereo,atrim=duration={odur:.3f}[a{n}]')
        parts.append('outro')
    g.append(''.join(f'[v{i}][a{i}]' for i in range(len(parts))) + f'concat=n={len(parts)}:v=1:a=1[vc][ac]')
    amap = '[ac]'
    if music:
        k = add('-stream_loop', '-1', '-i', str(music))
        mdur = main + (odur if opts.get('musicUnderOutro') else 0)
        g.append(f'[{k}:a]{norm},atrim=duration={mdur:.3f},volume={float(opts["musicGain"]):.1f}dB,afade=t=in:d=0.8,'
                 f'afade=t=out:st={max(0.0, mdur - 1.5):.3f}:d=1.5,apad=whole_dur={total:.3f}[mus]')
        if opts.get('duck', True):
            g.append('[ac]asplit[am][asc];[mus][asc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[md];'
                     '[am][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        else:
            g.append('[ac][mus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        amap = '[aout]'
    (work / 'graph.txt').write_text(';\n'.join(g), encoding='utf-8')
    out_dir = MEDIA / 'shorts'
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f'v{v["id"]}-r{pid}-{int(time.time())}.mp4'
    full = bool(opts.get('fullRes'))
    subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', *inputs, '-/filter_complex', 'graph.txt',
                    '-map', '[vc]', '-map', amap, '-c:v', 'libx264', *(['-preset', 'medium', '-crf', '19'] if full else ['-preset', 'veryfast', '-crf', '21']),
                    '-pix_fmt', 'yuv420p', '-r', '30', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(out)],
                   check=True, capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
    shutil.rmtree(work, ignore_errors=True)
    p = shorts.get_plan(db.get_video(v['id']), pid)
    renders = [{'url': f'/media/shorts/{out.name}', 'length': round(total, 2), 'saved': '', 'at': time.time(), 'full': full,
                'source': f'{vw}x{vh}', 'hash': fp}] + (p.get('renders') or [])
    shorts.save_plan(v['id'], pid, renders=renders, length=round(total, 2))
