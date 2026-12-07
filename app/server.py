import asyncio, json, logging, mimetypes, re, subprocess, time
from pathlib import Path

from aiohttp import WSMsgType, web

import analysis, core, db, relay, shorts, tts, videos
from paths import DATA, DIST, FONTS, MEDIA, PORT, USER_SFX

log = logging.getLogger('slidebook')
routes = web.RouteTableDef()


def ok(data=None, status=200):
    return web.json_response(data if data is not None else {'ok': True}, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))


def already(body, what, at=None):
    """An AI action that was already done: the app asks before it runs again (409; resent with force)."""
    if body.get('force') or not what:
        return None
    when = f' on {time.strftime("%d %b %H:%M", time.localtime(at))}' if at else ''
    text = what.replace('{when}', when) if '{when}' in what else f'{what}{when}.'
    return web.json_response({'already': text}, status=409)


def bad(msg, status=400):
    return web.json_response({'error': msg}, status=status)


def book_or_404(book_id):
    b = db.get_book(book_id)
    if not b:
        raise web.HTTPNotFound(text='no such book')
    return b


# ── pages ─────────────────────────────────────────────────────────────────────

def _page(name):
    async def handler(_):
        f = DIST / name
        if not f.exists():
            return web.Response(text='Frontend not built — run npm run build in web/.', status=500)
        return web.FileResponse(f, headers={'Cache-Control': 'no-store'})
    return handler


# ── books ─────────────────────────────────────────────────────────────────────

@routes.get('/api/books')
async def books(_):
    return ok(db.list_books())


@routes.get('/api/books/open')
async def book_open(_):
    """The book open in the editor (for the bot's "add to the open SlideBook")."""
    bid = (core.state.get('view') or {}).get('bookId')
    b = db.get_book(bid) if bid else None
    return ok({'bookId': b['id'], 'title': b['title'], 'pages': len(b['manifest'])} if b else {'bookId': None})


@routes.post('/api/books')
async def book_create(req):
    body = await req.json()
    b = db.create_book((body.get('title') or 'Untitled book').strip()[:120], group=body.get('group', ''))
    await core.book_changed(b['id'])
    return ok(b)


@routes.get('/api/books/{id}')
async def book_get(req):
    return ok(book_or_404(req.match_info['id']))


@routes.patch('/api/books/{id}')
async def book_patch(req):
    bid = req.match_info['id']
    book_or_404(bid)
    body = await req.json()
    b = db.update_book(bid, **{k: v for k, v in body.items() if k in ('title', 'group', 'styles', 'cardAspect')})
    await core.book_changed(bid)
    if 'styles' in body:
        await core.refresh_clip(bid)
    return ok(b)


@routes.delete('/api/books/{id}')
async def book_delete(req):
    bid = req.match_info['id']
    db.delete_book(bid)
    for key in ('view', 'live'):
        if core.state[key] and core.state[key]['bookId'] == bid:
            await core.control('unair') if key == 'live' else None
            core.state[key] = None
            db.set_setting(key, None)
    await core.book_changed(bid)
    await core.broadcast(core.snapshot())
    return ok()


def _after(v):
    try:
        return int(v) if v not in (None, '', 'null') else None
    except ValueError:
        return None


@routes.post('/api/books/{id}/pages/files')
async def pages_files(req):
    """Images and PDFs from disk, in the order given, inserted after `afterIndex` (0-based count)."""
    bid = req.match_info['id']
    book_or_404(bid)
    reader = await req.multipart()
    after, pages = None, []
    while (part := await reader.next()) is not None:
        if part.name == 'afterIndex':
            after = _after(await part.text())
            continue
        fname = part.filename or 'file'
        ext = Path(fname).suffix.lower()
        if ext in core.VIDEO_EXTS:
            # Streamed to disk (a video can be hundreds of MB), named by its content so a re-add reuses the file.
            import hashlib
            (MEDIA / 'video').mkdir(parents=True, exist_ok=True)
            tmp, h = MEDIA / 'video' / f'up-{time.time_ns()}{ext}', hashlib.sha1()
            with open(tmp, 'wb') as f:
                while chunk := await part.read_chunk(1 << 20):
                    h.update(chunk)
                    f.write(chunk)
            dest = MEDIA / 'video' / f'slide-{h.hexdigest()[:16]}{ext}'
            if dest.exists():
                tmp.unlink()
            else:
                tmp.replace(dest)
            try:
                pages.append(await asyncio.to_thread(core.video_page, dest, Path(fname).stem))
            except analysis.AnalysisError:
                continue
            continue
        data = await part.read(decode=False)
        if ext == '.pdf':
            pages += await asyncio.to_thread(core.pdf_pages, bytes(data))
        else:
            try:
                ref, aspect = core.write_image(bytes(data), ext)
            except Exception:
                continue
            pages.append({'id': db.new_id('img-'), 'kind': 'image', 'ref': ref, 'aspect': aspect, 'label': Path(fname).stem[:40]})
    if not pages:
        return bad('no readable image, PDF or video in the upload')
    b = await core.edit_manifest(bid, lambda m: core.insert_pages(m, pages, after))
    return ok({'book': b, 'added': len(pages)})


async def add_video_slide(bid, url, label=''):
    """A link as a video slide at the end of the book: the Videos library's copy when it has one,
    otherwise downloaded (in the background; the slide appears when the file is in)."""
    lib = db.video_by_url(url)
    if lib and lib.get('video'):
        path = MEDIA / lib['video'][len('/media/'):]
        label = label or lib.get('title') or ''
    else:
        await core.broadcast({'type': 'videoFetch', 'bookId': bid, 'status': 'running'})
        path = await asyncio.to_thread(analysis.download_media, url, f'slide-{int(time.time())}')
    page = await asyncio.to_thread(core.video_page, path, label or path.stem)
    b = await core.edit_manifest(bid, lambda m: core.insert_pages(m, [page]))
    await core.broadcast({'type': 'videoFetch', 'bookId': bid, 'status': 'done'})
    return b, page


@routes.post('/api/books/{id}/pages/video')
async def pages_video(req):
    bid = req.match_info['id']
    book_or_404(bid)
    url = ((await req.json()).get('url') or '').strip()
    if not url.startswith(('http://', 'https://')):
        return bad('Paste a video link.')

    async def run():
        try:
            await add_video_slide(bid, url)
        except Exception as e:
            log.exception('video slide failed')
            await core.broadcast({'type': 'videoFetch', 'bookId': bid, 'status': 'failed', 'error': str(e)[:300]})
    asyncio.ensure_future(run())
    return ok({'started': True})


@routes.post('/api/books/{id}/pages/card')
async def page_card(req):
    bid = req.match_info['id']
    book_or_404(bid)
    body = await req.json()
    kind = body.get('kind') if body.get('kind') in ('claim', 'fallacy') else 'claim'
    card = {'title': '', 'body': '', 'verdict': 'FALSE' if kind == 'claim' else '', 'severity': 'MEDIUM' if kind == 'claim' else '',
            'passage': '', 'sources': [], **(body.get('card') or {})}
    page = {'id': db.new_id('c-'), 'kind': kind, 'card': card}
    b = await core.edit_manifest(bid, lambda m: core.insert_pages(m, [page], _after(body.get('afterIndex'))))
    return ok({'book': b, 'page': page})


@routes.patch('/api/books/{id}/pages/{pid}')
async def page_patch(req):
    bid, pid = req.match_info['id'], req.match_info['pid']
    book_or_404(bid)
    body = await req.json()

    def fn(m):
        for p in m:
            if p['id'] == pid:
                if 'hidden' in body:
                    p['hidden'] = bool(body['hidden'])
                if 't' in body and p['kind'] not in db.CARD_KINDS:
                    if body['t'] is None:
                        p.pop('t', None)
                    else:
                        p['t'] = float(body['t'])
                if 'card' in body and p['kind'] in db.CARD_KINDS:
                    p['card'] = {**p.get('card', {}), **body['card']}
                if 'kind' in body and body['kind'] in ('claim', 'fallacy') and p['kind'] in ('claim', 'fallacy'):
                    p['kind'] = body['kind']
        return m
    return ok(await core.edit_manifest(bid, fn))


@routes.post('/api/books/{id}/pages/delete')
async def pages_delete(req):
    bid = req.match_info['id']
    book_or_404(bid)
    ids = set((await req.json()).get('pageIds') or [])
    return ok(await core.edit_manifest(bid, lambda m: [p for p in m if p['id'] not in ids]))


@routes.post('/api/books/{id}/pages/reorder')
async def pages_reorder(req):
    bid = req.match_info['id']
    book_or_404(bid)
    body = await req.json()
    frm, to = int(body['from']) - 1, int(body['to']) - 1

    def fn(m):
        if 0 <= frm < len(m) and 0 <= to < len(m):
            p = m.pop(frm)
            m.insert(to, p)
            # An image or video slide joins the time slot it is moved into: moved up, the one of the slide now
            # below it; moved down, the one above. A card keeps its own statement time.
            if p.get('kind') not in db.CARD_KINDS:
                nb = (m[to + 1] if to + 1 < len(m) else None) if to < frm else (m[to - 1] if to > 0 else None)
                t = core.seg_time(nb)
                if t is None:
                    p.pop('t', None)
                else:
                    p['t'] = t
        return m
    return ok(await core.edit_manifest(bid, fn))


@routes.post('/api/books/{id}/pages/copy')
async def pages_copy(req):
    bid = req.match_info['id']
    book_or_404(bid)
    body = await req.json()
    src = book_or_404(body['fromBookId'])
    want = body.get('pageIds') or []
    picked = [p for pid in want for p in src['manifest'] if p['id'] == pid]
    styles = src['styles'].get('pages') or {}
    copies, style_copies = [], {}
    for p in picked:
        c = json.loads(json.dumps(p))
        c['id'] = db.new_id('c-' if p['kind'] in db.CARD_KINDS else 'img-')
        copies.append(c)
        if p['id'] in styles:
            style_copies[c['id']] = styles[p['id']]
    if style_copies:
        dst = db.get_book(bid)
        st = dst['styles']
        st['pages'] = {**(st.get('pages') or {}), **style_copies}
        db.update_book(bid, styles=st)
    return ok(await core.edit_manifest(bid, lambda m: core.insert_pages(m, copies, _after(body.get('afterIndex')))))


@routes.post('/api/media/audio')
async def media_audio(req):
    reader = await req.multipart()
    part = await reader.next()
    data = await part.read(decode=False)
    return ok({'url': core.write_audio(bytes(data), Path(part.filename or 'a.mp3').suffix)})


@routes.get('/media/{path:.+}')
async def media(req):
    p = (MEDIA / req.match_info['path']).resolve()
    if MEDIA.resolve() not in p.parents or not p.is_file():
        raise web.HTTPNotFound()
    # Videos are never cached: Chrome lets only one request at a time fill a cache entry, so while one
    # player was still buffering a long file, the next player of the same file sat with nothing loaded
    # (the blank clip box). They are local and range-read, so caching bought nothing.
    if req.match_info['path'].startswith('video/'):
        return web.FileResponse(p, headers={'Cache-Control': 'no-store'})
    # Everything else is checked with the server on every use (BUG-2078): thumbnails, card pictures, voices and frames
    # are rewritten IN PLACE under the same name (words laid on again, a retitle, a rebuild), and "immutable for a
    # year" kept the old picture on screen. An unchanged file costs one 304; a changed one shows at once.
    return web.FileResponse(p, headers={'Cache-Control': 'no-cache'})


# ── fonts (the bundled library; the renderer asks /api/titles/fonts/<id>.ttf) ─

@routes.get('/api/fonts')
async def fonts(_):
    out = []
    if FONTS.exists():
        for f in sorted(FONTS.iterdir()):
            if f.suffix.lower() in ('.ttf', '.otf'):
                out.append({'family': f.stem, 'label': f.stem.replace('-', ' ').replace('_', ' '), 'url': f'/api/titles/fonts/{f.name}'})
    return ok(out)


@routes.get('/api/titles/fonts/{name}')
async def font_file(req):
    """A font from SlideBook's store, else from StudioMate's library (data/fonts) — the Thumbnail Maker's saved text
    styles name faces from that one library (StudioMate rule 18)."""
    from paths import STUDIOMATE
    for root in (FONTS, STUDIOMATE / 'data' / 'fonts'):
        p = (root / req.match_info['name']).resolve()
        if root.resolve() in p.parents and p.is_file():
            return web.FileResponse(p, headers={'Cache-Control': 'public, max-age=86400'})
    raise web.HTTPNotFound()


# ── control + live state ──────────────────────────────────────────────────────

@routes.get('/api/state')
async def get_state(_):
    return ok(core.snapshot())


@routes.post('/api/control')
async def post_control(req):
    body = await req.json()
    return ok(await core.control(body.get('action'), body.get('bookId'), body.get('page'), body.get('target') == 'live',
                                 replay=bool(body.get('replay')), edit=bool(body.get('edit'))))


@routes.post('/api/plain')
async def post_plain(req):
    core.plain = bool((await req.json()).get('on'))
    db.set_setting('plain', core.plain)
    await core.broadcast(core.snapshot({'event': 'plain'}))
    return ok({'plain': core.plain})


@routes.post('/api/cue')
async def post_cue(req):
    """Ask the Video window to jump to a second of the book's source video."""
    body = await req.json()
    await core.broadcast({'type': 'cue', 'bookId': body.get('bookId'), 't': float(body.get('t') or 0)})
    return ok()


@routes.post('/api/due')
async def post_due(req):
    """The Video window, following the slides, has played past the next card's moment: the editor
    pulses that page so the presenter knows to step. Never steps by itself (SLIDEBOOK_PLAN.md §11.5)."""
    body = await req.json()
    await core.broadcast({'type': 'due', 'bookId': body.get('bookId'), 'page': body.get('page')})
    return ok()


_fetching = set()


@routes.post('/api/books/{id}/video/fetch')
async def video_fetch(req):
    """Download a book's source video for the canvas (books analysed before it was kept had audio only)."""
    bid = req.match_info['id']
    b = book_or_404(bid)
    url = (b.get('source') or {}).get('url')
    if not url:
        raise web.HTTPBadRequest(text='This book has no source link.')
    if bid in _fetching:
        return ok({'fetching': True})
    _fetching.add(bid)

    async def run():
        await core.broadcast({'type': 'videoFetch', 'bookId': bid, 'status': 'running'})
        try:
            path = await asyncio.to_thread(analysis.download_media, url, f'book{bid}')
            cur = db.get_book(bid)
            if cur:
                db.update_book(bid, source={**(cur.get('source') or {}), 'video': f'/media/video/{path.name}'})
                await core.book_changed(bid)
            await core.broadcast({'type': 'videoFetch', 'bookId': bid, 'status': 'done'})
        except Exception as e:
            log.exception('video fetch failed')
            await core.broadcast({'type': 'videoFetch', 'bookId': bid, 'status': 'failed', 'error': str(e)[:300]})
        finally:
            _fetching.discard(bid)
    asyncio.ensure_future(run())
    return ok({'fetching': True})


@routes.get('/api/poster/{name}')
async def poster(req):
    """One frame of a book's video as a JPEG — what a clip shows while it flies in and before it plays,
    and all a frozen clip ever needs. Made once by ffmpeg and cached (an image, so cacheable)."""
    try:
        t = float(req.query.get('t', '0'))
    except ValueError:
        raise web.HTTPBadRequest()
    p = await asyncio.to_thread(core.poster_file, req.match_info['name'], t)
    if not p:
        raise web.HTTPNotFound()
    return web.FileResponse(p, headers={'Cache-Control': 'public, max-age=31536000, immutable'})


@routes.post('/api/transport')
async def post_transport(req):
    """The clip panel's play / pause: every window showing a clip follows it (the canvas, `/output`)."""
    body = await req.json()
    if body.get('action') in ('play', 'pause'):
        await core.broadcast({'type': 'transport', 'bookId': body.get('bookId'), 'action': body['action']})
    elif body.get('action') == 'seek':
        await core.broadcast({'type': 'transport', 'bookId': body.get('bookId'), 'action': 'seek', 't': float(body.get('t') or 0)})
    return ok()


@routes.post('/api/clipclock')
async def post_clipclock(req):
    """`/output`'s playhead for the clip on air, ~4 times a second; the canvas copy follows it."""
    body = await req.json()
    await core.broadcast({'type': 'clipclock', 'seq': body.get('seq'), 't': float(body.get('t') or 0), 'playing': bool(body.get('playing'))})
    return ok()


@routes.post('/api/books/{id}/video/loudness')
async def video_loudness(req):
    """Bring a book's already-downloaded video to broadcast loudness (files fetched before the pass)."""
    bid = req.match_info['id']
    b = book_or_404(bid)
    rel = (b.get('source') or {}).get('video') or ''
    if not rel.startswith('/media/'):
        raise web.HTTPBadRequest(text='This book has no downloaded video.')
    src = MEDIA / rel[len('/media/'):]
    path = await asyncio.to_thread(analysis.normalize_audio, src)
    if path != src or path.stem.endswith('.loud'):
        cur = db.get_book(bid)
        db.update_book(bid, source={**(cur.get('source') or {}), 'video': f'/media/video/{path.name}'})
        await core.book_changed(bid)
    return ok({'video': f'/media/video/{path.name}', 'normalized': path.stem.endswith('.loud')})


@routes.post('/api/clip')
async def post_clip(req):
    """`/output`: `here` (a heartbeat, so a step knows the clip will be played) or `done` (the clip
    before a card has played out, so the card may show)."""
    body = await req.json()
    if body.get('phase') == 'done':
        await core.clip_done(body.get('bookId'), body.get('page'), body.get('seq'))
    else:
        core.player_seen = time.time()
    # The heartbeat's answer: is the sound-effect source open? Then the output leaves the slide-change
    # sound to it, so OBS has the effect on a fader of its own.
    return ok({'sfx': time.time() - core.sfx_seen < 8})


@routes.post('/api/sfx')
async def post_sfx(req):
    """`/sfx` (the OBS sound-effect source) is open."""
    core.sfx_seen = time.time()
    return ok()


@routes.get('/ws')
async def ws_handler(req):
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(req)
    core.clients.add(ws)
    await ws.send_str(json.dumps(core.snapshot()))
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT and msg.data == 'ping':
                await ws.send_str('{"type":"pong"}')
    finally:
        core.clients.discard(ws)
    return ws


# ── analysis queue ────────────────────────────────────────────────────────────

@routes.post('/api/analyse')
async def analyse(req):
    """A link to analyse — pasted in the app, or sent by StudioMate's bot with the Mini App's answers
    (`kind`, `examine`, `speakers`, `stanceId`, `lang`, `expectation`, `mode`, `notify`)."""
    body = await req.json()
    url = (body.get('url') or '').strip()
    if not url.startswith(('http://', 'https://')):
        return bad('paste a full link (https://…)')
    # Picked up from Telegram with no action chosen (a group post, a link with no menu): into the library only, no AI
    # at all — and never a video that was deleted before (Nishad, 2026-12-03, BUG-2120).
    if body.get('libraryOnly'):
        if db.is_ignored(videos.url_hash(url)):
            return ok({'skipped': True, 'existing': {'warning': 'This video was deleted from SlideBook before, so it is not picked up again. Paste it in SlideBook to bring it back.'}})
        v = await videos.ingest(url, body.get('origin') or 'telegram', sender=body.get('sender'))
        return ok({'libraryOnly': True, 'videoId': v['id']})
    # Anything asked for on purpose brings a deleted video back.
    db.unignore(videos.url_hash(url))
    # A recording of an inaudible opening, uploaded in StudioMate's link menu (BUG-2206): stored with the video before
    # anything is downloaded or transcribed, so every copy of it carries the fixed sound.
    if (oa := body.get('openingAudio')) and oa.get('path'):
        try:
            import audiofix
            audiofix.save(url, oa['path'], float(oa.get('offset') or 0), float(oa['until']))
        except (OSError, KeyError, TypeError, ValueError) as e:
            return bad(f'the opening audio could not be used: {e}')
    book_id = body.get('bookId')
    if body.get('mode') == 'live':
        book_id = (core.state.get('live') or {}).get('bookId')
    opts = {k: body[k] for k in ('language', 'stanceId', 'instruction', 'kind', 'examine', 'speakers', 'context', 'expectation', 'notify', 'transcribeOnly', 'debunk', 'book')
            if body.get(k)}
    # The slide-book menu's "into the book on air / this book" asks for a book; nothing else makes one (GAP-26).
    if book_id:
        opts['book'] = True
    if body.get('lang') in LANGS:
        opts['language'] = LANGS[body['lang']]
    known = videos.transcribed(url) if body.get('kind') not in ('debate', 'panel') else None
    keys = ('kind', 'language', 'stanceId', 'instruction', 'examine', 'speakers', 'expectation')
    prev = next((j for j in db.done_jobs(url) if not j['options'].get('video')
                 and all(j['options'].get(k) == opts.get(k) for k in keys)), None)
    prev_note = 'This link was already analysed with the same settings' if prev else ''
    if (body.get('origin') or 'app') == 'app' and (r := already(body, prev_note, prev and prev['updated_at'])):
        return r
    if (body.get('origin') or 'app') != 'app':
        asyncio.ensure_future(videos.ingest(url, body['origin'], sender=body.get('sender')))
    jid = db.enqueue(url, body.get('origin') or 'app', mode='append' if book_id else 'new', book_id=book_id,
                     chat_id=(body.get('notify') or {}).get('chatId'), options=opts)
    job = db.get_job(jid)
    await core.broadcast({'type': 'job', 'job': job})
    warn = ' '.join(x for x in ((videos.already_note(known) or {}).get('warning', '') if known else '',
                                 prev_note + ' — analysing it again.' if prev else '') if x)
    return ok({**job, 'existing': {**(videos.already_note(known) if known else {}), 'warning': warn}} if warn else job)


LANGS = {'ml': 'Malayalam', 'en': 'English'}


@routes.get('/api/stances')
async def stances(_):
    crit = analysis.critique()
    return ok({'activeId': crit['activeId'], 'stances': [{'id': s['id'], 'name': s['name']} for s in crit['stances']]})


@routes.get('/api/jobs')
async def jobs(_):
    return ok(db.list_jobs())


@routes.post('/api/jobs/{id}/retry')
async def job_retry(req):
    jid = int(req.match_info['id'])
    db.update_job(jid, status='pending', attempts=0, next_at=0, error='', step='Queued')
    await core.broadcast({'type': 'job', 'job': db.get_job(jid)})
    return ok()


@routes.post('/api/jobs/{id}/drop')
async def job_drop(req):
    """A held request the sender no longer wants. What they typed stays, for the next menu."""
    jid = int(req.match_info['id'])
    db.update_job(jid, status='failed', step='Dropped by you')
    await core.broadcast({'type': 'job', 'job': db.get_job(jid)})
    return ok()


# ── records: the text record of each video, and the Claude runs made from it ──

def record_or_404(rid, full=True):
    r = db.get_record(int(rid), full)
    if not r:
        raise web.HTTPNotFound(text='no such record')
    return r


def _record_summary(r):
    runs = db.list_runs(r['vkey'])
    analyses = [x for x in runs if x['kind'] == 'analyse']
    jobs = core.video_jobs(r['vkey'])
    return {**r, 'videoId': analysis.youtube_id(r['url']), 'analyses': len(analyses), 'requests': len(jobs),
            'lastJob': core.job_summary(jobs[0] if jobs else None),
            'asks': sum(1 for x in runs if x['kind'] == 'ask'), 'reports': sum(1 for x in runs if x['kind'] == 'report'),
            'lastBookId': next((x['book_id'] for x in analyses if x['book_id']), None),
            'virality': (db.get_setting(f'virality:{r["id"]}') or {}).get('score')}


@routes.get('/api/records')
async def records_list(_):
    return ok([_record_summary(r) for r in db.list_records()])


@routes.get('/api/records/{id}')
async def record_get(req):
    r = record_or_404(req.match_info['id'])
    return ok({**_record_summary({k: v for k, v in r.items() if k != 'lines'}), 'lines': r['lines'], 'runs': db.list_runs(r['vkey']),
               'request': core.last_request(r['vkey'])})


@routes.get('/api/requests/last')
async def request_last(req):
    """What was typed last time for this link (any menu, any device), to fill the next menu with."""
    url = (req.query.get('url') or '').strip()
    if not url:
        return bad('need url')
    vkey = core.video_key(url)
    jobs = core.video_jobs(vkey)
    rec = db.latest_record(vkey)
    return ok({'request': core.last_request(vkey), 'lastJob': core.job_summary(jobs[0] if jobs else None),
               'requests': len(jobs), 'recordId': rec['id'] if rec else None})


@routes.get('/api/records/{id}/transcript.txt')
async def record_text(req):
    import reasoning
    r = record_or_404(req.match_info['id'])
    return web.Response(text=f'{r["title"]}\n{r["url"]}\n\n{reasoning.record_text(r)}\n', content_type='text/plain', charset='utf-8')


@routes.put('/api/records/{id}/names')
async def record_names(req):
    r = record_or_404(req.match_info['id'], full=False)
    names = {str(k): str(v).strip() for k, v in ((await req.json()).get('names') or {}).items() if str(v).strip()}
    return ok(db.set_record_names(r['id'], names))


@routes.post('/api/records/{id}/reanalyse')
async def record_reanalyse(req):
    """A fresh Claude analysis of the saved record, optionally refining an earlier run with feedback."""
    r = record_or_404(req.match_info['id'], full=False)
    body = await req.json()
    if body.get('baseRun') and not db.get_run(int(body['baseRun'])):
        return bad('no such earlier analysis')
    # A field the menu left out keeps what was typed before for this video, so a bare re-run never drops it.
    prev = {k: v for k, v in core.last_request(r['vkey']).items() if k in ('kind', 'examine', 'speakers', 'context', 'expectation', 'language')}
    given = {k: body[k] for k in ('prompt', 'baseRun', 'examine', 'language', 'notify', 'kind', 'speakers', 'context', 'expectation') if k in body}
    opts = {k: v for k, v in {'recordId': r['id'], **prev, **given}.items() if v}
    jid = db.enqueue(r['url'], body.get('origin') or 'app', chat_id=(body.get('notify') or {}).get('chatId'), options=opts)
    job = db.get_job(jid)
    await core.broadcast({'type': 'job', 'job': job})
    return ok(job)


@routes.post('/api/records/{id}/ask')
async def record_ask(req):
    import reasoning
    r = record_or_404(req.match_info['id'])
    q = ((await req.json()).get('question') or '').strip()
    if not q:
        return bad('ask a question')
    try:
        a = await asyncio.to_thread(reasoning.ask, r, q)
    except reasoning.ClaudeError as e:
        return bad(str(e), 502)
    run = db.add_run(r['vkey'], r['id'], 'ask', q, a['model'], a['answer'], {**a['usage'], 'cost': a['cost']})
    return ok({'answer': a['answer'], 'runId': run['id'], 'url': r['url'], 'videoId': analysis.youtube_id(r['url']), 'title': r['title']})


async def _write_reports(r, request, base, languages, deliver=None):
    """Claude writes each report in turn (the second reads the record from the prompt cache). With
    `deliver` (a Telegram chat id) each one goes to StudioMate's bot as soon as it is saved."""
    import reasoning
    made = []
    for language in languages:
        try:
            run = await asyncio.to_thread(core.write_report, r, request, base, language)
        except reasoning.ClaudeError as e:
            if deliver:
                await relay.post({'type': 'slidebook-report', 'chatId': deliver, 'error': str(e), 'title': r['title']})
            if made or deliver:
                break
            raise
        made.append({'runId': run['id'], 'version': run['version'], 'language': language, 'title': json.loads(run['result']).get('title', '')})
        if deliver:
            await relay.post({'type': 'slidebook-report', 'runId': run['id'], 'chatId': deliver})
    if request:
        asyncio.ensure_future(asyncio.to_thread(reasoning.learn_guidance, request))
    return made


@routes.post('/api/records/{id}/report')
async def record_report(req):
    """A phone report written by Claude from the record and an analysis (the given run, else the newest),
    shaped by the free-text request and the learned report preferences. The request is then folded into
    those preferences, so the next report starts closer to what is wanted. In the video's own language unless one is
    named (Nishad, 2026-12-03: one report, never an automatic pair). With `deliver` it answers at once and the PDFs follow in Telegram."""
    import reasoning
    r = record_or_404(req.match_info['id'])
    body = await req.json()
    request = (body.get('request') or '').strip()
    runs = db.list_runs(r['vkey'], 'analyse')
    base = db.get_run(int(body['runId'])) if body.get('runId') else (runs[0] if runs else None)
    languages = [body['language']] if body.get('language') in ('English', 'Malayalam') else [core.report_language(r)]
    if body.get('deliver'):
        asyncio.ensure_future(_write_reports(r, request, base, languages, int(body['deliver'])))
        return ok({'queued': True, 'languages': languages, 'title': r['title']})
    try:
        made = await _write_reports(r, request, base, languages)
    except reasoning.ClaudeError as e:
        return bad(str(e), 502)
    return ok({'reports': made, 'runId': made[0]['runId'], 'url': r['url'], 'videoId': analysis.youtube_id(r['url']), 'title': r['title']})


@routes.get('/api/reports')
async def reports_list(_):
    """Every saved report, newest first, with the transcript it was written from."""
    out = []
    for rec in db.list_records():
        lib = db.video_by_url(rec['url'])
        thumb = f'/media/{lib["thumb"]}' if lib and lib.get('thumb') else ''
        for run in db.list_runs(rec['vkey'], 'report'):
            try:
                result = json.loads(run['result'])
            except ValueError:
                result = {}
            title = result.get('title', '')
            # The original video's picture: the report's own cover frame, else the Videos library thumbnail.
            cover = result.get('cover') if str(result.get('cover') or '').startswith('/media/') else thumb
            out.append({'id': run['id'], 'version': run['version'], 'request': run['prompt'], 'title': title, 'createdAt': run['created_at'], 'cover': cover,
                        'language': (run.get('usage') or {}).get('language', ''),
                        'recordId': rec['id'], 'recordTitle': rec['title'], 'url': rec['url'], 'sourceTag': core.source_tag(rec['url'], rec['id'])})
    return ok(sorted(out, key=lambda x: -x['createdAt']))


@routes.post('/api/books/{id}/debunk')
async def book_debunk(req):
    """The Slides tab's One-click debunk: a DRAFT debunk short laid out as this book is (BUG-2063)."""
    import report_shorts
    try:
        out = await asyncio.to_thread(report_shorts.from_book, req.match_info['id'])
    except analysis.AnalysisError as e:
        return bad(str(e))
    await videos.publish(out['videoId'])
    return ok(out)


@routes.get('/api/books/{id}/project')
async def book_project(req):
    """The book's project number — its video's transcript record, the number the Assets panel and the shorts carry."""
    b = db.get_book(req.match_info['id'])
    if not b:
        raise web.HTTPNotFound()
    src = b.get('source') or {}
    rec = db.get_record(src['recordId'], full=False) if src.get('recordId') else (db.latest_record(core.video_key(src['url'])) if src.get('url') else None)
    return ok({'project': rec['id'] if rec else None})


@routes.get('/api/books/{id}/reports')
async def book_reports(req):
    """Every report whose tally is read from this book — what has to be republished after a correction."""
    bid = req.match_info['id']
    out = []
    for rec in db.list_records():
        for run in db.list_runs(rec['vkey'], 'report'):
            b = analysis.report_book(run, rec)
            if b and b['id'] == bid:
                out.append(run['id'])
    return ok(out)


@routes.get('/api/runs/{id}/report.html')
async def run_report_html(req):
    import report_html
    run = db.get_run(int(req.match_info['id']))
    if not run or run['kind'] != 'report':
        raise web.HTTPNotFound(text='no such report')
    rec = db.get_record(run['record_id'], full=False) or {}
    page = report_html.render(json.loads(run['result']), url=rec.get('url', ''), video_id=analysis.youtube_id(rec.get('url') or ''),
                              source=core.source_tag(rec.get('url', ''), rec.get('id')),
                              made_at=run['created_at'], screen=req.query.get('screen') == '1',
                              tally=analysis.report_tally(run, rec), language=(run.get('usage') or {}).get('language', ''), run_id=run['id'] if req.query.get('app') == '1' else None)
    return web.Response(text=page, content_type='text/html', charset='utf-8', headers={'Cache-Control': 'no-store'})


@routes.post('/api/runs/{id}/telegram')
async def run_to_telegram(req):
    """StudioMate's bot prints this report to a phone PDF and sends it to `chatId`, else the owner."""
    run = db.get_run(int(req.match_info['id']))
    if not run or run['kind'] != 'report':
        return bad('no such report')
    chat = ((await req.json()) if req.can_read_body else {}).get('chatId')
    await relay.post({'type': 'slidebook-report', 'runId': run['id'], **({'chatId': int(chat)} if chat else {})})
    return ok()


# ── news stories: fact-check report or debunk short, driven from StudioMate's bot (SLIDEBOOK_PLAN.md §14) ──

def _news(fn):
    async def handler(req):
        import news
        try:
            return await fn(req, news, (await req.json()) if req.can_read_body else {})
        except analysis.AnalysisError as e:
            return bad(str(e))
    return handler


@routes.get('/api/news')
@_news
async def news_list(req, news, body):
    return ok(news.listing())


@routes.post('/api/news/{id}/telegram')
@_news
async def news_to_telegram(req, news, body):
    """The report PDF, or with `short` the debunk short, sent to `chatId` through the bot."""
    news.send(int(req.match_info['id']), int(body.get('chatId') or 0), bool(body.get('short')))
    return ok()


@routes.post('/api/news')
@_news
async def news_create(req, news, body):
    return ok(news.create(body.get('url'), body.get('text'), body.get('notify')))


@routes.get('/api/news/{id}')
@_news
async def news_get(req, news, body):
    return ok(news.get(int(req.match_info['id'])))


@routes.get('/api/news/{id}/assets')
@_news
async def news_assets(req, news, body):
    return ok(await asyncio.to_thread(news.survey, int(req.match_info['id'])))


@routes.delete('/api/news/{id}')
@_news
async def news_delete(req, news, body):
    """The story and every file it made: pictures, voice-overs, renders, the Telegram copy and its work folders."""
    return ok(await asyncio.to_thread(news.delete, int(req.match_info['id'])))


@routes.post('/api/news/{id}/run')
@_news
async def news_run(req, news, body):
    news.start(int(req.match_info['id']), body.get('mode'), body.get('notify'))
    return ok()


# The explainer video made from a story (explainer.py, SLIDEBOOK_PLAN.md §15), driven by the Telegram Mini App.
@routes.get('/api/news/{id}/video')
@_news
async def news_video(req, news, body):
    import explainer
    return ok(explainer.state(int(req.match_info['id'])))


@routes.post('/api/news/{id}/video/suggest')
@_news
async def news_video_suggest(req, news, body):
    import explainer
    return ok(await asyncio.to_thread(explainer.suggest, int(req.match_info['id'])))


@routes.post('/api/news/{id}/video/plan')
@_news
async def news_video_plan(req, news, body):
    import explainer
    explainer.start(int(req.match_info['id']), body.get('plan') or {}, body.get('notify'))
    return ok(explainer.state(int(req.match_info['id'])))


@routes.post('/api/news/{id}/video/board')
@_news
async def news_video_board(req, news, body):
    import explainer
    return ok(await asyncio.to_thread(explainer.board_action, int(req.match_info['id']), body.get('action'), body.get('scenes'),
                                      body.get('index'), body.get('note') or ''))


@routes.post('/api/news/{id}/video/package')
@_news
async def news_video_package(req, news, body):
    import explainer
    return ok(explainer.package_action(int(req.match_info['id']), body.get('action'), body.get('title'), body.get('description'),
                                       body.get('hashtags'), body.get('note') or ''))


@routes.get('/api/news/{id}/report.html')
async def news_report_html(req):
    import news
    try:
        page = news.report_page(int(req.match_info['id']))
    except analysis.AnalysisError as e:
        raise web.HTTPNotFound(text=str(e))
    return web.Response(text=page, content_type='text/html', charset='utf-8', headers={'Cache-Control': 'no-store'})


@routes.get('/api/runs/{id}')
async def run_get(req):
    run = db.get_run(int(req.match_info['id']))
    if not run:
        raise web.HTTPNotFound(text='no such run')
    rec = db.get_record(run['record_id'], full=False) or {}
    return ok({**run, 'url': rec.get('url'), 'title': rec.get('title'), 'videoId': analysis.youtube_id(rec.get('url') or ''),
               'sourceTag': core.source_tag(rec.get('url') or '', rec.get('id'))})


# ── report shorts (a report point → a finished vertical Short) ───────────────

def _rs_bad(fn):
    async def handler(req):
        import report_shorts
        try:
            return await fn(req, report_shorts)
        except analysis.AnalysisError as e:
            return bad(str(e))
        except web.HTTPException:
            raise
        except Exception as e:
            # Anything unexpected still answers in JSON, so the page shows the reason instead of a parse error.
            log.exception('report shorts: %s failed', req.path)
            return bad(f'{type(e).__name__}: {e}', 500)
    return handler


@routes.get('/api/short-defaults')
@_rs_bad
async def short_defaults_get(_, rs):
    voices = await asyncio.to_thread(tts.voices)
    eleven = await asyncio.to_thread(tts.eleven_voices) if tts.eleven_key() else []
    return ok({'defaults': rs.defaults(), 'assets': rs.assets(), 'voices': voices, 'geminiVoices': list(tts.VOICES),
               'elevenVoices': [{'id': x['id'], 'name': x['name'], 'labels': x.get('labels') or ''} for x in eleven], 'paces': list(tts.PACES), 'provider': tts.provider()})


@routes.put('/api/short-defaults')
@_rs_bad
async def short_defaults_put(req, rs):
    return ok({'defaults': rs.set_defaults(await req.json())})


@routes.get('/api/tag-colors')
async def tag_colors_get(_):
    """Every verdict category and its colour — the report cards in the shorts and the report pages (BUG-2059)."""
    import report_html
    return ok(report_html.tag_colors())


@routes.put('/api/tag-colors')
async def tag_colors_put(req):
    import report_html
    return ok(report_html.set_tag_colors((await req.json()).get('colors') or {}))


@routes.get('/api/short-assets/library')
@_rs_bad
async def short_assets_library(req, rs):
    kind = req.query.get('kind')
    if kind not in ('music', 'outros'):
        return bad('kind is music or outros')
    return ok(rs.library(kind))


@routes.post('/api/short-assets')
@_rs_bad
async def short_assets_add(req, rs):
    body = await req.json()
    if body.get('kind') not in ('music', 'outros'):
        return bad('kind is music or outros')
    return ok({'added': rs.add_asset(body['kind'], str(body.get('path') or ''), str(body.get('name') or '')), 'assets': rs.assets()})


@routes.post('/api/short-assets/upload')
@_rs_bad
async def short_assets_upload(req, rs):
    kind = req.query.get('kind')
    if kind not in ('music', 'outros'):
        return bad('kind is music or outros')
    reader = await req.multipart()
    part = await reader.next()
    data = await part.read(decode=False)
    added = await asyncio.to_thread(rs.store_upload, kind, part.filename, bytes(data))
    return ok({'added': added, 'assets': rs.assets()})


@routes.delete('/api/short-assets/{kind}/{aid}')
@_rs_bad
async def short_assets_remove(req, rs):
    rs.remove_asset(req.match_info['kind'], req.match_info['aid'])
    return ok({'assets': rs.assets()})


@routes.get('/api/short-assets/file/{kind}/{aid}')
@_rs_bad
async def short_assets_file(req, rs):
    f = rs.asset(req.match_info['kind'], req.match_info['aid'])
    if not f:
        raise web.HTTPNotFound()
    return web.FileResponse(f, headers={'Cache-Control': 'no-store'})


@routes.get('/api/runs/{id}/items')
@_rs_bad
async def report_items(req, rs):
    return ok(rs.items(req.match_info['id']))


@routes.get('/api/runs/{id}/shorts')
@_rs_bad
async def report_shorts_status(req, rs):
    return ok(rs.status(req.match_info['id']))


async def _queue_report_short(rs, run_id, iid, force, lang=None):
    v, plan, made = await asyncio.to_thread(rs.make, run_id, iid, force, lang)
    if made:
        asyncio.ensure_future(shorts.queue_worker())
    await videos.publish(v['id'])
    return {'videoId': v['id'], 'planId': plan['id'], 'made': made, 'state': (plan.get('queue') or {}).get('state') or 'done'}


@routes.post('/api/runs/{id}/items/{iid}/short')
@_rs_bad
async def report_item_short(req, rs):
    body = (await req.json()) if req.can_read_body else {}
    return ok(await _queue_report_short(rs, req.match_info['id'], req.match_info['iid'], bool(body.get('force')), body.get('lang')))


@routes.get('/api/runs/{id}/items/{iid}/framing')
@_rs_bad
async def report_item_framing(req, rs):
    return ok(await asyncio.to_thread(rs.framing, req.match_info['id'], req.match_info['iid'], req.query.get('lang')))


@routes.get('/api/videos/{id}/faces')
@_rs_bad
async def video_faces(req, rs):
    return ok(await asyncio.to_thread(rs.faces_at, req.match_info['id'], req.query.get('t', '0')))


@routes.put('/api/videos/{id}/pins')
@_rs_bad
async def video_pins(req, rs):
    body = await req.json()
    return ok(rs.set_pins(int(req.match_info['id']), [float(x) for x in body['range']], body.get('pins') or []))


@routes.post('/api/runs/{id}/shorts')
@_rs_bad
async def report_shorts_many(req, rs):
    """Every point carrying the given tag (all timed points when none) into the queue; points already made are kept."""
    body = (await req.json()) if req.can_read_body else {}
    tag = body.get('tag') or ''
    out = []
    for it in rs.items(req.match_info['id']):
        if it['t'] and (not tag or it['tag'].upper() == tag.upper()):
            out.append(await _queue_report_short(rs, req.match_info['id'], it['id'], False, body.get('lang')))
    return ok(out)


@routes.post('/api/runs/{id}/shorts/debunk')
@_rs_bad
async def report_debunk(req, rs):
    """A debunk video from this report as ONE short in the given language (default the report's own): the points in
    `ids` when the operator picked them, else the `count` most ridiculous (Claude ranks them — one-click debunk).
    `chatId` gets the rendered file through StudioMate's bot."""
    body = (await req.json()) if req.can_read_body else {}
    # How many points: the body's `count`, else the record's saved debunk option (the Mini App / an operator asked
    # for "the 5 worst"), else 3.
    count = body.get('count')
    if not count:
        run = db.get_run(int(req.match_info['id']))
        count = (db.get_setting(f'debunk:{run["record_id"]}') or {}).get('count') if run else None
    out = await asyncio.to_thread(rs.debunk, req.match_info['id'], body.get('chatId'), body.get('lang'), int(count) if count else None,
                                  body.get('ids') or None, body.get('blur') if isinstance(body.get('blur'), bool) else None,
                                  body.get('parts') if isinstance(body.get('parts'), list) else None)
    asyncio.ensure_future(shorts.queue_worker())
    await videos.publish(out['videoId'])
    return ok(out)


DEBUNK_OPTS = ()   # the reports and thumbnail chips were retired 2026-12-03: one report in the video's language, thumbnails in the wizard


def rs_mod():
    import report_shorts
    return report_shorts


@routes.get('/api/records/{id}/debunk-options')
async def debunk_options_get(req):
    """The debunk's saved options for this video: how many points Claude picks (`count`)."""
    r = record_or_404(req.match_info['id'], full=False)
    return ok({'count': (db.get_setting(f'debunk:{r["id"]}') or {}).get('count') or 3, 'pointUsd': await asyncio.to_thread(core.debunk_point_usd)})


@routes.put('/api/records/{id}/debunk-options')
async def debunk_options_put(req):
    r = record_or_404(req.match_info['id'], full=False)
    body = await req.json()
    cur = db.get_setting(f'debunk:{r["id"]}') or {}
    cur.update({k: bool(body[k]) for k in DEBUNK_OPTS if k in body})
    if body.get('count'):
        cur['count'] = max(1, min(int(body['count']), rs_mod().MAX_CLIPS))
    db.set_setting(f'debunk:{r["id"]}', cur)
    return ok({**{k: bool(cur.get(k)) for k in DEBUNK_OPTS}, 'count': cur.get('count') or 3})


@routes.post('/api/videos/{id}/plans/{pid}/thumb-auto')
@_rs_bad
async def plan_thumb_auto(req, rs):
    """One thumbnail for a report short with no questions (prompt drafted if needed, picture drawn, sent to `chatId`):
    the Mini App's Vertical / Horizontal thumbnail buttons. Two Gemini calls. The vertical one becomes `report.thumb`
    (the cover), the landscape one `report.thumbH` (YouTube's)."""
    v = video_or_404(req)
    body = (await req.json()) if req.can_read_body else {}
    p = shorts.get_plan(v, int(req.match_info['pid']))
    r = p.get('report') or {}
    if not r.get('runId'):
        return bad('That short is not a report short.')
    aspect = body.get('aspect') if body.get('aspect') in rs.ASPECTS else '9:16'
    st = await asyncio.to_thread(rs.auto_thumb, r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect, body.get('chatId'))
    if st.get('url'):
        _plan_thumb(v['id'], p['id'], aspect, st['url'])
        await videos.publish(v['id'])
    return ok({'aspect': aspect, 'url': st.get('url') or '', 'title': st.get('title') or ''})


def _plan_thumb(vid, pid, aspect, url):
    """The short's own record of its thumbnails: `thumb` (vertical — the cover and the Reel's) and `thumbH` (landscape — YouTube's)."""
    cur = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
    shorts.save_plan(vid, pid, report={**cur, ('thumb' if aspect == '9:16' else 'thumbH'): url})


def _plan_run(req, rs):
    v = video_or_404(req)
    p = shorts.get_plan(v, int(req.match_info['pid']))
    r = p.get('report') or {}
    if not r.get('runId'):
        raise rs.ReportShortError('That short is not a report short.')
    return v, p, r


@routes.post('/api/runs/{id}/series')
@_rs_bad
async def series_make(req, rs):
    """Existing shorts of this report joined into a series, Ep 1… in the order of `planIds`."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.make_series, req.match_info['id'], [int(x) for x in (body.get('planIds') or [])]))


@routes.get('/api/runs/{id}/series/{sid}')
@_rs_bad
async def series_get(req, rs):
    return ok(await asyncio.to_thread(rs.series_state, req.match_info['id'], req.match_info['sid']))


@routes.post('/api/runs/{id}/series/{sid}/titles')
@_rs_bad
async def series_titles(req, rs):
    """Three series titles suggested from every episode's points (one Gemini call)."""
    return ok(await asyncio.to_thread(rs.series_titles, req.match_info['id'], req.match_info['sid']))


@routes.post('/api/runs/{id}/series/{sid}/title')
@_rs_bad
async def series_title(req, rs):
    """The series' one title: every episode titled "<title> — Ep n", both thumbnails per episode drawn with "<title> Ep n"
    (sent to `chatId` with the ✏️ button)."""
    body = await req.json()
    out = await asyncio.to_thread(rs.series_title, req.match_info['id'], req.match_info['sid'], body.get('title'), body.get('chatId'))
    for ep in out['episodes']:
        await videos.publish(ep['videoId'])
    return ok(out)


@routes.post('/api/runs/{id}/series/{sid}/picture')
@_rs_bad
async def series_picture(req, rs):
    """Nishad's own picture for the series (a file path the bot downloaded): the title and "Ep n" are drawn on by code."""
    body = await req.json()
    out = await asyncio.to_thread(rs.series_picture, req.match_info['id'], req.match_info['sid'], body.get('path'), body.get('chatId'))
    for ep in out.get('episodes') or []:
        await videos.publish(ep['videoId'])
    return ok(out)


@routes.get('/api/videos/{id}/plans/{pid}/thumb-refs')
@_rs_bad
async def plan_thumb_refs(req, rs):
    return ok(await asyncio.to_thread(rs.plan_thumb_refs, int(req.match_info['id']), int(req.match_info['pid']), req.query.get('aspect') or '9:16'))


@routes.post('/api/videos/{id}/plans/{pid}/thumb-generate')
@_rs_bad
async def plan_thumb_generate(req, rs):
    """The studio's one button: vertical + landscape from the canvas picture, the words and the prompt (BUG-2051)."""
    b = await req.json()
    return ok(await asyncio.to_thread(rs.generate_set, int(req.match_info['id']), int(req.match_info['pid']),
                                      b.get('name'), b.get('photo'), b.get('text'), b.get('prompt'), b.get('host', True) is not False,
                                      b.get('character') or '', b.get('subtitle') or '', b.get('textStyle'), b.get('photos') or []))


@routes.get('/api/thumb-host')
@_rs_bad
async def thumb_host(req, rs):
    return ok(rs.host_state())


@routes.put('/api/thumb-host')
@_rs_bad
async def thumb_host_save(req, rs):
    b = await req.json()
    return ok(await asyncio.to_thread(rs.host_save, b.get('image'), b.get('description'), bool(b.get('clearPhoto')), b.get('pick'), b.get('remove')))


@routes.get('/api/thumb-characters')
@_rs_bad
async def thumb_characters(req, rs):
    return ok(rs.characters_state())


@routes.put('/api/thumb-characters')
@_rs_bad
async def thumb_characters_save(req, rs):
    b = await req.json()
    return ok(await asyncio.to_thread(rs.characters_save, b.get('image'), b.get('noteUrl'), b.get('note'), b.get('remove')))


@routes.post('/api/videos/{id}/plans/{pid}/thumb-picture')
@_rs_bad
async def plan_thumb_picture(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.plan_new_picture, int(req.match_info['id']), int(req.match_info['pid']),
                                      body.get('aspect') or '9:16', body.get('picks'), body.get('text')))


@routes.post('/api/videos/{id}/thumbs/{name}/edit')
@_rs_bad
async def thumb_edit(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.edit_thumb, int(req.match_info['id']), req.match_info['name'], body.get('prompt'), body.get('aspect')))


@routes.post('/api/videos/{id}/thumbs/{name}/finish')
@_rs_bad
async def thumb_finish(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.finish_thumb, int(req.match_info['id']), req.match_info['name'],
                                      body.get('text'), body.get('style'), bool(body.get('gemini'))))


@routes.get('/api/videos/{id}/plans/{pid}/audio')
@_rs_bad
async def plan_audio(req, rs):
    return ok(await asyncio.to_thread(rs.audio_state, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.put('/api/videos/{id}/plans/{pid}/audio/map')
@_rs_bad
async def plan_audio_map(req, rs):
    """A point's map tour on or off (BUG-2090)."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.set_point_map, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), bool(body.get('on'))))


@routes.put('/api/videos/{id}/plans/{pid}/audio/tone')
@_rs_bad
async def plan_audio_tone(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.set_point_tone, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), str(body.get('tone') or '')))


@routes.post('/api/videos/{id}/plans/{pid}/audio/pictures/search')
@_rs_bad
async def plan_pictures_search(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.picture_search, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), body.get('prompt')))


@routes.post('/api/videos/{id}/plans/{pid}/audio/scenes')
@_rs_bad
async def plan_scenes(req, rs):
    body = await req.json() if req.can_read_body else {}
    return ok(await asyncio.to_thread(rs.scene_plan, int(req.match_info['id']), int(req.match_info['pid']), bool(body.get('force'))))


@routes.put('/api/videos/{id}/plans/{pid}/audio/scenes')
@_rs_bad
async def plan_scene_edit(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.scene_edit, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''),
                                      body.get('kind'), body.get('query')))


@routes.put('/api/videos/{id}/plans/{pid}/blur')
@_rs_bad
async def plan_blur(req, rs):
    b = await req.json()
    return ok(await asyncio.to_thread(rs.set_blur, int(req.match_info['id']), int(req.match_info['pid']), bool(b.get('on'))))


@routes.put('/api/videos/{id}/plans/{pid}/clip-subs')
@_rs_bad
async def plan_clip_subs(req, rs):
    b = await req.json()
    return ok(await asyncio.to_thread(rs.set_clip_subs, int(req.match_info['id']), int(req.match_info['pid']), bool(b.get('on'))))


@routes.get('/api/videos/{id}/plans/{pid}/render-log')
async def plan_render_log(req):
    v = video_or_404(req)
    pid = int(req.match_info['pid'])
    plan = next((p for p in v['plans'] if p['id'] == pid), None) or {}
    r = plan.get('report') or {}
    after = int(req.query['after']) if req.query.get('after', '').isdigit() else 0
    return ok(db.draft_log(v['id'], pid, r.get('runId'), r.get('itemId'), after))


@routes.get('/api/videos/{id}/plans/{pid}/lessons')
async def plan_lessons(req):
    import lessons
    return ok(lessons.state(int(req.match_info['id']), int(req.match_info['pid'])))


@routes.post('/api/videos/{id}/plans/{pid}/lessons/distil')
async def plan_lessons_distil(req):
    import lessons
    try:
        return ok(await asyncio.to_thread(lessons.distil, int(req.match_info['id']), int(req.match_info['pid'])))
    except ValueError as e:
        return bad(str(e))


@routes.put('/api/videos/{id}/plans/{pid}/good')
@_rs_bad
async def plan_good(req, rs):
    b = await req.json()
    return ok(await asyncio.to_thread(rs.mark_good, int(req.match_info['id']), int(req.match_info['pid']), str(b.get('itemId') or ''), bool(b.get('good'))))


@routes.put('/api/lessons/proposals/{pid}')
async def lessons_decide(req):
    import lessons
    b = await req.json()
    try:
        lessons.decide(req.match_info['pid'], bool(b.get('accept')), b.get('rule'))
    except ValueError as e:
        return bad(str(e))
    return ok(lessons.state())


@routes.delete('/api/lessons/guidance/{n}')
async def lessons_drop(req):
    import lessons
    lessons.drop_rule(int(req.match_info['n']))
    return ok(lessons.state())


@routes.get('/api/videos/{id}/plans/{pid}/audio/scenes/log')
@_rs_bad
async def plan_scenes_log(req, rs):
    return ok(rs.scenes_log(int(req.match_info['id']), int(req.match_info['pid'])))


@routes.put('/api/videos/{id}/plans/{pid}/audio/beats')
@_rs_bad
async def plan_audio_beats(req, rs):
    """A point's beats: {itemId, action: remove|retry|add, index, kind, what, mention} (BUG-2155)."""
    b = await req.json()
    return ok(await asyncio.to_thread(rs.beat_edit, int(req.match_info['id']), int(req.match_info['pid']), str(b.get('itemId') or ''),
                                      str(b.get('action') or ''), b.get('index'), b.get('kind'), b.get('what') or '', b.get('mention') or '',
                                      b.get('paper')))


@routes.post('/api/videos/{id}/plans/{pid}/audio/scenes/find')
@_rs_bad
async def plan_scenes_find(req, rs):
    return ok(await asyncio.to_thread(rs.scenes_find, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.post('/api/videos/{id}/plans/{pid}/audio/pictures/paste')
@_rs_bad
async def plan_pictures_paste(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.picture_paste, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), body.get('image')))


@routes.post('/api/videos/{id}/plans/{pid}/audio/pictures')
@_rs_bad
async def plan_pictures_pick(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.picture_pick, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''),
                                      body.get('url'), body.get('title'), body.get('mention'), body.get('credit')))


@routes.delete('/api/videos/{id}/plans/{pid}/audio/pictures')
@_rs_bad
async def plan_pictures_remove(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.picture_remove, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), body.get('url')))


@routes.put('/api/videos/{id}/plans/{pid}/audio/script')
@_rs_bad
async def plan_audio_script(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.set_point_script, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''),
                                      body.get('heading'), body.get('body')))


@routes.get('/api/videos/{id}/plans/{pid}/audio/sample')
@_rs_bad
async def plan_audio_sample_kept(req, rs):
    """The sample already made for the point's current text, played back with nothing worked out again (BUG-2164)."""
    out = await asyncio.to_thread(rs.kept_sample, int(req.match_info['id']), int(req.match_info['pid']), req.query.get('itemId') or '')
    return ok(out) if out else web.json_response({'error': 'not voiced yet'}, status=404)


@routes.post('/api/videos/{id}/plans/{pid}/audio/sample')
@_rs_bad
async def plan_audio_sample(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.sample_voice, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or '')))


# Each point reviewed in the Mini App after Debunk: OK, or Redo with a note (BUG-2131).
@routes.get('/api/videos/{id}/plans/{pid}/review')
@_rs_bad
async def plan_review(req, rs):
    return ok(await asyncio.to_thread(rs.review_state, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.put('/api/videos/{id}/plans/{pid}/review')
@_rs_bad
async def plan_review_ok(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.review_ok, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), body.get('ok') is not False))


@routes.post('/api/videos/{id}/plans/{pid}/review/redo')
@_rs_bad
async def plan_review_redo(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.review_redo, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), body.get('note')))


# Titles voiced again (BUG-2143): `ids` the points, none = every point.
@routes.post('/api/videos/{id}/plans/{pid}/audio/titles')
@_rs_bad
async def plan_audio_titles(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.redo_titles, int(req.match_info['id']), int(req.match_info['pid']), [str(x) for x in body.get('ids') or []]))


# One point rendered alone at 540x960 to look at before the real render (BUG-2121).
@routes.get('/api/videos/{id}/plans/{pid}/previews')
@_rs_bad
async def plan_previews(req, rs):
    import previews
    return ok(await asyncio.to_thread(previews.state, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.post('/api/videos/{id}/plans/{pid}/previews')
@_rs_bad
async def plan_preview_start(req, rs):
    import previews
    body = await req.json()
    return ok(await asyncio.to_thread(previews.start, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or '')))


# One point as a Short of its own: ElevenLabs voice, full size, ducked score into the outro (Nishad, 2026-12-05).
@routes.get('/api/videos/{id}/plans/{pid}/point-shorts')
@_rs_bad
async def plan_point_shorts(req, rs):
    import previews
    return ok(await asyncio.to_thread(previews.state, int(req.match_info['id']), int(req.match_info['pid']), True))


@routes.get('/api/videos/{id}/plans/{pid}/point-shorts/{iid}/price')
@_rs_bad
async def plan_point_short_price(req, rs):
    import previews
    return ok({'usd': await asyncio.to_thread(previews.short_usd, int(req.match_info['id']), int(req.match_info['pid']), req.match_info['iid'])})


@routes.post('/api/videos/{id}/plans/{pid}/point-shorts')
@_rs_bad
async def plan_point_short_start(req, rs):
    import previews
    body = await req.json()
    return ok(await asyncio.to_thread(previews.start, int(req.match_info['id']), int(req.match_info['pid']), str(body.get('itemId') or ''), True))


@routes.post('/api/videos/{id}/plans/{pid}/audio/refresh')
@_rs_bad
async def plan_audio_refresh(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.refresh_scripts, int(req.match_info['id']), int(req.match_info['pid']),
                                      body.get('ids'), bool(body.get('includeEdited'))))


def _take(fn):
    async def handler(req):
        import takes
        try:
            body = await req.json() if req.can_read_body else {}
            return ok(await asyncio.to_thread(fn, takes, int(req.match_info['id']), int(req.match_info['pid']), body))
        except analysis.AnalysisError as e:
            return bad(str(e))
        except Exception as e:
            log.exception('takes: %s failed', req.path)
            return bad(f'{type(e).__name__}: {e}', 500)
    return handler


# A camera take per point, recorded by OBS while the operator reads the teleprompter (BUG-2098).
routes.get('/api/videos/{id}/plans/{pid}/takes')(_take(lambda t, v, p, b: t.state(v, p)))
routes.get('/api/videos/{id}/plans/{pid}/takes/obs')(_take(lambda t, v, p, b: t.obs_ready()))
routes.post('/api/videos/{id}/plans/{pid}/takes/start')(_take(lambda t, v, p, b: t.start(v, p, str(b.get('itemId') or ''), b.get('heading') or '')))
routes.post('/api/videos/{id}/plans/{pid}/takes/stop')(_take(lambda t, v, p, b: t.stop(v, p, str(b.get('itemId') or ''), b.get('script') or '')))
routes.post('/api/videos/{id}/plans/{pid}/takes/review')(_take(lambda t, v, p, b: t.review(v, p, str(b.get('itemId') or ''))))
routes.put('/api/videos/{id}/plans/{pid}/takes/keep')(_take(lambda t, v, p, b: t.set_keep(v, p, str(b.get('itemId') or ''), b.get('keep') or {})))
routes.put('/api/videos/{id}/plans/{pid}/takes/use')(_take(lambda t, v, p, b: t.set_use(v, p, str(b.get('itemId') or ''), bool(b.get('use')))))
routes.post('/api/videos/{id}/plans/{pid}/takes/approve')(_take(lambda t, v, p, b: t.approve(v, p, str(b.get('itemId') or ''))))
routes.delete('/api/videos/{id}/plans/{pid}/takes')(_take(lambda t, v, p, b: t.remove(v, p, str(b.get('itemId') or ''))))


@routes.get('/api/videos/{id}/plans/{pid}/thumb-sets')
@_rs_bad
async def plan_thumb_sets(req, rs):
    return ok(await asyncio.to_thread(rs.thumb_sets, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.post('/api/videos/{id}/plans/{pid}/thumb-pick')
@_rs_bad
async def plan_thumb_pick(req, rs):
    b = await req.json()
    out = await asyncio.to_thread(rs.thumb_pick, int(req.match_info['id']), int(req.match_info['pid']), b.get('vertical') or '', b.get('landscape') or '')
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/thumb-use')
@_rs_bad
async def plan_thumb_use(req, rs):
    body = await req.json()
    out = await asyncio.to_thread(rs.thumb_use, int(req.match_info['id']), int(req.match_info['pid']), body.get('aspect') or '9:16', body.get('url'))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/thumb-upload')
@_rs_bad
async def plan_thumb_upload(req, rs):
    """Nishad's own thumbnail for one aspect, as a base64 image (`image`): cut to the aspect, kept as the short's (or
    the series') picture — "Ep n" stamped for a series. No model call."""
    body = await req.json()
    out = await asyncio.to_thread(rs.thumb_upload, int(req.match_info['id']), int(req.match_info['pid']),
                                  body.get('aspect') or '9:16', body.get('image'), body.get('chatId'))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.put('/api/runs/{id}/items/{iid}/text')
@_rs_bad
async def report_item_text_put(req, rs):
    """One point reworded in place (the report page's ✎ Edit, BUG-2037)."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.save_item_text, req.match_info['id'], req.match_info['iid'], body.get('headline'), body.get('text')))


@routes.get('/api/runs/{id}/report-edit')
@_rs_bad
async def report_edit_get(req, rs):
    return ok(await asyncio.to_thread(rs.report_editable, req.match_info['id']))


@routes.put('/api/runs/{id}/report-edit')
@_rs_bad
async def report_edit_put(req, rs):
    """The report edited by hand (BUG-2033): title, summary, conclusion, every point's headline/text/tag/speaker/time."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.save_report, req.match_info['id'], body))


@routes.get('/api/videos/{id}/assets')
@_rs_bad
async def video_assets(req, rs):
    """Everything made for this video — the Videos window's Assets tab (BUG-2031)."""
    return ok(await asyncio.to_thread(rs.video_assets, int(req.match_info['id'])))


# A thumbnail's two layers (BUG-2043): the picture (Rebuild, one Gemini call) and the words (Text & style, Merge — code).
@routes.post('/api/videos/{id}/thumbs/{name}/rebuild')
@_rs_bad
async def thumb_rebuild(req, rs):
    body = await req.json() if req.can_read_body else {}
    return ok(await asyncio.to_thread(rs.rebuild_thumb, int(req.match_info['id']), req.match_info['name'], body.get('picks')))


@routes.get('/api/videos/{id}/thumbs/{name}/refs')
@_rs_bad
async def thumb_refs(req, rs):
    return ok(await asyncio.to_thread(rs.thumb_refs, int(req.match_info['id']), req.match_info['name']))


@routes.get('/api/thumb-styles')
@_rs_bad
async def thumb_styles(req, rs):
    """The Thumbnail Maker's saved text styles (StudioMate uiSettings `thambi.text_styles`), so the wizard's text
    layer wears exactly the looks Nishad already made there (2026-12-03)."""
    return ok(await asyncio.to_thread(rs.thumb_styles))


@routes.put('/api/videos/{id}/thumbs/{name}/canvas')
@_rs_bad
async def thumb_canvas(req, rs):
    """The wizard's text editor rendered the words over the bare picture: `image` (a JPEG data URL at full size) and
    `layer` (the text, its style and where it sits) — saved as the thumbnail and its word layer."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.save_canvas, int(req.match_info['id']), req.match_info['name'], body.get('image') or '', body.get('layer') or {}))


@routes.put('/api/videos/{id}/thumbs/{name}/text')
@_rs_bad
async def thumb_text(req, rs):
    body = await req.json()
    return ok(await asyncio.to_thread(rs.set_thumb_text, int(req.match_info['id']), req.match_info['name'], body.get('text'), body.get('style'), body.get('change')))


@routes.post('/api/videos/{id}/thumbs/{name}/merge')
@_rs_bad
async def thumb_merge(req, rs):
    return ok(await asyncio.to_thread(rs.merge_thumb, int(req.match_info['id']), req.match_info['name']))


@routes.delete('/api/videos/{id}/thumbs/{name}')
@_rs_bad
async def thumb_delete(req, rs):
    return ok(await asyncio.to_thread(rs.delete_thumb, int(req.match_info['id']), req.match_info['name']))


@routes.post('/api/videos/{id}/plans/{pid}/narration-audio')
@_rs_bad
async def plan_narration_audio(req, rs):
    """The short's narrations stitched into one mp3 for review; with `chatId` it goes to that chat as audio."""
    body = (await req.json()) if req.can_read_body else {}
    out = await asyncio.to_thread(rs.narration_audio, int(req.match_info['id']), int(req.match_info['pid']))
    if body.get('chatId'):
        import relay
        p = shorts.get_plan(video_or_404(req), int(req.match_info['pid']))
        r = p.get('report') or {}
        ser = r.get('series') or {}
        label = (f'Ep {ser["n"]}/{ser["of"]} · ' if ser else '') + (f'S{r.get("sid")} · ' if r.get('sid') else '') + (p.get('title') or '')
        await relay.post({'type': 'slidebook-voice-file', 'chatId': int(body['chatId']), 'filePath': out['path'], 'title': f'Narration — {label}'[:64],
                          'caption': (f'🎙 Narration for review — {label}' + chr(10) + f'{out["parts"]} parts, {out["dur"]:.0f} s:' + chr(10)
                                      + chr(10).join(f'• {h}' for h in out['headings']))})
    return ok({k: out[k] for k in ('url', 'dur', 'parts', 'headings')})


@routes.get('/api/videos/{id}/plans/{pid}/wizard')
@_rs_bad
async def plan_wizard(req, rs):
    return ok(await asyncio.to_thread(rs.wizard_state, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.put('/api/videos/{id}/plans/{pid}/scorecard')
@_rs_bad
async def plan_scorecard(req, rs):
    """The progress report in or out of the short (the wizard's checkbox, BUG-2057)."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.set_score, int(req.match_info['id']), int(req.match_info['pid']), bool(body.get('on'))))


@routes.post('/api/videos/{id}/plans/{pid}/wizard-thumbs')
@_rs_bad
async def plan_wizard_thumbs(req, rs):
    """Both thumbnails with the chosen title (the wizard's second step; two Gemini image calls)."""
    body = await req.json()
    out = await asyncio.to_thread(rs.wizard_thumbs, int(req.match_info['id']), int(req.match_info['pid']), body.get('title'), body.get('chatId'))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.get('/api/videos/{id}/plans/{pid}/preflight')
@_rs_bad
async def plan_preflight(req, rs):
    keep = req.query.get('keepSettings')
    return ok(await asyncio.to_thread(rs.preflight, int(req.match_info['id']), int(req.match_info['pid']),
                                      None if keep is None else keep in ('1', 'true')))


@routes.post('/api/videos/{id}/plans/{pid}/rerender')
@_rs_bad
async def plan_rerender(req, rs):
    """The video rendered again in place. `keepSettings`: keep the voice and look it was made with instead of today's
    Settings (GAP-19). Refused while the pre-flight finds something blocking (no title, no thumbnail) unless `force`."""
    b = (await req.json()) if req.can_read_body else {}
    if not b.get('force'):
        pf = await asyncio.to_thread(rs.preflight, int(req.match_info['id']), int(req.match_info['pid']), b.get('keepSettings'))
        if pf['blocking']:
            return bad(' '.join(pf['blocking']))
    out = await asyncio.to_thread(rs.rerender, int(req.match_info['id']), int(req.match_info['pid']),
                                  b['keepSettings'] if isinstance(b.get('keepSettings'), bool) else None)
    asyncio.ensure_future(shorts.queue_worker())
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/thumb-text')
@_rs_bad
async def plan_thumb_text(req, rs):
    """The short's thumbnail drawn again with the given title text, exactly as typed — the Mini App's ✏️ (one Gemini image
    call). The new picture replaces the short's own (`thumb` / `thumbH`); with `chatId` it goes to the chat too."""
    v, p, r = _plan_run(req, rs)
    body = await req.json()
    aspect = body.get('aspect') if body.get('aspect') in rs.ASPECTS else '9:16'
    st = await asyncio.to_thread(rs.retitle_thumb, r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect, body.get('text'), body.get('chatId'))
    if st.get('url'):
        _plan_thumb(v['id'], p['id'], aspect, st['url'])
        await videos.publish(v['id'])
    return ok({'aspect': aspect, 'url': st.get('url') or '', 'title': st.get('title') or ''})


@routes.post('/api/videos/{id}/plans/{pid}/thumb-send')
@_rs_bad
async def plan_thumb_send(req, rs):
    """The short's thumbnail to a chat — as a FILE (`asDocument`, full size, saveable) or a photo. No Gemini."""
    v, p, r = _plan_run(req, rs)
    body = await req.json()
    aspect = body.get('aspect') if body.get('aspect') in rs.ASPECTS else '9:16'
    if not body.get('chatId'):
        return bad('chatId is required')
    await asyncio.to_thread(rs.send_thumb, r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect, int(body['chatId']), None, bool(body.get('asDocument', True)))
    return ok({'sent': True})


@routes.get('/api/runs/{id}/items/{iid}/script')
@_rs_bad
async def report_item_script(req, rs):
    return ok(await asyncio.to_thread(rs.script, req.match_info['id'], req.match_info['iid'], req.query.get('lang'), req.query.get('make') == '1'))


@routes.put('/api/runs/{id}/items/{iid}/script')
@_rs_bad
async def report_item_script_put(req, rs):
    body = await req.json()
    return ok(rs.set_script(req.match_info['id'], req.match_info['iid'], body.get('heading'), body.get('body'), body.get('lang')))


@routes.post('/api/runs/{id}/items/{iid}/voice')
@_rs_bad
async def report_item_voice(req, rs):
    lang = ((await req.json()) if req.can_read_body else {}).get('lang')
    return ok(await asyncio.to_thread(rs.voice, req.match_info['id'], req.match_info['iid'], None, lang))


@routes.post('/api/runs/{id}/items/{iid}/thumb-text')
@_rs_bad
async def report_item_thumb_text(req, rs):
    """The thumbnail drawn again with the given title text, exactly as typed (the bot's ✏️ Change text reply; BUG-2018).
    One Gemini image call. With `chatId` the new picture goes to that chat."""
    body = await req.json()
    return ok(await asyncio.to_thread(rs.retitle_thumb, req.match_info['id'], req.match_info['iid'], body.get('lang'), body.get('aspect') or '9:16',
                                      body.get('text'), body.get('chatId')))


@routes.get('/api/runs/{id}/items/{iid}/thumb')
@_rs_bad
async def report_item_thumb(req, rs):
    return ok(await asyncio.to_thread(rs.thumb_state, req.match_info['id'], req.match_info['iid'], req.query.get('lang')))


@routes.put('/api/runs/{id}/items/{iid}/thumb')
@_rs_bad
async def report_item_thumb_put(req, rs):
    body = await req.json()
    return ok(rs.save_thumb(req.match_info['id'], req.match_info['iid'], body.get('lang'), prompt=body.get('prompt'), picks=body.get('picks')))


@routes.post('/api/runs/{id}/items/{iid}/thumb/draft')
@_rs_bad
async def report_item_thumb_draft(req, rs):
    body = (await req.json()) if req.can_read_body else {}
    return ok(await asyncio.to_thread(rs.draft_thumb, req.match_info['id'], req.match_info['iid'], body.get('lang'), body.get('picks')))


@routes.post('/api/runs/{id}/items/{iid}/thumb')
@_rs_bad
async def report_item_thumb_make(req, rs):
    body = (await req.json()) if req.can_read_body else {}
    return ok(await asyncio.to_thread(rs.make_thumb, req.match_info['id'], req.match_info['iid'], body.get('lang'), body.get('prompt'), body.get('picks')))


@routes.get('/api/youtube/videos')
@_rs_bad
async def youtube_videos(req, rs):
    return ok(await asyncio.to_thread(rs.youtube_videos, req.query.get('pageToken')))


@routes.post('/api/youtube/signin')
async def youtube_signin(_):
    """Opens StudioMate's Google sign-in in the default browser: Google hands the sign-in back to StudioMate there,
    and StudioMate keeps the account SlideBook lists and uploads through."""
    import os
    import report_shorts
    os.startfile(f'{report_shorts.STUDIOMATE_API}/auth/google/start')
    return ok()


@routes.post('/api/facebook/signin')
async def facebook_signin(_):
    """Opens StudioMate's Facebook sign-in in the default browser, standalone: StudioMate picks the Page itself and
    keeps the token SlideBook posts Reels through (BUG-2042)."""
    import os
    import report_shorts
    os.startfile(f'{report_shorts.STUDIOMATE_API}/api/upload/facebook/start?standalone=1')
    return ok()


@routes.get('/api/instagram/account')
async def instagram_account(_):
    """Whether StudioMate's Page token reaches an Instagram Professional account: {connected, username?, error?}."""
    import report_shorts
    try:
        return ok(await asyncio.to_thread(report_shorts._sm, '/api/slidebook/instagram/status', None, 20))
    except Exception as e:
        return ok({'connected': False, 'error': str(e)})


@routes.get('/api/publish-prefs')
@_rs_bad
async def publish_prefs(_, rs):
    return ok(rs.publish_prefs())


@routes.post('/api/videos/{id}/plans/{pid}/publish')
@_rs_bad
async def short_publish(req, rs):
    b = await req.json()
    out = await asyncio.to_thread(rs.publish, int(req.match_info['id']), int(req.match_info['pid']), str(b.get('privacy') or ''),
                                  str(b.get('publishAt') or ''), bool(b.get('confirmed')))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.get('/api/motion/{pid}')
async def motion_get(req):
    """The teaser motion page (/cards/motion.html): a short's assets and the motion saved for it, else the default."""
    pid = req.match_info['pid']
    f = MEDIA / 'motion' / f'{pid}.json'
    a = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {'assets': [], 'bg': ''}
    return ok({**a, 'motion': db.get_setting(f'motion:{pid}') or db.get_setting('motion:default') or {}})


@routes.put('/api/motion/{pid}')
async def motion_put(req):
    m = await req.json()
    db.set_setting(f'motion:{req.match_info["pid"]}', m)
    db.set_setting('motion:default', m)
    return ok(m)


@routes.post('/api/videos/{id}/plans/{pid}/publish-private')
@_rs_bad
async def short_publish_private(req, rs):
    """The one-click upload (Shorts tab, Telegram app): always Private; writes a missing title or description first."""
    out = await asyncio.to_thread(rs.publish_private, int(req.match_info['id']), int(req.match_info['pid']))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/youtube/thumbs-sync')
@_rs_bad
async def youtube_thumbs_sync(req, rs):
    """Every short on YouTube gets its thumbnail as SlideBook picks it now (the vertical one for a Short) — one step,
    thumbnails only (BUG-2088)."""
    return ok(await asyncio.to_thread(rs.sync_all_youtube_thumbs))


@routes.post('/api/videos/{id}/plans/{pid}/publish-redo')
@_rs_bad
async def short_publish_redo(req, rs):
    """Delete the short on YouTube and upload the current render in its place, Private (BUG-2081). Needs confirmed."""
    body = await req.json() if req.can_read_body else {}
    out = await asyncio.to_thread(rs.publish_redo, int(req.match_info['id']), int(req.match_info['pid']), body.get('confirmed') is True)
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/review')
@_rs_bad
async def short_review(req, rs):
    """The wizard's “I watched it — looks right” for the newest render {video, renderedAt} (BUG-2048)."""
    b = (await req.json()) if req.can_read_body else {}
    return ok(await asyncio.to_thread(rs.review, int(req.match_info['id']), int(req.match_info['pid']), b.get('video'), b.get('renderedAt')))


@routes.post('/api/videos/{id}/plans/{pid}/instagram')
@_rs_bad
async def short_instagram(req, rs):
    """The short to Instagram Reels — PUBLIC at once (the one exception to the never-public rule, BUG-2002). The body
    must carry `confirmed: true`: the desktop and the Mini App ask first."""
    b = (await req.json()) if req.can_read_body else {}
    out = await asyncio.to_thread(rs.publish_instagram, int(req.match_info['id']), int(req.match_info['pid']), b.get('confirmed') is True)
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.get('/api/videos/{id}/plans/{pid}/instagram')
@_rs_bad
async def short_instagram_status(req, rs):
    return ok(await asyncio.to_thread(rs.instagram_status, int(req.match_info['id']), int(req.match_info['pid'])))


# The teaser (2026-12-03): up to 3:00 cut from the reviewed render, to Instagram as a Reel and to YouTube as a Short,
# both pointing to the full video. The full video goes to YouTube only.

@routes.get('/api/videos/{id}/plans/{pid}/teaser')
@_rs_bad
async def short_teaser(req, rs):
    return ok(await asyncio.to_thread(rs.teaser_state, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.post('/api/videos/{id}/plans/{pid}/teaser/motion')
@_rs_bad
async def short_teaser_motion(req, rs):
    """The teaser from the Animator's saved motion (Nishad, 2026-12-05)."""
    out = await asyncio.to_thread(rs.make_motion_teaser, int(req.match_info['id']), int(req.match_info['pid']))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/teaser/review')
@_rs_bad
async def short_teaser_review(req, rs):
    b = (await req.json()) if req.can_read_body else {}
    return ok(await asyncio.to_thread(rs.review_teaser, int(req.match_info['id']), int(req.match_info['pid']), b.get('at')))


@routes.post('/api/videos/{id}/plans/{pid}/teaser/youtube')
@_rs_bad
async def short_teaser_youtube(req, rs):
    out = await asyncio.to_thread(rs.publish_teaser_youtube, int(req.match_info['id']), int(req.match_info['pid']))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/publish-update')
@_rs_bad
async def short_publish_update(req, rs):
    """A short already on YouTube: its title, description, hashtags and thumbnail changed there to the package's current ones."""
    out = await asyncio.to_thread(rs.publish_update, int(req.match_info['id']), int(req.match_info['pid']))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.get('/api/videos/{id}/plans/{pid}/publish')
@_rs_bad
async def short_publish_status(req, rs):
    return ok(await asyncio.to_thread(rs.publish_status, int(req.match_info['id']), int(req.match_info['pid'])))


# ── made videos: every video SlideBook rendered, kept when its project is deleted (BUG-2097) ──

def _made_bad(fn):
    async def handler(req):
        import made
        try:
            return await fn(req, made)
        except (made.MadeError, analysis.AnalysisError) as e:
            return bad(str(e))
        except web.HTTPException:
            raise
        except Exception as e:
            log.exception('made videos: %s failed', req.path)
            return bad(f'{type(e).__name__}: {e}', 500)
    return handler


@routes.get('/api/made')
@_made_bad
async def made_list(_, made):
    return ok(await asyncio.to_thread(made.listing))


@routes.patch('/api/made/{id}')
@_made_bad
async def made_edit(req, made):
    """{title?, text?, seriesTitle?, episode?} — the thumbnails are made again by code; nothing goes to YouTube."""
    b = await req.json()
    return ok(await asyncio.to_thread(made.edit, int(req.match_info['id']), b.get('title'), b.get('text'), b.get('seriesTitle'), b.get('episode')))


@routes.post('/api/made/{id}/picture')
@_made_bad
async def made_picture(req, made):
    b = await req.json()
    return ok(await asyncio.to_thread(made.picture, int(req.match_info['id']), b.get('aspect'), b.get('image')))


@routes.post('/api/made/{id}/youtube')
@_made_bad
async def made_youtube(req, made):
    return ok(await asyncio.to_thread(made.send_youtube, int(req.match_info['id'])))


@routes.get('/api/made/report/{folder}/{path:.+}')
async def made_report_file(req):
    """The published report (index.html, report.pdf and its frames) from K-Ai-Repo — it outlives the project."""
    from paths import REPORTS_REPO
    root = (REPORTS_REPO / 'reports').resolve()
    f = (root / req.match_info['folder'] / req.match_info['path']).resolve()
    if root not in f.parents or not f.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(f, headers={'Cache-Control': 'no-store'})


@routes.get('/api/short-inserts')
@_rs_bad
async def short_inserts(_, rs):
    return ok(sorted(rs.inserts().values(), key=lambda x: -x.get('at', 0)))


@routes.post('/api/short-inserts')
@_rs_bad
async def short_inserts_add(req, rs):
    reader = await req.multipart()
    part = await reader.next()
    data = await part.read(decode=False)
    return ok(await asyncio.to_thread(rs.add_insert, part.filename, bytes(data)))


@routes.get('/api/runs/{id}/selection')
@_rs_bad
async def report_selection(req, rs):
    return ok({'items': rs.selection(req.match_info['id'])})


@routes.put('/api/runs/{id}/selection')
@_rs_bad
async def report_selection_put(req, rs):
    items = rs.set_selection(req.match_info['id'], (await req.json()).get('items'))
    await core.broadcast({'type': 'reportSelection', 'runId': int(req.match_info['id']), 'items': items})
    return ok({'items': items})


@routes.get('/api/runs/{id}/who')
@_rs_bad
async def report_who(req, rs):
    url = req.query.get('url') or ''
    if url not in rs.frames(req.match_info['id']) and not url.startswith('/media/frames/'):
        return bad('not a frame of this report')
    return ok(await asyncio.to_thread(rs.who, req.match_info['id'], url))


@routes.put('/api/runs/{id}/who')
@_rs_bad
async def report_who_put(req, rs):
    body = await req.json()
    if not str(body.get('url') or '').startswith('/media/frames/'):
        return bad('not a frame')
    return ok(rs.set_who(body['url'], body.get('name')))


@routes.get('/api/videos/{id}/plans/{pid}/package')
@_rs_bad
async def short_package(req, rs):
    return ok(await asyncio.to_thread(rs.package_state, int(req.match_info['id']), int(req.match_info['pid'])))


@routes.post('/api/videos/{id}/plans/{pid}/package/titles')
@_rs_bad
async def short_package_titles(req, rs):
    out = await asyncio.to_thread(rs.package_titles, int(req.match_info['id']), int(req.match_info['pid']))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/{id}/plans/{pid}/package/description')
@_rs_bad
async def short_package_description(req, rs):
    body = (await req.json()) if req.can_read_body else {}
    out = await asyncio.to_thread(rs.package_description, int(req.match_info['id']), int(req.match_info['pid']), body.get('title'))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.put('/api/videos/{id}/plans/{pid}/package')
@_rs_bad
async def short_package_save(req, rs):
    body = await req.json()
    out = await asyncio.to_thread(rs.save_package, int(req.match_info['id']), int(req.match_info['pid']), body.get('title'),
                                  body.get('description'), body.get('hashtags'), body.get('titles'))
    await videos.publish(int(req.match_info['id']))
    return ok(out)


@routes.post('/api/videos/play')
async def videos_play(req):
    """Plays a finished short in the Videos window (opened by the caller); an open one jumps to it."""
    url = str((await req.json()).get('url') or '')
    if not url.startswith('/media/shorts/'):
        return bad('not a short')
    await core.broadcast({'type': 'videosPlay', 'url': url})
    return ok()


HELP_ROLES = {'everyone', 'send', 'photo', 'transcribe', 'slidebook', 'reports', 'owner', 'desktop'}


def _help_roles(req):
    """`?for=a,b` — only those roles' sections (StudioMate's Mini App); absent — every section (the desktop)."""
    if 'for' not in req.query:
        return None
    return {r for r in req.query['for'].split(',') if r in HELP_ROLES}


@routes.get('/help')
async def help_page(req):
    import help_doc
    return web.Response(text=help_doc.page(_help_roles(req)), content_type='text/html', charset='utf-8', headers={'Cache-Control': 'no-store'})


@routes.get('/api/help')
async def help_json(req):
    import help_doc
    title, body, toc = help_doc.render(_help_roles(req))
    return ok({'title': title, 'html': body, 'toc': [{'id': i, 'title': t} for i, t in toc]})


@routes.get('/api/report-guidance')
async def report_guidance_get(_):
    import reasoning
    return ok({'text': reasoning.report_guidance(), 'default': reasoning.DEFAULT_REPORT_GUIDANCE})


@routes.put('/api/report-guidance')
async def report_guidance_put(req):
    text = ((await req.json()).get('text') or '').strip()
    db.set_setting('reportGuidance', text or None)
    return ok()


@routes.get('/api/house-rules')
async def house_rules_get(_):
    import reasoning
    return ok({'text': reasoning.house_rules(), 'default': reasoning.DEFAULT_HOUSE_RULES})


@routes.put('/api/house-rules')
async def house_rules_put(req):
    text = ((await req.json()).get('text') or '').strip()
    db.set_setting('houseRules', text or None)
    return ok()


# ── settings ──────────────────────────────────────────────────────────────────

@routes.get('/api/settings')
async def settings_get(_):
    return ok({
        'hasGeminiKey': bool(analysis.gemini_key()),
        'hasElevenKey': bool(tts.eleven_key()),
        # Nishad's own voice rules (BUG-2035): the closing line per language and the pronunciation table.
        'plug': {k: (db.get_setting('plug') or {}).get(k) or v for k, v in rs_mod().PLUG.items()},
        'plugDefault': dict(rs_mod().PLUG),
        'pronounce': {k: dict(v) for k, v in (db.get_setting('pronounce') or {}).items()},
        'usage': [dict(r) for r in (db.get_setting('usage') or []) if isinstance(r, dict)],
        'blurWords': [w for w in (db.get_setting('blurWords') or []) if isinstance(w, str)],
        'blurAllText': bool(db.get_setting('blurAllText')),
        'ttsProvider': tts.provider(),
        'elevenModel': tts.eleven_model(),
        'elevenModels': list(tts.ELEVEN_MODELS),
        'elevenMalayalam': list(tts.ELEVEN_MALAYALAM),
        'critique': analysis.critique(),
        'port': PORT,
        'cardLook': db.get_setting('cardLook'),
    })


@routes.put('/api/settings')
async def settings_put(req):
    body = await req.json()
    if body.get('geminiKey'):
        db.set_setting('geminiKey', body['geminiKey'].strip())
    if body.get('elevenKey'):
        db.set_setting('elevenKey', body['elevenKey'].strip())
    if body.get('ttsProvider') in tts.PROVIDERS:
        db.set_setting('ttsProvider', body['ttsProvider'])
    if body.get('elevenModel') in tts.ELEVEN_MODELS:
        db.set_setting('elevenModel', body['elevenModel'])
    if isinstance(body.get('plug'), dict):
        db.set_setting('plug', {k: ' '.join(str(v).split())[:400] for k, v in body['plug'].items() if k in ('English', 'Malayalam')})
    if isinstance(body.get('blurWords'), list):
        db.set_setting('blurWords', [str(w).strip()[:80] for w in body['blurWords'] if str(w).strip()][:200])
    if 'blurAllText' in body:
        db.set_setting('blurAllText', bool(body['blurAllText']))
    if isinstance(body.get('usage'), list):
        db.set_setting('usage', [{'avoid': str(r.get('avoid') or '').strip()[:120], 'use': str(r.get('use') or '').strip()[:120], 'note': str(r.get('note') or '').strip()[:200]}
                                 for r in body['usage'] if isinstance(r, dict) and str(r.get('avoid') or '').strip() and str(r.get('use') or '').strip()][:300])
    if isinstance(body.get('pronounce'), dict):
        table = {}
        for lang, rows in body['pronounce'].items():
            if lang in ('English', 'Malayalam', 'Both') and isinstance(rows, dict):
                table[lang] = {str(k).strip()[:80]: str(v).strip()[:160] for k, v in rows.items() if str(k).strip() and str(v).strip()}
        db.set_setting('pronounce', table)
    if 'critique' in body:
        db.set_setting('critique', body['critique'])
    if 'cardLook' in body:
        db.set_setting('cardLook', body['cardLook'])
    if 'defaultStyles' in body:
        db.set_setting('defaultStyles', body['defaultStyles'])
    return await settings_get(req)


# ── videos (the Videos window) ────────────────────────────────────────────────

def video_or_404(req):
    v = db.get_video(int(req.match_info['id']))
    if not v:
        raise web.HTTPNotFound(text='no such video')
    return v


@routes.get('/api/ai-estimates')
async def ai_estimates(_):
    """The likely cost of one press of each AI action (BUG-2124): the mean of its recent calls, a fallback until it ran."""
    return ok(await asyncio.to_thread(db.ai_estimates, tts.provider()))


@routes.get('/api/videos/{id}/cost')
async def video_cost(req):
    """What this video actually cost, by purpose — thumbnails, previews, voice samples, renders, searches, Claude runs
    (BUG-2124). `pid` adds how much of it was this one draft's render stages."""
    v = video_or_404(req)
    pid = int(req.query['pid']) if req.query.get('pid', '').isdigit() else None
    return ok(await asyncio.to_thread(db.cost_breakdown, core.video_key(v['url']), pid))


@routes.get('/api/videos/{id}/pipeline')
async def video_pipeline(req):
    """Where one video stands in Analyse → Virality → Debunk → wizard (the single window's tabs, 2026-12-03): its record,
    virality score, the original video's comments, the newest analysis, its reports, its drafts and the job running."""
    v = video_or_404(req)
    vkey = core.video_key(v['url'])
    rec = db.latest_record(vkey)
    out = {'videoId': v['id'], 'url': v['url'], 'record': None, 'virality': None, 'reception': None, 'analysis': None,
           'reports': [], 'drafts': [], 'bookId': None, 'job': None, 'youtube': bool(analysis.youtube_id(v['url']))}
    if rec:
        out['record'] = {k: rec[k] for k in ('id', 'kind', 'lang', 'speakers', 'names', 'title', 'duration', 'version')}
        out['record']['lines'] = len(rec.get('lines') or [])
        out['virality'] = db.get_setting(f'virality:{rec["id"]}')
        out['reception'] = db.get_setting(f'reception:{rec["id"]}')
        a = core.latest_analysis(rec)
        if a:
            out['analysis'] = {'id': a['id'], 'version': a['version'], 'at': a['created_at'], 'bookId': a.get('book_id')}
        out['reports'] = [{'id': r['id'], 'version': r['version'], 'language': (r.get('usage') or {}).get('language') or '',
                           'at': r['created_at'], 'baseRun': r.get('base_run'), 'title': (json.loads(r['result'] or '{}') or {}).get('title', '')}
                          for r in db.list_runs(vkey, 'report')]
        out['bookId'] = next((x['book_id'] for x in db.list_runs(vkey, 'analyse') if x.get('book_id') and db.get_book(x['book_id'])), None)
    for p in v.get('plans') or []:
        r = p.get('report') or {}
        if not r:
            continue
        q = p.get('queue') or {}
        out['drafts'].append({'planId': p['id'], 'title': (r.get('package') or {}).get('title') or p.get('title') or '', 'sid': r.get('sid'),
                              'state': q.get('state') or ('done' if p.get('renders') else 'draft'), 'error': q.get('error') or '',
                              'rendered': bool(p.get('renders')), 'runId': r.get('runId'), 'itemId': r.get('itemId'), 'lang': r.get('lang') or r.get('language'),
                              'series': r.get('series') or None, 'points': len(r.get('itemIds') or [r.get('itemId')]), 'at': p.get('at') or 0})
    out['drafts'].sort(key=lambda d: -float(d['at'] or 0))
    job = next((j for j in db.list_jobs(40) if core.video_key(j['url']) == vkey and j['status'] in ('pending', 'running', 'held')), None)
    if job:
        out['job'] = {'id': job['id'], 'status': job['status'], 'step': job['step'], 'debunk': bool(job['options'].get('debunk')),
                      'book': bool(job['options'].get('book'))}
    return ok(out)


@routes.get('/api/videos')
async def videos_list(_):
    return ok([videos.payload(v) for v in db.list_videos()])


@routes.post('/api/videos')
async def videos_add(req):
    url = ((await req.json()).get('url') or '').strip()
    if not url.startswith(('http://', 'https://')):
        return bad('paste a full link (https://…)')
    known = videos.transcribed(url)
    db.unignore(videos.url_hash(url))   # pasted on purpose: a video deleted before comes back (BUG-2120)
    return ok({**videos.payload(await videos.ingest(url, 'app')), **({'existing': videos.already_note(known)} if known else {})})


@routes.delete('/api/videos/{id}')
async def videos_delete(req):
    v = video_or_404(req)
    if videos.busy.get(v['id']):
        return bad(f"Busy: {videos.busy[v['id']]} — try again when it finishes.")
    n = videos.purge(v)
    videos.forget_for_good(v)
    await core.broadcast({'type': 'videoGone', 'videoId': v['id']})
    return ok({'files': n})


@routes.get('/api/videos/{id}/project')
@_rs_bad
async def project_survey(req, rs):
    """What deleting the whole project would remove: files, bytes, shorts, reports (BUG-2056)."""
    return ok(await asyncio.to_thread(rs.project_survey, int(req.match_info['id'])))


@routes.delete('/api/videos/{id}/project')
@_rs_bad
async def project_delete(req, rs):
    """The whole video project out of SlideBook — rows and files; YouTube and Instagram are not touched (BUG-2056)."""
    vid = int(req.match_info['id'])
    v = db.get_video(vid)
    out = await asyncio.to_thread(rs.delete_project, vid)
    if v:
        videos.forget_for_good(v)
    await core.broadcast({'type': 'videoGone', 'videoId': vid})
    return ok(out)


@routes.get('/api/videos/{id}/files')
async def videos_files(req):
    """What a delete would remove, so the app can say so before it happens."""
    v = video_or_404(req)
    files = videos.files_of(v)
    renders = sum(len(p.get('renders') or []) for p in v.get('plans') or [])
    return ok({'files': len(files), 'bytes': sum(f.stat().st_size for f in files), 'renders': renders,
               'clips': len(v.get('shorts') or []), 'subtitles': len(v.get('subtitles') or []),
               'plans': len(v.get('plans') or []), 'sharedWithBook': bool(db.book_video_for(v['url']))})


@routes.post('/api/videos/{id}/retry')
async def videos_retry(req):
    v = video_or_404(req)
    db.update_video(v['id'], status='pending', error='', step='Queued')
    await videos.publish(v['id'])
    return ok()


@routes.post('/api/videos/{id}/debunk')
async def videos_debunk(req):
    """Debunk a library video: the same queued job as the record's Debunk. A video not yet analysed is analysed in the
    same job first (transcript, virality), then fact-checked, reported and drafted."""
    v = video_or_404(req)
    rec = db.latest_record(core.video_key(v['url']))
    return await _enqueue_debunk(v['url'], rec, (await req.json()) if req.can_read_body else {})


async def _enqueue_debunk(url, rec, body):
    if any(j['url'] == url and (j['options'] or {}).get('debunk') and j['status'] in ('pending', 'running', 'held') for j in db.list_jobs(40)):
        return bad('A debunk of this video is already running.')
    d = {k: body[k] for k in ('ids', 'count', 'parts', 'blur', 'note', 'fresh') if body.get(k) is not None}
    if body.get('chatId'):
        d['chatId'] = int(body['chatId'])
    opts = {'debunk': d or True, **({'recordId': rec['id']} if rec else {'kind': 'single'})}
    if body.get('notify'):
        opts['notify'] = body['notify']
    jid = db.enqueue(url, body.get('origin') or 'app', chat_id=(body.get('notify') or {}).get('chatId') or d.get('chatId'), options=opts)
    job = db.get_job(jid)
    await core.broadcast({'type': 'job', 'job': job})
    return ok(job)


@routes.post('/api/records/{id}/debunk')
async def record_debunk(req):
    """Debunk (Nishad, 2026-12-03: Analyse → Virality → Debunk): the fact-check, the one report in the video's language
    and a draft — `ids` the operator's points (else Claude picks), `parts` their split into episodes, `chatId` the chat
    that gets the report PDF and later the video."""
    r = record_or_404(req.match_info['id'], full=False)
    return await _enqueue_debunk(r['url'], r, (await req.json()) if req.can_read_body else {})


@routes.post('/api/records/{id}/book')
async def record_book(req):
    """Make a slide book from this video — only ever on request (GAP-26). The analysis is reused when there is one."""
    r = record_or_404(req.match_info['id'], full=False)
    if any((j['options'] or {}).get('recordId') == r['id'] and (j['options'] or {}).get('book') and j['status'] in ('pending', 'running', 'held')
           for j in db.list_jobs(40)):
        return bad('A slide book of this video is already being made.')
    body = (await req.json()) if req.can_read_body else {}
    jid = db.enqueue(r['url'], body.get('origin') or 'app', options={'recordId': r['id'], 'book': True,
                                                                     **({'notify': body['notify']} if body.get('notify') else {})})
    job = db.get_job(jid)
    await core.broadcast({'type': 'job', 'job': job})
    return ok(job)


@routes.get('/api/records/{id}/virality')
async def record_virality(req):
    import virality
    r = record_or_404(req.match_info['id'], full=False)
    return ok(virality.get(r['id']))


@routes.post('/api/records/{id}/virality')
async def record_virality_again(req):
    """Score the virality again (one Gemini call)."""
    import paths
    import virality
    r = record_or_404(req.match_info['id'])

    def go():
        paths._ctx.vkey = r['vkey']
        try:
            return virality.score(r)
        finally:
            paths._ctx.vkey = ''
    try:
        out = await asyncio.to_thread(go)
    except Exception as e:
        return bad(f'Could not score it: {e}', 502)
    for v in db.list_videos():
        if core.video_key(v['url']) == r['vkey']:
            await videos.publish(v['id'])
    return ok(out)


@routes.get('/api/records/{id}/reception')
async def record_reception(req):
    r = record_or_404(req.match_info['id'], full=False)
    return ok(db.get_setting(f'reception:{r["id"]}'))


@routes.post('/api/records/{id}/reception')
async def record_reception_read(req):
    """Read the comments of the ORIGINAL video — the one being considered for a reaction, never SlideBook's own videos
    (Nishad, 2026-12-03). A button after transcription; one Sonnet call, booked to the video."""
    import reception
    r = record_or_404(req.match_info['id'], full=False)
    if not reception.is_youtube(r['url']):
        return bad('Comments can be read only for a YouTube video.')
    try:
        out = await asyncio.to_thread(reception.check, r['url'], r['vkey'])
    except Exception as e:
        return bad(f'Could not read the comments: {e}', 502)
    out = {**out, 'at': time.time()}
    db.set_setting(f'reception:{r["id"]}', out)
    return ok(out)


# ── the transcript ────────────────────────────────────────────────────────────

@routes.get('/api/videos/{id}/transcript')
async def videos_transcript(req):
    v = db.get_video(int(req.match_info['id']), full=True)
    if not v:
        raise web.HTTPNotFound(text='no such video')
    tr = v.get('transcript') or {}
    lines = tr.get('lines') or []
    return ok({'lines': lines, 'ends': shorts.ends_of(lines, v['duration']) if lines else [], 'langCode': tr.get('langCode') or '',
               'via': tr.get('via') or '', 'error': tr.get('error') or '', 'limit': shorts.LIMIT})


@routes.post('/api/videos/{id}/transcribe')
async def videos_transcribe(req):
    """Throw the transcript away and make it again (the background worker picks it up)."""
    v = video_or_404(req)
    body = await req.json() if req.can_read_body else {}
    if videos.transcribed(v['url']) and (r := already(body, 'This video already has a transcript')):
        return r
    # The shorts stay: when the new transcript is in, each is found again in it by its words (shorts.remap_plans).
    shorts.keep_for_retranscribe(v)
    db.update_video(v['id'], transcript='')
    await videos.publish(v['id'])
    return ok()


def _ready_or_bad(v):
    if v['status'] != 'ready':
        return bad('The video is not downloaded yet.')
    if videos.busy.get(v['id']):
        return bad(f"Busy: {videos.busy[v['id']]}")
    return None


@routes.post('/api/videos/{id}/plans/{pid}/queue/retry')
async def queue_retry(req):
    v = video_or_404(req)
    pid = int(req.match_info['pid'])
    plan = next((p for p in v['plans'] if p['id'] == pid), None)
    if not plan or not plan.get('queue'):
        return bad('That short is not in the queue.')
    shorts.set_queue(v['id'], pid, 'ready' if plan.get('images') else 'waiting')
    asyncio.ensure_future(shorts.queue_worker())
    await videos.publish(v['id'])
    return ok()


@routes.post('/api/videos/{id}/plans/{pid}/telegram-copy')
async def plan_telegram_copy(req):
    """The short's under-50MB copy for Telegram (made now if it was rendered before copies were made automatically)."""
    v = video_or_404(req)
    try:
        tg = await asyncio.to_thread(shorts.telegram_copy, v['id'], int(req.match_info['pid']))
    except analysis.AnalysisError as e:
        return bad(str(e))
    except subprocess.CalledProcessError as e:
        return bad(f'Making the Telegram copy failed: {(e.stderr or b"").decode(errors="replace").strip()[-300:]}', 500)
    return ok({'url': tg, 'path': str((MEDIA / tg[len('/media/'):]).resolve())})


@routes.get('/api/cost')
async def cost(req):
    """What one video cost: `vkey` or `url`. Gemini priced from its tokens by the table (/api/prices), Claude from the
    dollars its runs reported. Used for the line under a delivered debunk short and the bot's /cost."""
    q = req.query
    key = q.get('vkey') or (core.video_key(q['url']) if q.get('url') else '')
    if not key:
        return bad('vkey or url')
    return ok(db.cost_for(key))


@routes.get('/api/cost/summary')
async def cost_summary(_):
    return ok(db.cost_summary())


@routes.get('/api/prices')
async def prices_get(_):
    return ok({'prices': db.prices(), 'defaults': db.PRICES_DEFAULT, 'keys': list(db.PRICE_KEYS)})


@routes.put('/api/prices')
async def prices_put(req):
    body = await req.json()
    return ok({'prices': db.set_prices(body.get('prices') or body), 'defaults': db.PRICES_DEFAULT, 'keys': list(db.PRICE_KEYS)})


@routes.get('/api/activity')
async def activity(req):
    """The Shorts activity feed: every Gemini call (purpose, model, tokens, success or failure) and every render
    stage and step, newest first. With vid/pid, only that short (and its report point's thumbnail calls)."""
    q = req.query
    num = lambda k: int(q[k]) if q.get(k, '').isdigit() else None
    return ok(db.list_activity(num('vid'), num('pid'), num('run'), q.get('item') or None, num('after') or 0))


@routes.post('/api/videos/{id}/plans/{pid}/queue/abort')
async def queue_abort(req):
    """Stop a short mid-render: the running ffmpeg is killed and no further stage starts. It ends as failed
    ('Aborted by you'), so Retry makes it again."""
    import paths
    v = video_or_404(req)
    pid = int(req.match_info['pid'])
    plan = next((p for p in v['plans'] if p['id'] == pid), None)
    state = ((plan or {}).get('queue') or {}).get('state')
    if state not in ('waiting', 'ready', 'voice', 'subtitles', 'framing', 'rendering'):
        return bad('That short is not rendering.')
    if not plan.get('report'):
        return bad('Abort works on report shorts; take this one out of the queue instead.')
    if state in ('waiting', 'ready') or not videos.busy.get(v['id']):
        shorts.set_queue(v['id'], pid, 'failed', 'Aborted by you')
    else:
        paths.abort((v['id'], pid))
    await videos.publish(v['id'])
    return ok()


@routes.delete('/api/videos/{id}/plans/{pid}/queue')
async def queue_remove(req):
    """Out of the queue; the short itself stays in the builder."""
    v = video_or_404(req)
    pid = int(req.match_info['pid'])
    plans = db.get_video(v['id'])['plans']
    for p in plans:
        if p['id'] == pid:
            p.pop('queue', None)
    db.update_video(v['id'], plans=plans)
    await videos.publish(v['id'])
    return ok()


@routes.delete('/api/videos/{id}/plans/{pid}')
async def plan_delete(req):
    v = video_or_404(req)
    pid = int(req.match_info['pid'])
    # Its rendered files go with it; copies saved to the user's own folders stay.
    for plan in v['plans']:
        if plan['id'] == pid:
            for r in plan.get('renders') or []:
                shorts.drop_render(v, pid, r['url'])
    import made
    await asyncio.to_thread(made.snapshot, v['id'], pid)
    v = db.get_video(v['id'])
    db.update_video(v['id'], plans=[p for p in v['plans'] if p['id'] != pid])
    await videos.publish(v['id'])
    return ok()


@routes.delete('/api/videos/{id}/plans/{pid}/render')
async def plan_render_delete(req):
    v = video_or_404(req)
    try:
        shorts.drop_render(v, int(req.match_info['pid']), (await req.json()).get('url') or '')
    except analysis.AnalysisError as e:
        return bad(str(e))
    await videos.publish(v['id'])
    return ok()


@routes.post('/api/export')
async def export_file(req):
    """Copy a made file (a rendered short) into a folder the operator picked."""
    import shutil
    body = await req.json()
    src, folder = str(body.get('url') or ''), Path(body.get('folder') or '')
    p = (MEDIA / src[len('/media/'):]).resolve() if src.startswith('/media/') else None
    if not p or MEDIA.resolve() not in p.parents or not p.is_file():
        return bad('no such file')
    if not folder.is_dir():
        return bad(f'No such folder: {folder}')
    stem = videos._safe_name(body['name']) if body.get('name') else p.stem
    dest, n = folder / f'{stem}{p.suffix}', 2
    while dest.exists():
        dest = folder / f'{stem} ({n}){p.suffix}'
        n += 1
    shutil.copy2(p, dest)
    db.set_setting('clipFolder', str(folder))
    return ok({'path': str(dest)})


@routes.get('/api/soundfx')
async def soundfx_list(_):
    return ok(shorts.sfx_library())


@routes.get('/api/soundfx/file/{name}')
async def soundfx_file(req):
    p = shorts.sfx_path(req.match_info['name'])
    if not p:
        raise web.HTTPNotFound()
    return web.FileResponse(p, headers={'Cache-Control': 'max-age=3600'})


@routes.post('/api/soundfx/open')
async def soundfx_open(_):
    import subprocess
    subprocess.Popen(['explorer', str(USER_SFX.resolve())])
    return ok()


# The desktop shell (pywebview + PyInstaller), the updater and the exe were removed on 2026-11-30 (BUG-2007): SlideBook
# is the PM2 service alone and its UI is a browser tab (SlideBook.cmd opens it). What is left of them is the build
# stamp the page shows in its title, and a native folder dialog for the clip export.
VERSION = '0.1.0'


@routes.get('/api/update')
async def update_get(_):
    from build_info import BUILD, BUILT
    return ok({'state': 'none', 'version': VERSION, 'current': VERSION, 'build': BUILD, 'built': BUILT})


@routes.post('/api/open')
async def open_url(req):
    """A link opened in the default browser by the server. The UI lives in a browser popup (the Videos window), and a
    popup's own target=_blank links are what Edge's popup blocker eats (BUG-2010) — the server has no blocker."""
    import os
    url = str(((await req.json()) if req.can_read_body else {}).get('url') or '')
    if not url.startswith(('http://', 'https://')):
        return bad('not a web link')
    os.startfile(url)
    return ok()


_prompter_opened = 0.0
import os as _os
# The browsers the teleprompter may open in, best first, each with the publisher its signature must name.
PROMPTER_BROWSERS = [(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', 'O=Microsoft Corporation'),
                     (r'C:\Program Files\Microsoft\Edge\Application\msedge.exe', 'O=Microsoft Corporation'),
                     (r'C:\Program Files\Google\Chrome\Application\chrome.exe', 'O=Google LLC'),
                     (r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe', 'O=Google LLC'),
                     (_os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'), 'O=Google LLC')]


def _genuine_browser():
    """The first installed browser whose signature is valid and names its real publisher. On this PC an unsigned
    Chrome 145 sat in Edge's folders under Edge's name and in Chrome's x86 folder (2026-12-02): never start one."""
    from pathlib import Path as P
    found = [(p, org) for p, org in PROMPTER_BROWSERS if P(p).is_file()]
    if not found:
        return None, 'Neither Microsoft Edge nor Google Chrome is installed.'
    script = '; '.join(f"$s = Get-AuthenticodeSignature '{p}'; \"$($s.Status)|$($s.SignerCertificate.Subject)\"" for p, _ in found)
    out = subprocess.run(['powershell', '-NoProfile', '-Command', script], capture_output=True, text=True,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.strip().splitlines()
    for (p, org), line in zip(found, out):
        status, _, signer = line.partition('|')
        if status == 'Valid' and org in signer:
            return p, ''
        log.warning('prompter: %s is not a genuine browser (%s, %s) — skipped', p, status, signer or 'no signer')
    return None, ('No genuine browser found: every msedge.exe / chrome.exe here is unsigned or signed by someone else. '
                  'Install Microsoft Edge or Google Chrome from its own website.')


@routes.post('/api/prompter/open')
async def prompter_open(req):
    """The teleprompter opens as an app window, where it was last left, in a genuine Edge or Chrome — never the
    default browser: its voice following is the browser's speech recognition, and a Chromium without Google's speech
    keys (Avast Secure Browser, the default here) offers the API but fails every request with "network" (BUG-2099).
    Normal priority: the PM2 stack runs BelowNormal and a child inherits it."""
    from urllib.parse import urlencode
    b = await req.json()
    edge, why = await asyncio.to_thread(_genuine_browser)
    if not edge:
        return bad(why)
    global _prompter_opened, _prompter_want
    # ONE teleprompter window (BUG-2132): while one is open (its heartbeat is fresh) it is reused — told to switch to
    # this point unless it is recording — and no second window is started, whichever page asked.
    al = _prompter_alive
    if time.time() - al.get('at', 0) < 5:
        if al.get('base') == (b.get('base') or '') and al.get('item') == (b.get('item') or ''):
            return ok({'already': True})
        if al.get('recording'):
            return bad(f'The teleprompter is recording point {al.get("n") or "?"} — stop that take first.')
        _prompter_want = {'base': b.get('base') or '', 'item': b.get('item') or '', 'n': str(b.get('n') or '')}
        return ok({'already': True, 'switched': True})
    if time.time() - _prompter_opened < 8:   # a window that keeps reopening itself must not become a loop
        return bad('The teleprompter is already opening.')
    _prompter_opened = time.time()
    url = f'http://127.0.0.1:8780/prompter?{urlencode({"base": b.get("base") or "", "item": b.get("item") or "", "n": b.get("n") or "", "edge": 1})}'
    g = db.get_setting('prompterGeom') or {}
    args = [edge, f'--app={url}']
    if g.get('w') and g.get('h'):
        args += [f'--window-position={int(g.get("x", 0))},{int(g.get("y", 0))}', f'--window-size={int(g["w"])},{int(g["h"])}']
    subprocess.Popen(args, creationflags=0x20 | getattr(subprocess, 'DETACHED_PROCESS', 0))
    return ok()


_prompter_alive, _prompter_want = {}, None


@routes.put('/api/prompter/alive')
async def prompter_alive(req):
    """The open teleprompter's heartbeat (every 2 s): which point it shows and whether it records; the answer carries the
    point another page asked for, which it then switches to."""
    global _prompter_alive, _prompter_want
    b = await req.json()
    _prompter_alive = {'at': time.time(), 'base': str(b.get('base') or ''), 'item': str(b.get('item') or ''),
                       'n': str(b.get('n') or ''), 'recording': bool(b.get('recording'))}
    want = _prompter_want
    if want and (want['base'], want['item']) == (_prompter_alive['base'], _prompter_alive['item']):
        want = _prompter_want = None
    return ok({'want': want})


@routes.put('/api/prompter/geom')
async def prompter_geom(req):
    b = await req.json()
    db.set_setting('prompterGeom', {k: int(b[k]) for k in ('x', 'y', 'w', 'h') if isinstance(b.get(k), (int, float))})
    return ok()


@routes.post('/api/videos/{id}/plans/{pid}/references')
@_rs_bad
async def plan_references(req, rs):
    """Recompute the studies and named sources a short quotes and rewrite that block in its saved description."""
    v = video_or_404(req)
    out = await asyncio.to_thread(rs.refresh_references, v['id'], int(req.match_info['pid']))
    await videos.publish(v['id'])
    return ok(out)


@routes.post('/api/folder-dialog')
async def folder_dialog(req):
    """A native pick-a-folder dialog, from a helper process (tkinter wants a main thread of its own). PM2 runs the
    service in the signed-in session, so the dialog appears on the desktop. '' when cancelled."""
    import subprocess
    import sys
    body = (await req.json()) if req.can_read_body else {}
    start = str(body.get('start') or '')
    code = ('import sys,tkinter as tk;from tkinter import filedialog as fd;r=tk.Tk();r.withdraw();r.attributes("-topmost",True);'
            'print(fd.askdirectory(initialdir=sys.argv[1] or None, title="Save the clip in…") or "")')

    def ask():
        p = subprocess.run([sys.executable, '-c', code, start], capture_output=True, text=True, timeout=600,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return p.stdout.strip()
    try:
        return ok({'folder': await asyncio.to_thread(ask)})
    except Exception as e:
        return bad(f'The folder dialog could not open: {e}')


@routes.post('/api/reveal')
async def reveal(req):
    """Show a made file in Explorer: a short under media/, or a clip in the folder it was saved to."""
    raw = ((await req.json()).get('path') or '').split('?')[0]
    # Checked on the raw text: Path() turns '/media/…' into '\media\…' on Windows and the prefix never matched.
    p = MEDIA / raw[len('/media/'):] if raw.startswith('/media/') else Path(raw)
    if not p.is_file() or p.suffix.lower() not in ('.mp4', '.srt'):
        return bad(f'The file is not on disk: {p}')
    import subprocess
    subprocess.Popen(['explorer', '/select,', str(p.resolve())])
    return ok()


def make_app():
    app = web.Application(client_max_size=500 * 1024 ** 2)
    app.add_routes(routes)
    app.router.add_get('/', _page('index.html'))
    app.router.add_get('/output', _page('output.html'))
    app.router.add_get('/video', _page('video.html'))
    app.router.add_get('/sfx', _page('sfx.html'))
    app.router.add_get('/videos', _page('videos.html'))
    app.router.add_get('/prompter', _page('prompter.html'))
    if (DIST / 'assets').exists():
        app.router.add_static('/assets', DIST / 'assets')
    # The scene cards (BUG-2163): one HTML page the render captures and the Audio step plays live.
    app.router.add_static('/cards', Path(__file__).resolve().parent / 'cards')

    async def on_start(app):
        db.requeue_interrupted()
        shorts.requeue_interrupted_plans()
        removed = core.gc_media()
        if removed:
            log.info('removed %d unreferenced images', removed)
        core.listeners.append(relay.on_broadcast)
        app['worker'] = asyncio.create_task(core.worker())
        videos.backfill()
        app['videos'] = asyncio.create_task(videos.worker())
        app['transcribe'] = asyncio.create_task(shorts.transcribe_worker())
        shorts.resume_queue()
        import report_shorts
        asyncio.ensure_future(asyncio.to_thread(report_shorts.export_all))   # report shorts into their project folders
        app['queue'] = asyncio.create_task(shorts.queue_worker())
        # The open and the on-air book get their clip posters made now, before anyone steps.
        for bid in {(core.state.get(k) or {}).get('bookId') for k in ('view', 'live')} - {None}:
            asyncio.ensure_future(asyncio.to_thread(core.warm_posters, bid))

    async def on_stop(app):
        app['worker'].cancel()
        app['videos'].cancel()
        app['transcribe'].cancel()

    app.on_startup.append(on_start)
    app.on_cleanup.append(on_stop)
    return app


mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('text/css', '.css')


def run_forever(ready=None):
    """Runs the server on this thread's own event loop."""
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(), logging.FileHandler(DATA / 'slidebook.log', encoding='utf-8')])
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    runner = web.AppRunner(make_app())
    loop.run_until_complete(runner.setup())
    site = web.TCPSite(runner, '127.0.0.1', PORT)
    loop.run_until_complete(site.start())
    log.info('SlideBook on http://127.0.0.1:%d', PORT)
    if ready:
        ready.set()
    try:
        loop.run_forever()
    finally:
        loop.run_until_complete(runner.cleanup())


if __name__ == '__main__':
    # The service (PM2 `slidebook`): if a stray copy still holds the port, wait for it instead of crash-looping.
    import socket
    import time as _time
    while True:
        with socket.socket() as s:
            s.settimeout(1)
            if s.connect_ex(('127.0.0.1', PORT)) != 0:
                break
        print(f'SlideBook: port {PORT} is held by another copy, waiting for it to close', flush=True)
        _time.sleep(10)
    run_forever()
