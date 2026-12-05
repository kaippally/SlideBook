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
from pathlib import Path

import analysis
import db
import shorts
import usage
from paths import FONTS, MEDIA, tool, venc

log = logging.getLogger('slidebook.scenes')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
W, H = shorts.W, shorts.H
FPS = 30
OUT = MEDIA / 'inserts'
PLAN_V = 3   # 3: every showable thing a scene names is a beat of its own, one focused call per scene (BUG-2136)
BEAT_V = 1
VISUAL = ('picture', 'incident', 'study', 'chart', 'datamap', 'timeline')   # datamap: BUG-2169; timeline: 2026-12-05
KINDS = (*VISUAL, 'text')
PAPER_S, CHART_S, INCIDENT_S = 4.5, 6.0, 5.0
# Beats (BUG-2136): the showable things a scene names, each shown at its word. A page screenshot holds a little longer
# than a picture so its highlighted sentence can be read; two visuals never start closer than MIN_GAP seconds.
BEAT_KINDS = ('picture', 'document', 'news', 'study', 'chart', 'datamap', 'timeline')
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
- "timeline": the scene sets several dates, lifetimes, reigns or periods against each other (who was born when, what
  came before what, how far apart two things are). Give "data": the people, events or periods to line up.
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
- "timeline": several dates, lifetimes or periods set against each other. "data": what to line up.
- "datamap": a claim about MANY places at once that a world map makes plain (e.g. US military bases in 80 countries,
  attacks across a region). "data": what to plot, precisely.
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


BEAT_FIELD = {'document': 'doc', 'news': 'event', 'picture': 'query', 'study': 'study', 'chart': 'data', 'timeline': 'data', 'datamap': 'data'}


def beat_edit(vid, pid, iid, action, index=None, kind=None, what='', mention='', paper=None):
    """The operator's change to a point's beats (BUG-2155): `remove` one (kept as off, so the plan does not bring it back
    while the text is unchanged), `retry` a failed one, or `add` one of his own — found at once."""
    p = plan(vid, pid)
    s = next((x for x in p['scenes'] if x['itemId'] == iid), None)
    if not s:
        raise ValueError('That point has no scene plan yet.')
    beats = s.setdefault('beats', [])
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    sc = _rs().script(r['runId'], iid, r.get('lang') or r.get('language'))
    text = f'{sc.get("heading") or ""}\n{sc.get("body") or ""}'
    if action in ('remove', 'retry'):
        if index is None or not 0 <= int(index) < len(beats):
            raise ValueError('No such visual.')
        b = beats[int(index)]
        if action == 'remove':
            b['off'] = True
        else:
            b.pop('asset', None)
            resolve(b, text)
    elif action == 'paper':
        # The operator's own text for a law: drawn as a paper cut at once, no AI (BUG-2165).
        info = {k: ' '.join(str((paper or {}).get(k) or '').split()) for k in ('tag', 'title', 'text')}
        if index is not None and 0 <= int(index) < len(beats):
            b = beats[int(index)]
        else:
            mention = str(mention or '').strip()
            if not mention or mention not in (sc.get('body') or ''):
                raise ValueError('Give a word of the narration it appears at.')
            b = {'kind': 'document', 'mention': mention, 'doc': info['title'], 'added': True}
            beats.append(b)
        b['paper'] = info
        b.pop('asset', None)
        resolve(b, text)
        if (b.get('asset') or {}).get('error'):
            raise ValueError(b['asset']['error'])
    elif action == 'add':
        what, mention = ' '.join(str(what or '').split())[:300], str(mention or '').strip()
        if kind not in BEAT_FIELD or not what:
            raise ValueError('Say what to show.')
        if not mention or mention not in (sc.get('body') or ''):
            raise ValueError('Give a word of the narration it appears at.')
        b = {'kind': kind, 'mention': mention, BEAT_FIELD[kind]: what, 'added': True}
        resolve(b, text)
        beats.append(b)
    shorts.patch_report(vid, pid, scenes=p)
    return p


def edit(vid, pid, iid, kind=None, query=None):
    """The Audio step's change to one scene: its kind and what to look for. Its visual is found again."""
    p = plan(vid, pid)
    for s in p['scenes']:
        if s['itemId'] == iid:
            if kind in KINDS:
                s['kind'] = kind
            if query is not None:
                q = ' '.join(str(query).split())[:300]
                key = {'study': 'study', 'chart': 'data', 'timeline': 'data', 'datamap': 'data'}.get(s['kind'], 'query')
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
    look = {'study': s.get('study'), 'chart': s.get('data'), 'timeline': s.get('data'), 'datamap': s.get('data'), 'incident': ' · '.join(x for x in (s.get('event'), s.get('country')) if x)}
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
                       'error': (b.get('asset') or {}).get('error') or '', 'i': i, 'paper': b.get('paper')} for i, b in enumerate(s.get('beats') or []) if not b.get('off')]}


def scene_of(r, iid):
    """The point's scene when it was planned from the point's text as it stands now, else None. A corrected point keeps
    its visual, as make_plan does (P43 Point 2 lost its timeline when CE was added to its years, 2026-12-05)."""
    s = next((x for x in (r.get('scenes') or {}).get('scenes') or [] if x['itemId'] == iid), None)
    if not s:
        return None
    if s.get('kind') in VISUAL:
        return s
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
    return _h(s['kind'], s.get('query'), s.get('study'), s.get('data'), s.get('country'), s.get('event'), s.get('doc'),
              json.dumps(s.get('paper'), sort_keys=True) if s.get('paper') else '')


def resolve(s, text):
    """The scene's visual, found and drawn: a still (`url`) for a picture or an incident, a clip (`clip`, `dur`) for a
    study or a chart. Kept on the scene by what it was made from, so an unchanged scene is never looked up again."""
    key = _key(s)
    if _cached(s, key):
        return s['asset']
    a = {'key': key}
    try:
        if s.get('paper'):
            a.update(law_paper(s['paper']))
        elif s['kind'] == 'picture' and s.get('query'):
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
        elif s['kind'] == 'datamap':
            a.update(_datamap(s, text))
        elif s['kind'] == 'timeline':
            a.update(_timeline(s, text))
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
    todo += [{**b, 'scene': s['scene'], 'itemId': s['itemId'], '_beat': b} for s in p['scenes'] for b in s.get('beats') or [] if not b.get('off')]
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
            if s['kind'] == 'timeline' and a.get('data') and vo.get('words'):
                # Drawn for this voice: the camera follows the periods as they are named (Nishad, 2026-12-05).
                url, d_ = timeline_cued(a, vo, a_)
                b_ = round(min(a_ + d_, dur + rs.LEAD), 3)
                if all(b_ <= q['from'] or a_ >= q['to'] for q in pics):
                    clips.append({'url': url, 'from': a_, 'to': b_, 'kind': 'timeline'})
            elif a.get('clip') and free:
                clips.append({'url': a['clip'], 'from': a_, 'to': b_, 'kind': s['kind']})
            elif a.get('url') and shorts.pic_path(a['url']) and free:
                pics.append({'url': a['url'], 'title': a.get('title') or '', 'mention': s.get('mention') or '', 'from': a_, 'to': b_})
    # Every beat the scene names, at its word: never on top of another visual and never starting closer than MIN_GAP
    # to one (BUG-2136). The hand-picked pictures and the scene's own visual came first and keep their places.
    for b in [b for b in (s or {}).get('beats') or [] if not b.get('off')]:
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
        # An earlier beat still showing hands over to this one (several paper cuts in one point, BUG-2165); a picture the
        # operator placed himself is never cut short, and nothing starts closer than MIN_GAP to another visual.
        for q in taken:
            if not q.get('asked') and q['from'] < a_ < q['to'] and a_ - q['from'] >= MIN_GAP:
                q['to'] = a_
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
  // The sentence split across tags ("The <b>Byzantine Empire</b>, also known as…"): the paragraph's whole text.
  for (let n = 8; n >= 3; n--) {
    const needle = words.slice(0, Math.min(n, words.length)).join(' ');
    for (const el of document.querySelectorAll('p,li,td,blockquote')) {
      if (el.offsetParent === null || !norm(el.textContent).includes(needle)) continue;
      el.style.background = 'rgba(255,210,31,.55)'; el.style.color = '#000'; el.style.outline = '6px solid rgba(255,210,31,.9)';
      el.scrollIntoView({ block: 'center' });
      return true;
    }
  }
  return false;
}'''


# Text on a page screenshot drawn this much larger than the page sets it (Nishad, 2026-12-05: "larger font, at least 120%").
_BIGGER_JS = r'''(k) => {
  for (const el of document.body.querySelectorAll('*')) {
    const cs = getComputedStyle(el), fs = parseFloat(cs.fontSize);
    if (!fs) continue;
    el.dataset.fs = fs; el.dataset.lh = cs.lineHeight.endsWith('px') ? parseFloat(cs.lineHeight) : '';
  }
  for (const el of document.body.querySelectorAll('[data-fs]')) {
    el.style.setProperty('font-size', (el.dataset.fs * k) + 'px', 'important');
    if (el.dataset.lh) el.style.setProperty('line-height', (el.dataset.lh * k) + 'px', 'important');
  }
}'''
SHOT_TEXT = 1.2


def page_shot(url, quote, name):
    """The page at `url` as a phone shows it, in a headless Chromium: its cookie banner dismissed, every text 120% of the
    page's own size, the paragraph holding `quote` highlighted in the channel's gold and scrolled to the middle. A
    1080x1920 JPEG — the Short's own shape, so the render fills the screen with it uncropped (Nishad, 2026-12-05: "screenshots
    for a vertical screen") — in media/pics. The browser is always closed."""
    from playwright.sync_api import sync_playwright
    shorts.PICS.mkdir(parents=True, exist_ok=True)
    f = shorts.PICS / f'{name}-{_h(url, quote, "phone")}.jpg'
    if f.exists():
        return f, True
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        try:
            # A 360x640 phone at 3x: the site's mobile layout, 1080x1920 pixels.
            pg = b.new_page(viewport={'width': 360, 'height': 640}, device_scale_factor=3, is_mobile=True, has_touch=True, locale='en-IN',
                            user_agent='Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36')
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
            try:
                pg.evaluate(_BIGGER_JS, SHOT_TEXT)
            except Exception as e:
                log.info('text not enlarged on %s: %s', url, e)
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


LAW_S = 7.0   # a quoted article needs longer on screen than a study's title


# ── the data map (BUG-2169): countries lit up on the world map, a dot each sized by its count ──────────────────────
DATAMAP_S = 8.0
_GEO = {}


def _geo_index():
    """Country name (several spellings) → its outline as an SVG path and its centre, projected exactly as
    app/cards/world.svg is drawn (equirectangular, 1000 x 394, latitudes 84 to -58)."""
    if _GEO:
        return _GEO
    W_, LAT0, LAT1 = 1000, 84, -58
    H_ = round(W_ * (LAT0 - LAT1) / 360)
    xy = lambda lon, lat: ((lon + 180) / 360 * W_, (LAT0 - lat) / (LAT0 - LAT1) * H_)
    g = json.loads((Path(__file__).resolve().parent.parent / 'geo' / 'countries-50m.geojson').read_text(encoding='utf-8'))
    for f in g['features']:
        pr, geom = f['properties'], f['geometry']
        polys = geom['coordinates'] if geom['type'] == 'MultiPolygon' else [geom['coordinates']]
        d, big = [], []
        for poly in polys:
            ring = poly[0]
            pts = [xy(*q[:2]) for q in ring[::max(1, len(ring) // 120)]]
            if len(pts) < 3 or max(abs(a[0] - b[0]) for a, b in zip(pts, pts[1:] + pts[:1])) > W_ / 2:
                continue
            d.append('M' + 'L'.join(f'{x:.1f},{y:.1f}' for x, y in pts) + 'Z')
            if len(ring) > len(big):
                big = [xy(*q[:2]) for q in ring]
        if not big:
            continue
        cx, cy = sum(x for x, _ in big) / len(big), sum(y for _, y in big) / len(big)
        rec = {'d': ''.join(d), 'x': round(cx, 1), 'y': round(cy, 1)}
        for k in ('NAME', 'NAME_LONG', 'ADMIN', 'NAME_EN', 'FORMAL_EN', 'ISO_A3', 'ADM0_A3', 'SOVEREIGNT'):
            if pr.get(k):
                _GEO[str(pr[k]).lower()] = rec
    return _GEO


def _datamap(s, text):
    """Google Search lists the places and their counts; the outlines and centres come from SlideBook's own map file."""
    got = _grounded('Search for this data and list EVERY country it covers — all of them, not only the largest (US bases abroad are in '
                    'about 80 countries: list them all) — with its count: ' + (s.get('data') or s.get('query') or '') +
                    '. Use one named, recent source (for US bases: the Pentagon Base Structure Report or a study citing it). "country" '
                    'in English as on a world map; "count" a number (0 when the source gives no number). Also a short English "title", '
                    '"unit" (what the places are, plural, e.g. "countries"), "countUnit" (what is counted, e.g. "bases") and "source". '
                    'Only what the search results show. Respond ONLY with JSON {"title":"","unit":"","countUnit":"","source":"",'
                    '"places":[{"country":"","count":0}]}.\n\nIn this narration: ' + text[:1500])
    idx = _geo_index()
    places = []
    for p in got.get('places') or []:
        name = ' '.join(str(p.get('country') or '').split())
        g = idx.get(name.lower()) or idx.get(name.lower().replace('the ', ''))
        if g and name not in {x['name'] for x in places}:
            try:
                n = int(float(str(p.get('count') or 0).replace(',', '')))
            except ValueError:
                n = 0
            places.append({'name': name, 'count': n, **g})
    if len(places) < 2:
        raise ValueError('no places found to plot')
    places.sort(key=lambda x: -x['count'])
    data = {k: ' '.join(str(got.get(k) or '').split())[:160] for k in ('title', 'unit', 'countUnit', 'source')}
    data['places'] = places
    f = html_clip('datamap', data, DATAMAP_S, f'hmap{CARD_V}-{_h(json.dumps(data, sort_keys=True))}')
    return {'clip': f'/media/inserts/{f.name}', 'dur': DATAMAP_S, 'title': data['title'], 'data': data, 'card': 'datamap'}


def law_paper(info):
    """A constitution article or a section of an Act as a paper cut quoting its own words, from the text the operator
    typed (Nishad, 2026-12-04, BUG-2165: "this should not take AI tokens, I can fill in the text"). No AI call."""
    info = {k: ' '.join(str(info.get(k) or '').split()) for k in ('tag', 'title', 'text')}
    if not info['title'] and not info['text']:
        raise ValueError('Type the article or section and its text.')
    info['tag'] = info['tag'] or 'CONSTITUTION OF INDIA'
    f = html_clip('study', info, LAW_S, f'hlaw{CARD_V}-{_h(json.dumps(info, sort_keys=True))}')
    return {'clip': f'/media/inserts/{f.name}', 'dur': LAW_S, 'title': info['title'], 'info': info, 'card': 'study'}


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


# ── the scene cards: one HTML page, captured by Playwright (BUG-2163) ────────────────────────────────────────────
# app/cards/card.html draws a chart, a study paper or a news card at any moment (setup(kind, data), renderAt(t)). The render
# captures it frame by frame here; the Audio step plays the same page live against the voice sample. Chromium shapes
# Malayalam, which PIL could not.

CARD_URL = 'http://127.0.0.1:8780/cards/card.html'
CARD_V = 3   # bump when card.html changes the look, so cached clips are drawn again


def _card_page(pw, kind, data):
    b = pw.chromium.launch()
    pg = b.new_page(viewport={'width': W, 'height': H})
    pg.goto(CARD_URL, wait_until='load', timeout=30_000)
    pg.evaluate('([k, d]) => window.setup(k, d)', [kind, data])
    return b, pg


def html_clip(kind, data, dur, name):
    """A card animation as a full-frame RGBA .mov in media/inserts, cached by `name`."""
    from playwright.sync_api import sync_playwright
    out = OUT / f'{name}.mov'
    if out.exists():
        return out
    work = OUT / f'work-{name}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        with sync_playwright() as pw:
            b, pg = _card_page(pw, kind, data)
            try:
                for k in range(int(dur * FPS)):
                    pg.evaluate('t => window.renderAt(t)', k / FPS)
                    pg.screenshot(path=str(work / f'{k:04d}.png'), omit_background=True)
            finally:
                b.close()
        _encode(work, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def paper_clip(info):
    """The study's title unrolled as a paper cut (card.html, kind study)."""
    return html_clip('study', info, PAPER_S, f'hpaper{CARD_V}-{_h(json.dumps(info, sort_keys=True))}')


TIMELINE_S = 9.0


def timeline_clip(data, cues=None, dur=None):
    """The periods on a tall vertical timeline the camera travels down (card.html, kind timeline). `cues`: for each item,
    the second (on the clip's clock) its words are spoken — the camera settles there and the period lights up. Without
    cues (the Audio step's preview, before the voice exists) one every 1.6 s."""
    if dur is None:   # the preview: one item every 1.6 s (card.html's own spacing), then 2.5 s on the last
        dur = max(TIMELINE_S, 0.8 + 1.6 * (len(data.get('items') or []) - 1) + 2.5)
    d = {**data, 'dur': round(dur, 2), **({'cues': [None if c is None else round(c, 2) for c in cues]} if cues else {})}
    return html_clip('timeline', d, dur, f'htl{CARD_V}.1-{_h(json.dumps(d, sort_keys=True))}')


def timeline_cued(a, vo, at):
    """The timeline drawn for this voice: each item's cue from the word that names it, the clip as long as the voice
    needs (the last period named, then 2.5 s to read it) → (clip url, seconds)."""
    rs = _rs()
    words = rs.body_words(vo)
    cues = []
    for x in a['data']['items']:
        t = rs.mention_time(words, x.get('mention') or '') if x.get('mention') else None
        cues.append(None if t is None else max(0.4, t + rs.LEAD - at))
    known = [c for c in cues if c is not None]
    dur = max(TIMELINE_S * 0.7, (max(known) if known else 1.6 * len(cues)) + 2.5)   # as long as the voice needs: a 24 s cap cut the slower Gemini voice off before Aisha
    return f'/media/inserts/{timeline_clip(a["data"], cues if known else None, dur).name}', dur


def _timeline(s, text):
    """The dates and periods the point sets against each other, checked on the web, as a vertical timeline. A date the
    narration states is drawn exactly as stated, so the screen never contradicts the voice."""
    data = _grounded('Search the web and give the dates for a vertical timeline: 3 to 8 items, each a person’s lifetime, a '
                     'reign, a period or a single event, with years as integers (CE; negative for BCE). "to" is the end year of '
                     'a span, or null for a single moment. "approx" true when the year is only approximate. "label" is short, '
                     'in the narration’s own language and script (names of foreign people and works in English letters); '
                     '"note" a few words or "". "mention": the word of the narration that SAYS this item\'s year (the year '
                     'as written, e.g. "810-ൽ"), else the first word naming it, copied EXACTLY as written (any script, with '
                     'its ending), "" if it is not spoken of — the camera reaches the year as the voice says it. "hi" true for '
                     'the ONE item the narration’s point turns on. Every date the narration states MUST appear exactly as '
                     'stated; a hadith, verse or page number is not a date. "title": a short heading in the narration’s '
                     'language. "source": the named sources the dates come from. Respond ONLY with JSON '
                     '{"title":"","items":[{"label":"","from":0,"to":null,"approx":false,"note":"","mention":"","hi":false}],"source":""}.\n\n'
                     f'What to line up: {s.get("data") or s.get("query") or s.get("reason")}\nIn this narration: {text[:1500]}')
    items = []
    for x in data.get('items') or []:
        try:
            a = int(x.get('from'))
            b = int(x['to']) if x.get('to') not in (None, '') else None
        except (TypeError, ValueError):
            continue
        items.append({'label': usage.prophet(' '.join(str(x.get('label') or '').split()))[:60], 'from': a, 'to': b if b is None or b >= a else None,
                      'approx': bool(x.get('approx')), 'note': ' '.join(str(x.get('note') or '').split())[:60], 'hi': bool(x.get('hi')),
                      'mention': str(x.get('mention') or '').strip() if str(x.get('mention') or '').strip() in text else ''})
    if len(items) < 2:
        raise ValueError('no usable dates found')
    data = {'title': usage.prophet(' '.join(str(data.get('title') or s.get('data') or '').split()))[:120], 'items': items[:8],
            'source': ' '.join(str(data.get('source') or '').split())[:160], 'years': 'വർഷം' if re.search('[ഀ-ൿ]', text) else 'years'}
    f = timeline_clip(data)
    return {'clip': f'/media/inserts/{f.name}', 'dur': max(TIMELINE_S, 0.8 + 1.6 * (len(items[:8]) - 1) + 2.5), 'title': data['title'], 'data': data, 'card': 'timeline'}


def chart_clip(data):
    """The figures as an animated chart: bars rising (or a line drawing itself), values counting up, the source under it."""
    return html_clip('chart', data, CHART_S, f'hchart{CARD_V}-{_h(json.dumps(data, sort_keys=True))}')


def redraw_cards(vid, pid, progress=None):
    """Every chart and study paper of the short drawn again by the HTML card from the figures it already found — no
    search — so a short made with the PIL drawings gets the new ones (BUG-2163). → how many were redrawn."""
    p = plan(vid, pid)
    n = 0
    for s in p['scenes']:
        for x in [s, *(s.get('beats') or [])]:
            a = x.get('asset') or {}
            try:
                if x.get('kind') == 'chart' and a.get('data'):
                    a['clip'] = f'/media/inserts/{chart_clip(a["data"]).name}'
                elif x.get('kind') == 'timeline' and a.get('data'):
                    a['clip'] = f'/media/inserts/{timeline_clip(a["data"]).name}'
                elif x.get('kind') == 'study' and a.get('info'):
                    a['clip'] = f'/media/inserts/{paper_clip(a["info"]).name}'
                elif x.get('kind') == 'document' and a.get('card') == 'study' and a.get('info'):
                    a['clip'] = f'/media/inserts/{html_clip("study", a["info"], LAW_S, f"hlaw{CARD_V}-{_h(json.dumps(a["info"], sort_keys=True))}").name}'
                else:
                    continue
            except Exception as e:
                log.warning('card redraw failed for scene %s: %s', s.get('scene'), e)
                continue
            n += 1
            if progress:
                progress(f'Redrawn {n}: {a.get("title") or x.get("kind")}')
    shorts.patch_report(vid, pid, scenes=p)
    return n


def incident_still(photo, news):
    """The incident: the free photo filling the screen, the news report's outlet, date and headline on a card over it —
    the card page's last frame, as a still."""
    from playwright.sync_api import sync_playwright
    shorts.PICS.mkdir(parents=True, exist_ok=True)
    f = shorts.PICS / f'incident-{_h(photo["url"], json.dumps(news, sort_keys=True), CARD_V)}.jpg'
    if not f.exists():
        with sync_playwright() as pw:
            b, pg = _card_page(pw, 'incident', {**news, 'photo': 'http://127.0.0.1:8780' + photo['url']})
            try:
                pg.evaluate('t => window.renderAt(t)', 2.0)
                pg.screenshot(path=str(f), type='jpeg', quality=90)
            finally:
                b.close()
    return {'url': f'/media/pics/{f.name}', 'title': news['headline'], 'photo': photo['url'], 'news': news}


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
