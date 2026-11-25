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

TIME_RE = re.compile(r'[\[(]?\b\d{1,2}:\d{2}(?::\d{2})?\b(?:\s*[–-]\s*\d{1,2}:\d{2}(?::\d{2})?)?[\])]?')


def _clean(s):
    s = TIME_RE.sub('', str(s or ''))
    s = re.sub(r'\(\s*\)|\[\s*\]', '', s)
    return ' '.join(s.split())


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


def _scripts(run_id):
    return db.get_setting(f'rs:{run_id}') or {}


def script(run_id, iid):
    """{heading, body}: what the analysis card shows and the voice reads. Edited by hand, else the point itself."""
    run, rep, it = report_item(run_id, iid)
    have = _scripts(run_id).get(str(iid))
    if have:
        return have
    return {'heading': _clean(it.get('headline')), 'body': _clean(it.get('text')), 'edited': False}


def set_script(run_id, iid, heading, body):
    report_item(run_id, iid)
    s = _scripts(run_id)
    s[str(iid)] = {'heading': ' '.join(str(heading or '').split())[:300], 'body': ' '.join(str(body or '').split())[:3000], 'edited': True}
    db.set_setting(f'rs:{run_id}', s)
    return s[str(iid)]


def _condense(body, language):
    raw = shorts._ask(f'Shorten this analysis to at most 75 words in {language}, keeping its verdict, its key facts and its '
                      f'tone; plain sentences for a narrator, no timestamps, no lists. Respond ONLY with JSON {{"text":"..."}}.\n\n{body}', 0.3)
    return ' '.join(str(raw.get('text') or '').split()) or body


def spoken(sc):
    h = sc['heading'].strip()
    if h and h[-1] not in '.!?:;।':
        h += '.'
    return ' '.join(x for x in (h, sc['body'].strip()) if x)


def voice(run_id, iid, opts=None):
    """The point's voice-over (made once per text/voice/pace). A long point is condensed first, and the condensed
    text is kept as the point's script so the card shows exactly what is read."""
    opts = opts or defaults()
    run, _, _ = report_item(run_id, iid)
    sc = script(run_id, iid)
    if not sc.get('edited') and len(sc['body'].split()) > 85:
        sc = set_script(run_id, iid, sc['heading'], _condense(sc['body'], (run.get('usage') or {}).get('language') or 'English'))
    v = tts.speak(spoken(sc), opts.get('voice'), opts.get('pace'))
    return {**v, 'heading': sc['heading'], 'body': sc['body'], 'nHeading': len(sc['heading'].split())}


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


def _range(it, rec, opts, duration):
    t = _secs(it.get('t'))
    if t is None:
        raise ReportShortError('This point has no time in the video.')
    te = _secs(it.get('tEnd'))
    if te is None or te <= t:
        lines = rec.get('lines') or []
        line = max((l for l in lines if l['t'] <= t + 0.5), key=lambda l: l['t'], default=None)
        te = (line['t'] + float(line.get('d') or 4)) if line else t + 6
        te = max(te, t + 3)
    start = max(0.0, t - float(opts['padBefore']))
    end = te + float(opts['padAfter'])
    if duration:
        end = min(end, duration)
    return round(start, 3), round(end, 3)


def find_plan(run_id, iid):
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            if r.get('runId') == int(run_id) and r.get('itemId') == str(iid):
                return v, p
    return None, None


def make(run_id, iid, force=False):
    """The point as a short in the render queue. A point already made returns its short unless `force`."""
    v0, p0 = find_plan(run_id, iid)
    if p0 and not force:
        return v0, p0, False
    run, rep, it = report_item(run_id, iid)
    opts = defaults()
    v, rec = video_for(run)
    start, end = _range(it, rec, opts, v['duration'] or rec.get('duration') or 0)
    if p0:
        for x in p0.get('renders') or []:
            if x['url'].startswith('/media/shorts/'):
                (MEDIA / x['url'][len('/media/'):]).unlink(missing_ok=True)
        db.update_video(v0['id'], plans=[p for p in db.get_video(v0['id'])['plans'] if p['id'] != p0['id']])
        v = db.get_video(v['id'])
    lines = ((db.get_video(v['id'], full=True).get('transcript') or {}).get('lines')) or []
    idx = [i for i, l in enumerate(lines) if start - 0.5 <= float(l['t']) < end] or [0]
    lang = (run.get('usage') or {}).get('language') or 'English'
    pid = int(time.time() * 1000)
    plan = {'id': pid, 'title': (_clean(it.get('headline')) or rep.get('title') or 'Report short')[:90], 'hook': '', 'idea': it.get('tag') or '',
            'span': [idx[0], idx[-1]], 'keep': [[idx[0], idx[-1]]], 'virality': shorts._clean_virality({}), 'sfx': [],
            'layout': shorts.default_layout((rec.get('lang') or ''), ''), 'renders': [], 'thumbPrompt': '', 'subs': {}, 'edited': True,
            'at': time.time(), 'length': round(end - start, 2), 'range': [start, end],
            'report': {'runId': int(run_id), 'itemId': str(iid), 'tag': it.get('tag') or '', 'speaker': it.get('speaker') or '',
                       'language': lang, 'recordId': rec['id'], 'opts': opts},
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
                out.append({'itemId': r.get('itemId'), 'videoId': v['id'], 'planId': p['id'],
                            'state': (p.get('queue') or {}).get('state') or ('done' if rr else ''),
                            'error': (p.get('queue') or {}).get('error') or '', 'url': rr['url'] if rr else ''})
    return out


# ── the queue stages ──────────────────────────────────────────────────────────

def _stage_voice(v, pid, progress):
    p = shorts.get_plan(v, pid)
    r = p['report']
    progress('Writing the voice-over')
    vo = voice(r['runId'], r['itemId'], r.get('opts'))
    shorts.save_plan(v['id'], pid, report={**r, 'voice': vo})


def _stage_framing(v, pid, progress):
    p = shorts.get_plan(v, pid)
    start, end = p['range']
    if not p['report'].get('opts', {}).get('track', True):
        shorts.save_plan(v['id'], pid, track={'range': [start, end], 'path': []})
        return
    if (p.get('track') or {}).get('range') == [start, end]:
        return
    progress('Finding the speaker')
    src = videos._file(v)
    vw, vh = shorts._dims(src)
    path = facetrack.track(src, start, end - start, vw, vh)
    shorts.save_plan(v['id'], pid, track={'range': [start, end], 'path': path, 'noFace': not path})


def _stage_subs(v, pid, progress):
    """The clip's own transcript for its subtitles: the record's lines can drift or skip a stretch of speech, a fresh
    listen to just these seconds does not. Falls back to the record's lines if Gemini fails."""
    p = shorts.get_plan(v, pid)
    start, end = p['range']
    if (p.get('clipSubs') or {}).get('range') == [start, end]:
        return
    progress('Transcribing the clip for its subtitles')
    work = DATA / 'work' / f'rsubs-{v["id"]}-{pid}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    lines, err = [], ''
    try:
        clip = work / 'clip.m4a'
        subprocess.run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{start:.3f}', '-t', f'{end - start:.3f}', '-i', str(videos._file(v)),
                        '-vn', '-ac', '1', '-c:a', 'aac', '-b:a', '96k', str(clip)], check=True, capture_output=True, creationflags=NO_WINDOW)
        tr = analysis.gemini_transcribe(clip)
        lines = [{'t': round(float(l['t']) + start, 3), 'd': l.get('d'), 'text': l['text']} for l in tr.get('lines') or [] if l.get('text')]
    except Exception as e:
        err = str(e)[:300]
        log.info('clip transcript failed for video %s short %s: %s', v['id'], pid, e)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    shorts.save_plan(v['id'], pid, clipSubs={'range': [start, end], 'lines': lines, 'error': err})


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


def seg_ass(path, rec_lines, start, end, opts):
    """The clip's subtitles: the record's lines inside the range, a few words at a time, the spoken word lit."""
    size, y = int(opts['subSize']), float(opts['subY'])
    rows = _ass_head([_style('Sub', SUB_FONT, size, C(opts['highlight']), C('#FFFFFF'), C('#000000'), '&H80000000', 1, max(3, round(size * 0.08)), 1)])
    pos = f'{{\\pos({W // 2},{int(y * H)})}}'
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


def _fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')).hexdigest()


def _stat(p):
    return [str(p), p.stat().st_size, int(p.stat().st_mtime)] if p and p.exists() else None


def render(v, pid, progress):
    p = shorts.get_plan(v, pid)
    r = p['report']
    opts = {**DEFAULTS, **(r.get('opts') or {})}
    vo = r.get('voice')
    if not vo:
        raise ReportShortError('The voice-over is missing.')
    voice_f = MEDIA / vo['url'][len('/media/'):]
    start, end = p['range']
    sd = end - start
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
    path = (p.get('track') or {}).get('path') or []
    outro = asset('outros', opts.get('outro'))
    music = asset('music', opts.get('music'))
    card = LEAD + vo['dur'] + TAIL
    odur = _seconds(outro) if outro else 0.0
    total = sd + card + odur
    if total > shorts.LIMIT:
        raise ReportShortError(f'This short would run {total:.0f} s: shorten the script or the range (a Short is under 3:00).')

    work = DATA / 'work' / f'rshort-{v["id"]}-{pid}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for stem in {SUB_FONT, HEAD_FONT, BODY_FONT}:
        f = shorts._font_file(stem)
        if f:
            shutil.copy2(f, work / f.name)
    seg_ass(work / 'seg.ass', (p.get('clipSubs') or {}).get('lines') or rec.get('lines') or [], start, end, opts)
    card_ass(work / 'card.ass', vo, r.get('tag') or '', r.get('speaker') or '', card, opts)
    fp = _fingerprint({'src': _stat(src), 'range': [start, end], 'crop': [cw, ch], 'track': path, 'voice': _stat(voice_f),
                       'seg': (work / 'seg.ass').read_text(encoding='utf-8'), 'card': (work / 'card.ass').read_text(encoding='utf-8'),
                       'outro': _stat(outro), 'music': _stat(music), 'opts': opts, 'v': 1})
    same = next((x for x in p.get('renders') or [] if x.get('hash') == fp and (MEDIA / x['url'][len('/media/'):]).exists()), None)
    if same:
        shutil.rmtree(work, ignore_errors=True)
        raise ReportShortError(f'Already rendered exactly like this on {time.strftime("%d %b %H:%M", time.localtime(same["at"]))}.')

    progress('Rendering the report short')
    still = work / 'last.png'
    subprocess.run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{max(0.0, end - 0.08):.3f}', '-i', str(src), '-frames:v', '1', str(still)],
                   check=True, capture_output=True, creationflags=NO_WINDOW)
    x_expr = facetrack.crop_x_expr(path, vw, cw)
    x_end = int(facetrack.left_at(path, sd, vw, cw))
    norm = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    inputs = ['-ss', f'{start:.3f}', '-t', f'{sd:.3f}', '-i', str(src),
              '-loop', '1', '-framerate', '30', '-t', f'{card:.3f}', '-i', str(still),
              '-i', str(voice_f)]
    g = [f"[0:v]crop=w={cw}:h={ch}:x='{x_expr}':y={cy},scale={W}:{H},setsar=1,fps=30,format=yuv420p,"
         f"ass=filename=seg.ass:fontsdir=.:shaping=complex[v0]",
         f'[0:a]{norm},afade=t=in:d=0.12,afade=t=out:st={max(0.0, sd - 0.35):.3f}:d=0.35[a0]',
         f'[1:v]crop={cw}:{ch}:{x_end}:{cy},scale={W}:{H},setsar=1,gblur=sigma=30,eq=brightness=-0.30:saturation=0.7,'
         f'fps=30,format=yuv420p,ass=filename=card.ass:fontsdir=.:shaping=complex,fade=t=in:d=0.3[v1]',
         f'[2:a]{norm},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={card:.3f},atrim=duration={card:.3f}[a1]']
    n = 2
    if outro:
        inputs += ['-i', str(outro)]
        k = sum(1 for x in inputs if x == '-i') - 1
        g.append(f'[{k}:v]split[ob][of];[ob]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,'
                 f'eq=brightness=-0.15[obg];[of]scale={W}:{H}:force_original_aspect_ratio=decrease[ofg];'
                 f'[obg][ofg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p[v2]')
        g.append(f'[{k}:a]{norm},apad=whole_dur={odur:.3f},atrim=duration={odur:.3f}[a2]' if _has_audio(outro)
                 else f'anullsrc=r=48000:cl=stereo,atrim=duration={odur:.3f}[a2]')
        n = 3
    g.append(''.join(f'[v{i}][a{i}]' for i in range(n)) + f'concat=n={n}:v=1:a=1[vc][ac]')
    amap = '[ac]'
    if music:
        inputs += ['-stream_loop', '-1', '-i', str(music)]
        k = sum(1 for x in inputs if x == '-i') - 1
        mdur = sd + card + (odur if opts.get('musicUnderOutro') else 0)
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
