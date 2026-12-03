"""Every video SlideBook rendered, as a record that outlives its project (2026-12-02, BUG-2097). Deleting a project
removes its assets; the record keeps the title, the series and episode, the YouTube / Instagram ids, the report it
came from, and its own copy of each thumbnail with the picture under the words, so a thumbnail, a title or an episode
number can still be changed — and sent to YouTube — long after the project is gone. The thumbnail is never in the
video itself, which is what makes that possible."""
import base64, io, json, logging, re, shutil, time
from pathlib import Path

import db
from paths import MEDIA, REPORTS_REPO

log = logging.getLogger('slidebook.made')
MADE = MEDIA / 'made'
ASPECTS = ('9:16', '16:9')
SIZE = {'9:16': (1080, 1920), '16:9': (1920, 1080)}
TAG = {'9:16': 'v', '16:9': 'h'}


class MadeError(Exception):
    pass


def _rs():
    import report_shorts
    return report_shorts


def _file(url):
    f = MEDIA / url[len('/media/'):] if str(url or '').startswith('/media/') else None
    return f if f and f.is_file() else None


def _url(f):
    return '/media/' + Path(f).resolve().relative_to(MEDIA.resolve()).as_posix()


def _report(run_id):
    """(title, folder name in K-Ai-Repo/reports) of a report; '' for what cannot be read any more."""
    run = db.get_run(int(run_id)) if run_id else None
    if not run:
        return '', ''
    try:
        title = (json.loads(run['result']) or {}).get('title') or ''
    except (ValueError, TypeError, AttributeError):
        title = ''
    try:
        folder = _rs().project_dir(run_id).parent.name
    except Exception:
        folder = ''
    return title, folder


def _base_of(r, url, aspect):
    """The picture under the words of the thumbnail at `url` → (file, words, style, baked). `baked`: the words are part
    of the picture (an uploaded finished image, or a drawing from before the layers), so new words go on top."""
    rs = _rs()
    f = rs._media(url)
    if not f or not f.exists():
        return None, '', '', False
    s0 = re.sub(r'-ep\d+$', '', f.stem)
    lay = rs._layers(s0)
    if lay.get('base') and (rs.THUMBS / lay['base']).is_file():
        return rs.THUMBS / lay['base'], lay.get('text') or '', lay.get('style') or '', False
    ser = r.get('series') or {}
    pic = rs._media(ser.get('picture') or '')
    if ser.get('id') and s0.startswith(f'series-{ser["id"]}-base') and pic and pic.exists():
        return pic, ser.get('title') or '', '', False
    plain = rs.THUMBS / f'{s0}.jpg'
    return (plain if plain.is_file() else f), '', '', True


def _keep_base(mid, aspect, src, cover=True):
    """The picture saved as the record's own base for `aspect`, cut (or fitted) to the shape."""
    from PIL import Image
    rs = _rs()
    MADE.mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert('RGB') if not isinstance(src, Image.Image) else src
    w, h = SIZE[aspect]
    im = rs._cover(im, w, h) if cover else rs._fit(im, w, h)
    out = MADE / f'{mid}-{TAG[aspect]}-base-{time.time_ns()}.png'
    im.save(out)
    return out


def _copy(mid, aspect, src):
    MADE.mkdir(parents=True, exist_ok=True)
    out = MADE / f'{mid}-{TAG[aspect]}-{time.time_ns()}.jpg'
    shutil.copy2(src, out)
    return out


def _drop(*urls):
    for u in urls:
        f = _file(u)
        if f and MADE.resolve() in f.resolve().parents:
            f.unlink(missing_ok=True)


def sync(v, p):
    """The record of one rendered short brought up to date from its plan (made when there is none). The plan is the
    truth while it exists; a thumbnail is copied only when the plan's picture changed."""
    rs = _rs()
    r = p.get('report') or {}
    rr = (p.get('renders') or [None])[0]
    if not r.get('runId') or not rr:
        return None
    m = db.made_for(v['id'], p['id']) or db.add_made(v['id'], p['id'], r['runId'], float(rr.get('at') or time.time()))
    title, folder = _report(r['runId'])
    rec = db.get_record(r['recordId'], full=False) if r.get('recordId') else None
    pub, ig, ser = r.get('publish') or {}, r.get('instagram') or {}, r.get('series') or {}
    sent = pub.get('uploaded') or {}
    data = {**m,
            'sid': r.get('sid'), 'recordId': r.get('recordId'), 'lang': r.get('lang') or r.get('language') or '',
            'reportTitle': title or m.get('reportTitle') or '', 'reportFolder': folder or m.get('reportFolder') or '',
            'sourceUrl': (rec or {}).get('url') or v.get('url') or m.get('sourceUrl') or '',
            'sourceTitle': v.get('title') or m.get('sourceTitle') or '',
            'points': len(r.get('itemIds') or [r.get('itemId')]), 'length': float(rr.get('length') or 0), 'renderedAt': rr.get('at'),
            'renders': len(p.get('renders') or []),
            'title': ((r.get('package') or {}).get('title') or p.get('title') or '').strip(),
            'series': {'id': ser['id'], 'title': ser.get('title') or '', 'n': ser.get('n'), 'of': ser.get('of')} if ser.get('id') else None}
    if pub.get('videoId'):
        data['youtube'] = {**(m.get('youtube') or {}), 'videoId': pub['videoId'], 'privacy': pub.get('privacy') or '',
                           'state': pub.get('state') or '', 'description': sent.get('description') or (m.get('youtube') or {}).get('description') or '',
                           'tags': sent.get('tags') or (m.get('youtube') or {}).get('tags') or [],
                           'sentTitle': sent.get('title') or (m.get('youtube') or {}).get('sentTitle') or '',
                           'sentSrc': sent.get('thumb') or (m.get('youtube') or {}).get('sentSrc') or ''}
    elif m.get('youtube') and not pub:
        data['youtube'] = None   # deleted on YouTube (publish_status forgets it) or replaced
    if ig.get('mediaId'):
        data['instagram'] = {'mediaId': ig['mediaId'], 'permalink': ig.get('permalink') or ''}
    thumbs = dict(m.get('thumbs') or {})
    for aspect, shape in (('9:16', 'vertical'), ('16:9', 'landscape')):
        url = rs._shapes(r)[shape]
        f = rs._media(url) if url else None
        t = thumbs.get(aspect) or {}
        if not f or not f.exists():
            continue
        at = f.stat().st_mtime
        if t.get('src') == url and float(t.get('srcAt') or 0) >= at and _file(t.get('url')):
            continue
        base, words, style, baked = _base_of(r, url, aspect)
        _drop(t.get('url'), t.get('base'))
        thumbs[aspect] = {'src': url, 'srcAt': at, 'url': _url(_copy(m['id'], aspect, f)),
                          'base': _url(_keep_base(m['id'], aspect, base)) if base else '', 'text': words, 'style': style, 'baked': baked}
    data['thumbs'] = thumbs
    return db.save_made(m['id'], data)


def snapshot(vid, pid):
    """The record brought up to date and marked gone, just before its plan is removed."""
    v = db.get_video(vid)
    p = next((x for x in (v or {}).get('plans') or [] if x['id'] == pid), None)
    if not v or not p:
        return
    try:
        m = sync(v, p)
    except Exception as e:
        log.warning('made record of short %s/%s could not be updated before deletion: %s', vid, pid, e)
        m = db.made_for(vid, pid)
    if m:
        db.save_made(m['id'], m, deleted_at=time.time())


def sync_all():
    live = set()
    for v in db.list_videos():
        for p in v.get('plans') or []:
            if (p.get('report') or {}).get('runId') and p.get('renders'):
                live.add((v['id'], p['id']))
                try:
                    sync(v, p)
                except Exception as e:
                    log.warning('made record of short %s/%s: %s', v['id'], p['id'], e)
    for m in db.list_made():
        if not m['deletedAt'] and (m['videoId'], m['planId']) not in live:
            db.save_made(m['id'], m, deleted_at=time.time())


YT_SHORT_MAX = 180.0   # a video already on YouTube at 3:00 or less IS a Short there (made before every video ran 10 min)


def _yt_aspect(m):
    """The shape YouTube shows: the vertical picture for a Short (up to 3:00), the landscape one for a longer video."""
    short = 0 < float(m.get('length') or 0) <= YT_SHORT_MAX
    th = m.get('thumbs') or {}
    first, other = ('9:16', '16:9') if short else ('16:9', '9:16')
    return first if (th.get(first) or {}).get('url') else other


def _brief(m):
    yt = m.get('youtube') or {}
    cur = (m.get('thumbs') or {}).get(_yt_aspect(m)) or {}
    out = {**m, 'live': not m['deletedAt']}
    if yt.get('videoId'):
        # The picture YouTube has is known by the file that was sent: the record's own copy, or the plan's thumbnail.
        now = {cur.get('url') or '', str(_file(cur.get('url')) or ''), str(_rs()._media(cur.get('src') or '') or '')} - {'', 'None'}
        was = {yt.get('sentThumb') or '', yt.get('sentSrc') or ''} - {''}
        out['youtube'] = {**yt, 'url': f'https://youtu.be/{yt["videoId"]}', 'thumbChanged': bool(now) and not (now & was),
                          'titleChanged': (yt.get('sentTitle') or '') != (m.get('title') or '')[:100]}
        out['youtube']['changed'] = out['youtube']['thumbChanged'] or out['youtube']['titleChanged']
    return out


def report_files(folder):
    d = REPORTS_REPO / 'reports' / folder if folder and re.fullmatch(r'[\w\-.]+', folder) else None
    return {k: f'/api/made/report/{folder}/{n}' for k, n in (('html', 'index.html'), ('pdf', 'report.pdf')) if d and (d / n).is_file()}


def listing():
    """Every record, grouped by the report it was made from, newest report first, with the count per report."""
    sync_all()
    groups = {}
    for m in db.list_made():
        g = groups.setdefault(m['runId'], {'runId': m['runId'], 'reportTitle': m.get('reportTitle') or '', 'reportFolder': m.get('reportFolder') or '',
                                           'sourceUrl': m.get('sourceUrl') or '', 'sourceTitle': m.get('sourceTitle') or '', 'videos': []})
        g['videos'].append(_brief(m))
    out = []
    for g in groups.values():
        g['videos'].sort(key=lambda x: ((x.get('series') or {}).get('id') or '', (x.get('series') or {}).get('n') or 0, x['madeAt']))
        out.append({**g, 'count': len(g['videos']), 'files': report_files(g['reportFolder']),
                    'latest': max(x['madeAt'] for x in g['videos'])})
    return sorted(out, key=lambda g: -g['latest'])


def _get(mid):
    m = db.get_made(int(mid))
    if not m:
        raise MadeError('No such video record.')
    return m


def _plan(m):
    """(video, plan) while the project still has this short, else (None, None)."""
    if m['deletedAt']:
        return None, None
    v = db.get_video(m['videoId'])
    p = next((x for x in (v or {}).get('plans') or [] if x['id'] == m['planId']), None)
    return (v, p) if p else (None, None)


def _compose(m, aspect):
    """The record's thumbnail for `aspect` made again from its base: the words laid on by code, "Ep n" stamped for a
    series episode. The plan, while it exists, gets the same picture (and the wizard shows it); nothing goes to YouTube."""
    rs = _rs()
    t = dict((m.get('thumbs') or {}).get(aspect) or {})
    base = _file(t.get('base'))
    if not base:
        return m
    ser = m.get('series') or {}
    # A picture whose words are part of it gets only "Ep n" for a series; a single video's words are what was typed.
    words = ('' if t.get('baked') else ser.get('title')) if ser.get('id') else t.get('text')
    stem = f'made-{m["id"]}-{TAG[aspect]}-{time.time_ns()}'
    shutil.copy2(base, rs.THUMBS / f'{stem}.base.png')
    rs._save_layers(stem, {'base': f'{stem}.base.png', 'text': words or '', 'style': t.get('style') or rs.thumb_style_default(),
                           'aspect': aspect, 'merged': False, 'made': m['id']})
    rs.merge_layers(stem)
    out = rs.THUMBS / f'{stem}.jpg'
    if ser.get('id') and ser.get('n'):
        out = rs.stamp_episode(out, ser['n'], aspect)
    _drop(t.get('url'))
    t.update(url=_url(_copy(m['id'], aspect, out)), text=words or '')
    v, p = _plan(m)
    if p:
        r = p['report']
        url = f'/media/thumbs/{out.name}'
        rs.save_thumb(r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect, url=url, title=(words or '').replace('\n', ' ') or None)
        db_shorts().patch_report(v['id'], p['id'], **{('thumb' if aspect == '9:16' else 'thumbH'): url}, thumbAt=time.time())
        t.update(src=url, srcAt=out.stat().st_mtime)
    return db.save_made(m['id'], {**m, 'thumbs': {**(m.get('thumbs') or {}), aspect: t}})


def db_shorts():
    import shorts
    return shorts


def _ep_title(title, n):
    return _rs().ep_title(title, n)


def _set_title(m, title):
    """The record's title, and the package title of its short while the project has it."""
    m = db.save_made(m['id'], {**m, 'title': title})
    v, p = _plan(m)
    if p:
        r = p['report']
        db_shorts().patch_report(v['id'], p['id'], package={**(r.get('package') or {}), 'title': title})
    return m


def _set_series(m, ser):
    m = db.save_made(m['id'], {**m, 'series': ser})
    v, p = _plan(m)
    if p:
        r = p['report']
        db_shorts().patch_report(v['id'], p['id'], series={**(r.get('series') or {}), 'title': ser['title'], 'n': ser['n'], 'of': ser.get('of')})
    return m


def _episodes(m):
    sid = (m.get('series') or {}).get('id')
    return [x for x in db.list_made() if sid and (x.get('series') or {}).get('id') == sid] if sid else [m]


def edit(mid, title=None, text=None, series_title=None, episode=None):
    """Change what a video record says: its title, the words on its thumbnail (a single video), the series title (every
    episode: its thumbnail words and the "<series> — Ep n" titles that still follow the pattern) or its episode number.
    The thumbnails are made again by code — no Gemini. Nothing is sent to YouTube here (`send_youtube`)."""
    m = _get(mid)
    ser = m.get('series') or {}
    if series_title is not None and ser.get('id'):
        new = ' '.join(str(series_title).split())
        if not new:
            raise MadeError('The series needs a title.')
        for e in _episodes(m):
            es = e.get('series') or {}
            if e.get('title') == _ep_title(es.get('title') or '', es.get('n')) or not e.get('title'):
                e = _set_title(e, _ep_title(new, es.get('n')))
            e = _set_series(e, {**es, 'title': new})
            for a in ASPECTS:
                e = _compose(e, a)
        m = _get(mid)
        ser = m.get('series') or {}
    if episode is not None and ser.get('id'):
        n = int(episode)
        if n < 1:
            raise MadeError('An episode number starts at 1.')
        if m.get('title') == _ep_title(ser.get('title') or '', ser.get('n')):
            m = _set_title(m, _ep_title(ser.get('title') or '', n))
        m = _set_series(m, {**ser, 'n': n})
        for a in ASPECTS:
            m = _compose(m, a)
    if text is not None and not ser.get('id'):
        words = '\n'.join(' '.join(ln.split()) for ln in str(text).splitlines() if ln.strip())
        th = {a: {**t, 'text': words} for a, t in (m.get('thumbs') or {}).items()}
        m = db.save_made(m['id'], {**m, 'thumbs': th})
        for a in ASPECTS:
            m = _compose(m, a)
    if title is not None:
        t = ' '.join(str(title).split())
        if not t:
            raise MadeError('The title cannot be empty.')
        m = _set_title(m, t[:100])
    return _brief(_get(mid))


def picture(mid, aspect, image):
    """A new picture under the words for `aspect`, from a file you pick. For a series it is the picture of every
    episode (the series keeps one image; only its title and the episode number change)."""
    from PIL import Image
    if aspect not in ASPECTS:
        raise MadeError('Pick the vertical or the landscape thumbnail.')
    raw = str(image or '')
    if raw.startswith('data:') and ',' in raw[:80]:
        raw = raw.split(',', 1)[1]
    try:
        im = Image.open(io.BytesIO(base64.b64decode(raw))).convert('RGB')
    except Exception:
        raise MadeError('That is not an image file.')
    for e in _episodes(_get(mid)):
        t = dict((e.get('thumbs') or {}).get(aspect) or {})
        _drop(t.get('base'))
        t.update(base=_url(_keep_base(e['id'], aspect, im, cover=False)), baked=False)
        e = db.save_made(e['id'], {**e, 'thumbs': {**(e.get('thumbs') or {}), aspect: t}})
        _compose(e, aspect)
    return _brief(_get(mid))


def send_youtube(mid):
    """The record's title and the thumbnail YouTube shows sent to its YouTube video. The description and tags are the
    ones last sent (the package's, while the project exists). Privacy is never touched."""
    rs = _rs()
    m = _get(mid)
    yt = dict(m.get('youtube') or {})
    if not yt.get('videoId'):
        raise MadeError('This video is not on YouTube.')
    if not (m.get('title') or '').strip():
        raise MadeError('Give it a title first.')
    v, p = _plan(m)
    if p:
        meta = rs._listing(p['report'])
        desc, tags = meta['description'], meta['tags']
    else:
        desc, tags = yt.get('description') or '', yt.get('tags') or []
    thumb = _file(((m.get('thumbs') or {}).get(_yt_aspect(m)) or {}).get('url'))
    out = rs._sm('/api/slidebook/youtube/update', {'videoId': yt['videoId'], 'title': m['title'][:100], 'description': desc, 'tags': tags,
                                                   'thumbnailPath': str(thumb) if thumb else None}, timeout=60)
    yt.update(sentTitle=m['title'][:100], sentThumb=_url(thumb) if thumb else '', sentSrc=str(thumb) if thumb else '', description=desc, tags=tags, sentAt=time.time(),
              warning=out.get('warning') or '')
    m = db.save_made(m['id'], {**m, 'youtube': yt})
    if p:
        pub = dict(p['report'].get('publish') or {})
        pub.update(uploaded={'title': m['title'][:100], 'description': desc, 'tags': tags, 'thumb': str(thumb) if thumb else ''},
                   updatedAt=time.time(), thumbSentAt=time.time())
        db_shorts().patch_report(v['id'], p['id'], publish=pub)
        rs._post_log(v['id'], p['id'], p['report'], 'YouTube: title and thumbnail sent from Made videos', ok=not out.get('warning'), error=out.get('warning') or '')
    if out.get('warning'):
        raise MadeError(out['warning'])
    return _brief(m)
