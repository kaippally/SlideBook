"""A text (a news link or a pasted script) → a narrated explainer video, steered from StudioMate's Telegram Mini App
(SLIDEBOOK_PLAN.md §15). The wizard picks the direction (Gemini suggests three for this text), language, format
(9:16 Short or 16:9 YouTube), length, animation style and image style. Claude writes the script as a storyboard of
scenes (photo, card or infographic); the pictures are drawn for review; the operator edits and approves it. Then the
titles, description and thumbnail are drafted for approval, and the video renders scene by scene."""
import json
import shutil
import subprocess
import time

import news
import reasoning
import relay
import report_html
import report_shorts as rs
import shorts
from paths import LOGO_PNG, MEDIA, tool, run as paths_run

FORMATS = {'short': (1080, 1920), 'youtube': (1920, 1080)}
LENGTHS = {'short': (30, 60, 90, 150), 'youtube': (120, 300, 480, 720)}
KINDS = ('factcheck', 'explain', 'argue', 'story', 'verbatim')
ANIMS = {'photo': ('photo',), 'cards': ('card', 'photo'), 'info': ('info', 'card'), 'mix': ('photo', 'card', 'info')}
IMAGE_STYLES = {
    'story': 'Photorealistic editorial news photograph',
    'photoreal': 'Photorealistic editorial photograph, natural light',
    'illustrated': 'Flat vector editorial illustration, bold simple shapes, limited palette',
    'cinematic': 'Cinematic 3D render, dramatic lighting, shallow depth of field',
    'documentary': 'Archival documentary photograph, film grain, muted colours',
    'minimal': 'Minimal dark graphic illustration, one strong subject, lots of negative space',
}
WPS = {'English': 2.5, 'Malayalam': 1.9}      # spoken words per second, for the length → word budget
# Where things sit in each format: the picture box, the badge, and the text column under (Short) or beside (YouTube) it.
LAYOUT = {
    'short': {'box': (40, 220, 1000, 820), 'badge': (540, 140), 'col': (540, 980, 1090, 1840), 'head': 72, 'body': 62, 'aspect': '5:4'},
    'youtube': {'box': (70, 150, 1060, 795), 'badge': (600, 85), 'col': (1515, 680, 170, 1010), 'head': 64, 'body': 48, 'aspect': '4:3'},
}
LEAD_S, TAIL_S, HOLD = 0.3, 0.45, 1.0
CARD_ACCENT = '#F59E0B'
BADGE = {'factcheck': ('FACT CHECK', 'വസ്തുതാ പരിശോധന'), 'explain': ('EXPLAINED', 'വിശദീകരണം'),
         'argue': ('THE CASE', 'വാദം'), 'story': ('THE STORY', 'കഥ'), 'verbatim': ('', '')}
STAMPS = {'TRUE': (LOGO_PNG.parent / 'stamp-true.png', LOGO_PNG.parent / 'sfx-true.mp3', 0),
          'FALSE': (LOGO_PNG.parent / 'stamp-false.png', LOGO_PNG.parent / 'sfx-false.mp3', 9)}
STAMP_DROP, STAMP_AFTER = 0.2, 0.35
NORM = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'


class ExplainerError(news.NewsError):
    pass


def _plan(it):
    p = it.get('video') or {}
    if not p:
        raise ExplainerError('Choose how to make the video first.')
    return p


def _verdict(it):
    return (it.get('check') or {}).get('verdict') or ''


def _accent(it):
    v = _verdict(it) if _plan(it)['kind'] == 'factcheck' else ''
    return report_html._color(v) if v else CARD_ACCENT


# ── the wizard ────────────────────────────────────────────────────────────────

def state(nid):
    """What the Mini App draws: the screen this story is on, and everything that screen needs."""
    it = news.get(nid)
    art = it.get('article') or {}
    busy = int(nid) in news._busy
    stage = it.get('stage') or 'wizard'
    return {
        'id': it['id'], 'url': it.get('url') or '', 'text': (it.get('text') or '')[:600],
        'title': (it.get('check') or {}).get('title') or art.get('title') or (it.get('text') or it.get('url') or '')[:90],
        'photos': art.get('images') or [], 'screen': 'working' if busy else stage, 'step': it.get('step') or '',
        'error': '' if busy else (it.get('error') or ''), 'suggestions': it.get('suggestions'),
        'plan': it.get('video'), 'board': it.get('board'), 'verdict': _verdict(it),
        'package': {'titles': it.get('titles') or [], 'title': it.get('title') or '', 'description': it.get('description') or '',
                    'hashtags': it.get('hashtags') or [], 'thumb': it.get('thumb') or '', 'thumbTitle': it.get('thumbTitle') or ''},
        'render': {k: (it.get('render') or {}).get(k) for k in ('url', 'length', 'at')} if it.get('render') and stage == 'done' else None,
        'options': {'lengths': LENGTHS, 'imageStyles': list(IMAGE_STYLES)},
    }


def suggest(nid):
    """Three directions for this text, written once by Gemini after the page (for a link) has been read."""
    it = news.get(nid)
    if it.get('suggestions'):
        return it['suggestions']
    art = it.get('article') or news.read_story(it)
    it = news.save(nid, article=art)
    raw = shorts._ask(
        'You plan short narrated videos for "Kaipps Cafe", a rationalist, science-first channel in Kerala, India. Read the text '
        'below and suggest THREE clearly different directions a video about it could take. Each has a kind: "factcheck" (test '
        'its claims against evidence), "explain" (make the subject clear), "argue" (make an evidence-based case) or "story" '
        '(tell it through people and moments). Respond ONLY with JSON {"directions":[{"kind":"...","title":"at most 8 words",'
        '"pitch":"one sentence: the angle and what the viewer comes away with"}]}. Write in English.\n\n'
        f'TITLE: {art.get("title") or "(none)"}\nTEXT:\n{(art.get("text") or it.get("url") or "")[:8000]}', 0.7)
    out = [{'kind': d['kind'] if d.get('kind') in KINDS else 'explain', 'title': ' '.join(str(d.get('title') or '').split())[:80],
            'pitch': ' '.join(str(d.get('pitch') or '').split())[:300]} for d in raw.get('directions') or [] if d.get('title')][:3]
    news.save(nid, suggestions=out)
    return out


def start(nid, plan, notify=None):
    """The wizard's choices → the script and storyboard, written and drawn in the background."""
    it = news.get(nid)
    kind = plan.get('kind')
    fmt = plan.get('format')
    if kind not in KINDS:
        raise ExplainerError('Pick a direction.')
    if fmt not in FORMATS:
        raise ExplainerError('Pick a format.')
    if plan.get('lang') not in WPS:
        raise ExplainerError('Pick English or Malayalam.')
    if plan.get('anim') not in ANIMS:
        raise ExplainerError('Pick an animation style.')
    if plan.get('imageStyle') not in IMAGE_STYLES:
        raise ExplainerError('Pick an image style.')
    length = int(plan.get('length') or 0)
    if kind != 'verbatim' and length not in LENGTHS[fmt]:
        raise ExplainerError('Pick a length.')
    clean = {'kind': kind, 'format': fmt, 'lang': plan['lang'], 'length': length, 'anim': plan['anim'],
             'imageStyle': plan['imageStyle'], 'notes': ' '.join(str(plan.get('notes') or '').split())[:1500],
             'title': str(plan.get('title') or '')[:120], 'pitch': str(plan.get('pitch') or '')[:400]}
    fields = {'video': clean, 'lang': clean['lang'], 'board': None, 'titles': None, 'title': None, 'description': None,
              'hashtags': None, 'thumb': None, 'thumbTitle': None, 'render': None, 'stage': 'wizard', 'error': '', 'status': 'boarding'}
    if notify:
        fields['notify'] = {**it.get('notify', {}), **notify}
    news.save(nid, **fields)
    news._background(nid, _write_board)


# ── the script as a storyboard ────────────────────────────────────────────────

VIDEO_RULES = '''You write narrated explainer videos for "Kaipps Cafe", a rationalist, science-first channel run by Nishad Kaippally in Kerala, India.

Honesty
- Never invent a source, a quote, a number, a date or a URL. An infographic shows only numbers that are in the material you are given. If the material has no numbers, use cards, not infographics.
- Religious, supernatural and pseudo-scientific claims are judged by evidence like any other claim; scripture, tradition and authority are not evidence.

Style
- Short, concrete spoken sentences a viewer understands in one hearing. No sneering; the target is the claim, not the people.
- NEVER address the viewer with an instruction or a call to action: nothing like share, comment, like, follow, subscribe, watch till the end, think about it. No timestamps, lists, URLs or hashtags in the narration.
- For Malayalam, write the way Kerala viewers talk; English names and technical terms stay in English letters, never respelled in Malayalam script and never followed by their meaning in brackets.'''

DIRECTIONS = {
    'factcheck': 'A fact-check. Open with what the story claims, as a hook; then what the evidence actually shows, one point per scene, sources by name; end with the verdict in one punchy line.',
    'explain': 'An explainer for a curious viewer who knows nothing about the subject: what it is, why it matters, how it works, and what people most often get wrong about it.',
    'argue': 'Make the strongest evidence-based case for the position the material supports, and meet the main objection head-on before the closing line.',
    'story': 'Tell it as a story: open on a person or a moment, build the tension, show what happened and end on what it means.',
    'verbatim': 'The operator\'s text IS the narration. Split it into scenes in order and copy it word for word into "say": do not add, drop, reorder or reword a single word. Only design the visuals.',
}

_S = {'type': 'string'}
BOARD_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['headline', 'scenes'],
    'properties': {
        'headline': {'type': 'string', 'description': 'The video\'s hook in at most 8 words'},
        'scenes': {'type': 'array', 'minItems': 3, 'maxItems': 70, 'items': {
            'type': 'object', 'additionalProperties': False,
            'required': ['kind', 'say', 'show', 'image', 'picture', 'card', 'info'],
            'properties': {
                'kind': {'type': 'string', 'enum': ['photo', 'card', 'info']},
                'say': {'type': 'string', 'description': 'What the narrator reads during this scene'},
                'show': {'type': 'string', 'description': 'photo scenes: a bold on-screen caption, at most 7 words; else ""'},
                'image': {'type': 'integer', 'description': 'photo scenes: the number of a story photo to show (1-based), or 0 to draw one; else 0'},
                'picture': {'type': 'string', 'description': 'photo scenes with image 0: an English prompt for the picture (no text in it, no real faces unless public figures named in the material); else ""'},
                'card': {'type': 'object', 'additionalProperties': False, 'required': ['tag', 'heading', 'body'],
                         'description': 'card scenes: a title card; else all ""',
                         'properties': {'tag': {'type': 'string', 'description': 'One or two words above the heading (CLAIM, FACT, WHY, MYTH, SOURCE…)'},
                                        'heading': {'type': 'string', 'description': 'At most 10 words'},
                                        'body': {'type': 'string', 'description': 'At most 30 words'}}},
                'info': {'type': 'object', 'additionalProperties': False, 'required': ['type', 'title', 'items'],
                         'description': 'info scenes: an animated infographic; else type "number", title "" and no items',
                         'properties': {'type': {'type': 'string', 'enum': ['number', 'bars', 'timeline', 'compare'],
                                                 'description': 'number: one big figure; bars: 2-6 quantities; timeline: 2-6 dated events; compare: exactly two things side by side'},
                                        'title': {'type': 'string', 'description': 'At most 8 words'},
                                        'items': {'type': 'array', 'maxItems': 6, 'items': {
                                            'type': 'object', 'additionalProperties': False, 'required': ['label', 'value', 'num'],
                                            'properties': {'label': {'type': 'string', 'description': 'What it is (timeline: the event), at most 6 words'},
                                                           'value': {'type': 'string', 'description': 'As shown: "₹4,000 crore", "62%", "1998"'},
                                                           'num': {'type': 'number', 'description': 'The bare number, for bar lengths; 0 when not a quantity'}}}}}},
            }}},
    },
}


def _scene_budget(plan):
    per = 9 if plan['format'] == 'short' else 14
    return max(3, min(60, round(plan['length'] / per)))


def _write_board(nid, note=''):
    it = news.get(nid)
    plan = _plan(it)
    if plan['kind'] == 'factcheck':
        it = news._check(nid, '')
    it = news.get(nid)
    art = it.get('article') or news.read_story(it)
    it = news.save(nid, article=art)
    news._step(nid, 'Writing the script and storyboard…')
    imgs = art.get('images') or []
    kinds = ANIMS[plan['anim']]
    material = (f'TITLE: {art.get("title") or "(none)"}\nSOURCE: {it.get("url") or "pasted text"}\n\nTEXT:\n{(art.get("text") or "")[:14000]}')
    c = it.get('check')
    if c:
        claims = '\n'.join(f'- [{x["verdict"]}] {x["claim"]} — {x["explanation"]} (sources: {", ".join(s.get("title") or s["url"] for s in x.get("sources") or [])})'
                           for x in c['claims'])
        material += f'\n\nFACT-CHECK (verdict {c["verdict"]}):\n{" ".join(c.get("summary") or [])}\n{claims}\nCONCLUSION: {c.get("conclusion") or ""}'
    if plan['kind'] == 'verbatim':
        size = 'Use as many scenes as the text needs, about one per 2-3 spoken sentences.'
    else:
        words = round(plan['length'] * WPS[plan['lang']])
        size = f'About {plan["length"]} seconds when read aloud: {round(words * 0.9)}-{round(words * 1.1)} words of narration in all, in about {_scene_budget(plan)} scenes.'
    use = {'photo': 'photo (a picture with a caption)', 'card': 'card (a title card: tag, heading, body)',
           'info': 'info (an animated infographic built only from numbers in the material)'}
    prompt = (material + f'\n\nSTORY PHOTOS: {len(imgs)} (numbered 1-{len(imgs)})\n\n'
              f'Write the narration and storyboard for a {"vertical 9:16 Short" if plan["format"] == "short" else "16:9 YouTube video"} '
              f'in {plan["lang"]}. {DIRECTIONS[plan["kind"]]} '
              + (f'The angle the operator picked: "{plan["title"]}" — {plan["pitch"]} ' if plan.get('title') else '')
              + f'{size} Scene kinds allowed: {"; ".join(use[k] for k in kinds)}. Pick the kind that shows each scene best. '
              + (f'Use a story photo where one fits (image = its number); otherwise image 0 and a picture prompt. ' if imgs and 'photo' in kinds else
                 'Every photo scene is image 0 with a picture prompt. ' if 'photo' in kinds else '')
              + (f'\n\nThe operator\'s notes: {plan["notes"]}' if plan.get('notes') else '')
              + (f'\n\nThe operator rejected this earlier storyboard; write a clearly better one. Their note: {note}\n'
                 + json.dumps(it.get('board'), ensure_ascii=False) if note and it.get('board') else ''))
    out = reasoning.run(VIDEO_RULES, prompt, reasoning.ASK_MODEL, schema=BOARD_SCHEMA, timeout=1200)
    board = out['data']
    for s in board['scenes']:
        if s['kind'] not in kinds:
            s['kind'] = kinds[0]
        if s['kind'] == 'info' and (len(s['info']['items']) < (1 if s['info']['type'] == 'number' else 2)):
            s['kind'] = 'card' if 'card' in kinds else 'photo'
            s['card'] = {'tag': '', 'heading': s['info']['title'] or s['show'], 'body': ''}
        if s['kind'] == 'card' and not s['card']['heading']:
            s['card']['heading'] = s['show'] or s['say'][:60]
        if not 1 <= int(s.get('image') or 0) <= len(imgs):
            s['image'] = 0
        if s['kind'] == 'photo' and not s['image'] and not s['picture']:
            s['picture'] = s['show'] or s['say']
        s['img'] = ''
    news.save(nid, board=board)
    _draw_all(nid)


def _draw_scene(it, s, note=''):
    """The scene's picture as the storyboard shows it: a story photo, a drawn picture, or the card / infographic."""
    plan = _plan(it)
    if s['kind'] != 'photo':
        return graphic_preview(it, s)
    imgs = (it.get('article') or {}).get('images') or []
    if s['image'] and not note:
        return imgs[s['image'] - 1]
    style = IMAGE_STYLES[plan['imageStyle']]
    prompt = (f'{s["picture"] or s["show"]} {style}, {LAYOUT[plan["format"]]["aspect"]}, no text, no captions, no logos.'
              + (f' The operator\'s direction, which wins: {note}' if note else ''))
    return news._store(news._draw(prompt, aspect=LAYOUT[plan['format']]['aspect']))


def _draw_all(nid):
    it = news.get(nid)
    scenes = it['board']['scenes']
    for n, s in enumerate(scenes):
        if s.get('img'):
            continue
        news._step(nid, f'Drawing the storyboard: scene {n + 1} of {len(scenes)}…')
        url = _draw_scene(news.get(nid), s)
        it = news.get(nid)
        it['board']['scenes'][n]['img'] = url
        news.save(nid, board=it['board'])
    it = news.save(nid, stage='board', status='board', step='🎞 Storyboard ready for your approval.')
    news._tell(it, step='🎞 Storyboard ready — review it in the app.', open='board')


def _apply_edits(nid, scenes):
    """The operator's text edits to the storyboard; a card or infographic whose words changed is drawn again."""
    if not scenes:
        return news.get(nid)
    it = news.get(nid)
    board = it.get('board') or {}
    for s, e in zip(board.get('scenes') or [], scenes):
        before = json.dumps([s.get('card'), s.get('info', {}).get('title')], ensure_ascii=False)
        s['say'] = ' '.join(str(e.get('say', s['say'])).split())
        s['show'] = ' '.join(str(e.get('show', s['show'])).split())
        if isinstance(e.get('card'), dict):
            s['card'] = {k: ' '.join(str(e['card'].get(k, s['card'].get(k, ''))).split()) for k in ('tag', 'heading', 'body')}
        if isinstance(e.get('info'), dict) and 'title' in e['info']:
            s['info']['title'] = ' '.join(str(e['info']['title']).split())
        if s['kind'] != 'photo' and json.dumps([s.get('card'), s.get('info', {}).get('title')], ensure_ascii=False) != before:
            s['img'] = graphic_preview(it, s)
    return news.save(nid, board=board)


def board_action(nid, action, scenes=None, index=None, note=''):
    it = news.get(nid)
    if not it.get('board') or (it.get('stage') or '') not in ('board', 'package'):
        raise ExplainerError('There is no storyboard to answer.')
    it = _apply_edits(nid, scenes)
    if action == 'edit':
        return state(nid)
    if action == 'redraw':
        n = int(index if index is not None else -1)
        if not 0 <= n < len(it['board']['scenes']):
            raise ExplainerError('No such scene.')

        def redraw(nid):
            news._step(nid, f'Drawing scene {n + 1} again…')
            cur = news.get(nid)
            s = cur['board']['scenes'][n]
            s['img'] = _draw_scene(cur, s, note)
            if note and s['kind'] == 'photo':
                s['image'] = 0
            news.save(nid, board=cur['board'], step='🎞 Storyboard ready for your approval.')
        news._background(nid, redraw)
    elif action == 'redo':
        news.save(nid, stage='wizard')
        news._background(nid, lambda n: _write_board(n, note or 'Make it better.'))
    elif action == 'ok':
        plan = _plan(it)
        words = sum(len(s['say'].split()) for s in it['board']['scenes'])
        est = words / WPS[plan['lang']] + len(it['board']['scenes']) * (LEAD_S + TAIL_S) + HOLD
        if plan['format'] == 'short' and est > shorts.LIMIT - 12:
            raise ExplainerError(f'This would run about {est:.0f} s; a Short must stay under 3:00 with the outro. Shorten the narration.')
        news._background(nid, _make_package)
    else:
        raise ExplainerError('Unknown storyboard answer.')
    return state(nid)


# ── titles, description and thumbnail ────────────────────────────────────────

def _narration(it):
    return ' '.join(s['say'] for s in it['board']['scenes'])


def _make_package(nid):
    it = news.get(nid)
    plan = _plan(it)
    news._step(nid, 'Writing title options…')
    kind = {'factcheck': 'fact-check', 'explain': 'explainer', 'argue': 'argument', 'story': 'story', 'verbatim': 'explainer'}[plan['kind']]
    raw = shorts._ask(
        f'You title {"vertical Short" if plan["format"] == "short" else "YouTube"} {kind} videos for "Kaipps Cafe". Write THREE titles in '
        f'{plan["lang"]} (for Malayalam, the way Kerala viewers talk; English names and terms in English letters). Each at most '
        f'{70 if plan["format"] == "short" else 90} characters, each from a different angle: the plain point, a curiosity hook, the sharpest '
        'contrast. No hashtags, no emojis, no clickbait the video does not deliver. Respond ONLY with JSON {"titles":["...","...","..."]}.\n\n'
        + (f'Verdict: {_verdict(it)}\n' if plan['kind'] == 'factcheck' else '') + f'Narration: {_narration(it)[:6000]}', 0.7)
    titles = [' '.join(str(t).split())[:100] for t in raw.get('titles') or [] if str(t).strip()][:3]
    if not titles:
        raise ExplainerError('Gemini wrote no titles.')
    it = news.save(nid, titles=titles, title=titles[0])
    news._step(nid, 'Writing the description…')
    desc, tags = _description(it)
    news.save(nid, description=desc, hashtags=tags)
    _make_thumb(nid)
    it = news.save(nid, stage='package', status='package', step='🏷 Title, description and thumbnail ready for your approval.')
    news._tell(it, step='🏷 Title, description and thumbnail ready — review them in the app.', open='package')


def _description(it):
    plan = _plan(it)
    raw = shorts._ask(
        f'Write the description for a {"vertical Short" if plan["format"] == "short" else "YouTube video"} titled "{it["title"]}" on '
        f'"Kaipps Cafe" by Nishad Kaippally, in {plan["lang"]} (for Malayalam, the way Kerala viewers talk; English names and terms in '
        f'English letters). {"50-100" if plan["format"] == "short" else "120-220"} words in short paragraphs: a hook line, what the video '
        'shows, and an invitation to follow Kaipps Cafe. Plain text, no hashtags inside the text, no links, at most one emoji. Then 6-10 '
        'topical hashtags, not including #KaippsCafe or #NishadKaippally. Respond ONLY with JSON {"description":"...","hashtags":["#..."]}.\n\n'
        f'Narration: {_narration(it)[:6000]}', 0.6)
    desc = str(raw.get('description') or '').strip()
    if not desc:
        raise ExplainerError('Gemini wrote no description.')
    c = it.get('check') or {}
    sources = list(dict.fromkeys(s['url'] for x in c.get('claims') or [] for s in x.get('sources') or [] if s.get('url')))[:4]
    if it.get('url') or sources:
        desc += '\n\n' + '\n'.join(([f'Story: {it["url"]}'] if it.get('url') else []) + [f'Source: {u}' for u in sources])
    return desc, rs._tags(raw.get('hashtags') or [], short=plan['format'] == 'short')


def _make_thumb(nid, note=''):
    it = news.get(nid)
    plan = _plan(it)
    news._step(nid, 'Drawing the thumbnail…' if not note else 'Drawing a new thumbnail…')
    title = rs.given_title(note) or it['title']
    aspect = '9:16' if plan['format'] == 'short' else '16:9'
    pics = [news._media(s['img']) for s in it['board']['scenes'] if s['kind'] == 'photo' and s.get('img')][:3]
    pics = [p for p in pics if p and p.exists()]
    raw = shorts._ask(
        f'You write prompts for an image model that makes {aspect} YouTube thumbnails for "Kaipps Cafe", a rationalist channel. '
        f'The video is titled "{it["title"]}"' + (f' and its verdict is {_verdict(it)}' if plan['kind'] == 'factcheck' else '') + '. '
        + (f'{len(pics)} pictures from the video are attached; use them for the people, setting and colours. ' if pics else '')
        + f'Image style: {IMAGE_STYLES[plan["imageStyle"]]}. Write ONE prompt (English, 90-150 words): the idea in one sentence, then a '
          'bold composition with one simple visual metaphor readable at a glance, dramatic lighting and strong contrast. It must render '
          f'a short bold title in {plan["lang"]}: EXACTLY "{title}", character for character, large and readable on a phone. Keep the '
          'top-right corner plain (a logo goes there). No other text, logos or watermarks. '
        + (f'The operator rejected the last thumbnail (its prompt: "{it.get("thumbPrompt") or ""}"). Their direction, which wins over '
           f'everything above except the plain top-right corner: {note} ' if note else '')
        + 'Respond ONLY with JSON {"prompt":"..."}.', 0.6, images=[p.read_bytes() for p in pics])
    prompt = ' '.join(str(raw.get('prompt') or '').split())
    if not prompt:
        raise ExplainerError('Gemini wrote no thumbnail prompt.')
    prompt += rs.exact_title_line(title)
    url = news._store(news._with_logo(news._draw(prompt, pics, aspect=aspect)))
    news.save(nid, thumb=url, thumbPrompt=prompt, thumbTitle=title)


def package_action(nid, action, title=None, description=None, hashtags=None, note=''):
    it = news.get(nid)
    if it.get('stage') != 'package':
        raise ExplainerError('There is nothing to approve yet.')
    fields = {}
    if title is not None and ' '.join(str(title).split()):
        fields['title'] = ' '.join(str(title).split())[:100]
    if description is not None:
        fields['description'] = str(description).strip()[:4800]
    if hashtags is not None:
        fields['hashtags'] = rs._tags([str(h) for h in hashtags], short=_plan(it)['format'] == 'short')
    if fields:
        it = news.save(nid, **fields)
    if action == 'edit':
        pass
    elif action == 'thumb':
        def redraw(nid):
            _make_thumb(nid, note)
            news.save(nid, step='🏷 Title, description and thumbnail ready for your approval.')
        news._background(nid, redraw)
    elif action == 'back':
        news.save(nid, stage='board')
    elif action == 'ok':
        if not it.get('thumb'):
            raise ExplainerError('There is no thumbnail yet.')
        news._background(nid, _render)
    else:
        raise ExplainerError('Unknown answer.')
    return state(nid)


# ── the graphic scenes (cards and infographics), drawn by libass so Malayalam is shaped ──

def _panel(path, w, h, accent, strip):
    from PIL import Image, ImageDraw
    im = Image.new('RGB', (w, h), '#0B1220')
    d = ImageDraw.Draw(im)
    for y in range(h):
        k = y / h
        d.line([(0, y), (w, y)], fill=(int(15 + 8 * k), int(23 + 6 * k), int(42 + 10 * k)))
    d.rectangle([0, 0, w - 1, h - 1], outline='#334155', width=3)
    if strip:
        d.rectangle([0, 0, 13, h], fill=accent)
    im.save(path, 'PNG')


def _backdrop(path, w, h):
    from PIL import Image, ImageDraw
    im = Image.new('RGB', (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):
        k = y / h
        d.line([(0, y), (w, y)], fill=(int(8 + 10 * k), int(11 + 8 * k), int(20 + 16 * k)))
    im.save(path, 'PNG')


def _lines(text, font, size, width):
    return [' '.join(w for _, w in ln) for ln in rs._wrap(text.split(), font, size, width)] if text else []


def graphic_ass(path, it, s, bw, bh):
    """The card or infographic inside its box, on the scene's own clock: everything is in place by 2.4 s."""
    acc, white, grey = rs.C(_accent(it)), rs.C('#FFFFFF'), rs.C('#CBD5E1')
    e = shorts._esc
    pad = round(bw * 0.07)
    rows = rs._ass_head([
        rs._style('Tag', rs.HEAD_FONT, round(bw * 0.034), white, white, acc, acc, 3, 12, 0, 7),
        rs._style('Head', rs.HEAD_FONT, round(bw * 0.062), white, white, rs.C('#000000'), '&H80000000', 1, 0, 0, 7),
        rs._style('Body', rs.BODY_FONT, round(bw * 0.042), grey, grey, rs.C('#000000'), '&H80000000', 1, 0, 0, 7),
        rs._style('Big', rs.HEAD_FONT, round(bw * 0.13), acc, acc, rs.C('#000000'), '&H80000000', 1, 0, 0, 5),
        rs._style('Label', rs.BODY_FONT, round(bw * 0.038), white, white, rs.C('#000000'), '&H80000000', 1, 0, 0, 7),
        rs._style('Bar', rs.BODY_FONT, 20, acc, acc, acc, acc, 1, 0, 0, 7),
    ], (bw, bh))
    end = '0:00:30.00'

    def ev(style, text, layer=0):
        rows.append(f'Dialogue: {layer},0:00:00.00,{end},{style},,0,0,0,,{text}')

    if s['kind'] == 'card':
        c = s['card']
        y = pad
        if c.get('tag'):
            ev('Tag', f'{{\\move({pad - 80},{y},{pad},{y},0,350)\\fad(150,0)}}{e(c["tag"].upper())}')
            y += round(bw * 0.034 * 2.2)
        hs, bs = round(bw * 0.062), round(bw * 0.042)
        while True:
            head, bod = _lines(c.get('heading') or '', rs.HEAD_FONT, hs, bw - 2 * pad), _lines(c.get('body') or '', rs.BODY_FONT, bs, bw - 2 * pad)
            if y + len(head) * hs * 1.25 + 30 + len(bod) * bs * 1.4 <= bh - pad or hs < 30:
                break
            hs, bs = hs - 4, max(24, bs - 3)
        for ln in head:
            ev('Head', f'{{\\fs{hs}\\move({pad},{y + 30},{pad},{y},200,650)\\fad(300,0)}}{e(ln)}')
            y += round(hs * 1.25)
        y += 30
        for ln in bod:
            ev('Body', f'{{\\fs{bs}\\alpha&HFF&\\t(800,1200,\\alpha&H00&)\\pos({pad},{y})}}{e(ln)}')
            y += round(bs * 1.4)
    else:
        info = s['info']
        items = info['items'][:6]
        top = pad
        if info.get('title'):
            ts = round(bw * 0.05)
            for ln in _lines(info['title'], rs.HEAD_FONT, ts, bw - 2 * pad):
                ev('Head', f'{{\\an8\\fs{ts}\\pos({bw // 2},{top})\\fad(300,0)}}{e(ln)}')
                top += round(ts * 1.25)
            top += 20
        if info['type'] == 'number':
            x = items[0]
            ev('Big', f'{{\\pos({bw // 2},{(top + bh) // 2 - 30})\\fscx40\\fscy40\\t(150,650,\\fscx100\\fscy100)\\fad(150,0)}}{e(x["value"])}')
            ls = round(bw * 0.042)
            yy = (top + bh) // 2 + round(bw * 0.09)
            for ln in _lines(x['label'], rs.BODY_FONT, ls, bw - 2 * pad):
                ev('Label', f'{{\\an8\\fs{ls}\\alpha&HFF&\\t(700,1000,\\alpha&H00&)\\pos({bw // 2},{yy})}}{e(ln)}')
                yy += round(ls * 1.3)
        elif info['type'] == 'compare':
            vs = round(bw * 0.09)
            for side, x in zip((0.27, 0.73), items[:2]):
                cx, cy = round(bw * side), (top + bh) // 2
                frm = -bw // 3 if side < 0.5 else bw + bw // 3
                ev('Big', f'{{\\fs{vs}\\move({frm},{cy - 20},{cx},{cy - 20},0,500)}}{e(x["value"])}')
                yy = cy + round(vs * 0.7)
                for ln in _lines(x['label'], rs.BODY_FONT, round(bw * 0.036), round(bw * 0.4)):
                    ev('Label', f'{{\\an8\\fs{round(bw * 0.036)}\\alpha&HFF&\\t(600,900,\\alpha&H00&)\\pos({cx},{yy})}}{e(ln)}')
                    yy += round(bw * 0.036 * 1.3)
            ev('Label', f'{{\\an5\\fs{round(bw * 0.05)}\\c{grey}\\alpha&HFF&\\t(500,800,\\alpha&H00&)\\pos({bw // 2},{(top + bh) // 2 - 20})}}vs')
        elif info['type'] == 'bars':
            n = len(items)
            rowh = (bh - pad - top) / n
            x0 = round(pad + bw * 0.36)
            x1 = bw - pad - round(bw * 0.17)
            top_num = max([abs(float(x.get('num') or 0)) for x in items] or [0])
            ls = round(min(rowh * 0.3, bw * 0.036))
            barh = round(min(rowh * 0.45, bw * 0.05))
            for i, x in enumerate(items):
                yc = round(top + rowh * (i + 0.5))
                t0 = 300 + i * 180
                ln = ' '.join(_lines(x['label'], rs.BODY_FONT, ls, x0 - pad - 16)[:2])
                ev('Label', f'{{\\an4\\fs{ls}\\pos({pad},{yc})\\fad(200,0)}}{e(ln)}')
                frac = abs(float(x.get('num') or 0)) / top_num if top_num else 1.0
                L = max(8, round((x1 - x0) * frac))
                ev('Bar', f'{{\\an7\\pos({x0},{yc - barh // 2})\\bord0\\shad0\\p1\\fscx0\\t({t0},{t0 + 700},\\fscx100)}}m 0 0 l {L} 0 l {L} {barh} l 0 {barh}{{\\p0}}')
                ev('Label', f'{{\\an4\\fs{ls}\\b1\\alpha&HFF&\\t({t0 + 600},{t0 + 800},\\alpha&H00&)\\pos({x0 + L + 14},{yc})}}{e(x["value"])}')
        else:   # timeline
            n = len(items)
            ly = round(top + (bh - top) * 0.45)
            ev('Bar', f'{{\\an7\\pos({pad},{ly - 3})\\bord0\\shad0\\p1\\c{grey}\\fscx0\\t(100,900,\\fscx100)}}m 0 0 l {bw - 2 * pad} 0 l {bw - 2 * pad} 6 l 0 6{{\\p0}}')
            colw = (bw - 2 * pad) / n
            ls = round(min(bw * 0.032, colw * 0.16))
            for i, x in enumerate(items):
                cx = round(pad + colw * (i + 0.5))
                t0 = 400 + i * 250
                fade = f'\\alpha&HFF&\\t({t0},{t0 + 250},\\alpha&H00&)'
                ev('Bar', f'{{\\an5\\pos({cx},{ly})\\bord0\\shad0\\p1\\frz45{fade}}}m -11 -11 l 11 -11 l 11 11 l -11 11{{\\p0}}', 1)
                ev('Label', f'{{\\an2\\fs{round(ls * 1.3)}\\b1\\c{acc}{fade}\\pos({cx},{ly - 24})}}{e(x["value"])}')
                lab = '\\N'.join(e(t) for t in _lines(x['label'], rs.BODY_FONT, ls, round(colw - 12))[:4])
                ev('Label', f'{{\\an8\\fs{ls}{fade}\\pos({cx},{ly + 24})}}{lab}')
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def _copy_fonts(work):
    for stem in {rs.HEAD_FONT, rs.BODY_FONT}:
        f = shorts._font_file(stem)
        if f:
            shutil.copy2(f, work / f.name)


def graphic_preview(it, s):
    """The card or infographic as it stands once its animation has settled, for the storyboard."""
    plan = _plan(it)
    _, _, bw, bh = LAYOUT[plan['format']]['box']
    work = shorts.fresh_work(f'xprev-{it["id"]}')
    try:
        _copy_fonts(work)
        _panel(work / 'panel.png', bw, bh, _accent(it), s['kind'] == 'card')
        graphic_ass(work / 'g.ass', it, s, bw, bh)
        subprocess.run([tool('ffmpeg'), '-y', '-v', 'error', '-loop', '1', '-framerate', '30', '-t', '3', '-i', 'panel.png',
                        '-vf', 'ass=filename=g.ass:fontsdir=.:shaping=complex', '-ss', '2.8', '-frames:v', '1', '-q:v', '3', 'out.jpg'],
                       check=True, capture_output=True, cwd=str(work), creationflags=rs.NO_WINDOW)
        return news._store((work / 'out.jpg').read_bytes())
    except subprocess.CalledProcessError as e:
        raise ExplainerError(f'The scene graphic failed: {(e.stderr or b"").decode(errors="replace").strip()[-300:]}')
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ── render: one chunk per scene (watermark included), then the thumbnail still + scenes + outro joined with the
# video copied and only the score mixed in. The watermark is stamped per chunk because a final graph that overlays the
# logo AND mixes the score off the one concat input deadlocks in ffmpeg (stalls at the outro, BUG-1991).

def _watermark(g, add, vin, W, H, d):
    """The 20 % Kaipps Cafe logo, top-right, onto `vin`; → the label to use next."""
    if not (rs.defaults().get('watermark', True) and LOGO_PNG.exists()):
        return vin
    k = add('-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', str(LOGO_PNG))
    wm = round(rs.WM_SIZE * W / 1080) if W > H else rs.WM_SIZE
    g.append(f'[{k}:v]crop=746:746:143:128,scale={wm}:-1,format=rgba,colorchannelmixer=aa={rs.WM_ALPHA}[wm];'
             f'{vin}[wm]overlay=W-w-{rs.WM_MARGIN}:{rs.WM_MARGIN}:format=auto,format=yuv420p[vwm]')
    return '[vwm]'


def _scene_ass(path, it, s, vo, d, last):
    plan = _plan(it)
    W, H = FORMATS[plan['format']]
    L = LAYOUT[plan['format']]
    cx, width, top, bottom = L['col']
    acc = rs.C(_accent(it))
    hl = rs.C(rs.defaults()['highlight'])
    rows = rs._ass_head([
        rs._style('Badge', rs.HEAD_FONT, 44, rs.C('#FFFFFF'), rs.C('#FFFFFF'), acc, acc, 3, 14, 0),
        rs._style('Head', rs.HEAD_FONT, L['head'], rs.C('#FFFFFF'), rs.C('#FFFFFF'), rs.C('#000000'), '&H80000000', 1, 3, 2),
        rs._style('Body', rs.BODY_FONT, L['body'], rs.C('#FFFFFF'), rs.C('#FFFFFF'), rs.C('#000000'), '&H80000000', 1, 2, 1),
    ], (W, H))
    t1 = shorts._ass_time(d)
    en, ml = BADGE[plan['kind']]
    badge = ml if plan['lang'] == 'Malayalam' else en
    if badge:
        if plan['kind'] == 'factcheck' and _verdict(it):
            badge += f' · {_verdict(it)}'
        rows.append(f'Dialogue: 2,0:00:00.00,{t1},Badge,,0,0,0,,{{\\pos({L["badge"][0]},{L["badge"][1]})}}{shorts._esc(badge)}')
    fx = '\\fad(200,200)'
    y = top
    if s['kind'] == 'photo' and s['show']:
        for ln in rs._wrap(s['show'].split(), rs.HEAD_FONT, L['head'], width):
            rows.append(f'Dialogue: 1,0:00:00.00,{t1},Head,,0,0,0,,{{\\pos({cx},{y + L["head"] // 2 + 6}){fx}}}{shorts._esc(" ".join(w for _, w in ln))}')
            y += round(L['head'] * 1.28)
        y += 24
    words = [w['w'] for w in vo['words']]
    times = [(w['s'] + LEAD_S, w['e'] + LEAD_S) for w in vo['words']]
    mine = list(enumerate(words))
    size = L['body']
    while size > 30 and len(rs._wrap(words, rs.BODY_FONT, size, width)) * size * 1.42 > bottom - y:
        size -= 3
    lh = round(size * 1.42)
    cols = (rs.C('#94A3B8'), hl, rs.C('#FFFFFF'))
    for line in rs._wrap(words, rs.BODY_FONT, size, width):
        line = [(mine[j][0], w) for j, w in line]
        rows.append(f'Dialogue: 0,0:00:00.00,{t1},Body,,0,0,0,,{{\\pos({cx},{y + lh // 2})\\fs{size}{fx}}}{rs._lit(line, times, 0, cols)}')
        y += lh
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def _encode(work, inputs, graph, vmap, amap, out):
    (work / 'graph.txt').write_text(';\n'.join(graph), encoding='utf-8')
    try:
        paths_run([tool('ffmpeg'), '-y', '-loglevel', 'error', *inputs, '-/filter_complex', 'graph.txt', '-map', vmap, '-map', amap,
                   '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-pix_fmt', 'yuv420p', '-r', '30',
                   '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', str(out)],
                  check=True, capture_output=True, cwd=str(work), creationflags=rs.NO_WINDOW)
    except subprocess.CalledProcessError as e:
        raise ExplainerError(f'The render failed: {(e.stderr or b"").decode(errors="replace").strip()[-300:]}')


def _scene_chunk(work, it, n, s, vo, last):
    plan = _plan(it)
    W, H = FORMATS[plan['format']]
    bx, by, bw, bh = LAYOUT[plan['format']]['box']
    d = LEAD_S + vo['dur'] + TAIL_S
    _scene_ass(work / f's{n}.ass', it, s, vo, d, last)
    inputs, g = [], []

    def add(*args):
        inputs.extend(args)
        return sum(1 for x in inputs if x == '-i') - 1

    frame = f'drawbox=x={bx - 4}:y={by - 4}:w={bw + 8}:h={bh + 8}:color=white@0.85:t=4'
    if s['kind'] == 'photo':
        k = add('-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', str(news._media(s['img'])))
        g.append(f'[{k}:v]split[b][f];'
                 f'[b]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=40,eq=brightness=-0.5:saturation=0.7[bg];'
                 f'[f]scale={bw * 2}:{bh * 2}:force_original_aspect_ratio=increase,crop={bw * 2}:{bh * 2},'
                 f"zoompan=z='min(1+0.0007*on,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={bw}x{bh}:fps=30[fg];"
                 f'[bg][fg]overlay={bx}:{by},{frame}[v0]')
    else:
        _panel(work / f'p{n}.png', bw, bh, _accent(it), s['kind'] == 'card')
        graphic_ass(work / f'g{n}.ass', it, s, bw, bh)
        kb = add('-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', 'backdrop.png')
        kp = add('-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', f'p{n}.png')
        g.append(f'[{kp}:v]ass=filename=g{n}.ass:fontsdir=.:shaping=complex[fg];[{kb}:v][fg]overlay={bx}:{by},{frame}[v0]')
    g.append(f'[v0]setsar=1,fps=30,format=yuv420p,trim=duration={d:.3f},setpts=PTS-STARTPTS,'
             f'ass=filename=s{n}.ass:fontsdir=.:shaping=complex[v1]')
    vlast = '[v1]'
    stamp = STAMPS.get(_verdict(it)) if last and plan['kind'] == 'factcheck' else None
    stamp = stamp if stamp and stamp[0].exists() and stamp[1].exists() else None
    if stamp:
        at = STAMP_AFTER
        sw = round(bw * 0.76)
        k = add('-loop', '1', '-framerate', '30', '-t', f'{d - at:.3f}', '-i', str(stamp[0]))
        g.append(f"[{k}:v]format=rgba,scale=w='{sw}*(1+2.2*pow(max(0,1-t/{STAMP_DROP}),2))':h=-2:eval=frame,"
                 f'fade=t=in:d=0.08:alpha=1,setpts=PTS+{at:.3f}/TB[st]')
        g.append(f"[v1][st]overlay=x='{bx + bw // 2}-overlay_w/2':y='{by + bh // 2}-overlay_h/2+16*sin((t-{at + STAMP_DROP:.3f})*55)*exp(-(t-{at + STAMP_DROP:.3f})*9)*gte(t,{at + STAMP_DROP:.3f})'"
                 ':eval=frame:eof_action=pass,format=yuv420p[v2]')
        vlast = '[v2]'
    vlast = _watermark(g, add, vlast, W, H, d)
    k = add('-i', str(news._media(vo['url'])))
    g.append(f'[{k}:a]{NORM},adelay={int(LEAD_S * 1000)}:all=1,apad=whole_dur={d:.3f},atrim=duration={d:.3f}' + ('[av]' if stamp else '[a]'))
    if stamp:
        k = add('-i', str(stamp[1]))
        g.append(f'[{k}:a]{NORM},volume={stamp[2]}dB,adelay={int((STAMP_AFTER + STAMP_DROP) * 1000)}:all=1[sx];'
                 '[av][sx]amix=inputs=2:duration=first:normalize=0[a]')
    out = work / f'c{n:03d}.mp4'
    _encode(work, inputs, g, vlast, '[a]', out)
    return out, d


def _render(nid):
    it = news.get(nid)
    plan = _plan(it)
    W, H = FORMATS[plan['format']]
    opts = rs.defaults()
    scenes = it['board']['scenes']
    voices = []
    for n, s in enumerate(scenes):
        news._step(nid, f'Recording the voice-over: scene {n + 1} of {len(scenes)}…')
        voices.append(rs.narrate(s['say'], plan['lang'], opts))
    total_main = sum(LEAD_S + v['dur'] + TAIL_S for v in voices)
    outro = rs.asset('outros', opts.get('outro'))
    odur = rs._seconds(outro) if outro else 0.0
    total = HOLD + total_main + odur
    if plan['format'] == 'short' and total > shorts.LIMIT:
        news.save(nid, stage='board')
        raise ExplainerError(f'This Short would run {total:.0f} s; it must stay under 3:00. Shorten the narration in the storyboard.')
    import paths
    out, length = paths.scoped(('news', it['id']), _assemble, nid, it, voices, opts, outro, odur)
    tg = shorts.telegram_file(out, length)
    it = news.save(nid, render={'url': f'/media/shorts/{out.name}', 'length': length, 'at': time.time(), 'tg': str(tg.resolve())},
                   stage='done', status='done', step=f'✅ Video ready ({length:.0f} s).')
    news._tell(it, step=f'✅ Video ready ({length:.0f} s) — sending it.')
    if (it.get('notify') or {}).get('chatId'):
        relay.post_sync({'type': 'slidebook-short-file', 'chatId': it['notify']['chatId'], 'filePath': str(tg.resolve()),
                         'caption': f'🎬 {it["title"]}\n\n{" ".join(it.get("hashtags") or [])}'.strip()[:1024]})


def _assemble(nid, it, voices, opts, outro, odur):
    plan = _plan(it)
    W, H = FORMATS[plan['format']]
    scenes = it['board']['scenes']
    thumb = news._media(it['thumb'])
    for p in [thumb] + [news._media(s['img']) for s in scenes if s['kind'] == 'photo']:
        if not p or not p.exists():
            raise ExplainerError('A picture is missing on disk; draw that scene again.')
    work = shorts.fresh_work(f'explainer-{it["id"]}')
    _copy_fonts(work)
    _backdrop(work / 'backdrop.png', W, H)
    chunks = []
    # The thumbnail opens the video for one second (it carries the full logo, so the watermark starts after it).
    _encode(work, ['-loop', '1', '-framerate', '30', '-t', f'{HOLD:.3f}', '-i', str(thumb)],
            [f'[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,format=yuv420p[v]',
             f'anullsrc=r=48000:cl=stereo,atrim=duration={HOLD:.3f}[a]'], '[v]', '[a]', work / 'c_thumb.mp4')
    chunks.append(work / 'c_thumb.mp4')
    for n, (s, vo) in enumerate(zip(scenes, voices)):
        news._step(nid, f'Rendering scene {n + 1} of {len(scenes)}…')
        c, _ = _scene_chunk(work, it, n, s, vo, n == len(scenes) - 1)
        chunks.append(c)
    if outro:
        ins = ['-i', str(outro)]

        def add(*args):
            ins.extend(args)
            return sum(1 for x in ins if x == '-i') - 1
        g = [f'[0:v]split[ob][of];[ob]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,eq=brightness=-0.15[obg];'
             f'[of]scale={W}:{H}:force_original_aspect_ratio=decrease[ofg];[obg][ofg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p,'
             f'fade=t=in:d={rs.FADE:.3f}[v]',
             f'[0:a]{NORM},apad=whole_dur={odur:.3f},atrim=duration={odur:.3f}[a]' if rs._has_audio(outro)
             else f'anullsrc=r=48000:cl=stereo,atrim=duration={odur:.3f}[a]']
        _encode(work, ins, g, _watermark(g, add, '[v]', W, H, odur), '[a]', work / 'c_outro.mp4')
        chunks.append(work / 'c_outro.mp4')
    (work / 'list.txt').write_text(''.join(f"file '{c.name}'\n" for c in chunks), encoding='utf-8')
    news._step(nid, 'Joining the scenes and the score…')
    total = HOLD + sum(LEAD_S + v['dur'] + TAIL_S for v in voices) + odur
    inputs = ['-f', 'concat', '-safe', '0', '-i', 'list.txt']
    g, n_in, amap = [], 1, '0:a'
    music = rs.asset('music', opts.get('music'))
    if music:
        mdur = total - (0 if opts.get('musicUnderOutro') else odur)
        inputs += ['-stream_loop', '-1', '-t', f'{mdur:.3f}', '-i', str(music)]
        g.append(f'[{n_in}:a]{NORM},atrim=duration={mdur:.3f},volume={float(opts["musicGain"]):.1f}dB,afade=t=in:d=0.8,'
                 f'afade=t=out:st={max(0.0, mdur - 1.5):.3f}:d=1.5,apad=whole_dur={total:.3f}[mus]')
        if opts.get('duck', True):
            g.append('[0:a]asplit[am2][asc];[mus][asc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[md];'
                     '[am2][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        else:
            g.append('[0:a][mus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        amap, n_in = '[aout]', n_in + 1
    inputs += ['-i', str(thumb)]
    out_dir = MEDIA / 'shorts'
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f'explainer{it["id"]}-{plan["format"]}-{int(time.time())}.mp4'
    cmd = [tool('ffmpeg'), '-y', '-loglevel', 'error', *inputs]
    if g:
        (work / 'final.txt').write_text(';\n'.join(g), encoding='utf-8')
        cmd += ['-/filter_complex', 'final.txt']
    cmd += ['-map', '0:v', '-map', amap, '-map', f'{n_in}:v', '-c:v:0', 'copy', '-c:v:1', 'mjpeg', '-disposition:v:1', 'attached_pic',
            '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(out)]
    try:
        paths_run(cmd, check=True, capture_output=True, cwd=str(work), creationflags=rs.NO_WINDOW)
    except subprocess.CalledProcessError as e:
        raise ExplainerError(f'The final join failed: {(e.stderr or b"").decode(errors="replace").strip()[-300:]}')
    shutil.rmtree(work, ignore_errors=True)
    return out, round(total, 2)
