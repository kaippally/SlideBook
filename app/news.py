"""A news story (a link or pasted text) sent to StudioMate's bot → a fact-check report, or a finished vertical debunk
short: Claude checks the story with web search, writes a narrated script the operator approves in Telegram, Gemini
offers titles, the picked title drives the description and the thumbnail (Kaipps Cafe logo top-right), and the short
renders as a 1 s still of the thumbnail, the narrated beats over the story's photos (or drawn ones) and the standard
outro (SLIDEBOOK_PLAN.md §14)."""
import io
import json
import logging
import re
import shutil
import subprocess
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
import report_shorts as rs
import shorts
from paths import DATA, LOGO_PNG, MEDIA, tool, run as paths_run

log = logging.getLogger('slidebook.news')

NEWS = DATA / 'news'
LANGS = {'en': 'English', 'ml': 'Malayalam'}
VERDICTS = ['FALSE', 'MISLEADING', 'PARTLY TRUE', 'TRUE', 'UNPROVEN']
W, H = shorts.W, shorts.H
HOLD = 1.0                       # the thumbnail still the short opens with
BOX_X, BOX_Y, BOX_W, BOX_H = 40, 220, 1000, 820
BEAT_FADE = 0.25
LOGO_W, LOGO_MARGIN = 230, 40    # the Kaipps Cafe logo on the thumbnail, full strength
# A TRUE or FALSE verdict is stamped onto the last beat's picture with its sound: (stamp, sound, gain dB).
STAMPS = {'TRUE': (LOGO_PNG.parent / 'stamp-true.png', LOGO_PNG.parent / 'sfx-true.mp3', 0),
          'FALSE': (LOGO_PNG.parent / 'stamp-false.png', LOGO_PNG.parent / 'sfx-false.mp3', 9)}
STAMP_W, STAMP_DROP, STAMP_AFTER = 760, 0.2, 0.35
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


# ── the short: script → titles → description + thumbnail → render ─────────────

SCRIPT_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['headline', 'beats'],
    'properties': {
        'headline': {'type': 'string', 'description': 'The hook shown on screen, at most 8 words'},
        'beats': {'type': 'array', 'minItems': 3, 'maxItems': 6, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['say', 'show', 'image', 'picture'],
            'properties': {
                'say': {'type': 'string', 'description': 'What the narrator reads for this beat, 12-35 words'},
                'show': {'type': 'string', 'description': 'A bold on-screen caption for this beat, at most 7 words'},
                'image': {'type': 'integer', 'description': 'The number of the story photo to show (1-based), or 0 for a drawn picture'},
                'picture': {'type': 'string', 'description': 'When image is 0: an English prompt for an illustrative picture (no text, no real faces unless public figures named in the story); else ""'},
            }}},
    },
}


def _script(nid, note=''):
    it = get(nid)
    lang = it['lang']
    c = it['check']
    imgs = (it.get('article') or {}).get('images') or []
    _step(nid, 'Writing the narration script…')
    claims = '\n'.join(f'- [{x["verdict"]}] {x["claim"]} — {x["explanation"]}' for x in c['claims'])
    prev = it.get('script')
    prompt = (f'FACT-CHECK of "{c["title"]}" (story verdict {c["verdict"]}):\n{" ".join(c.get("summary") or [])}\n\nCLAIMS:\n{claims}\n\n'
              f'CONCLUSION: {c.get("conclusion") or ""}\n\nSTORY PHOTOS: {len(imgs)} (numbered 1-{len(imgs)})\n\n'
              f'Write the narration for a vertical 60-second debunk video in {lang}. 3-6 beats, 90-140 words in all. Beat 1 states what '
              'the story claims, as a hook. The middle beats show what the evidence actually says, one point per beat, concrete '
              'numbers and sources by name. The last beat gives the verdict in one punchy line. Plain spoken sentences: no '
              'timestamps, no lists, no URLs, no hashtags, no "subscribe". '
              'NEVER address the viewer with an instruction or a call to action: nothing like share, don\'t share, skip this, '
              'ignore this detail, comment, like, follow, watch till the end, think about it, check it yourself. Every sentence '
              'states a claim, a piece of evidence or the verdict, nothing else. '
              + ('For Malayalam, write the way Kerala viewers talk; English names and technical terms stay in English letters, never respelled in Malayalam script and never followed by their meaning in brackets. ' if lang == 'Malayalam' else '')
              + (f'Use a story photo where one fits (image = its number); otherwise image 0 and a picture prompt. ' if imgs else 'There are no story photos: every beat is image 0 with a picture prompt. ')
              + (f'\n\nThe operator rejected this earlier script; write a clearly different one.{f" Their note: {note}" if note else ""}\n'
                 + json.dumps(prev, ensure_ascii=False) if prev else ''))
    out = reasoning.run(NEWS_RULES, prompt, reasoning.ASK_MODEL, schema=SCRIPT_SCHEMA, timeout=600)
    sc = out['data']
    for b in sc['beats']:
        if not 1 <= int(b.get('image') or 0) <= len(imgs):
            b['image'] = 0
    it = save(nid, script=sc, titles=None, title=None, status='script')
    lines = [f'📝 Script ({lang}) — {sc["headline"]}', '']
    for n, b in enumerate(sc['beats'], 1):
        lines += [f'{n}. {b["say"]}', f'   ▸ {b["show"]} · ' + (f'🖼 story photo {b["image"]}' if b['image'] else f'🎨 {b["picture"][:90]}'), '']
    _tell(it, ask='script', text='\n'.join(lines).strip())


def _titles(nid):
    it = get(nid)
    sc, c, lang = it['script'], it['check'], it['lang']
    _step(nid, 'Writing title options…')
    raw = shorts._ask(
        f'You title vertical fact-check videos for "Kaipps Cafe" on YouTube and Instagram. Write THREE titles in {lang} '
        '(for Malayalam, the way Kerala viewers talk; English names and terms in English letters). Each at most 70 characters, each '
        'from a different angle: (1) the verdict stated plainly, (2) a curiosity hook, (3) the sharpest contrast between the claim '
        'and the facts. No hashtags, no emojis, no clickbait the video does not deliver. Respond ONLY with JSON '
        f'{{"titles":["...","...","..."]}}.\n\nStory: {c["title"]} (verdict {c["verdict"]})\nNarration: '
        + ' '.join(b['say'] for b in sc['beats']), 0.7)
    titles = [' '.join(str(t).split())[:100] for t in raw.get('titles') or [] if str(t).strip()][:3]
    if not titles:
        raise NewsError('Gemini wrote no titles.')
    it = save(nid, titles=titles, status='titles')
    _tell(it, ask='titles', titles=titles, text='🏷 Pick a title:\n\n' + '\n'.join(f'{n}. {t}' for n, t in enumerate(titles, 1)))


def _description(it):
    sc, c, lang = it['script'], it['check'], it['lang']
    raw = shorts._ask(
        f'Write the description for a vertical fact-check video titled "{it["title"]}" on "Kaipps Cafe" by Nishad Kaippally, for '
        f'YouTube and Instagram, in {lang} (for Malayalam, the way Kerala viewers talk; English names and terms in English letters). '
        '50-100 words in 2-3 short paragraphs: a hook line, what the story claimed and what the evidence shows, the verdict, and an '
        'invitation to follow Kaipps Cafe. Plain text, no hashtags inside the text, no links, at most one emoji. Then 6-10 topical '
        'hashtags, not including #KaippsCafe or #NishadKaippally. Respond ONLY with JSON {"description":"...","hashtags":["#..."]}.\n\n'
        f'Story: {c["title"]} (verdict {c["verdict"]})\nNarration: ' + ' '.join(b['say'] for b in sc['beats']), 0.6)
    desc = str(raw.get('description') or '').strip()
    if not desc:
        raise NewsError('Gemini wrote no description.')
    sources = list(dict.fromkeys(s['url'] for x in c['claims'] for s in x.get('sources') or [] if s.get('url')))[:4]
    if it['url'] or sources:
        desc += '\n\n' + '\n'.join(([f'Story: {it["url"]}'] if it['url'] else []) + [f'Source: {u}' for u in sources])
    return desc, rs._tags(raw.get('hashtags') or [], short=True)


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


def _thumbnail(it, note=''):
    c, lang = it['check'], it['lang']
    # The operator's title (a title in the redo note, else the title picked for the video) is drawn exactly as given.
    title = rs.given_title(note) or it['title']
    imgs = [_media(u) for u in (it.get('article') or {}).get('images') or []][:3]
    imgs = [p for p in imgs if p and p.exists()]
    raw = shorts._ask(
        'You write prompts for an image model that makes vertical 9:16 YouTube Shorts thumbnails for a fact-checking channel. '
        f'The video is titled "{it["title"]}"; the story "{c["title"]}" is rated {c["verdict"]}. '
        + (f'{len(imgs)} photos from the story are attached; use them for the people, setting and colours. ' if imgs else '')
        + 'Write ONE prompt (English, 90-150 words): the idea in one sentence, then a bold composition with one simple visual '
          'metaphor that makes the verdict obvious at a glance, dramatic cinematic lighting and strong contrast, vertical 9:16. It must render a short bold '
          f'title in {lang}: EXACTLY "{title}", character for character, never shortened, translated or reworded, large in the upper-middle third and readable on a phone. '
          'Keep the top-right corner plain (a logo goes there). No other text, logos or watermarks. '
        + (f'The operator rejected the last thumbnail (its prompt: "{it.get("thumbPrompt") or ""}"). Their direction, which wins '
           f'over everything above except the plain top-right corner: {note} ' if note else '')
        + 'Respond ONLY with JSON {"prompt":"..."}.',
        0.6, images=[p.read_bytes() for p in imgs])
    prompt = ' '.join(str(raw.get('prompt') or '').split())
    if not prompt:
        raise NewsError('Gemini wrote no thumbnail prompt.')
    prompt += rs.exact_title_line(title)
    return _store(_with_logo(_draw(prompt, imgs))), prompt


def _beat_images(it):
    imgs = (it.get('article') or {}).get('images') or []
    out = []
    for n, b in enumerate(it['script']['beats'], 1):
        if b['image']:
            out.append(imgs[b['image'] - 1])
            continue
        _step(it['id'], f'Drawing picture {n} of {len(it["script"]["beats"])}…')
        out.append(_store(_draw(f'{b["picture"]} Photorealistic editorial news illustration, 5:4, no text, no captions, no logos.',
                                aspect='5:4')))
    return out


def _make(nid, index):
    """The picked title → description, the beat pictures and the voice-over, then the thumbnail, which waits for the
    operator's ✅ before anything renders (it opens the video)."""
    it = get(nid)
    titles = it.get('titles') or []
    if not 0 <= index < len(titles):
        raise NewsError('Pick one of the offered titles.')
    it = save(nid, title=titles[index], status='making')
    _step(nid, 'Writing the description…')
    desc, tags = _description(it)
    it = save(nid, description=desc, hashtags=tags)
    _tell(it, text=f'🏷 {it["title"]}\n\n{desc}\n\n{" ".join(tags)}')
    pics = _beat_images(it)
    _step(nid, 'Recording the voice-over…')
    vo = rs.narrate(' '.join(b['say'] for b in it['script']['beats']), it['lang'], rs.defaults())
    save(nid, images=pics, voice=vo)
    _thumb(nid)


def _thumb(nid, note=''):
    it = get(nid)
    _step(nid, 'Drawing the thumbnail…' if not note else 'Drawing a new thumbnail…')
    url, prompt = _thumbnail(it, note)
    it = save(nid, thumb=url, thumbPrompt=prompt, status='thumb')
    _step(nid, '🖼 Thumbnail ready — use it, or ask for a better one.')
    _tell(it, photo=str(_media(url).resolve()), ask='thumb', caption=f'🖼 Thumbnail — {it["title"]}')


def _finish(nid):
    it = get(nid)
    opts = rs.defaults()
    _step(nid, 'Rendering the short…')
    out, length = paths_scoped_render(it, opts)
    tg = shorts.telegram_file(out, length)
    it = save(nid, render={'url': f'/media/shorts/{out.name}', 'length': length, 'at': time.time(), 'tg': str(tg.resolve())},
              status='done')
    _tell(it, step=f'✅ Short ready ({length:.0f} s) — sending it.')
    if (it.get('notify') or {}).get('chatId'):
        relay.post_sync({'type': 'slidebook-short-file', 'chatId': it['notify']['chatId'], 'filePath': str(tg.resolve()),
                         'caption': f'🎬 {it["title"]}\n\n{" ".join(it["hashtags"])}'})


def paths_scoped_render(it, opts):
    import paths
    return paths.scoped(('news', it['id']), render, it, opts)


# ── render ────────────────────────────────────────────────────────────────────

def _beat_spans(it, vo, main):
    """Each beat's [start, end) on the main part's clock, cut where its first word is spoken."""
    beats = it['script']['beats']
    counts = [len(b['say'].split()) for b in beats]
    words = vo['words']
    total = sum(counts)
    starts, k = [], 0
    for c in counts:
        i = min(len(words) - 1, round(k * len(words) / total)) if words else 0
        starts.append(0.0 if not starts else max(starts[-1] + 0.8, rs.LEAD + words[i]['s']))
        k += c
    starts = [min(s, main - 0.8 * (len(starts) - n)) for n, s in enumerate(starts)]
    return [(s, starts[n + 1] if n + 1 < len(starts) else main) for n, s in enumerate(starts)], counts


def _ass(path, it, vo, spans, counts, opts):
    c = it['check']
    acc = rs.C(report_html._color(c['verdict']))
    hl = rs.C(opts['highlight'])
    head_size, body_size, width = 72, 62, 980
    rows = rs._ass_head([
        rs._style('Badge', rs.HEAD_FONT, 46, rs.C('#FFFFFF'), rs.C('#FFFFFF'), acc, acc, 3, 14, 0),
        rs._style('Head', rs.HEAD_FONT, head_size, rs.C('#FFFFFF'), rs.C('#FFFFFF'), rs.C('#000000'), '&H80000000', 1, 3, 2),
        rs._style('Body', rs.BODY_FONT, body_size, rs.C('#FFFFFF'), rs.C('#FFFFFF'), rs.C('#000000'), '&H80000000', 1, 2, 1),
    ])
    words = [w['w'] for w in vo['words']]
    times = [(w['s'] + rs.LEAD, w['e'] + rs.LEAD) for w in vo['words']]
    badge = ('വസ്തുതാ പരിശോധന' if it['lang'] == 'Malayalam' else 'FACT CHECK') + f' · {c["verdict"]}'
    rows.append(f'Dialogue: 2,0:00:00.00,{shorts._ass_time(spans[-1][1])},Badge,,0,0,0,,{{\\pos({W // 2},140)\\fad(250,0)}}{shorts._esc(badge)}')
    cols = (rs.C('#94A3B8'), hl, rs.C('#FFFFFF'))
    k = 0
    for (a, b), beat, n in zip(spans, it['script']['beats'], counts):
        t0, t1 = shorts._ass_time(a), shorts._ass_time(b)
        fx = f'\\fad({int(BEAT_FADE * 1000)},{int(BEAT_FADE * 1000)})'
        y = BOX_Y + BOX_H + 50
        for line in rs._wrap(beat['show'].split(), rs.HEAD_FONT, head_size, width):
            rows.append(f'Dialogue: 1,{t0},{t1},Head,,0,0,0,,{{\\pos({W // 2},{y + 46}){fx}}}{shorts._esc(" ".join(w for _, w in line))}')
            y += 92
        y += 24
        mine = [(i, words[i]) for i in range(k, min(k + n, len(words)))]
        k += n
        size = body_size
        while size > 38 and len(rs._wrap([w for _, w in mine], rs.BODY_FONT, size, width)) * size * 1.42 > H - 80 - y:
            size -= 4
        lh = round(size * 1.42)
        for line in rs._wrap([w for _, w in mine], rs.BODY_FONT, size, width):
            line = [(mine[j][0], w) for j, w in line]
            rows.append(f'Dialogue: 0,{t0},{t1},Body,,0,0,0,,{{\\pos({W // 2},{y + lh // 2})\\fs{size}{fx}}}{rs._lit(line, times, a, cols)}')
            y += lh
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def render(it, opts):
    """[thumbnail still 1 s] [each beat: its picture slowly zooming in a framed box over a blurred copy of itself, the
    verdict badge, the beat's caption and the narration lit word by word] [outro]; the score ducked under the voice,
    the 20% watermark from the end of the still on (the still carries the full logo)."""
    vo = it['voice']
    voice_f = _media(vo['url'])
    thumb = _media(it['thumb'])
    pics = [_media(u) for u in it['images']]
    for p in [voice_f, thumb, *pics]:
        if not p or not p.exists():
            raise NewsError('A picture or the voice-over is missing on disk; make the short again.')
    main = rs.LEAD + vo['dur'] + rs.TAIL
    spans, counts = _beat_spans(it, vo, main)
    outro = rs.asset('outros', opts.get('outro'))
    music = rs.asset('music', opts.get('music'))
    odur = rs._seconds(outro) if outro else 0.0
    total = HOLD + main + odur
    if total > shorts.LIMIT:
        raise NewsError(f'This short would run {total:.0f} s; a Short must stay under 3:00. Redo the script shorter.')

    work = shorts.fresh_work(f'news-{it["id"]}')
    for stem in {rs.HEAD_FONT, rs.BODY_FONT}:
        f = shorts._font_file(stem)
        if f:
            shutil.copy2(f, work / f.name)
    _ass(work / 'main.ass', it, vo, spans, counts, opts)
    norm = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    inputs, g = [], []

    def add(*args):
        inputs.extend(args)
        return sum(1 for x in inputs if x == '-i') - 1

    k = add('-loop', '1', '-framerate', '30', '-t', f'{HOLD:.3f}', '-i', str(thumb))
    g.append(f'[{k}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,format=yuv420p[vt]')
    g.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={HOLD:.3f}[at]')
    for n, ((a, b), pic) in enumerate(zip(spans, pics)):
        d = b - a
        k = add('-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', str(pic))
        g.append(f'[{k}:v]split[b{n}][f{n}];'
                 f'[b{n}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=40,eq=brightness=-0.5:saturation=0.7[bg{n}];'
                 f'[f{n}]scale={BOX_W * 2}:{BOX_H * 2}:force_original_aspect_ratio=increase,crop={BOX_W * 2}:{BOX_H * 2},'
                 f"zoompan=z='min(1+0.0007*on,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={BOX_W}x{BOX_H}:fps=30[fg{n}];"
                 f'[bg{n}][fg{n}]overlay={BOX_X}:{BOX_Y},drawbox=x={BOX_X - 4}:y={BOX_Y - 4}:w={BOX_W + 8}:h={BOX_H + 8}:color=white@0.85:t=4,'
                 f'setsar=1,fps=30,format=yuv420p,trim=duration={d:.3f},setpts=PTS-STARTPTS[vb{n}]')
    stamp = STAMPS.get(it['check']['verdict'])
    at = spans[-1][0] + STAMP_AFTER     # the verdict beat
    g.append(''.join(f'[vb{n}]' for n in range(len(spans))) + f'concat=n={len(spans)}:v=1:a=0,'
             'ass=filename=main.ass:fontsdir=.:shaping=complex' + ('[vs]' if stamp else '[vm]'))
    if stamp:
        # The stamp drops from three times its size onto the picture in 0.2 s, then shudders as it lands.
        k = add('-loop', '1', '-framerate', '30', '-t', f'{main - at:.3f}', '-i', str(stamp[0]))
        cx, cy = BOX_X + BOX_W // 2, BOX_Y + BOX_H // 2
        g.append(f"[{k}:v]format=rgba,scale=w='{STAMP_W}*(1+2.2*pow(max(0,1-t/{STAMP_DROP}),2))':h=-2:eval=frame,"
                 f'fade=t=in:d=0.08:alpha=1,setpts=PTS+{at:.3f}/TB[st]')
        g.append(f"[vs][st]overlay=x='{cx}-overlay_w/2':y='{cy}-overlay_h/2+16*sin((t-{at + STAMP_DROP:.3f})*55)*exp(-(t-{at + STAMP_DROP:.3f})*9)*gte(t,{at + STAMP_DROP:.3f})'"
                 ':eval=frame:eof_action=pass,format=yuv420p[vm]')
    k = add('-i', str(voice_f))
    g.append(f'[{k}:a]{norm},adelay={int(rs.LEAD * 1000)}:all=1,apad=whole_dur={main:.3f},atrim=duration={main:.3f}' + ('[av]' if stamp else '[am]'))
    if stamp:
        k = add('-i', str(stamp[1]))
        g.append(f'[{k}:a]{norm},volume={stamp[2]}dB,adelay={int((at + STAMP_DROP) * 1000)}:all=1[sx];'
                 '[av][sx]amix=inputs=2:duration=first:normalize=0[am]')
    parts = ['[vt][at]', '[vm][am]']
    if outro:
        k = add('-i', str(outro))
        g.append(f'[{k}:v]split[ob][of];[ob]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,'
                 f'eq=brightness=-0.15[obg];[of]scale={W}:{H}:force_original_aspect_ratio=decrease[ofg];'
                 f'[obg][ofg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p,fade=t=in:d={rs.FADE:.3f}[vo]')
        g.append(f'[{k}:a]{norm},apad=whole_dur={odur:.3f},atrim=duration={odur:.3f}[ao]' if rs._has_audio(outro)
                 else f'anullsrc=r=48000:cl=stereo,atrim=duration={odur:.3f}[ao]')
        parts.append('[vo][ao]')
    g.append(''.join(parts) + f'concat=n={len(parts)}:v=1:a=1[vc][ac]')
    vmap = '[vc]'
    if opts.get('watermark', True) and LOGO_PNG.exists():
        k = add('-loop', '1', '-i', str(LOGO_PNG))
        g.append(f'[{k}:v]crop=746:746:143:128,scale={rs.WM_SIZE}:-1,format=rgba,colorchannelmixer=aa={rs.WM_ALPHA}[wm];'
                 f"[vc][wm]overlay=W-w-{rs.WM_MARGIN}:{rs.WM_MARGIN}:shortest=1:format=auto:enable='gte(t,{HOLD})',format=yuv420p[vw]")
        vmap = '[vw]'
    amap = '[ac]'
    if music:
        k = add('-stream_loop', '-1', '-i', str(music))
        mdur = HOLD + main + (odur if opts.get('musicUnderOutro') else 0)
        g.append(f'[{k}:a]{norm},atrim=duration={mdur:.3f},volume={float(opts["musicGain"]):.1f}dB,afade=t=in:d=0.8,'
                 f'afade=t=out:st={max(0.0, mdur - 1.5):.3f}:d=1.5,apad=whole_dur={total:.3f}[mus]')
        if opts.get('duck', True):
            g.append('[ac]asplit[am2][asc];[mus][asc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[md];'
                     '[am2][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        else:
            g.append('[ac][mus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        amap = '[aout]'
    (work / 'graph.txt').write_text(';\n'.join(g), encoding='utf-8')
    out_dir = MEDIA / 'shorts'
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f'news{it["id"]}-{int(time.time())}.mp4'
    k = add('-i', str(thumb))
    try:
        paths_run([tool('ffmpeg'), '-y', '-loglevel', 'error', *inputs, '-/filter_complex', 'graph.txt',
                   '-map', vmap, '-map', amap, '-map', f'{k}:v', '-c:v:1', 'mjpeg', '-disposition:v:1', 'attached_pic',
                   '-c:v:0', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt:v:0', 'yuv420p', '-r:v:0', '30',
                   '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(out)],
                  check=True, capture_output=True, cwd=str(work), creationflags=rs.NO_WINDOW)
    except subprocess.CalledProcessError as e:
        raise NewsError(f'The render failed: {(e.stderr or b"").decode(errors="replace").strip()[-300:]}')
    shutil.rmtree(work, ignore_errors=True)
    return out, round(total, 2)


# ── what the routes call ──────────────────────────────────────────────────────

def start(nid, mode, lang='', notify=None):
    it = get(nid)
    if notify:
        it = save(nid, notify={**it.get('notify', {}), **notify})
    if mode == 'report':
        _background(nid, _report)
    elif mode == 'short':
        if lang not in LANGS.values():
            raise NewsError('Pick English or Malayalam.')
        save(nid, lang=lang, status='checking')
        _background(nid, lambda n: (_check(n, ''), _script(n)))
    else:
        raise NewsError('Unknown choice.')


def answer_script(nid, action, note=''):
    it = get(nid)
    if not it.get('script'):
        raise NewsError('There is no script to answer.')
    _background(nid, _titles if action == 'ok' else (lambda n: _script(n, note)))


def answer_thumb(nid, action, note=''):
    it = get(nid)
    if not it.get('thumb') or not it.get('voice'):
        raise NewsError('There is no thumbnail to answer.')
    _background(nid, _finish if action == 'ok' else (lambda n: _thumb(n, note)))


def pick_title(nid, index):
    _background(nid, _make, int(index))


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
