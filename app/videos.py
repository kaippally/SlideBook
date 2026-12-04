"""The Videos window's library: every link that arrives by Telegram is downloaded here with a thumbnail,
and a chosen range of it can be fact-checked (a queue job → a book), summarised, or cut into a short."""
import asyncio
import logging
import subprocess
import threading
import time
import urllib.request

import analysis
import core
import db
from paths import DATA, MEDIA, tool

log = logging.getLogger('slidebook.videos')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
busy = {}   # video id → what it is doing right now (summarising, cutting a short)
transcribing = {}   # video id → transcription progress (runs beside, not instead of, other work)


def payload(v):
    rid = db.latest_record_id(core.video_key(v['url']))
    vir = (db.get_setting(f'virality:{rid}') or {}).get('score') if rid else None
    return {**v, 'busy': busy.get(v['id'], ''), 'transcribing': transcribing.get(v['id'], ''), 'virality': vir, 'recordId': rid}


async def publish(video_id):
    v = db.get_video(video_id)
    if v:
        await core.broadcast({'type': 'video', 'video': payload(v)})


def url_hash(url):
    """The address a deleted video is remembered by: SHA-256 of its normalised key (core.video_key)."""
    import hashlib
    return hashlib.sha256(core.video_key(url).encode('utf-8')).hexdigest()


def forget_for_good(v):
    """A video deleted from the library: Telegram never picks it up again (BUG-2120)."""
    db.ignore_video(url_hash(v['url']), core.video_key(v['url']), v['url'], v.get('title') or '')


async def ingest(url, origin, tg=None, sender=None):
    v, created = db.add_video(url, origin, tg)
    if not created and tg:
        db.update_video(v['id'], tg=tg)
    add_sender(v, sender)
    await publish(v['id'])
    return db.get_video(v['id'])


def add_sender(v, sender):
    """Who sent this link on Telegram. Everyone who sent it is kept, first sender first."""
    if not sender or not (sender.get('name') or sender.get('id')):
        return
    s = {'id': str(sender.get('id') or ''), 'name': str(sender.get('name') or '').strip(),
         'username': str(sender.get('username') or '').lstrip('@'), 'at': time.time()}
    have = db.get_video(v['id']).get('senders') or []
    if any((h.get('id') and h['id'] == s['id']) or (not s['id'] and h.get('name') == s['name']) for h in have):
        return
    db.update_video(v['id'], senders=have + [s])


def _thumb_from_url(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = r.read()
    ext = url.split('?')[0].rsplit('.', 1)[-1].lower()
    return core.write_image(data, ext if ext in ('jpg', 'jpeg', 'png', 'webp') else 'jpg')[0]


def _thumb_from_file(path, duration):
    out = DATA / 'work' / f'{path.stem}.thumb.jpg'
    subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-ss', f'{max(0, (duration or 10) * 0.1):.1f}', '-i', str(path),
                    '-frames:v', '1', '-vf', 'scale=640:-2', str(out)], check=True, creationflags=NO_WINDOW)
    try:
        return core.write_image(out.read_bytes(), 'jpg')[0]
    finally:
        out.unlink(missing_ok=True)


def _download(v, step):
    step('Reading the link')
    meta = analysis.probe(v['url'])
    db.update_video(v['id'], title=meta['title'][:200], uploader=meta['uploader'], duration=meta['duration'] or 0)
    thumb = ''
    if meta['thumbnail']:
        try:
            thumb = _thumb_from_url(meta['thumbnail'])
        except Exception as e:
            log.info('thumbnail download failed: %s', e)
    reuse = db.book_video_for(v['url'])
    path = MEDIA / reuse['video'][len('/media/'):] if reuse else None
    if not (path and path.exists()):
        step('Downloading the video')
        path = analysis.download_media(v['url'], f'v{v["id"]}')
    if not thumb:
        thumb = _thumb_from_file(path, meta['duration'])
    duration = meta['duration'] or analysis._media_seconds(path) or 0
    db.update_video(v['id'], video=f'/media/video/{path.name}', thumb=thumb, duration=duration,
                    status='ready', step='', error='')


async def worker():
    db.requeue_videos()
    loop = asyncio.get_running_loop()
    while True:
        v = db.next_pending_video()
        if not v:
            await asyncio.sleep(2)
            continue
        db.update_video(v['id'], status='downloading', step='Queued')

        def step(text, vid=v['id']):
            db.update_video(vid, step=text)
            asyncio.run_coroutine_threadsafe(publish(vid), loop)

        await publish(v['id'])
        try:
            await asyncio.to_thread(_download, v, step)
        except Exception as e:
            log.warning('video %s failed: %s', v['id'], e)
            db.update_video(v['id'], status='failed', step='', error=str(e)[:400])
        await publish(v['id'])


# ── range work ────────────────────────────────────────────────────────────────

def _file(v):
    return MEDIA / v['video'][len('/media/'):]


def transcribed(url):
    """The library video for this link when it already has a whole transcript (and its file), else None."""
    v = db.video_by_url(url)
    return v if v and v['transcriptState'] == 'ready' and v.get('video') and _file(v).exists() else None


def files_of(v):
    """Every file the library made for this video, under data/media — minus any a slide book still plays.
    Copies saved to the user's own folders are not ours to delete."""
    urls = [v.get('video'), v.get('full')]
    urls += [x.get('url') for x in v.get('shorts') or []]
    for sub in v.get('subtitles') or []:
        urls += [sub.get('srt'), sub.get('vtt')]
    urls += [u for p in v.get('plans') or [] for r in p.get('renders') or [] for u in (r.get('url'), r.get('tg'))]
    urls += [im.get('url') for p in v.get('plans') or [] for im in p.get('images') or []]
    book = db.book_video_for(v['url'])
    keep = {book['video']} if book else set()
    keep |= {'/media/' + r for r in db.referenced_media()}   # a file a video slide plays
    keep |= {r['video'] for r in db.list_records() if r.get('video')}   # a record's download, which report shorts reuse
    out = []
    for u in dict.fromkeys(u for u in urls if u and u.startswith('/media/') and u not in keep):
        f = (MEDIA / u[len('/media/'):]).resolve()
        if MEDIA.resolve() in f.parents and f.is_file():
            out.append(f)
    return out


def purge(v):
    """Delete the video from the library and its files from disk. Returns how many files went."""
    files = files_of(v)
    db.delete_video(v['id'])
    _unlink(files)
    return len(files)


def _unlink(files, tries=20):
    # Windows refuses to delete a file that is still open (the preview streaming it), so retry until it is let go.
    held = []
    for f in files:
        try:
            f.unlink(missing_ok=True)
        except OSError:
            held.append(f)
    if held and tries:
        threading.Timer(3, _unlink, (held, tries - 1)).start()
    elif held:
        log.warning('could not delete %s', ', '.join(map(str, held)))


def already_note(v):
    return {'videoId': v['id'], 'title': v['title'] or v['url'],
            'warning': f'“{v["title"] or v["url"]}” is already in the library with a transcript. Reusing it — no new download or transcription.'}


def _safe_name(text):
    return ''.join(c for c in text if c not in '<>:"/\\|?*').strip()[:80] or 'clip'


def backfill():
    """Links that came by Telegram before the Videos window existed join the library — ONCE, ever. It ran at every
    start, so a video you deleted came back with the next restart ("Me at the Zoo", deleted 20 times, BUG-2089)."""
    if db.get_setting('videosBackfilled'):
        return
    for j in db.list_jobs(limit=500):
        if j['origin'] in ('studiomate-bot', 'telegram'):
            db.add_video(j['url'], j['origin'])
    db.set_setting('videosBackfilled', True)
