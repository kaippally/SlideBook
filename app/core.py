"""Shared state for the HTTP server: books, the live/preview cursor, the link queue.

Navigation is server-authoritative: every surface (canvas, strip, keys, Telegram, the output page)
sends a command, and the one broadcast that follows is the only way any of them moves.
"""
import asyncio, hashlib, io, json, logging, re, subprocess, time, traceback
from pathlib import Path

from PIL import Image

import analysis, db
from paths import DATA, MEDIA, tool

log = logging.getLogger('slidebook')

# ── broadcast hub ─────────────────────────────────────────────────────────────

clients = set()
listeners = []  # callables(msg) — relay.py hears job updates through this


async def broadcast(msg):
    data = json.dumps(msg)
    for ws in list(clients):
        try:
            await ws.send_str(data)
        except Exception:
            clients.discard(ws)
    for fn in listeners:
        try:
            r = fn(msg)
            if asyncio.iscoroutine(r):
                await r
        except Exception:
            log.exception('listener failed')


def book_changed(book_id):
    b = db.get_book(book_id)
    return broadcast({'type': 'book', 'id': book_id, 'rev': b['rev'] if b else None, 'deleted': b is None})


# ── live / preview cursor ─────────────────────────────────────────────────────

state = {'view': db.get_setting('view'), 'live': db.get_setting('live')}
# Plain: slides drawn flat and front-on, on the canvas AND on air (the video object keeps its pose).
plain = bool(db.get_setting('plain'))
for _k in ('view', 'live'):
    if state[_k]:
        state[_k].pop('clip', None)

# ── clip before the card ──────────────────────────────────────────────────────
# Stepping on air to a timed fact-check or fallacy card first plays the moment it is about, PRE seconds
# before to POST seconds after, as the video object on the stage (`styles.video`), and only then shows
# the card. `/output` plays it and reports the end; it announces itself, so with no output open the
# card shows at once.
DEFAULT_CLIP = {'on': True, 'pre': 3, 'post': 3, 'maxLen': 60}
player_seen = 0.0
sfx_seen = 0.0
_clip_seq = 0
_last_step = ('', 0.0)


def poster_file(name, t):
    """The cached JPEG of `name` (a file in media/video) at second `t`, rounded to 0.1 s (the client
    rounds the same way, so the URLs meet). Made with ffmpeg on first ask."""
    src = MEDIA / 'video' / Path(name).name
    if not src.is_file():
        return None
    t = round(max(0.0, float(t)), 1)
    out = MEDIA / 'posters' / f'{src.stem}@{t:.1f}.jpg'
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix('.part.jpg')
    try:
        subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-ss', f'{t:.1f}', '-i', str(src), '-frames:v', '1',
                        '-vf', 'scale=1280:-2', '-q:v', '3', str(tmp)],
                       check=True, capture_output=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        tmp.replace(out)
        return out
    except (OSError, subprocess.SubprocessError):
        tmp.unlink(missing_ok=True)
        return None


def warm_posters(book_id):
    """Make every segment's start and end posters ahead of time, so a step never waits on ffmpeg."""
    book = db.get_book(book_id)
    if not book or not (book.get('source') or {}).get('video'):
        return
    name = Path(book['source']['video']).name
    groups = _seg_groups(book['manifest'])
    for g in dict.fromkeys(groups):
        spec = _clip_span(book, groups.index(g) + 1)
        if spec:
            poster_file(name, spec['t0'])
            poster_file(name, _play_span(book, groups.index(g) + 1)['t0'])
            poster_file(name, max(spec['t0'], spec['t1'] - 0.35))


def seg_time(p):
    """A page's place on the video: a card's statement time, or the time slot an image / video slide was
    moved into (`t`, set when it is moved next to a timed slide). None = untimed, a segment of its own."""
    if not p:
        return None
    return (p.get('card') or {}).get('t') if p.get('kind') in db.CARD_KINDS else p.get('t')


def _seg_key(p):
    t = seg_time(p)
    return None if t is None else round(float(t))


def _seg_groups(manifest):
    """Time segments: consecutive pages at the same second of the video share one (web/src/lib/segments.ts)."""
    out, g, prev = [], -1, None
    for p in manifest:
        k = _seg_key(p)
        if k is None or k != prev:
            g += 1
        prev = k
        out.append(g)
    return out


def _video_cfg(book):
    return {**DEFAULT_CLIP, **((book.get('styles') or {}).get('video') or {})}


def _after_mode(book):
    """"Card after video": the clip is a stop of its own. "Together" (`mode: together`) keeps the old flow."""
    return _video_cfg(book).get('mode') != 'together'


def _clip_for(book, page, came_from=None):
    """Together mode: the clip a step to `page` plays beside its card, with `/output` there to play it."""
    if time.time() - player_seen > 8:
        return None
    groups = _seg_groups(book['manifest'])
    if came_from and 0 < came_from <= len(groups) and groups[came_from - 1] == groups[page - 1]:
        return None
    return _play_span(book, page)


def _clip_span(book, page):
    """The clip of `page`'s segment: its earliest statement to its latest, PRE before and POST after,
    no longer than `maxLen`. None when the page has no timed card or the book no video."""
    cfg = _video_cfg(book)
    manifest = book['manifest']
    if not cfg['on'] or not 0 < page <= len(manifest) or not (book.get('source') or {}).get('video'):
        return None
    groups = _seg_groups(manifest)
    timed = [p for i, p in enumerate(manifest) if groups[i] == groups[page - 1]
             and p.get('kind') in db.CARD_KINDS and (p.get('card') or {}).get('t') is not None]
    if not timed:
        return None
    # A range set by hand on the clip timeline, kept against the segment's first timed card, wins.
    own = (cfg.get('ranges') or {}).get(timed[0]['id'])
    if own and own.get('t1', 0) > own.get('t0', 0):
        return {'t0': float(own['t0']), 't1': float(own['t1'])}
    cards = [p['card'] for p in timed]
    t = min(float(c['t']) for c in cards)
    end = max(float(c.get('tEnd') or float(c['t']) + 8) for c in cards)
    t0, t1 = max(0.0, t - float(cfg['pre'])), end + float(cfg['post'])
    # A question's span is its whole answer, minutes long; the clip stops at the longest the show wants.
    if float(cfg.get('maxLen') or 0) > 0:
        t1 = min(t1, t0 + float(cfg['maxLen']))
    return {'t0': t0, 't1': t1}


def _play_span(book, page):
    """What a step to `page` plays: its segment's clip, started early enough to run through every hidden
    segment just before it — a hidden segment's slides are skipped, its video is not. Mirrors playRange."""
    spec = _clip_span(book, page)
    if not spec:
        return None
    manifest, groups = book['manifest'], _seg_groups(book['manifest'])
    first = groups.index(groups[page - 1])
    while first > 0:
        prev = groups.index(groups[first - 1])
        pages = [p for i, p in enumerate(manifest) if groups[i] == groups[prev]]
        own = _clip_span(book, prev + 1) if all(p.get('hidden') for p in pages) else None
        if not own:
            break
        spec = {**spec, 't0': min(spec['t0'], own['t0'])}
        first = prev
    return spec


async def refresh_clip(book_id):
    """A book's clip settings changed (a range dragged on the clip timeline, Before / After, Longest).
    A clip stop on screen for it is re-cut at once, in place: same seq, so the players keep their
    element and playhead and simply run on to the new end."""
    book = db.get_book(book_id)
    changed = False
    for key in ('view', 'live'):
        cur = state[key]
        clip = (cur or {}).get('clip') or {}
        if not cur or cur['bookId'] != book_id or not clip.get('hold'):
            continue
        spec = _play_span(book, cur['page'])
        if not spec or (abs(spec['t0'] - clip['t0']) < 0.05 and abs(spec['t1'] - clip['t1']) < 0.05):
            continue
        cur['clip'] = {**clip, **spec}
        changed = True
    if state['live'] and state['view'] and state['live']['bookId'] == state['view']['bookId'] and 'clip' in state['live']:
        state['view']['clip'] = dict(state['live']['clip'])   # one clip, seen in both
    if changed:
        await broadcast(snapshot({'event': 'clip-range'}))


async def clip_done(book_id, page, seq=None):
    live = state['live']
    if not live or live['bookId'] != book_id or live['page'] != page or 'clip' not in live:
        return
    if seq is not None and live['clip'].get('seq') != seq:
        return
    live.pop('clip')
    await broadcast(snapshot({'event': 'reveal'}))


async def _clip_guard(book_id, page, seq, secs):
    await asyncio.sleep(secs + 15)
    await clip_done(book_id, page, seq)


def _visible(book):
    return [i + 1 for i, p in enumerate(book['manifest']) if not p.get('hidden')]


def snapshot(extra=None):
    return {'type': 'state', 'view': state['view'], 'live': state['live'], 'plain': plain, **(extra or {})}


async def control(action, book_id=None, page=None, on_air=False, replay=False, edit=False):
    """`replay` (a segment's timestamp clicked): play that segment's clip even from inside it.
    `edit` (the canvas is in Edit mode): step straight between pages, no clip stops."""
    global _clip_seq, _last_step
    # One key press can reach here twice — the SlideBook window's own arrow handler AND an OBS global
    # hotkey on the same key — which jumped two pages and looked like an auto-advance. A repeat of the
    # same step within a third of a second is that echo, never a second intention.
    if action in ('next', 'prev'):
        now = time.monotonic()
        if _last_step[0] == action and now - _last_step[1] < 0.33:
            return snapshot()
        _last_step = (action, now)
    view, live = state['view'], state['live']
    target = book_id or (on_air and live or view or {}).get('bookId')
    book = db.get_book(target) if target else None
    extra = {}
    if action == 'unair':
        if live:
            extra = {'event': 'hide'}
        state['live'] = None
    elif not book:
        return snapshot()
    elif action == 'select':
        start = live['page'] if live and live['bookId'] == target else (page or (_visible(book) or [1])[0])
        state['view'] = {'bookId': target, 'page': start}
        asyncio.ensure_future(asyncio.to_thread(warm_posters, target))
    elif action == 'air':
        start = page or (view['page'] if view and view['bookId'] == target else (_visible(book) or [1])[0])
        state['live'] = {'bookId': target, 'page': start}
        state['view'] = dict(state['live'])
        extra = {'event': 'show'}
        asyncio.ensure_future(asyncio.to_thread(warm_posters, target))
    elif action in ('next', 'prev', 'goto'):
        cursor = live if live and live['bookId'] == target else view if view and view['bookId'] == target else {'page': 1}
        cur = cursor['page']
        vis = _visible(book)
        groups = _seg_groups(book['manifest'])
        seg = lambda n: groups[n - 1] if 0 < n <= len(groups) else None
        later = [n for n in vis if n > cur]
        earlier = [n for n in vis if n < cur]
        after = _after_mode(book) and not edit
        at_clip = after and bool((cursor.get('clip') or {}).get('hold'))
        stop = None   # "Card after video": the clip stop the step lands on, {'frozen': bool}
        if action == 'goto':
            nxt = page if page and 1 <= page <= len(book['manifest']) else cur
            if after and (replay or seg(nxt) != seg(cur)):
                stop = {'frozen': False}
        elif action == 'next':
            if at_clip:
                nxt = cur                       # the clip is waiting: its card comes in
            else:
                nxt = min(later) if later else cur
                if after and nxt != cur and seg(nxt) != seg(cur):
                    stop = {'frozen': False}    # into a new segment: its clip plays, then waits
        else:
            if at_clip:
                nxt = max(earlier) if earlier else cur
            else:
                prv = max(earlier) if earlier else None
                if after and (prv is None or seg(prv) != seg(cur)) and _clip_span(book, cur):
                    nxt, stop = cur, {'frozen': True}   # back onto this segment's clip — not played again
                else:
                    nxt = prv or cur
        spec = _play_span(book, nxt) if stop else None
        if nxt == cur and action != 'goto' and bool(spec) == at_clip:
            return snapshot()
        reverse = nxt < cur
        dest = {'bookId': target, 'page': nxt}
        if spec:
            _clip_seq += 1
            dest['clip'] = {**spec, 'seq': _clip_seq, 'hold': True, 'frozen': stop['frozen']}
        state['view'] = dict(dest)
        if live and live['bookId'] == target:
            state['live'] = dict(dest)
            extra = {'event': 'goto', 'reverse': reverse, 'action': action, 'replay': replay}
            if not after and not edit:
                # Together: the clip plays beside the card, which shows at once.
                clip = None if reverse and action == 'prev' else _clip_for(book, nxt, None if replay else cur)
                if clip:
                    _clip_seq += 1
                    clip['seq'] = _clip_seq
                    state['live']['clip'] = clip
                    asyncio.ensure_future(_clip_guard(target, nxt, _clip_seq, clip['t1'] - clip['t0']))
        else:
            extra = {'event': 'preview', 'reverse': reverse, 'action': action, 'replay': replay}
    db.set_setting('view', state['view'] and {k: v for k, v in state['view'].items() if k != 'clip'})
    db.set_setting('live', state['live'] and {k: v for k, v in state['live'].items() if k != 'clip'})
    msg = snapshot(extra)
    await broadcast(msg)
    return msg


async def repin(book_id, old_manifest, new_manifest):
    """A page was inserted/moved/deleted in a book somebody is looking at: keep the cursor on the same
    page (found by its stable id) rather than on whatever slid into its slot."""
    changed = False
    for key in ('view', 'live'):
        cur = state[key]
        if not cur or cur['bookId'] != book_id:
            continue
        pid = old_manifest[cur['page'] - 1]['id'] if 0 < cur['page'] <= len(old_manifest) else None
        idx = next((i + 1 for i, p in enumerate(new_manifest) if p['id'] == pid), None)
        if idx is None:
            idx = max(1, min(cur['page'], len(new_manifest)))
        if idx != cur['page']:
            state[key] = {'bookId': book_id, 'page': idx}
            changed = True
    if changed:
        db.set_setting('view', state['view'])
        db.set_setting('live', state['live'])
        await broadcast(snapshot({'event': 'repin'}))


def _recount(manifest):
    """The scorecard card counts what the book says NOW: every visible claim, fallacy, exchange and
    contradiction per speaker. A card corrected, hidden or deleted changes the tally at once."""
    rows = analysis.scorecard_rows([p for p in manifest if not p.get('hidden')])
    return [{**p, 'card': {**(p.get('card') or {}), 'rows': rows}} if p.get('kind') == 'scorecard' else p for p in manifest]


async def edit_manifest(book_id, fn):
    before = db.get_book(book_id)
    if not before:
        return None
    after = db.mutate_manifest(book_id, lambda m: _recount(fn(m)))
    await repin(book_id, before['manifest'], after['manifest'])
    await book_changed(book_id)
    # Reports read their tally from this book; StudioMate's bot republishes any that are public.
    import relay
    await relay.post({'type': 'slidebook-book-corrected', 'bookId': book_id})
    return after


# ── media ─────────────────────────────────────────────────────────────────────

def write_image(data: bytes, ext: str):
    """The one way an image enters the store: content-hashed under media/images, returns (ref, aspect)."""
    ext = (ext or 'jpg').lower().lstrip('.')
    if ext == 'jpeg':
        ext = 'jpg'
    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
        if ext not in ('jpg', 'png', 'webp', 'gif'):
            buf = io.BytesIO()
            im.convert('RGB').save(buf, 'JPEG', quality=90)
            data, ext = buf.getvalue(), 'jpg'
    name = f'{hashlib.sha1(data).hexdigest()}.{ext}'
    path = MEDIA / 'images' / name
    if not path.exists():
        path.write_bytes(data)
    return f'images/{name}', (w / h if h else 16 / 9)


def write_audio(data: bytes, ext: str):
    name = f'{hashlib.sha1(data).hexdigest()}.{(ext or "mp3").lower().lstrip(".")}'
    path = MEDIA / 'audio' / name
    if not path.exists():
        path.write_bytes(data)
    return f'/media/audio/{name}'


def pdf_pages(data: bytes):
    import fitz
    pages = []
    with fitz.open(stream=data, filetype='pdf') as doc:
        for i, pg in enumerate(doc):
            pix = pg.get_pixmap(dpi=150)
            ref, aspect = write_image(pix.tobytes('jpeg', jpg_quality=85), 'jpg')
            pages.append({'id': db.new_id('p'), 'kind': 'pdf', 'ref': ref, 'aspect': aspect, 'label': f'p{i + 1}'})
    return pages


def gc_media():
    refs = db.referenced_media()
    gone = 0
    for f in (MEDIA / 'images').iterdir():
        if f'images/{f.name}' not in refs:
            f.unlink(missing_ok=True)
            gone += 1
    return gone


VIDEO_EXTS = ('.mp4', '.webm', '.mov', '.mkv', '.m4v')


def video_page(path, label):
    """A video slide: the file under media/video plays in the slide's box; `ref` is its opening frame,
    so thumbnails, the page strip and the entrance (held until the poster decodes) work as for an image."""
    out = DATA / 'work' / f'poster-{time.time_ns()}.jpg'
    out.parent.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    for t in ('0.5', '0'):
        subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-ss', t, '-i', str(path), '-frames:v', '1',
                        '-vf', 'scale=1280:-2', '-q:v', '3', str(out)], capture_output=True, timeout=60, creationflags=flags)
        if out.is_file() and out.stat().st_size:
            break
    if not out.is_file():
        raise analysis.AnalysisError(f'Could not read a frame from {Path(path).name}.')
    try:
        ref, aspect = write_image(out.read_bytes(), 'jpg')
    finally:
        out.unlink(missing_ok=True)
    return {'id': db.new_id('vid-'), 'kind': 'video', 'ref': ref, 'aspect': aspect,
            'video': f'video/{Path(path).name}', 'label': str(label)[:60]}


def insert_pages(manifest, pages, after=None):
    at = len(manifest) if after is None else max(0, min(len(manifest), after))
    return manifest[:at] + pages + manifest[at:]


# ── link queue worker ─────────────────────────────────────────────────────────

MAX_ATTEMPTS = 3


def brief(opts):
    """The operator's own words for this job: the app's instruction and the Mini App's expectation."""
    parts = [opts.get('instruction'), opts.get('context') and f"Background, from the person who sent this link: {opts['context']}",
             opts.get('expectation') and f"The person who sent this link expects: {opts['expectation']}",
             opts.get('speakers') and f"Speakers: {opts['speakers']}"]
    return '\n'.join(p for p in parts if p)


FULL_EXAMINE = ['claims', 'fallacies', 'answers', 'moderation', 'tally', 'contradictions']

# What the operator typed for a video, remembered across every request for it (Telegram link menu, Mini App,
# desktop) so the next menu opens filled in. Each field comes from the newest request that set it.
REQUEST_FIELDS = ('kind', 'examine', 'speakers', 'context', 'expectation', 'prompt', 'language', 'stanceId')


def video_jobs(vkey):
    return [j for j in db.all_jobs() if video_key(j['url']) == vkey]


def last_request(vkey):
    out = {}
    for j in video_jobs(vkey):
        for k in REQUEST_FIELDS:
            if k not in out and j['options'].get(k):
                out[k] = j['options'][k]
    return out


def job_summary(j):
    return j and {'id': j['id'], 'status': j['status'], 'step': j['step'], 'error': j['error'], 'nextAt': j['next_at'],
                  'createdAt': j['created_at'], 'origin': j['origin'], 'debunk': bool((j['options'] or {}).get('debunk'))}


# "Claude: You've hit your weekly limit · resets Nov 28, 4:30am (Asia/Kolkata)". Not a failure: the request
# waits for the reset, then asks the sender whether to run it (they may have moved on).
LIMIT = re.compile(r'hit your .*limit|out of usage credits', re.I)
RESET = re.compile(r'resets\s+(?:([A-Z][a-z]{2})\s+(\d{1,2}),\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)', re.I)


def limit_reset_at(msg, now=None):
    import datetime as dt
    now = dt.datetime.fromtimestamp(now or time.time())
    m = RESET.search(msg)
    if not m:
        return now.timestamp() + 3600
    mon, day, h, mi, ap = m.groups()
    h = int(h) % 12 + (12 if ap.lower() == 'pm' else 0)
    at = now.replace(hour=h, minute=int(mi or 0), second=0, microsecond=0)
    if mon:
        months = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
        at = at.replace(month=months.index(mon.lower()) + 1, day=int(day))
        if at < now - dt.timedelta(days=180):
            at = at.replace(year=at.year + 1)
    elif at <= now:
        at += dt.timedelta(days=1)
    return at.timestamp() + 120


class Stages:
    """A job's progress as the sender reads it: 'Step 3 of 5 — Transcribing: who said what, part 12 of 104 · 41%'.
    The plan is fixed when the job starts, so N never changes; a stage that turns out not to be needed is
    skipped over and the percentage simply jumps. Weights are rough shares of the usual run time."""

    PLANS = {
        'analyse': [('read', 'Reading the link', 3), ('download', 'Downloading the video', 15), ('transcribe', 'Transcribing', 72),
                    ('virality', 'Scoring the virality', 10)],
        'link-debunk': [('read', 'Reading the link', 2), ('download', 'Downloading the video', 6), ('transcribe', 'Transcribing', 30),
                        ('virality', 'Scoring the virality', 4), ('analyse', 'Claude is fact-checking', 30),
                        ('report', 'Claude is writing the report', 25), ('pick', 'Picking the points', 3),
                        ('visuals', 'Voicing every point and finding its visuals', 12)],
        'link-book': [('read', 'Reading the link', 2), ('download', 'Downloading the video', 8), ('transcribe', 'Transcribing', 45),
                      ('virality', 'Scoring the virality', 5), ('analyse', 'Claude is analysing', 35), ('book', 'Making the slide book', 5)],
        'debunk': [('analyse', 'Claude is fact-checking', 40), ('report', 'Claude is writing the report', 35), ('pick', 'Picking the points', 5),
                   ('visuals', 'Voicing every point and finding its visuals', 20)],
        'book': [('analyse', 'Claude is analysing', 90), ('book', 'Making the slide book', 10)],
        'transcribe': [('read', 'Reading the link', 5), ('download', 'Downloading the video', 15), ('transcribe', 'Transcribing', 80)],
        'reanalyse': [('analyse', 'Claude is analysing', 100)],
    }

    def __init__(self, progress, plan):
        self.progress, self.plan = progress, self.PLANS[plan]
        self.total = sum(w for *_, w in self.plan)

    def __call__(self, key, detail='', frac=0.0):
        i = next(n for n, (k, _, _) in enumerate(self.plan) if k == key)
        done = sum(w for _, _, w in self.plan[:i]) + self.plan[i][2] * min(max(frac, 0.0), 1.0)
        self.progress(f'Step {i + 1} of {len(self.plan)} — {self.plan[i][1]}{": " + detail if detail else ""} · {int(100 * done / self.total)}%')

    def ticking(self, key, detail, expected_sec, fn):
        """Run fn while the stage reports elapsed time against an estimate every 20 s — Claude gives no
        progress of its own. Capped at 95% of the stage, so the bar never claims it is done before it is."""
        import threading
        t0, stop = time.time(), threading.Event()

        def tick():
            while not stop.wait(20):
                left = max(0, expected_sec - (time.time() - t0))
                self(key, f'{detail} — about {max(1, round(left / 60))} min left' if left > 30 else f'{detail} — nearly done',
                     min(0.95, (time.time() - t0) / expected_sec))
        self(key, detail)
        threading.Thread(target=tick, daemon=True).start()
        try:
            return fn()
        finally:
            stop.set()


def _claude_sec(rec):
    # Measured: ~280 s for a 104-minute debate on Opus.
    return 60 + 2.1 * (rec.get('duration') or 3600) / 60


def video_key(url):
    """One name for a video across every link to it: the YouTube id, else the link without its query."""
    vid = analysis.youtube_id(url)
    return f'yt:{vid}' if vid else url.split('?')[0].rstrip('/')


def source_tag(url, rec_id=None):
    """The short name of the video being debunked, printed on everything made from it — the report header, the
    short's card, the upload title, every chat caption — so nobody has to ask which video is meant (BUG-2009):
    'YT dQw4w9WgXcQ', 'FB 1124345660578699', 'IG C1a2b3', else 'host/last-path-part'; with the record number appended
    ('· P22', the project number) when known."""
    import re
    from urllib.parse import urlparse
    u = str(url or '')
    yt = analysis.youtube_id(u)
    if yt:
        tag = f'YT {yt}'
    else:
        p = urlparse(u)
        host = p.netloc.lower().removeprefix('www.').removeprefix('m.')
        parts = [x for x in p.path.split('/') if x]
        if 'facebook.com' in host or host == 'fb.watch':
            m = re.search(r'/(?:reel|videos|watch)/(\d{6,})', p.path) or re.search(r'[?&]v=(\d{6,})', u) or re.search(r'/share/[rv]/([\w-]+)', p.path)
            tag = f'FB {m.group(1)}' if m else f'FB {parts[-1] if parts else host}'
        elif 'instagram.com' in host:
            m = re.search(r'/(?:reel|reels|p|tv)/([\w-]+)', p.path)
            tag = f'IG {m.group(1)}' if m else f'IG {parts[-1] if parts else host}'
        else:
            tag = f'{host}/{parts[-1]}' if parts else host or u[:40]
    return f'{tag} · P{int(rec_id)}' if rec_id else tag


def _stance_line(stance):
    # The house rules already carry the rationalist standard; another stance picked for this link is added to the brief.
    return stance.get('standing', '') if stance.get('id') not in ('neutral', 'rationalist') else ''


def _claude_cards(rec, brief_text, language, examine, base=None, max_claims=25, stages=None):
    import reasoning
    detail = f'transcript v{rec["version"]}, {language}' + (f', refining v{base["version"]}' if base else '')
    run_claude = lambda: reasoning.analyse(rec, brief_text, language=language, examine=examine, base=base, max_claims=max_claims)
    res = stages.ticking('analyse', detail, _claude_sec(rec), run_claude) if stages else run_claude()
    # The names Claude worked out become the record's speaker names, unless the operator already set some.
    found = {s['label']: s['name'] for s in res.get('speakers') or [] if s.get('label') in (rec.get('speakers') or []) and s.get('name')}
    if found and not rec.get('names'):
        db.set_record_names(rec['id'], found)
    cards = analysis.build_debate_cards(res, rec['lines'], examine)
    run = db.add_run(rec['vkey'], rec['id'], 'analyse', brief_text, res['model'], res['raw'],
                     {**res['usage'], 'cost': res['cost'], 'examine': examine, 'language': language},
                     base_run=base['id'] if base else None)
    return res, cards, run


def _reanalyse_job(opts, crit, progress):
    """A fresh Claude pass over a saved record — no download, no transcription. It makes an analysis run only; a slide
    book is made from it when the operator asks (GAP-26)."""
    stages = Stages(progress, 'reanalyse')
    rec = db.get_record(int(opts['recordId']))
    if not rec:
        raise analysis.AnalysisError('That record no longer exists.')
    base = db.get_run(int(opts['baseRun'])) if opts.get('baseRun') else None
    prev = db.list_runs(rec['vkey'], 'analyse')
    last_usage = (base or (prev[0] if prev else None) or {}).get('usage') or {}
    examine = opts.get('examine') or last_usage.get('examine') or (FULL_EXAMINE if rec['kind'] == 'debate' else ['claims', 'fallacies'])
    language = opts.get('language') or last_usage.get('language') or analysis.lang_for(crit.get('language'), rec['lang'])
    brief_text = '\n'.join(p for p in (brief(opts), opts.get('prompt', '')) if p)
    res, cards, run = _claude_cards(rec, brief_text, language, examine, base=base,
                                    max_claims=int(crit.get('maxResults') or 25), stages=stages)
    return {'step': f'Analysis v{run["version"]}: {len(res["claims"])} claims, {len(res["fallacies"])} fallacies',
            'options': {'recordId': rec['id'], 'analysisRun': run['id']}}, None


def latest_analysis(rec):
    """The newest analysis run made from this record, or None."""
    return next((r for r in db.list_runs(rec['vkey'], 'analyse') if r['record_id'] == rec['id']), None)


def write_report(rec, request, base, language):
    """One report by Claude from the record and an analysis run, saved as a report run (Nishad's usage dictionary
    applied to a Malayalam one). Returns the run."""
    import reasoning
    import usage
    rep = reasoning.write_report(rec, request, base['result'] if base else None, language)
    reasoning.add_frames(rec, rep['report'], db.new_id('r'))
    # Nishad's words, enforced on exact matches (BUG-2036), and Muhammed without titles in any language (2026-12-05).
    rep['report'] = usage.apply_report(rep['report']) if language == 'Malayalam' else usage.prophet_report(rep['report'])
    return db.add_run(rec['vkey'], rec['id'], 'report', request, rep['model'], json.dumps(rep['report'], ensure_ascii=False),
                      {**rep['usage'], 'cost': rep['cost'], 'language': language}, base_run=base['id'] if base else None)


def report_language(rec):
    """The one language a video's report is written in: the video's own (Nishad, 2026-12-03). A Malayalam video's report
    keeps the speakers' English terms in English letters (reasoning.MALAYALAM_RULES)."""
    return analysis.lang_for(None, rec.get('lang') or '')


def _analysis_for(rec, opts, crit, stages, fresh=False):
    """The record's newest analysis, else a new one by Claude (single speaker: claims and fallacies; a debate: all).
    `fresh`: always a new one, with the video's remembered request fields (a restarted debunk)."""
    run = None if fresh else latest_analysis(rec)
    if fresh:
        opts = {**last_request(rec['vkey']), **opts}
    if run:
        stages('analyse', f'reusing the fact-check of {time.strftime("%d %b", time.localtime(run["created_at"]))}', 1)
        return run
    stance = next((s for s in crit['stances'] if s['id'] == (opts.get('stanceId') or crit['activeId'])), crit['stances'][0])
    language = analysis.lang_for(opts.get('language') or crit.get('language'), rec['lang'])
    examine = opts.get('examine') or (FULL_EXAMINE if rec['kind'] == 'debate' else ['claims', 'fallacies'])
    brief_text = '\n'.join(p for p in (brief(opts), _stance_line(stance)) if p)
    return _claude_cards(rec, brief_text, language, examine, max_claims=int(crit.get('maxResults') or 25), stages=stages)[2]


def _debunk_job(rec, opts, crit, stages):
    """Debunk (the operator's button after the virality score): the fact-check (reused when there is one), the ONE
    report in the video's language (reused when it exists for that fact-check), the points picked — Claude's pick, or
    the operator's `ids` — and a DRAFT for the wizard. No slide book (GAP-26)."""
    import relay
    import report_shorts
    d = opts['debunk'] if isinstance(opts.get('debunk'), dict) else {}
    chat = (opts.get('notify') or {}).get('chatId') or d.get('chatId')
    # Restart (Nishad, 2026-12-05: old videos debunked again to see how the pipeline has improved): a new fact-check
    # and a new report instead of the stored ones; the old drafts and videos stay.
    fresh = bool(d.get('fresh'))
    run = _analysis_for(rec, opts, crit, stages, fresh)
    lang = report_language(rec)
    rep = None if fresh else next((r for r in db.list_runs(rec['vkey'], 'report')
                                   if r.get('base_run') == run['id'] and (r.get('usage') or {}).get('language') == lang), None)
    if rep:
        stages('report', f'reusing the {lang} report', 1)
    else:
        rep = stages.ticking('report', f'in {lang}', _claude_sec(rec),
                             lambda: write_report(rec, d.get('note') or opts.get('expectation') or '', run, lang))
        if chat:
            relay.post_sync({'type': 'slidebook-report', 'runId': rep['id'], 'chatId': chat})
    stages('pick', "the operator's points" if d.get('ids') else 'Claude picks the strongest points')
    dd = report_shorts.debunk(rep['id'], chat, count=d.get('count'), ids=d.get('ids') or None,
                              blur=d.get('blur') if isinstance(d.get('blur'), bool) else None, parts=d.get('parts') or None)
    drafts = [{'videoId': s['videoId'], 'planId': s['planId'], 'count': s['count'], 'headlines': s['headlines']} for s in dd['shorts']]
    # Every point voiced and every visual found now, so each point can be reviewed in the Mini App (BUG-2131). A draft
    # that fails here is still a draft: the render does the same stage again.
    for k, x in enumerate(dd['shorts'], 1):
        tag = f'draft {k} of {len(drafts)}: ' if len(drafts) > 1 else ''
        try:
            report_shorts.prepare_review(x['videoId'], x['planId'], lambda m, tag=tag: stages('visuals', tag + str(m)))
            relay.post_sync({'type': 'slidebook-review', 'videoId': x['videoId'], 'planId': x['planId'], 'points': x['count'],
                             'title': x['headlines'][0] if x['headlines'] else '', **({'chatId': chat} if chat else {})})
        except Exception as e:
            log.warning('review prep of %s/%s failed: %s', x['videoId'], x['planId'], e)
            stages('visuals', f'{tag}failed — {e}', 1)
    return {'step': f'✓ Draft ready — {dd["total"]} points' + (f' in {len(drafts)} episodes' if len(drafts) > 1 else '') + ', voiced with their visuals. Review each point in the Mini App.',
            'options': {'recordId': rec['id'], 'analysisRun': run['id'], 'reportRun': rep['id'], 'drafts': drafts,
                        **({'series': dd['series']} if dd.get('series') else {})}}, None


def debunk_point_usd(last=8):
    """The mean AI spend per point of the newest debunks that prepared their points (voices and visuals) → USD, or
    None when there is none to go by. The restart's confirmation quotes it."""
    per = []
    for j in db.list_jobs(300):
        o = j['options'] or {}
        if not (o.get('debunk') and j['status'] == 'done' and o.get('drafts')):
            continue
        usd = sum(db.cost_since(x['videoId'], x['planId'], j['created_at']) - db.cost_since(x['videoId'], x['planId'], j['updated_at'] + 1)
                  for x in o['drafts'])
        n = sum(x.get('count') or 0 for x in o['drafts'])
        if usd > 0 and n:
            per.append(usd / n)
        if len(per) >= last:
            break
    return round(sum(per) / len(per), 3) if per else None


def book_cards(rec, run):
    """The slide book's pages from a stored analysis run — no Claude call (GAP-26)."""
    import reasoning
    examine = (run.get('usage') or {}).get('examine') or (FULL_EXAMINE if rec['kind'] == 'debate' else ['claims', 'fallacies'])
    return analysis.build_debate_cards(reasoning.shape(json.loads(run['result']), examine), rec['lines'], examine)


def book_source(rec, run, cards):
    vid = analysis.youtube_id(rec['url'])
    res = json.loads(run['result'] or '{}')
    return {'url': rec['url'], 'title': rec['title'] or rec['url'], 'duration': rec['duration'], 'videoId': vid,
            'start': analysis.youtube_start(rec['url']) if vid else 0, 'platform': 'youtube' if vid else 'other', 'video': rec['video'],
            'lines': rec['lines'], 'langCode': rec['lang'], 'transcriptVia': rec['via'], 'speakers': rec['speakers'],
            'recordId': rec['id'], 'runId': run['id'], 'analysedAt': run['created_at'], 'model': run.get('model') or '',
            'language': (run.get('usage') or {}).get('language') or '', 'generated': True,
            'kind': 'debate' if rec['kind'] == 'debate' else 'single', 'claims': len(res.get('claims') or []),
            'fallacies': len(res.get('fallacies') or []), 'exchanges': len(res.get('exchanges') or [])}


def _book_job(rec, opts, crit, stages):
    """Make a slide book — only when the operator asks (GAP-26). The analysis is reused when there is one."""
    run = _analysis_for(rec, opts, crit, stages)
    if not rec.get('video') or not (MEDIA / rec['video'][len('/media/'):]).exists():
        lib = _library_file(rec['url'], wait=0)
        if lib:
            rec = {**rec, 'video': f'/media/video/{lib.name}'}
    cards = book_cards(rec, run)
    stages('book', f'{len(cards)} cards')
    return book_source(rec, run, cards), cards


def _library_file(url, wait=1800):
    """The Videos library's download of this link: used instead of a second download. A download still running is
    waited for (up to `wait` seconds) — the bot's link goes to the library and to this job at the same time (SB-01)."""
    import videos
    t0 = time.time()
    while True:
        v = db.video_by_url(url)
        if not v or v['status'] == 'failed':
            return None
        if v['status'] == 'ready' and v.get('video'):
            f = videos._file(v)
            return f if f and f.exists() else None
        if time.time() - t0 >= wait:
            return None
        time.sleep(3)


def process_job(job, progress):
    # Every Gemini call made on this thread for this job is booked to the video (db.log_activity vkey → /api/cost).
    import paths
    paths._ctx.vkey = video_key(job['url']) if job.get('url') else ''
    try:
        return _process_job(job, progress)
    finally:
        paths._ctx.vkey = ''


def _process_job(job, progress):
    """One queued job. A link is ANALYSED: downloaded, transcribed once and scored for virality — nothing else is spent
    (Nishad, 2026-12-03). `debunk` goes on to the fact-check, the report and a draft; `book` to a slide book;
    `transcribeOnly` stops at the record. A job on a saved record (`recordId`) is a debunk, a book or a re-analysis."""
    url = job['url']
    opts = job['options']
    crit = analysis.critique()

    if opts.get('recordId'):
        rec = db.get_record(int(opts['recordId']))
        if not rec:
            raise analysis.AnalysisError('That record no longer exists.')
        if opts.get('debunk'):
            return _debunk_job(rec, opts, crit, Stages(progress, 'debunk'))
        if opts.get('book'):
            return _book_job(rec, opts, crit, Stages(progress, 'book'))
        return _reanalyse_job(opts, crit, progress)
    plan = 'transcribe' if opts.get('transcribeOnly') else 'link-debunk' if opts.get('debunk') else 'link-book' if opts.get('book') else 'analyse'
    stages = Stages(progress, plan)
    stages('read')
    meta = analysis.probe(url)
    vid = analysis.youtube_id(url)
    debate = opts.get('kind') in ('debate', 'panel')

    # The record is the one transcription of this video. A debate needs a speaker-labelled one; a speaker-
    # labelled record serves a plain analysis too.
    rec = db.latest_record(video_key(url))
    if rec and (rec['kind'] == 'debate' or not debate):
        stages('transcribe', f'reusing the saved transcript v{rec["version"]}', 1)
    else:
        rec = _transcribe(job, url, meta, vid, debate, opts, stages)
    if opts.get('transcribeOnly'):
        return {'madeRecord': rec['id'], 'title': rec['title'], 'step': f'Transcribed — record #{rec["id"]}',
                'options': {'madeRecord': rec['id']}}, None
    import virality
    v = virality.get(rec['id'])
    if v:
        stages('virality', 'already scored', 1)
    else:
        stages('virality', 'reading the transcript')
        try:
            v = virality.score(rec)
        except Exception as e:
            log.warning('virality score failed for record %s: %s', rec['id'], e)
            v = None
    out = {'recordId': rec['id'], 'madeRecord': rec['id'], 'virality': v}
    if opts.get('debunk'):
        res, _ = _debunk_job(rec, opts, crit, stages)
        return {**res, 'options': {**out, **res['options']}}, None
    if opts.get('book'):
        return _book_job(rec, opts, crit, stages)
    score = f'virality {v["score"]}/100' if v else 'virality not scored'
    return {'step': f'✓ Analysed — {score}. Debunk when you are ready.', 'options': out}, None


def _transcribe(job, url, meta, vid, debate, opts, stages):
    """Download (the library's copy when there is one) and transcribe → the saved record."""
    tr = None
    import audiofix
    # A sent recording of the opening (BUG-2206) means the video's own sound, and so its captions, cannot be trusted.
    if vid and not debate and not audiofix.get(url):
        stages('read', 'looking for captions', 0.5)
        try:
            tr = analysis.youtube_captions(vid)
        except Exception as e:
            log.info('captions unavailable for %s: %s', vid, e)
    # A video already in the library with its whole transcript is reused as it is — a plain transcript
    # carries no speakers, so a debate still needs its own.
    import videos   # videos imports core
    known = None if debate else videos.transcribed(url)
    if known:
        stages('transcribe', 'reusing the library transcript', 1)
        tr = db.get_video(known['id'], full=True)['transcript']
    # A finished transcription is kept with the job, so a retry after a failed analysis does not pay
    # for (or wait on) the transcription again.
    tr_cache = DATA / 'work' / f'job{job["id"]}-{"debate" if debate else "plain"}.transcript.json'
    if not tr and tr_cache.exists():
        tr = json.loads(tr_cache.read_text(encoding='utf-8'))
    stages('download', 'the library copy')
    path = _library_file(url)
    if path and audiofix.get(url):
        stages('download', 'swapping in the opening audio')
        path = audiofix.library_copy(url, path)
    if not path:
        stages('download')
        path = analysis.download_media(url, f'job{job["id"]}')
    video = f'/media/video/{path.name}'
    if not tr:
        what = 'who said what' if debate else 'with Gemini'
        stages('transcribe', what)
        who = ' '.join(p for p in (opts.get('speakers'), opts.get('context') and f"(background: {opts['context']})") if p)
        tr = analysis.gemini_transcribe(path, speakers=who if debate else None,
                                        on_part=lambda n, total: stages('transcribe', f'{what}, part {n} of {total}', n / total))
        tr_cache.write_text(json.dumps(tr, ensure_ascii=False), encoding='utf-8')
    if not tr or not tr['lines']:
        raise analysis.AnalysisError('No speech found to analyse.')
    if meta['duration']:
        # Gemini's clock can run a little past the end of the final part; the recording's own length wins.
        for l in tr['lines']:
            l['t'] = min(l['t'], max(0, meta['duration'] - 1))
    speakers = tr.get('speakers') or sorted({l.get('speaker') for l in tr['lines'] if l.get('speaker')})
    rec = db.save_record(video_key(url), 'debate' if debate else 'plain', url, meta['title'], meta['duration'] or 0,
                         video, tr['lines'], speakers, tr.get('langCode') or '', tr.get('via') or '')
    # The bot hears of the record when there are speakers to name.
    if opts.get('notify') and speakers:
        import relay
        relay.post_sync({'type': 'slidebook-record', **opts['notify'], 'recordId': rec['id'], 'title': rec['title'],
                         'speakers': speakers, 'url': url})
    return rec


async def _ask_held():

    """A request held for the Claude limit, now past its reset: ask the sender (Telegram) whether to run it.
    A desktop request has no chat; its row in the jobs list says so and carries Retry."""
    import relay
    for j in db.held_jobs_due():
        if j['options'].get('asked'):
            continue
        db.update_job(j['id'], step='Claude is available again — tap Run to send it', options={**j['options'], 'asked': True})
        rec = db.get_record(int(j['options']['recordId'])) if j['options'].get('recordId') else None
        chat = (j['options'].get('notify') or {}).get('chatId') or j['chat_id']
        if chat:
            await relay.post({'type': 'slidebook-limit-reset', 'chatId': chat, 'jobId': j['id'], 'url': j['url'],
                              'title': (rec or {}).get('title') or '', 'request': last_request(video_key(j['url']))})
        await broadcast({'type': 'job', 'job': db.get_job(j['id'])})


async def worker():
    while True:
        await _ask_held()
        job = db.claim_job()
        if not job:
            await asyncio.sleep(1.5)
            continue
        loop = asyncio.get_running_loop()

        def progress(step, jid=job['id']):
            db.update_job(jid, step=step)
            asyncio.run_coroutine_threadsafe(broadcast({'type': 'job', 'job': db.get_job(jid)}), loop)

        await broadcast({'type': 'job', 'job': db.get_job(job['id'])})
        try:
            source, cards = await asyncio.to_thread(process_job, job, progress)
            if cards is None:   # no book: analysed, debunked, transcribed or re-analysed — the result is in the options
                db.update_job(job['id'], status='done', step=source.get('step') or 'Done', error='',
                              options={**job['options'], **(source.get('options') or {})})
                await broadcast({'type': 'job', 'job': db.get_job(job['id'])})
                continue
            target =job['book_id'] if job['mode'] == 'append' and job['book_id'] and db.get_book(job['book_id']) else None
            if target:
                await edit_manifest(target, lambda m: m + cards)
                book_id = target
            else:
                book = db.create_book(source['title'][:120], manifest=cards, source=source)
                book_id = book['id']
                await book_changed(book_id)
            if source.get('runId'):
                db.set_run_book(source['runId'], book_id)
                # A new analysis gives its video's reports a new tally; public copies are republished.
                import relay
                await relay.post({'type': 'slidebook-book-corrected', 'bookId': book_id})
            db.update_job(job['id'], status='done', step=f'Slide book: {source["claims"]} claims, {source["fallacies"]} fallacies', book_id=book_id, error='',
                          options={**job['options'], 'recordId': source.get('recordId'), 'analysisRun': source.get('runId')})
        except Exception as e:
            log.warning('job %s failed: %s', job['id'], traceback.format_exc())
            if LIMIT.search(str(e)):
                at = limit_reset_at(str(e))
                db.update_job(job['id'], status='held', error=str(e)[:500], next_at=at,
                              step=f'Claude usage limit — waits until {time.strftime("%d %b %H:%M", time.localtime(at))}, then asks you',
                              options={**job['options'], 'asked': False})
                await broadcast({'type': 'job', 'job': db.get_job(job['id'])})
                continue
            attempts = job['attempts'] + 1
            permanent = isinstance(e, analysis.AnalysisError) or attempts >= MAX_ATTEMPTS
            db.update_job(job['id'], attempts=attempts, error=str(e)[:500],
                          status='failed' if permanent else 'pending', next_at=time.time() + 30 * 2 ** attempts,
                          step='Failed' if permanent else f'Retrying (attempt {attempts + 1})')
        await broadcast({'type': 'job', 'job': db.get_job(job['id'])})
