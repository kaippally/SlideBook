"""The visual plan of a report short (BUG-2117): the whole numbered script goes to Gemini once, which says per scene what
would illustrate it — a picture, an incident (a free photo with the news report's headline), a study (its title unrolled
as a paper cut) or a chart (its fuller data looked up) — and how much a visual adds there. The top half by that score get
their visual, the rest stay text scroll, and no two visual scenes sit side by side where it can be helped. A figure of
speech is never illustrated ("sitting in front of the camera" is not a camera). Every picture found is shown to Gemini
with its scene and refused when it does not show what the scene means. The same call rates each scene's intensity, and
the narration's tone follows it (BUG-2115). The plan is shown and edited in the Audio step; a picture picked by hand wins."""
import hashlib
import io
import json
import logging
import math
import random
import re
import shutil
import subprocess
import threading
import time

import analysis
import db
import shorts
from paths import FONTS, MEDIA, tool, venc

log = logging.getLogger('slidebook.scenes')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
W, H = shorts.W, shorts.H
FPS = 30
OUT = MEDIA / 'inserts'
PLAN_V = 3   # 3: every showable thing a scene names is a beat of its own, one focused call per scene (BUG-2136)
BEAT_V = 1
VISUAL = ('picture', 'incident', 'study', 'chart')
KINDS = (*VISUAL, 'text')
PAPER_S, CHART_S, INCIDENT_S = 4.5, 6.0, 5.0
# Beats (BUG-2136): the showable things a scene names, each shown at its word. A page screenshot holds a little longer
# than a picture so its highlighted sentence can be read; two visuals never start closer than MIN_GAP seconds.
BEAT_KINDS = ('picture', 'document', 'news', 'study', 'chart')
PAGE_S, MIN_GAP, MAX_BEATS = 5.0, 4.0, 10
# The body is said with force (Nishad, 2026-12-03): no plain or deadpan point any more.
# Sarcastic, never angry (Nishad, 2026-12-04): the harsher the point, the drier the delivery.
TONE_BANDS = {1: ('sarcastic', 'deadpan'), 2: ('sarcastic', 'deadpan'), 3: ('sarcastic', 'deadpan')}
GOLD = (255, 210, 31)
UA = 'SlideBook/0.1 (studio tool; local)'


def _rs():
    import report_shorts
    return report_shorts


def _h(*parts):
    return hashlib.sha1('\n'.join(str(p) for p in parts).encode('utf-8')).hexdigest()[:16]


def scene_texts(r):
    """[(itemId, heading, body)] in the short's order: the scripts as the voice reads them."""
    rs = _rs()
    lang = r.get('lang') or r.get('language')
    out = []
    for x in r.get('itemIds') or [r['itemId']]:
        sc = rs.script(r['runId'], x, lang)
        out.append((x, sc.get('heading') or '', sc.get('body') or ''))
    return out


# ── the plan ─────────────────────────────────────────────────────────────────

PLAN_RULES = '''You plan the visuals of a narrated short video. The script below is split into numbered scenes; read ALL of it
first, so you know what the video is about, then answer for every scene.

For each scene choose the ONE visual that would most help a viewer, and score how much it adds (value 0-10):
- "study": the scene names a study, survey, paper or official report. Give "study": how the narration cites it (authors,
  body, year).
- "chart": the scene states a statistic that a graph would make vivid (a rise, a fall, a share, a comparison). Give
  "data": what series to look up, precisely (what, where, which years or groups).
- "incident": the scene refers to a real event in a real country. Give "country" and "event".
- "picture": a named, real, photographable subject the scene is about: a person, a place, a building, an organism, an
  object that the scene is literally about. Give "query": an English search phrase for Wikimedia Commons.
Always name the best candidate, even for a weak scene, and grade value across the whole range: 9-10 a named study or a
striking statistic, 6-8 a named real event, place or person the scene is about, 3-5 a related subject that helps a
little, 1-2 a stretch, 0 only when nothing real can be shown. Use the whole scale; do not give everything 0 or 10.
When a scene both cites a study and states its numbers (a percentage, a count, a rise or fall), choose "chart": the
study shows as the chart's source. "study" is for a study cited for what it found, with no figure to draw.
A statistic is a "chart", never a "picture": a picture query names something a camera can photograph, never a number,
a survey or a data set.
Never illustrate a figure of speech or a passing word: "sitting in front of the camera", "climbing a mountain" used as a
metaphor, "a plant that bends" used as a comparison, "the room", "the classroom" spoken of in general, a person being
criticised. Never a generic stock object, and generic everyday scenes (a classroom, students writing an exam, a
microphone, a woman walking, a liquor shop) score 0-2. Prefer named people, places, events and studies. A scene that only argues or
mocks scores low.

Also rate each scene's "intensity" RELATIVE TO THE OTHER SCENES of this script: about a third each, 1 for its calmest,
most explanatory scenes, 2 for the pointed or sarcastic middle, 3 for its harshest, most scathing ones.

For every scene give "mention": the FIRST word of the words the visual illustrates, copied exactly as written in the
script (any script, any ending), and "reason": one short English sentence saying why this visual fits.

Respond ONLY with JSON {"scenes":[{"scene":1,"value":0,"intensity":1,"kind":"picture","mention":"...","query":"...",
"study":"","data":"","country":"","event":"","reason":"..."}]}, one entry per scene, in order.'''


STRONG = 6


def rank(values):
    """Which scenes get a visual: half of them, best first (ties to the earlier scene). Strong scenes are spread out so
    two visuals do not sit side by side; a weak scene never takes a strong one's place just to keep the spacing; a scene
    worth nothing is never chosen."""
    n = len(values)
    want = math.ceil(n / 2)
    order = sorted((i for i in range(n) if values[i] > 0), key=lambda i: (-values[i], i))
    chosen = set()
    for i in order:
        if len(chosen) >= want or values[i] < STRONG:
            break
        if i - 1 not in chosen and i + 1 not in chosen:
            chosen.add(i)
    for i in order:
        if len(chosen) >= want:
            break
        chosen.add(i)
    return chosen


def auto_tone(iid, intensity, prev=''):
    """A tone from the scene's intensity band: random within the band but fixed for the point (seeded by its id), so a
    remake reuses the voice already made; never the same tone twice in a row when the band has another."""
    band = TONE_BANDS.get(int(intensity or 2), TONE_BANDS[2])
    pick = random.Random(iid).choice(band)
    if pick == prev:
        pick = next((t for t in band if t != prev), pick)
    return pick


def _src(texts):
    return _h(*(f'{h}\n{b}' for _, h, b in texts))


def make_plan(r, keep=None):
    """One Gemini call over the whole numbered script → the plan. Scenes the operator edited keep their edit while their
    own text is unchanged."""
    texts = scene_texts(r)
    listing = '\n\n'.join(f'SCENE {n}\n{h}\n{b}' for n, (_, h, b) in enumerate(texts, 1))
    raw = shorts._ask(f'{PLAN_RULES}\n\n{listing}', 0.2)
    got = {int(s.get('scene') or 0): s for s in (raw.get('scenes') or []) if isinstance(s, dict)}
    scenes = []
    for n, (iid, h, b) in enumerate(texts, 1):
        s = got.get(n) or {}
        kind = s.get('kind') if s.get('kind') in VISUAL else 'picture'
        scenes.append({'scene': n, 'itemId': iid, 'src': _h(h, b), 'value': max(0, min(10, int(s.get('value') or 0))),
                       'intensity': max(1, min(3, int(s.get('intensity') or 2))), 'kind': kind, 'suggested': kind,
                       'mention': str(s.get('mention') or '').strip(), 'query': str(s.get('query') or '').strip(),
                       'study': str(s.get('study') or '').strip(), 'data': str(s.get('data') or '').strip(),
                       'country': str(s.get('country') or '').strip(), 'event': str(s.get('event') or '').strip(),
                       'reason': str(s.get('reason') or '').strip(), 'edited': False})
    chosen = rank([s['value'] for s in scenes])
    for i, s in enumerate(scenes):
        if i not in chosen:
            s['kind'] = 'text'
    old = {s['itemId']: s for s in (keep or {}).get('scenes') or []}
    for i, s in enumerate(scenes):
        o = old.get(s['itemId'])
        # A point whose text did not change keeps its scene as it was — kind, search and the visual already found — so a
        # correction to one point re-plans only that point (Nishad, 2026-12-04), not the visuals of the others.
        if o and o.get('src') == s['src']:
            scenes[i] = {**o, 'scene': s['scene']}
        # A corrected point keeps the visual it had (P50 point 4 lost its Fleming paper cut to a text scroll when its text
        # was corrected, 2026-12-04): same kind, search and visual, now counted as made from the new text.
        elif o and o.get('kind') in VISUAL:
            scenes[i] = {**o, 'scene': s['scene'], 'src': s['src']}
    # The beats: one focused call per scene whose text changed (a call over all of them at once named one thing per
    # scene and filled the rest with stock scenes). The whole script goes along as context; several run at once.
    from concurrent.futures import ThreadPoolExecutor
    about = ' '.join(f'{h}' for _, h, _ in texts)[:1500]
    redo = [s for s in scenes if not (s.get('bv') == BEAT_V and (old.get(s['itemId']) or {}).get('src') == s['src'] and 'beats' in s)]
    by = {iid: (h, b) for iid, h, b in texts}
    with ThreadPoolExecutor(6) as ex:
        for s, beats in zip(redo, ex.map(lambda s: plan_beats(about, *by[s['itemId']]), redo)):
            s['beats'], s['bv'] = beats, BEAT_V
    prev = ''
    for s in scenes:
        s['tone'] = auto_tone(s['itemId'], s['intensity'], prev)
        prev = s['tone']
    return {'v': PLAN_V, 'src': _src(texts), 'at': time.time(), 'scenes': scenes}


BEAT_RULES = """You list what a narrated debunk video should SHOW while one passage of its narration is read. The viewer must
almost never look at a blank screen, so list EVERY real, showable thing the passage names, in the order spoken. A
40-second passage usually names 3 to 8 such things. One entry per thing:
- "document": a law, an Act, an article or section of a constitution or code, a court ruling, a government order, an
  official report or treaty. "doc": its full official name with country and year, e.g. "Constitution of India, Article
  21A", "The Citizenship Act, 1955 (India)", "Right of Children to Free and Compulsory Education Act, 2009 (India)".
- "news": a dated real event, or a claim about what happened somewhere. "event" and "country".
- "picture": a NAMED real person, place, building, institution, organism or object. "query": an English search phrase
  for Wikimedia Commons naming it exactly.
- "study": a named study, survey or report. "study": how it is cited. "chart": a statistic. "data": what to chart.
Never: a figure of speech, a generic stock scene (a classroom, a microphone, a family, children studying, a crowd), the
speaker being criticised, a thing only implied. A thing named twice is one entry, at its first mention.
"mention": the first word of it, copied EXACTLY as written in the passage (any script, with its ending).
Respond ONLY with JSON {"beats":[{"kind":"document","mention":"","doc":"","query":"","event":"","country":"","study":"","data":""}]}."""


def plan_beats(about, heading, body):
    try:
        raw = shorts._ask(f'{BEAT_RULES}\n\nWHAT THE VIDEO IS ABOUT: {about}\n\nPASSAGE HEADING: {heading}\nPASSAGE: {body}', 0.2)
    except Exception as e:
        log.warning('beats for %r failed: %s', heading[:40], e)
        return []
    return [b for b in _beats(raw.get('beats') if isinstance(raw, dict) else raw) if b['mention'] in body]


def _beats(raw):
    out, seen = [], set()
    for b in raw or []:
        if not isinstance(b, dict) or b.get('kind') not in BEAT_KINDS or not str(b.get('mention') or '').strip():
            continue
        b = {k: ' '.join(str(b.get(k) or '').split())[:300] for k in ('kind', 'mention', 'doc', 'query', 'event', 'country', 'study', 'data')}
        what = (b['kind'], (b['doc'] or b['query'] or b['event'] or b['study'] or b['data']).lower())
        if what in seen:
            continue
        seen.add(what)
        out.append(b)
    return out[:MAX_BEATS]


def current(r):
    """The kept plan when it was made from the scripts as they stand, else None."""
    p = r.get('scenes')
    if not p or p.get('v') != PLAN_V:
        return None
    try:
        return p if p.get('src') == _src(scene_texts(r)) else None
    except Exception:
        return None


def plan(vid, pid, force=False):
    """The short's plan, made when there is none or its scripts changed since. Its tones are kept per point once set
    (`autoTones`), so a remake reuses the voices; `force` makes the plan and the tones again. The first plan of a short
    whose pictures were prefilled point by point (BUG-2108, the noun picker that showed a camera for "in front of the
    camera") drops those prefilled lists: the plan chooses instead."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    have = None if force else current(r)
    if have:
        return have
    made = make_plan(r, keep=r.get('scenes'))
    tones_now = {s['itemId']: s['tone'] for s in made['scenes']}
    extra = {'autoTones': tones_now if force else {**tones_now, **(r.get('autoTones') or {})}}
    if r.get('picsAuto'):
        extra['addPics'] = {k: v for k, v in (r.get('addPics') or {}).items() if k not in r['picsAuto']}
        extra['picsAuto'] = {}
    shorts.patch_report(vid, pid, scenes=made, **extra)
    return made


def edit(vid, pid, iid, kind=None, query=None):
    """The Audio step's change to one scene: its kind and what to look for. Its visual is found again."""
    p = plan(vid, pid)
    for s in p['scenes']:
        if s['itemId'] == iid:
            if kind in KINDS:
                s['kind'] = kind
            if query is not None:
                q = ' '.join(str(query).split())[:300]
                key = {'study': 'study', 'chart': 'data'}.get(s['kind'], 'query')
                s[key] = q
            s.pop('asset', None)
            s['edited'] = True
    shorts.patch_report(vid, pid, scenes=p)
    return p


def brief(r, iid):
    """The point's scene for the Audio step: what it shows, what is searched, why, and what was found."""
    s = next((x for x in (r.get('scenes') or {}).get('scenes') or [] if x['itemId'] == iid), None)
    if not s:
        return None
    a = s.get('asset') or {}
    look = {'study': s.get('study'), 'chart': s.get('data'), 'incident': ' · '.join(x for x in (s.get('event'), s.get('country')) if x)}
    return {'scene': s['scene'], 'kind': s['kind'], 'suggested': s.get('suggested'), 'value': s.get('value'),
            'intensity': s.get('intensity'), 'look': look.get(s['kind']) or s.get('query') or '', 'reason': s.get('reason') or '',
            'mention': s.get('mention') or '', 'edited': bool(s.get('edited')), 'stale': scene_of(r, iid) is None,
            'url': a.get('url') or '', 'clip': a.get('clip') or '', 'clipPreview': preview_of(a.get('clip')) if a.get('clip') else '',
            'title': a.get('title') or '', 'error': a.get('error') or '',
            # Every other showable thing the point names, each shown at its word (BUG-2136).
            'beats': [{'kind': b['kind'], 'mention': b.get('mention') or '', 'what': b.get('doc') or b.get('query') or b.get('event') or b.get('study') or b.get('data') or '',
                       'url': (b.get('asset') or {}).get('url') or '', 'clip': (b.get('asset') or {}).get('clip') or '',
                       'clipPreview': preview_of((b.get('asset') or {}).get('clip')) if (b.get('asset') or {}).get('clip') else '',
                       'title': (b.get('asset') or {}).get('title') or '', 'page': (b.get('asset') or {}).get('page') or '',
                       'error': (b.get('asset') or {}).get('error') or ''} for b in s.get('beats') or []]}


def scene_of(r, iid):
    """The point's scene when it was planned from the point's text as it stands now, else None."""
    s = next((x for x in (r.get('scenes') or {}).get('scenes') or [] if x['itemId'] == iid), None)
    if not s:
        return None
    sc = _rs().script(r['runId'], iid, r.get('lang') or r.get('language'))
    return s if s.get('src') == _h(sc.get('heading') or '', sc.get('body') or '') else None


# ── finding what each scene shows ────────────────────────────────────────────

def _grounded(prompt):
    """Gemini with Google Search, answering JSON (search and a JSON mime type do not go together, so it is parsed)."""
    from google.genai import types
    client = analysis.gemini_client()
    r = client.models.generate_content(model=analysis.DEFAULT_MODEL, contents=prompt,
                                       config={'temperature': 0.0, 'tools': [types.Tool(google_search=types.GoogleSearch())]})
    return json.loads(shorts._escape_stray_quotes(analysis._strip(r.text or '')) or '{}')


# Wikimedia answers parallel lookups with an error page instead of JSON (BUG-2136): one request at a time, retried once.
_WIKI = threading.Lock()


def _commons(query, n=5):
    """Wikimedia Commons photographs for `query`: [(title, url)] at up to 1600 px."""
    with _WIKI:
        out = _commons_once(query, n)
        if out is None:
            time.sleep(2)
            out = _commons_once(query, n)
    return out or []


def _commons_once(query, n):
    import requests
    try:
        j = requests.get('https://commons.wikimedia.org/w/api.php', headers={'User-Agent': UA}, timeout=20, params={
            'action': 'query', 'generator': 'search', 'gsrnamespace': 6, 'gsrsearch': f'{query} filetype:bitmap', 'gsrlimit': n,
            'prop': 'imageinfo', 'iiprop': 'url|mime', 'iiurlwidth': 1600, 'format': 'json'}).json()
    except Exception as e:
        log.info('commons search %r failed: %s', query, e)
        return None
    pages = sorted(((j.get('query') or {}).get('pages') or {}).values(), key=lambda p: p.get('index', 99))
    out = []
    for pg in pages:
        ii = (pg.get('imageinfo') or [{}])[0]
        if ii.get('mime') in ('image/jpeg', 'image/png') and (ii.get('thumburl') or ii.get('url')):
            out.append((pg.get('title', '').replace('File:', ''), ii.get('thumburl') or ii['url']))
    return out


def _fetch(url):
    import requests
    from PIL import Image
    data = requests.get(url, headers={'User-Agent': UA}, timeout=60).content
    im = Image.open(io.BytesIO(data)).convert('RGB')
    im.thumbnail((1600, 1600))
    return im


def _jpeg(im):
    b = io.BytesIO()
    im.save(b, 'JPEG', quality=88)
    return b.getvalue()


def _shows(im, what, scene_text):
    """Gemini looks at the picture: does it really show what the scene means?"""
    small = im.copy()
    small.thumbnail((768, 768))
    try:
        raw = shorts._ask('A narrated video scene says:\n' + scene_text[:1200] + f'\n\nThis picture is meant to show: {what}.\n'
                          'Answer ok=true only if the picture clearly shows that subject as the scene means it: not a different '
                          'thing with the same name, not a logo, a diagram, a map or a page of text unless that was asked for, '
                          'not a generic stock object. Respond ONLY with JSON {"ok":true,"why":"..."}.', 0.0, images=[_jpeg(small)])
        return bool(raw.get('ok')), str(raw.get('why') or '')
    except Exception as e:
        log.info('picture check failed: %s', e)
        return False, str(e)


def find_picture(query, scene_text, tries=6):
    """The first picture for `query` that Gemini agrees shows it: the Wikipedia lead picture, then Commons results.
    → {url, title} saved under media/pics, or None."""
    rs = _rs()
    cands = []
    with _WIKI:
        lead = rs.wiki_picture(query)
    if lead:
        cands.append((lead['title'], None, shorts.pic_path(lead['url'])))
    cands += [(t, u, None) for t, u in _commons(query)]
    for title, url, path in cands[:tries]:
        try:
            from PIL import Image
            im = Image.open(path).convert('RGB') if path else _fetch(url)
        except Exception as e:
            log.info('picture %r failed to load: %s', title, e)
            continue
        ok, why = _shows(im, query, scene_text)
        log.info('picture for %r: %s → %s (%s)', query, title, ok, why)
        if ok:
            shorts.PICS.mkdir(parents=True, exist_ok=True)
            f = shorts.PICS / f'scene-{_h(query, title)}.jpg'
            im.save(f, 'JPEG', quality=90)
            return {'url': f'/media/pics/{f.name}', 'title': title}
    return None


# A failed lookup is kept (not retried at every render) once it failed under the current finders; one that failed under
# older ones is tried again (BUG-2136: the first run's made-up addresses and refused government sites).
TRIED_V = 2


def _cached(s, key):
    a = s.get('asset') or {}
    return a.get('key') == key and (bool(a.get('url') or a.get('clip')) or (bool(a.get('error')) and a.get('tried') == TRIED_V))


def _key(s):
    return _h(s['kind'], s.get('query'), s.get('study'), s.get('data'), s.get('country'), s.get('event'), s.get('doc'))


def resolve(s, text):
    """The scene's visual, found and drawn: a still (`url`) for a picture or an incident, a clip (`clip`, `dur`) for a
    study or a chart. Kept on the scene by what it was made from, so an unchanged scene is never looked up again."""
    key = _key(s)
    if _cached(s, key):
        return s['asset']
    a = {'key': key}
    try:
        if s['kind'] == 'picture' and s.get('query'):
            a.update(find_picture(s['query'], text) or {'error': 'no picture that shows it', 'tried': TRIED_V})
        elif s['kind'] == 'incident':
            a.update(_incident(s, text))
        elif s['kind'] == 'study':
            a.update(_study(s, text))
        elif s['kind'] == 'chart':
            a.update(_chart(s, text))
        elif s['kind'] == 'document':
            a.update(_document(s, text))
        elif s['kind'] == 'news':
            a.update(_news(s, text))
    except Exception as e:
        log.warning('scene %s (%s) visual failed: %s', s.get('scene'), s['kind'], e)
        a['error'], a['tried'] = str(e)[:200], TRIED_V
    s['asset'] = a
    return a


def resolve_all(vid, pid, progress=None):
    """Every visual scene of the plan found (only what changed since); the plan saved with them."""
    p = plan(vid, pid)
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    texts = {iid: f'{h}\n{b}' for iid, h, b in scene_texts(r)}
    todo = [s for s in p['scenes'] if s['kind'] in VISUAL]
    todo += [{**b, 'scene': s['scene'], 'itemId': s['itemId'], '_beat': b} for s in p['scenes'] for b in s.get('beats') or []]
    # Four at a time (BUG-2136): seventy beats one by one took most of an hour. Each worker has its own browser.
    from concurrent.futures import ThreadPoolExecutor
    kept_ = [_cached(s, _key(s)) for s in todo]
    with ThreadPoolExecutor(4) as ex:
        found = list(ex.map(lambda s: resolve(s, texts.get(s['itemId'], '')), todo))
    for k, (s, a, kept) in enumerate(zip(todo, found, kept_), 1):
        if s.get('_beat') is not None:
            s['_beat']['asset'] = a
        if progress and kept:
            what = a.get('title') or s.get('query') or s.get('study') or ''
            progress(f'Scene {s["scene"]} ({s["kind"]}): already found{" — " + what if what else ""}, reused')
            continue
        if progress:
            what = a.get('title') or s.get('query') or s.get('study') or s.get('event') or ''
            progress(f'Scene {s["scene"]} ({s["kind"]}): ' + (f'failed — {a["error"]}' if a.get('error') else
                     f'found{" — " + what if what else ""}' if a.get('url') or a.get('clip') else 'nothing found'))
    shorts.patch_report(vid, pid, scenes=p)
    return p


def attach(s, vo, mine):
    """→ (pics, clips) on the card's clock for one point: the pictures picked by hand (`mine`, they win a clash), then
    the scene's visual, placed when its word is spoken (else a third of the way in). A scene whose visual was not found
    yet is looked up here (a preview of one point), without saving."""
    rs = _rs()
    dur = float(vo.get('dur') or 0)
    pics = []
    for x in mine:
        t = rs.place_pic(vo, x.get('mention') or '')
        if t and shorts.pic_path(x.get('url') or ''):
            pics.append({'url': x['url'], 'title': x.get('title') or '', 'mention': x['mention'], 'from': t[0], 'to': t[1], 'asked': True})
    clips = []
    if s and s['kind'] in VISUAL:
        resolve(s, ' '.join(x for x in (vo.get('heading'), vo.get('body')) if x))
    a = (s or {}).get('asset') or {}
    if s and s['kind'] in VISUAL and (a.get('url') or a.get('clip')):
        at = rs.mention_time(rs.body_words(vo), s.get('mention') or '')
        at = (at if at is not None else dur / 3) + rs.LEAD
        hold = float(a.get('dur') or (INCIDENT_S if s['kind'] == 'incident' else rs.PIC_HOLD))
        a_, b_ = round(at, 3), round(min(at + hold, dur + rs.LEAD), 3)
        if b_ - a_ >= 1.0:
            free = all(b_ <= q['from'] or a_ >= q['to'] for q in pics)
            if a.get('clip') and free:
                clips.append({'url': a['clip'], 'from': a_, 'to': b_, 'kind': s['kind']})
            elif a.get('url') and shorts.pic_path(a['url']) and free:
                pics.append({'url': a['url'], 'title': a.get('title') or '', 'mention': s.get('mention') or '', 'from': a_, 'to': b_})
    # Every beat the scene names, at its word: never on top of another visual and never starting closer than MIN_GAP
    # to one (BUG-2136). The hand-picked pictures and the scene's own visual came first and keep their places.
    for b in (s or {}).get('beats') or []:
        a = b.get('asset') or {}
        if not (a.get('url') or a.get('clip')):
            continue
        at = rs.mention_time(rs.body_words(vo), b.get('mention') or '')
        if at is None:
            continue
        at += rs.LEAD
        hold = float(a.get('dur') or (PAGE_S if b['kind'] in ('document', 'news') else rs.PIC_HOLD))
        a_, b_ = round(at, 3), round(min(at + hold, dur + rs.LEAD), 3)
        taken = pics + clips
        if b_ - a_ < 1.0 or any(a_ < q['to'] and b_ > q['from'] for q in taken) or any(abs(a_ - q['from']) < MIN_GAP for q in taken):
            continue
        if a.get('clip'):
            clips.append({'url': a['clip'], 'from': a_, 'to': b_, 'kind': b['kind']})
        elif shorts.pic_path(a['url']):
            pics.append({'url': a['url'], 'title': a.get('title') or '', 'mention': b.get('mention') or '', 'from': a_, 'to': b_})
    pics.sort(key=lambda q: q['from'])
    clips.sort(key=lambda q: q['from'])
    return pics, clips


# ── page screenshots: laws and news reports (BUG-2136) ───────────────────────

_MARK_JS = r'''(quote) => {
  const norm = t => t.replace(/\s+/g, ' ').trim().toLowerCase();
  const words = norm(quote).split(' ').filter(Boolean);
  if (!words.length) return false;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = 8; n >= 3; n--) {
    const needle = words.slice(0, Math.min(n, words.length)).join(' ');
    walker.currentNode = document.body;
    let node;
    while ((node = walker.nextNode())) {
      const i = node.nodeValue.replace(/\s+/g, ' ').toLowerCase().indexOf(needle);
      if (i < 0 || !node.parentElement || node.parentElement.offsetParent === null) continue;
      const el = node.parentElement.closest('p,li,td,blockquote,section,div') || node.parentElement;
      el.style.background = 'rgba(255,210,31,.55)'; el.style.color = '#000'; el.style.outline = '6px solid rgba(255,210,31,.9)';
      el.scrollIntoView({ block: 'center' });
      return true;
    }
  }
  return false;
}'''


def page_shot(url, quote, name):
    """The page at `url` in a headless Chromium, its cookie banner dismissed, the paragraph holding `quote` highlighted in
    the channel's gold and scrolled to the middle: a 1080x1060 JPEG (wider than tall, so the render shows it whole, never cropped) in media/pics. The browser is always closed."""
    from playwright.sync_api import sync_playwright
    shorts.PICS.mkdir(parents=True, exist_ok=True)
    f = shorts.PICS / f'{name}-{_h(url, quote)}.jpg'
    if f.exists():
        return f, True
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        try:
            pg = b.new_page(viewport={'width': 1080, 'height': 1060}, locale='en-IN',
                            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36')
            resp = pg.goto(url, wait_until='domcontentloaded', timeout=40_000)
            if resp is None or resp.status >= 400:
                raise ValueError(f'the page answered {resp.status if resp else "nothing"}')
            pg.wait_for_timeout(2500)
            if 'access denied' in (pg.title() or '').lower():
                raise ValueError('the page refused the visit')
            for label in ('Accept all', 'Accept All', 'Accept', 'I agree', 'Agree', 'Got it', 'OK'):
                btn = pg.get_by_role('button', name=label, exact=True)
                if btn.count():
                    try:
                        btn.first.click(timeout=2000)
                        break
                    except Exception:
                        pass
            found = bool(quote) and bool(pg.evaluate(_MARK_JS, quote))
            pg.wait_for_timeout(400)
            pg.screenshot(path=str(f), type='jpeg', quality=88)
        finally:
            b.close()
    return f, found


# Sites that answer every automated browser with "Access Denied" (tested 2026-12-04): never tried.
BLOCKED = ('indiacode.nic.in', 'legislative.gov.in')


def _shot(text, ask, name, what):
    """The page Google Search found for `ask`, screenshotted. The address Gemini writes is often made up (half of the
    first run's pages were 404), so the search's own result pages are tried after it, in order, until one opens."""
    from google.genai import types
    client = analysis.gemini_client()
    r = client.models.generate_content(model=analysis.DEFAULT_MODEL, config={'temperature': 0.0, 'tools': [types.Tool(google_search=types.GoogleSearch())]},
                                       contents=ask + '\nGive the page\'s exact address, its title, and "quote": ONE sentence copied word '
                                       'for word from that page that says what the narration refers to (at most 30 words, in the page\'s '
                                       'own language). Respond ONLY with JSON {"url":"","title":"","quote":""}.\n\nIn this narration: ' + text[:1500])
    try:
        got = json.loads(shorts._escape_stray_quotes(analysis._strip(r.text or '')) or '{}')
    except ValueError:
        got = {}
    meta = r.candidates[0].grounding_metadata if r.candidates else None
    urls = [str(got.get('url') or '').strip()] + [c.web.uri for c in (getattr(meta, 'grounding_chunks', None) or []) if getattr(c, 'web', None)]
    urls = [u for u in dict.fromkeys(urls) if u.startswith('http') and not any(d in u for d in BLOCKED)]
    why = 'no page found'
    for url in urls[:5]:
        try:
            f, found = page_shot(url, str(got.get('quote') or ''), name)
        except Exception as e:
            why = str(e)[:120]
            continue
        # A page whose quoted sentence was not on it must show the thing itself: a made-up indiankanoon number opened an
        # unrelated Gujarat High Court case for the Citizenship Act (BUG-2136).
        if not found:
            from PIL import Image
            ok, note = _shows(Image.open(f).convert('RGB'), f'a web page with the text of, or a report on: {what}', text)
            if not ok:
                f.unlink(missing_ok=True)
                why = f'wrong page ({note[:80]})'
                continue
        return {'url': f'/media/pics/{f.name}', 'title': ' '.join(str(got.get('title') or '').split())[:160], 'page': url,
                'quote': str(got.get('quote') or '')[:300], 'marked': found, 'dur': PAGE_S}
    raise ValueError(why)


def _wiki_shot(query, name):
    """The Wikipedia article Wikipedia's own search names for `query`, screenshotted: the fallback when no page the web
    search offered was the right one (four Indian Acts on the first verified run, BUG-2136). Never a made-up address."""
    import requests
    with _WIKI:
        try:
            j = requests.get('https://en.wikipedia.org/w/api.php', headers={'User-Agent': UA}, timeout=20,
                             params={'action': 'opensearch', 'search': query, 'limit': 1, 'namespace': 0, 'format': 'json'}).json()
        except Exception as e:
            raise ValueError(f'wikipedia search failed: {e}')
    if len(j) < 4 or not j[3]:
        raise ValueError('no page found')
    f, _ = page_shot(j[3][0], '', name)
    return {'url': f'/media/pics/{f.name}', 'title': j[1][0], 'page': j[3][0], 'quote': '', 'marked': False, 'dur': PAGE_S}


def _document(s, text):
    try:
        return _document_web(s, text)
    except ValueError:
        return _wiki_shot(re.sub(r'\s*\([^)]*\)', '', s.get('doc') or s.get('query') or ''), 'doc')


def _document_web(s, text):
    return _shot(text, 'Find the online text of this document: ' + (s.get('doc') or s.get('query') or '') + ', on a page anyone '
                 'can open. For India: indiankanoon.org for an Act, a section or a ruling; constitutionofindia.net for an article '
                 'of the Constitution; prsindia.org. Elsewhere the government\'s or court\'s own site. Else the Wikipedia article '
                 'on it. Never indiacode.nic.in or legislative.gov.in (they refuse visitors). The page must show the article or '
                 'section the narration means.', 'doc', s.get('doc') or s.get('query') or '')


def _news(s, text):
    try:
        return _news_web(s, text)
    except ValueError:
        return _wiki_shot(s.get('event') or s.get('query') or '', 'news')


def _news_web(s, text):
    return _shot(text, f'Find ONE real news report of this: {s.get("event") or s.get("query") or ""} ({s.get("country") or ""}), '
                 'from a known outlet (Reuters, AP, BBC, Al Jazeera, The Hindu, the Indian Express, the Guardian, NYT), the page '
                 'of the article itself.', 'news', f'a news report on {s.get("event") or s.get("query") or ""}')


# ── drawing ──────────────────────────────────────────────────────────────────

def _font(size, weight='Bold'):
    from PIL import ImageFont
    f = FONTS / f'NotoSansMalayalam-{weight}.ttf'
    return ImageFont.truetype(str(f), size) if f.exists() else ImageFont.load_default()


def _wrap(d, text, font, width):
    lines, cur = [], ''
    for w in str(text).split():
        t = f'{cur} {w}'.strip()
        if d.textlength(t, font=font) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def _encode(frames_dir, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-framerate', str(FPS), '-i', str(frames_dir / '%04d.png'),
                    '-c:v', 'png', '-pix_fmt', 'rgba', str(out)], check=True, creationflags=NO_WINDOW)


def preview_of(clip_url):
    """A browser-playable copy of a scene clip for the Audio step's preview (Nishad, 2026-12-04: none played): the clip is
    PNG-in-MOV with transparency for the render's overlay, which no browser decodes. H.264 over the app's dark background,
    540 wide, made once next to the clip. '' when it cannot be made."""
    if not str(clip_url or '').startswith('/media/'):
        return ''
    src = MEDIA / clip_url[len('/media/'):]
    out = src.with_name(f'{src.stem}.preview.mp4')
    if not out.exists() and src.exists():
        try:
            subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-i', str(src), '-filter_complex',
                            'color=c=0x0d1117:s=540x960:r=30[bg];[0:v]scale=540:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,format=yuv420p',
                            *venc(24), '-movflags', '+faststart', '-an', str(out)],
                           check=True, creationflags=NO_WINDOW, timeout=120)
        except Exception as e:
            log.warning('scene preview of %s failed: %s', src.name, e)
            return ''
    return f'/media/{out.relative_to(MEDIA).as_posix()}' if out.exists() else ''


def _frames(name, dur, draw):
    """A clip of `dur` seconds drawn frame by frame by `draw(t) → RGBA image`, cached by `name`."""
    out = OUT / f'{name}.mov'
    if out.exists():
        return out
    work = OUT / f'work-{name}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        for k in range(int(dur * FPS)):
            draw(k / FPS).save(work / f'{k:04d}.png')
        _encode(work, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def _paper_sheet(info, width=900):
    """The study as a sheet of paper torn from a journal: label, title, authors · journal · year."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    ft, fm, fl = _font(54), _font(32, 'Medium'), _font(28, 'SemiBold')
    pad = 64
    title = _wrap(probe, info['title'], ft, width - 2 * pad)[:6]
    meta = ' · '.join(x for x in (info.get('authors'), info.get('journal'), str(info.get('year') or '')) if x)
    meta_l = _wrap(probe, meta, fm, width - 2 * pad)[:3]
    h = pad + 50 + len(title) * 68 + 30 + len(meta_l) * 44 + pad
    rnd = random.Random(info['title'])
    sheet = Image.new('RGBA', (width, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(sheet)
    edge = lambda y0, sign: [(x, y0 + sign * rnd.randint(0, 14)) for x in range(0, width + 1, 18)]
    top, bot = edge(10, 1), edge(h - 10, -1)
    d.polygon(top + list(reversed(bot)), fill=(240, 230, 206, 255))
    # Paper grain: speckles of a brown tint, only where the sheet is.
    grain = Image.effect_noise((width, h), 40).convert('L').point(lambda v: max(0, v - 150))
    tint = Image.new('RGBA', (width, h), (110, 86, 50, 0))
    tint.putalpha(ImageChops.darker(grain, sheet.split()[3]))
    sheet = Image.alpha_composite(sheet, tint)
    d = ImageDraw.Draw(sheet)
    y = pad
    d.text((pad, y), 'STUDY', font=fl, fill=(178, 34, 34, 255))
    y += 50
    for ln in title:
        d.text((pad, y), ln, font=ft, fill=(28, 24, 20, 255))
        y += 68
    y += 10
    d.line([(pad, y), (width - pad, y)], fill=(120, 100, 70, 255), width=2)
    y += 20
    for ln in meta_l:
        d.text((pad, y), ln, font=fm, fill=(70, 58, 44, 255))
        y += 44
    shadow = Image.new('RGBA', (width + 60, h + 60), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 130), (30, 40), sheet.split()[3].point(lambda v: 255 if v else 0))
    return sheet, shadow.filter(ImageFilter.GaussianBlur(14))


def paper_clip(info):
    """The study's title unrolled as a paper cut: the backdrop dims, the sheet unrolls downward from a curl that moves
    with its edge, settles at a slight tilt and floats while it is read."""
    from PIL import Image, ImageDraw
    sheet, shadow = _paper_sheet(info)
    sw, sh = sheet.size
    x0, y0 = (W - sw) // 2, max(140, (H - sh) // 2 - 80)

    def draw(t):
        im = Image.new('RGBA', (W, H), (0, 0, 0, int(160 * _ease(t / 0.4))))
        p = _ease((t - 0.3) / 1.9)
        vis = max(1, int(sh * p))
        bob = int(6 * math.sin(t * 1.6))
        layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        layer.alpha_composite(shadow.crop((0, 0, shadow.width, min(shadow.height, vis + 70))), (x0 - 30, y0 - 20 + bob))
        layer.alpha_composite(sheet.crop((0, 0, sw, vis)), (x0, y0 + bob))
        if p < 0.999:
            d = ImageDraw.Draw(layer)
            cy = y0 + bob + vis
            for k in range(26):   # the curl: a band shaded like a cylinder
                shade = int(150 + 90 * math.sin(math.pi * k / 26))
                d.line([(x0 - 6, cy + k - 13), (x0 + sw + 6, cy + k - 13)], fill=(shade, int(shade * 0.93), int(shade * 0.8), 255))
        im.alpha_composite(layer.rotate(-1.6 * p, resample=Image.BICUBIC, center=(W / 2, y0 + sh / 2)))
        return im

    return _frames(f'paper-{_h(json.dumps(info, sort_keys=True))}', PAPER_S, draw)


def chart_clip(data):
    """The figures as an animated chart: bars rise one after another (or a line draws itself), each value counting up,
    the source under it."""
    from PIL import Image, ImageDraw
    labels, values = data['labels'], data['values']
    n = len(values)
    pw, ph = 980, 1180
    px, py = (W - pw) // 2, (H - ph) // 2 - 60
    ft, fv, fl, fs = _font(50), _font(40), _font(28, 'Medium'), _font(24, 'Regular')
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    title = _wrap(probe, data['title'], ft, pw - 100)[:3]
    top = py + 60 + len(title) * 62 + (46 if data.get('unit') else 10)
    base, left, right = py + ph - 200, px + 70, px + pw - 70
    vmax = max(values) * 1.12 or 1
    hi = values.index(max(values)) if data.get('kind') != 'line' else n - 1

    def fmt(v):
        return f'{v:,.1f}'.rstrip('0').rstrip('.') + (data.get('suffix') or '')

    def draw(t):
        im = Image.new('RGBA', (W, H), (0, 0, 0, int(150 * _ease(t / 0.4))))
        d = ImageDraw.Draw(im)
        a = int(235 * _ease(t / 0.5))
        d.rounded_rectangle([px, py, px + pw, py + ph], radius=36, fill=(18, 22, 30, a))
        y = py + 50
        for ln in title:
            d.text((px + 50, y), ln, font=ft, fill=(255, 255, 255, a))
            y += 62
        if data.get('unit'):
            d.text((px + 50, y + 4), data['unit'], font=fl, fill=(160, 170, 185, a))
        d.line([(left, base), (right, base)], fill=(90, 100, 115, a), width=3)
        slot = (right - left) / n
        pts = []
        for i, v in enumerate(values):
            g = _ease((t - 0.6 - i * 0.25) / 1.1)
            cx = left + slot * (i + 0.5)
            yv = base - (base - top) * (v / vmax) * g
            col = GOLD if i == hi else (96, 165, 250)
            if data.get('kind') == 'line':
                pts.append((cx, yv, g))
            else:
                bw = slot * 0.62
                if g > 0:
                    d.rounded_rectangle([cx - bw / 2, yv, cx + bw / 2, base], radius=10, fill=(*col, a))
            if g > 0.05:
                s = fmt(v * g)
                # On a line, a value lower than the one before it is labelled under its dot, clear of the line coming down.
                below = data.get('kind') == 'line' and i > 0 and v < values[i - 1]
                d.text((cx - d.textlength(s, font=fv) / 2, yv + 22 if below else yv - 52), s, font=fv, fill=(*col, a))
            for k, ln in enumerate(_wrap(d, labels[i], fl, slot - 8)[:2]):
                d.text((cx - d.textlength(ln, font=fl) / 2, base + 14 + k * 34), ln, font=fl, fill=(200, 205, 215, a))
        if pts:
            shown = [(x, y) for x, y, g in pts if g > 0]
            if len(shown) > 1:
                d.line(shown, fill=(96, 165, 250, a), width=7, joint='curve')
            for i, (x, y, g) in enumerate(pts):
                if g > 0:
                    r_ = 11 if i != hi else 15
                    d.ellipse([x - r_, y - r_, x + r_, y + r_], fill=(*(GOLD if i == hi else (96, 165, 250)), a))
        for k, ln in enumerate(_wrap(d, 'Source: ' + data.get('source', ''), fs, pw - 100)[:2]):
            d.text((px + 50, py + ph - 100 + k * 32), ln, font=fs, fill=(150, 158, 170, a))
        return im

    return _frames(f'chart-{_h(json.dumps(data, sort_keys=True))}', CHART_S, draw)


def incident_still(photo, news):
    """The incident: the free photo filling the screen, the news report's outlet, date and headline on a card over it."""
    from PIL import Image, ImageDraw
    src = Image.open(shorts.pic_path(photo['url'])).convert('RGB')
    k = max(W / src.width, H / src.height)
    src = src.resize((int(src.width * k + 1), int(src.height * k + 1)), Image.LANCZOS)
    im = src.crop(((src.width - W) // 2, (src.height - H) // 2, (src.width - W) // 2 + W, (src.height - H) // 2 + H)).convert('RGBA')
    shade = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(shade)
    for y in range(H // 2, H):
        ds.line([(0, y), (W, y)], fill=(0, 0, 0, int(200 * (y - H // 2) / (H // 2))))
    im = Image.alpha_composite(im, shade)
    d = ImageDraw.Draw(im)
    fo, fh = _font(30, 'Bold'), _font(50, 'Bold')
    lines = _wrap(d, news['headline'], fh, W - 220)[:4]
    ch = 60 + 44 + len(lines) * 64 + 40
    cx, cy = 70, H - ch - 330
    d.rounded_rectangle([cx, cy, W - 70, cy + ch], radius=22, fill=(255, 255, 255, 245))
    d.rectangle([cx, cy, cx + 14, cy + ch], fill=(200, 30, 40, 255))
    head = ' · '.join(x for x in (news.get('outlet'), news.get('date')) if x).upper()
    d.text((cx + 50, cy + 40), head, font=fo, fill=(200, 30, 40, 255))
    y = cy + 40 + 54
    for ln in lines:
        d.text((cx + 50, y), ln, font=fh, fill=(20, 20, 24, 255))
        y += 64
    shorts.PICS.mkdir(parents=True, exist_ok=True)
    f = shorts.PICS / f'incident-{_h(photo["url"], json.dumps(news, sort_keys=True))}.jpg'
    im.convert('RGB').save(f, 'JPEG', quality=90)
    return {'url': f'/media/pics/{f.name}', 'title': news['headline']}


def _study(s, text):
    info = _grounded('Search the web for this study, survey or report and give its exact published title, its authors as '
                     '"First author et al." (or the organisation), the journal or publisher, and the year. Only what the search '
                     'results show. Respond ONLY with JSON {"title":"","authors":"","journal":"","year":""}.\n\n'
                     f'Cited as: {s.get("study") or s.get("reason")}\nIn this narration: {text[:1500]}')
    if not str(info.get('title') or '').strip():
        raise ValueError('study not found')
    info = {k: ' '.join(str(info.get(k) or '').split()) for k in ('title', 'authors', 'journal', 'year')}
    return {'clip': f'/media/inserts/{paper_clip(info).name}', 'dur': PAPER_S, 'title': info['title'], 'info': info}


def _chart(s, text):
    data = _grounded('Search the web for this data and give the figures for a simple chart: up to 8 points, each a short '
                     'English label and a number, from ONE named source you found (a study, a survey, WHO, the World Bank, '
                     'a government statistics office). "kind" is "line" for a series over time, else "bar". "suffix" is "%" '
                     'for percentages, else "". Only numbers the search results show. When the narration states a figure, '
                     'the chart MUST contain that figure exactly as the narration states it (same year, group and measure), '
                     'so the screen never contradicts the voice. Respond ONLY with JSON '
                     '{"title":"","unit":"","kind":"bar","suffix":"","labels":[],"values":[],"source":""}.\n\n'
                     f'What to chart: {s.get("data") or s.get("query") or s.get("reason")}\nIn this narration: {text[:1500]}')
    labels = [str(x)[:40] for x in data.get('labels') or []]
    try:
        values = [float(str(v).replace(',', '').rstrip('%')) for v in data.get('values') or []]
    except ValueError:
        raise ValueError('chart values not numeric')
    if len(values) < 2 or len(values) != len(labels) or not data.get('source') or max(values) <= 0:
        raise ValueError('no usable figures found')
    data = {'title': ' '.join(str(data.get('title') or s.get('data') or '').split())[:160], 'unit': str(data.get('unit') or '')[:60],
            'kind': 'line' if data.get('kind') == 'line' else 'bar', 'suffix': '%' if data.get('suffix') == '%' else '',
            'labels': labels[:8], 'values': values[:8], 'source': ' '.join(str(data['source']).split())[:160]}
    return {'clip': f'/media/inserts/{chart_clip(data).name}', 'dur': CHART_S, 'title': data['title'], 'data': data}


def _incident(s, text):
    news = _grounded('Search the news for this incident and give ONE real news report of it: the outlet, the date as '
                     '"D Mon YYYY", the headline in English (translated if the report is in another language), and an English '
                     'search phrase for a free photograph of the place or event on Wikimedia Commons. Only what the search '
                     'results show. Respond ONLY with JSON {"outlet":"","date":"","headline":"","photo":""}.\n\n'
                     f'Country: {s.get("country")}\nEvent: {s.get("event")}\nIn this narration: {text[:1500]}')
    photo = find_picture(news.get('photo') or f'{s.get("event")} {s.get("country")}', text) or find_picture(s.get('country') or '', text)
    if not photo:
        raise ValueError('no photo found')
    if not str(news.get('headline') or '').strip():
        return photo
    news = {k: ' '.join(str(news.get(k) or '').split())[:220] for k in ('outlet', 'date', 'headline')}
    return {**incident_still(photo, news), 'news': news}
