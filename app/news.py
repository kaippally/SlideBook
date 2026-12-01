"""A news story (a link or pasted text) sent to StudioMate's bot: kept here, read, fact-checked by Claude with web
search, and printed as a report (SLIDEBOOK_PLAN.md §14). A video made from it is explainer.py (§15)."""
import io
import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import analysis
import reasoning
import relay
import report_html
import shorts
from paths import DATA, LOGO_PNG, MEDIA

log = logging.getLogger('slidebook.news')

NEWS = DATA / 'news'
LANGS = {'en': 'English', 'ml': 'Malayalam'}
VERDICTS = ['FALSE', 'MISLEADING', 'PARTLY TRUE', 'TRUE', 'UNPROVEN']
W, H = shorts.W, shorts.H
LOGO_W, LOGO_MARGIN = 230, 40    # the Kaipps Cafe logo on the thumbnail, full strength
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'


class NewsError(analysis.AnalysisError):
    pass


# ── the item: one JSON file per story under data/news ─────────────────────────

_lock = threading.Lock()
_busy = set()


def _file(nid):
    return NEWS / f'{int(nid)}.json'


def get(nid):
    try:
        return json.loads(_file(nid).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise NewsError('No such news item.')


def _write(it):
    _file(it['id']).write_text(json.dumps(it, ensure_ascii=False, indent=1), encoding='utf-8')


def save(nid, **fields):
    with _lock:
        it = {**get(nid), **fields, 'updated': time.time()}
        _write(it)
        return it


def create(url='', text='', notify=None):
    url, text = (url or '').strip(), ' '.join((text or '').split())[:20000]
    if not url and len(text) < 40:
        raise NewsError('Send a news link or paste the story.')
    NEWS.mkdir(parents=True, exist_ok=True)
    with _lock:
        nid = max([int(p.stem) for p in NEWS.glob('*.json') if p.stem.isdigit()] or [0]) + 1
        it = {'id': nid, 'url': url, 'text': text, 'notify': notify or {}, 'created': time.time(), 'status': 'new'}
        _write(it)
    return it


def _store(data):
    """A news picture into media/news, content-hashed. Not media/images: SlideBook's start-up clean-up deletes every
    image there that no book uses."""
    import hashlib
    d = MEDIA / 'news'
    d.mkdir(parents=True, exist_ok=True)
    f = d / f'{hashlib.sha1(data).hexdigest()}.jpg'
    if not f.exists():
        f.write_bytes(data)
    return f'/media/news/{f.name}'


def _media(url):
    return MEDIA / url[len('/media/'):] if (url or '').startswith('/media/') else None


# ── Telegram: progress, questions and files go back through the bot ───────────

def _tell(it, **event):
    n = it.get('notify') or {}
    if n.get('chatId'):
        relay.post_sync({'type': 'slidebook-news', 'chatId': n['chatId'], 'messageId': n.get('messageId'), 'newsId': it['id'],
                         'title': (it.get('check') or {}).get('title') or (it.get('article') or {}).get('title') or '', **event})


def _step(nid, text):
    it = save(nid, step=text)
    _tell(it, step=text)


def _background(nid, fn, *args):
    """One stage at a time per story; a failure is said in the chat."""
    with _lock:
        if nid in _busy:
            raise NewsError('This story is already being worked on.')
        _busy.add(nid)

    def go():
        try:
            fn(nid, *args)
        except Exception as e:
            log.exception('news %s: %s failed', nid, fn.__name__)
            msg = str(e) if isinstance(e, (analysis.AnalysisError, reasoning.ClaudeError)) else f'{type(e).__name__}: {e}'
            it = save(nid, status='failed', error=msg)
            _tell(it, error=msg)
        finally:
            _busy.discard(nid)
    threading.Thread(target=go, daemon=True, name=f'news-{nid}').start()


# ── reading the story ─────────────────────────────────────────────────────────

class _Page(HTMLParser):
    SKIP = {'script', 'style', 'noscript', 'nav', 'footer', 'header', 'aside', 'form', 'svg', 'button', 'figcaption'}
    TEXT = {'p', 'h1', 'h2', 'h3', 'li', 'blockquote'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.title, self.paras, self.imgs = {}, '', [], []
        self._skip, self._in, self._buf, self._title = 0, None, [], False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta':
            k = (a.get('property') or a.get('name') or '').lower()
            if k and a.get('content'):
                self.meta.setdefault(k, a['content'])
        elif tag == 'title':
            self._title = True
        elif tag in self.SKIP:
            self._skip += 1
        elif tag == 'img' and not self._skip:
            src = a.get('data-src') or a.get('data-lazy-src') or a.get('src') or ''
            if a.get('srcset') and not a.get('data-src'):
                src = a['srcset'].split(',')[-1].strip().split(' ')[0] or src
            if src and not src.startswith('data:'):
                self.imgs.append(src)
        elif tag in self.TEXT and not self._skip:
            self._in, self._buf = tag, []

    def handle_endtag(self, tag):
        if tag == 'title':
            self._title = False
        elif tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == self._in:
            t = ' '.join(''.join(self._buf).split())
            if len(t) >= 40:
                self.paras.append(t)
            self._in = None

    def handle_data(self, data):
        if self._title:
            self.title += data
        elif self._in and not self._skip:
            self._buf.append(data)


def _get(url, limit=8_000_000, timeout=20):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'en,ml;q=0.8'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit), r.headers.get_content_charset() or 'utf-8', r.headers.get_content_type()


def _keep_images(urls, most=6):
    """The story's own photos, big enough to fill the frame (logos, icons and thumbnails dropped), into the image store."""
    from PIL import Image
    out = []
    for u in urls:
        if len(out) >= most:
            break
        if re.search(r'logo|icon|avatar|sprite|placeholder|blank|pixel|\.svg', u, re.I):
            continue
        try:
            data, _, ctype = _get(u, limit=15_000_000, timeout=15)
            with Image.open(io.BytesIO(data)) as im:
                w, h = im.size
                if w < 480 or h < 270 or not 0.5 <= w / h <= 2.6:
                    continue
                buf = io.BytesIO()
                im.convert('RGB').save(buf, 'JPEG', quality=90)
            url = _store(buf.getvalue())
            if url not in out:
                out.append(url)
        except Exception as e:
            log.info('story image %s skipped: %s', u, e)
    return out


def read_story(it):
    """→ {title, site, text, images}. A page that cannot be read here (paywall, a 403 to scripts) leaves text empty;
    Claude then opens the link itself."""
    if not it['url']:
        return {'title': '', 'site': '', 'text': it['text'], 'images': []}
    art = {'title': '', 'site': urllib.parse.urlparse(it['url']).netloc.removeprefix('www.'), 'text': '', 'images': []}
    try:
        raw, cs, ctype = _get(it['url'])
        if 'html' not in ctype:
            raise NewsError(f'the link is {ctype}, not a web page')
        p = _Page()
        p.feed(raw.decode(cs, errors='replace'))
        m = p.meta
        art['title'] = ' '.join((m.get('og:title') or m.get('twitter:title') or p.title).split())
        art['site'] = m.get('og:site_name') or art['site']
        art['text'] = '\n'.join(dict.fromkeys(p.paras))[:15000]
        lead = [m.get(k) for k in ('og:image', 'og:image:url', 'twitter:image', 'twitter:image:src') if m.get(k)]
        cands = list(dict.fromkeys(urllib.parse.urljoin(it['url'], u) for u in lead + p.imgs))[:20]
        art['images'] = _keep_images(cands)
    except Exception as e:
        log.info('news %s: the page could not be read here: %s', it['id'], e)
    if it['text']:
        art['text'] = (it['text'] + '\n\n' + art['text']).strip()
    return art


# ── the fact-check (Claude with web search) ───────────────────────────────────

NEWS_RULES = '''You fact-check news stories for "Kaipps Cafe", a rationalist, science-first fact-checking channel run by Nishad Kaippally in Kerala, India.

How you work
- Find the story's central factual claims: the ones the headline and the reader's takeaway depend on. Skip trivia.
- Check each one against the best public evidence you can find with web search: official data, court and government records, peer-reviewed research, reputable wire services and fact-checkers (AFP, Reuters, BOOM, Alt News, Newschecker, PIB Fact Check). Open the pages you cite.
- Give each claim one verdict: FALSE, MISLEADING (true parts arranged to give a false picture, or missing context that changes it), PARTLY TRUE, TRUE or UNPROVEN (no good evidence either way).
- Name the trick when there is one: an old photo or video reused, a quote cut from context, a statistic without its base, a correlation sold as cause, a satire piece taken as news, a single anecdote as a trend.
- Religious, supernatural and pseudo-scientific claims are judged by evidence like any other claim; scripture, tradition and authority are not evidence.

Honesty
- Never invent a source, a quote, a number or a URL. Cite only pages you actually opened. If you could not verify something, the verdict is UNPROVEN and you say why.
- If the story is accurate, say so plainly. A debunk of a true story is a lie.

Style
- Short, concrete sentences a viewer understands in one reading. No sneering; the target is the claim, not the people.'''

_S = {'type': 'string'}
CHECK_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['title', 'outlet', 'summary', 'verdict', 'claims', 'conclusion'],
    'properties': {
        'title': {'type': 'string', 'description': 'A short neutral title for the fact-check, naming the story'},
        'outlet': {'type': 'string', 'description': 'Who published the story, if known'},
        'summary': {'type': 'array', 'items': _S, 'description': '2-4 short paragraphs: what the story says and what is actually true'},
        'verdict': {'type': 'string', 'enum': VERDICTS, 'description': 'The verdict on the story as a whole'},
        'claims': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['claim', 'verdict', 'explanation', 'sources'],
            'properties': {
                'claim': _S, 'verdict': {'type': 'string', 'enum': VERDICTS},
                'explanation': {'type': 'string', 'description': '2-5 sentences: what the evidence shows'},
                'sources': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['title', 'url'],
                                                      'properties': {'title': _S, 'url': _S}}},
            }}},
        'conclusion': _S,
    },
}


def _check(nid, lang):
    it = get(nid)
    if it.get('check'):
        return it
    _step(nid, 'Reading the story…')
    art = read_story(it)
    it = save(nid, article=art)
    _step(nid, 'Claude is checking the claims with web search (a few minutes)…')
    write_in = lang or ('the story\'s own language (English or Malayalam)')
    prompt = (f'STORY LINK: {it["url"] or "(pasted text, no link)"}\n'
              f'STORY TITLE: {art["title"] or "(unknown)"}\nPUBLISHED BY: {art["site"] or "(unknown)"}\n\n'
              + (f'STORY TEXT:\n{art["text"]}\n\n' if art['text'] else
                 'The page could not be read here. Open the link yourself with WebFetch and check what it says.\n\n')
              + f'Fact-check this story. Write every field in {write_in}; for Malayalam, write the way Kerala readers talk, '
                'and keep English names and technical terms in English letters.')
    out = reasoning.run(NEWS_RULES, prompt, reasoning.ANALYSE_MODEL, schema=CHECK_SCHEMA, tools=('WebSearch', 'WebFetch'),
                        timeout=1800)
    return save(nid, check=out['data'], checkedAt=time.time(), checkLang=lang or '', usage=out['usage'])


# ── the report ────────────────────────────────────────────────────────────────

def report_page(nid):
    it = get(nid)
    c = it.get('check')
    if not c:
        raise NewsError('This story has not been fact-checked yet.')
    art = it.get('article') or {}
    ml = it.get('checkLang') == 'Malayalam' or bool(re.search(r'[ഀ-ൿ]', c.get('title') or ''))
    sources = list({s['url']: s for x in c['claims'] for s in x.get('sources') or [] if s.get('url')}.values())
    rep = {
        'title': c['title'],
        'subtitle': ' · '.join(x for x in (('വസ്തുതാ പരിശോധന' if ml else 'Fact check') + f': {c["verdict"]}', c.get('outlet') or art.get('site')) if x),
        'cover': (art.get('images') or [None])[0],
        'summary': c.get('summary') or [],
        'sections': [{'heading': 'പരിശോധിച്ച അവകാശവാദങ്ങൾ' if ml else 'Claims checked',
                      'items': [{'tag': x['verdict'], 'headline': x['claim'], 'text': x['explanation']} for x in c['claims']]},
                     *([{'heading': 'സ്രോതസ്സുകൾ' if ml else 'Sources',
                         'items': [{'headline': s.get('title') or s['url'], 'text': s['url']} for s in sources]}] if sources else [])],
        'conclusion': c.get('conclusion') or '',
    }
    return report_html.render(rep, url=it['url'], made_at=it.get('checkedAt'))


def _report(nid):
    it = _check(nid, '')
    c = it['check']
    save(nid, status='reported')
    _tell(it, step=f'📄 Fact-check done: {c["verdict"]} — the report is on its way.',
          report=True, caption=f'📄 {c["title"]}\nVerdict: {c["verdict"]} · {len(c["claims"])} claims checked')


# ── pictures (used by explainer.py) ───────────────────────────────────────────

def _draw(prompt, photos=(), aspect='9:16'):
    """One Gemini picture → its bytes (JPEG). `photos` are reference images sent before the prompt."""
    from google.genai import types
    from PIL import Image
    parts = [types.Part.from_bytes(data=p.read_bytes(), mime_type='image/jpeg') for p in photos]
    client = analysis.gemini_client()   # held: a client dropped mid-call is closed under the request
    err = 'no picture came back'
    for _ in range(2):
        try:
            r = client.models.generate_content(
                model=shorts.IMAGE_MODEL, contents=[*parts, prompt],
                config=types.GenerateContentConfig(response_modalities=['IMAGE'], image_config=types.ImageConfig(aspect_ratio=aspect)))
            got = r.candidates[0].content.parts if r.candidates and r.candidates[0].content else None
            data = next((x.inline_data.data for x in got or [] if x.inline_data and x.inline_data.data), None)
            if data:
                buf = io.BytesIO()
                Image.open(io.BytesIO(data)).convert('RGB').save(buf, 'JPEG', quality=92)
                return buf.getvalue()
        except Exception as e:
            err = str(e)
    raise NewsError(f'Gemini drew no picture: {err[:200]}')


def _with_logo(data):
    """The Kaipps Cafe logo, full strength, in the thumbnail's top-right corner."""
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert('RGB')
    if LOGO_PNG.exists():
        logo = Image.open(LOGO_PNG).convert('RGBA').crop((143, 128, 143 + 746, 128 + 746))   # the mark without its padding
        w = round(LOGO_W * im.width / W)
        logo = logo.resize((w, round(logo.height * w / logo.width)), Image.LANCZOS)
        m = round(LOGO_MARGIN * im.width / W)
        im.paste(logo, (im.width - w - m, m), logo)
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=92)
    return buf.getvalue()


# ── what the routes call ──────────────────────────────────────────────────────

def start(nid, mode, notify=None):
    it = get(nid)
    if notify:
        save(nid, notify={**it.get('notify', {}), **notify})
    if mode == 'notify':
        return
    if mode != 'report':
        raise NewsError('Unknown choice.')
    _background(nid, _report)


def listing():
    """Every story, newest first, for the reports lists (Mini App, public site): what it is and what was made of it."""
    out = []
    for f in sorted(NEWS.glob('*.json'), key=lambda p: int(p.stem) if p.stem.isdigit() else 0, reverse=True):
        try:
            it = json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        c, art, r = it.get('check') or {}, it.get('article') or {}, it.get('render') or {}
        out.append({
            'id': it['id'], 'url': it.get('url') or '', 'text': (it.get('text') or '')[:200],
            'title': c.get('title') or art.get('title') or (it.get('text') or it.get('url') or '')[:90],
            'verdict': c.get('verdict') or '', 'outlet': c.get('outlet') or art.get('site') or '',
            'summary': (c.get('summary') or [''])[0], 'claims': len(c.get('claims') or []),
            'hasReport': bool(c), 'checkedAt': it.get('checkedAt') or 0, 'createdAt': it.get('created') or 0,
            'lang': it.get('lang') or '', 'status': it.get('status') or '', 'step': it.get('step') or '', 'error': it.get('error') or '',
            'cover': (art.get('images') or [None])[0], 'thumb': it.get('thumb') or '',
            'short': {'title': it.get('title') or '', 'length': r.get('length'), 'at': r.get('at'), 'url': r['url'],
                      'description': it.get('description') or '', 'hashtags': it.get('hashtags') or []} if r.get('url') else None,
        })
    return out


def send(nid, chat_id, short=False):
    """The report PDF (printed by the bot) or the debunk short, to `chat_id`."""
    it = get(nid)
    if not chat_id:
        raise NewsError('No chat to send it to.')
    if short:
        r = it.get('render') or {}
        if not r.get('tg') or not Path(r['tg']).exists():
            raise NewsError('This story has no rendered short.')
        relay.post_sync({'type': 'slidebook-short-file', 'chatId': chat_id, 'filePath': r['tg'],
                         'caption': f'🎬 {it.get("title") or ""}\n\n{" ".join(it.get("hashtags") or [])}'.strip()})
        return
    c = it.get('check')
    if not c:
        raise NewsError('This story has not been fact-checked yet.')
    relay.post_sync({'type': 'slidebook-news', 'chatId': chat_id, 'newsId': nid, 'title': c['title'], 'report': True,
                     'caption': f'📄 {c["title"]}\nVerdict: {c["verdict"]} · {len(c["claims"])} claims checked'})


# ── delete: every file a story made, after showing what it weighs ─────────────

_MEDIA_URL = re.compile(r'/media/[^"\s?#]+')


def _assets(nid):
    """(files, folders) a story owns: its JSON, every /media file it names, its Telegram copy, every render of it in
    media/shorts and its work folders. A media file another story or the library still names is left out."""
    it = get(nid)
    text = json.dumps(it, ensure_ascii=False)
    files = {_file(nid)}
    for u in set(_MEDIA_URL.findall(text)):
        files.add(MEDIA / u[len('/media/'):])
    tg = (it.get('render') or {}).get('tg')
    if tg:
        files.add(Path(tg))
    for pat in (f'explainer{int(nid)}-*', f'news{int(nid)}-*'):
        files.update((MEDIA / 'shorts').glob(pat))
    others = ''.join(p.read_text(encoding='utf-8', errors='ignore') for p in NEWS.glob('*.json') if p != _file(nid))
    import db
    others += json.dumps([v.get('plans') for v in db.list_videos()], ensure_ascii=False)
    files = {f for f in files if f.is_file() and (f == _file(nid) or f.resolve().is_relative_to(MEDIA.resolve()) and
                                                  f'/media/{f.relative_to(MEDIA).as_posix()}' not in others)}
    folders = {d for d in (DATA / 'work').glob(f'*-{int(nid)}') if d.is_dir() and d.name.split('-')[0] in ('explainer', 'xprev', 'news')}
    return files, folders


def _size(files, folders):
    return sum(f.stat().st_size for f in files) + sum(p.stat().st_size for d in folders for p in d.rglob('*') if p.is_file())


def survey(nid):
    files, folders = _assets(nid)
    return {'id': int(nid), 'files': len(files) + sum(1 for d in folders for p in d.rglob('*') if p.is_file()),
            'bytes': _size(files, folders), 'busy': int(nid) in _busy}


def delete(nid):
    if int(nid) in _busy:
        raise NewsError('This story is still being made. Wait for it to finish, then delete it.')
    import shutil
    files, folders = _assets(nid)
    size, failed = _size(files, folders), []
    for f in sorted(files, key=lambda f: f == _file(nid)):   # the JSON last, so a failure leaves the story listed
        try:
            f.unlink()
        except OSError as e:
            failed.append(f'{f.name}: {e.strerror}')
    for d in folders:
        shutil.rmtree(d, ignore_errors=True)
    if failed:
        raise NewsError('Some files could not be deleted (open in a player?): ' + '; '.join(failed[:5]))
    log.info('news %s deleted: %d files, %d bytes', nid, len(files), size)
    return {'id': int(nid), 'files': len(files), 'bytes': size}
