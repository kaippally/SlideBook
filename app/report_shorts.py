"""One click on a report point → a finished vertical Short: the point's moment of the video (2 s either side) with
the speaker tracked into the middle of a 9:16 crop and subtitles below, then the analysis read by an AI voice over a
dark, blurred still of the speaker with its words lighting up as they are spoken and scrolling smoothly, then the
outro, all over a ducked background score. The short is a plan on the Videos library's copy of the video, so it
waits in the same render queue and is previewed in the Videos window like every other short."""
import asyncio
import hashlib
import io
import json
import logging
import re
import shutil
import threading
import os
import time
from pathlib import Path

import analysis
import core
import db
import facetrack
import privacy
import reasoning
import lessons
import report_html
import scenes
import shorts
import tts
import videos
import paths
from paths import DATA, LOGO_PNG, MEDIA, REPORTS_REPO, SHORT_ASSETS, STUDIOMATE, tool, venc, run as paths_run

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
            'voice': 'Charon', 'voiceMl': '', 'titleVoice': 'Charon', 'titleEngine': 'gemini', 'pace': 'normal', 'tone': 'mocking', 'padBefore': 2.0, 'padAfter': 2.0,
            'subSize': 62, 'subY': 0.75, 'highlight': '#FFD21F', 'badgeSize': 40, 'scoreDing': 'ding.mp3', 'scoreDingDb': 0.0, 'cardHead': 70, 'cardBody': 56, 'track': True, 'fullRes': True, 'watermark': True,
            'stripMusic': True}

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

# A timestamp with whatever is hyphenated onto it ("00:41:27-ൽ", "1:03-ന്"), and the colon that introduces a quote after it.
TIME_RE = re.compile(r'(?:\b(?:at|around|from|by|in)\s+)?[\[(]?\b\d{1,2}:\d{2}(?::\d{2})?\b(?:\s*[–-]\s*\d{1,2}:\d{2}(?::\d{2})?)?(?:-[^\s,.;:)\]]*)?[\])]?\s*:?', re.I)


_BRACKET_TIME = re.compile(r'[\[(]\s*\d{1,2}:\d{2}(?::\d{2})?(?:\s*[–-]\s*\d{1,2}:\d{2}(?::\d{2})?)?\s*[\])]')
_BARE_TIME = re.compile(r'(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d:])(?:-([ഀ-ൿ]+))?')


def _say_times(s, lang):
    """A timestamp inside a sentence said as words, not deleted (Nishad, 2026-12-04, BUG-2154: "00:03:17 മുതൽ 00:15:43 വരെ
    ഒരേ ചോദ്യം" lost both times and read "മുതൽ വരെ ഒരേ ചോദ്യം"). Malayalam: "3-ാം മിനിറ്റ് മുതൽ", "19-ാം മിനിറ്റിൽ" (the voice
    reads the ordinal as a word); English: "minute 3". A time in brackets is a citation and is still dropped by _clean."""
    s = _BRACKET_TIME.sub(' ', str(s or ''))

    def one(m):
        a, b, c, suf = m.groups()
        h, mi = (int(a), int(b)) if c is not None else (0, int(a))
        if lang == 'Malayalam':
            word = (f'{h} മണിക്കൂർ ' if h else '') + f'{mi}-ാം മിനിറ്റ്'
            return tts._with_suffix(word, suf) if suf else word
        return (f'hour {h}, ' if h else '') + f'minute {mi}'
    return _BARE_TIME.sub(one, s)


def _clean(s):
    s = TIME_RE.sub(' ', str(s or ''))
    s = re.sub(r'\(\s*\)|\[\s*\]', '', s)
    s = re.sub(r'\s+([,.;:!?])', r'\1', ' '.join(s.split()))
    s = re.sub(r'^[\s,.;:–-]+', '', s)
    return s[:1].upper() + s[1:]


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
    return [{'id': f'{si}.{ii}', 'tag': it.get('tag') or '', 'headline': it.get('headline') or '', 't': it.get('t') or '',
             'tEnd': it.get('tEnd') or '', 'speaker': it.get('speaker') or '', 'image': it.get('image') or ''}
            for si, s in enumerate(rep.get('sections') or []) for ii, it in enumerate(s.get('items') or [])]


LANGS = ('English', 'Malayalam')


def _scripts(run_id):
    return db.get_setting(f'rs:{run_id}') or {}


def native(run):
    return (run.get('usage') or {}).get('language') or 'English'


def _lang(run, lang):
    return lang if lang in LANGS else native(run)


def _key(run, iid, lang):
    # The report's own language keeps the bare point id (scripts saved before there were two languages).
    return str(iid) if lang == native(run) else f'{iid}|{lang}'


def _translate(sc, lang):
    raw = shorts._ask(f'Translate this fact-check card into {lang} for a narrator to read aloud on a YouTube Short for a Kerala '
                      'audience. Natural spoken language in the speakers\' own usage; keep names, numbers and the verdict exact; '
                      'keep the sarcasm, irony and rhetorical jabs of the original — critical and dry, never angry or abusive, no words of contempt or rage; '
                      'English names and technical terms stay in English, written in English letters, never respelled in Malayalam script and never followed by their meaning in brackets. No timestamps. '
                      f'{reasoning.HOST_VOICE}{lessons.guidance_text()}\n\n'
                      f'Respond ONLY with JSON {{"heading":"...","body":"..."}}.\n\nHeading: {sc["heading"]}\n\nBody: {sc["body"]}', 0.3)
    h, b = ' '.join(str(raw.get('heading') or '').split()), ' '.join(str(raw.get('body') or '').split())
    if not b:
        raise ReportShortError(f'Gemini did not translate the point into {lang}.')
    return {'heading': h or sc['heading'], 'body': b}


def script(run_id, iid, lang=None, make=False):
    """{heading, body, lang}: what the analysis card shows and the voice reads, in either language. The report's own
    language starts from the point itself; the other is translated once by Gemini (only when `make`) and kept. An
    edit by hand is kept per language. A kept script made from an older wording of the report point (its `src` hash
    differs) is dropped and made again from the corrected point — only scripts edited by hand survive a correction."""
    run, rep, it = report_item(run_id, iid)
    lang = _lang(run, lang)
    have = _scripts(run_id).get(_key(run, iid, lang))
    if have and (have.get('edited') or not have.get('src') or have['src'] == _src_hash(it)):
        return _bare({**have, 'lang': lang})
    base = {'heading': _clean(_say_times(it.get('headline'), native(run))), 'body': _clean(_say_times(it.get('text'), native(run))), 'edited': False}
    if lang == native(run):
        return _bare({**base, 'lang': lang})
    if not make:
        return {'heading': '', 'body': '', 'edited': False, 'lang': lang, 'untranslated': True}
    sc = {**_translate(base, lang), 'edited': False}
    _save(run_id, run, iid, lang, sc)
    return _bare({**sc, 'lang': lang})


_LIST_NO = re.compile(r'^\s*(?:#\s*)?\d{1,2}\s*[.):\-–]\s+')


def _bare(sc):
    """A title never starts with a list number: the report's summary section numbers its points ("1.", "5."), and the
    voice read them out and the card showed them (Nishad, 2026-12-04: "remove the serial numbers")."""
    return {**sc, 'heading': _LIST_NO.sub('', sc.get('heading') or '')}


# Every Indian script but Malayalam (Devanagari … Kannada, U+0900–U+0CFF): Gemini sometimes writes a word of Malayalam
# text in Tamil or another neighbour (P50, 2026-12-04: "இல்லாத" for ഇല്ലാത്ത).
FOREIGN_SCRIPT = re.compile(r'\S*[ऀ-೿]\S*')
# Subtitles are strictly Malayalam and English (Nishad, 2026-12-04): any letter outside the Malayalam block and Latin —
# Tamil, Devanagari, Arabic, anything — marks a line to be heard again.
NOT_ML_EN = re.compile(r'[^ഀ-ൿ -ɏ -⁯₹\s]')


def malayalam_only(*texts):
    """The texts with every word written in another Indian script put into Malayalam script — one small Gemini call, and
    only when such a word is there."""
    words = sorted({w for t in texts for w in FOREIGN_SCRIPT.findall(t or '')})
    if not words:
        return list(texts)
    try:
        raw = shorts._ask('These words appear inside Malayalam sentences but were written in another Indian script by mistake. '
                          'Give each one as the same word written in Malayalam script (translate it when it is not a word Malayalam '
                          'shares). Respond ONLY with JSON {"words":{"<word as given>":"<Malayalam>"}}.\n\n' + '\n'.join(words), 0)
        fix = {k: str(v) for k, v in (raw.get('words') or {}).items() if k in words and v and not FOREIGN_SCRIPT.search(str(v))}
    except Exception as e:
        log.warning('foreign-script repair failed: %s', e)
        return list(texts)
    out = []
    for t in texts:
        for k, v in fix.items():
            t = (t or '').replace(k, v)
        out.append(t)
    return out


def _save(run_id, run, iid, lang, sc):
    import usage
    if lang == 'Malayalam':
        h, b = malayalam_only(sc.get('heading') or '', sc.get('body') or '')
        sc = {**sc, 'heading': usage.apply(h), 'body': usage.apply(b)}
    s = _scripts(run_id)
    # `src`: the report point's text this script was made from, so a later correction of the report shows as stale.
    s[_key(run, iid, lang)] = {**{k: sc[k] for k in ('heading', 'body', 'edited', 'latin', 'fit', 'host') if k in sc},
                               'src': sc.get('src') or _src_hash(report_item(run_id, iid)[2])}
    db.set_setting(f'rs:{run_id}', s)


def _src_hash(it):
    return hashlib.sha1(f'{_clean(it.get("headline"))}\n{_clean(it.get("text"))}'.encode('utf-8')).hexdigest()[:12]


def set_script(run_id, iid, heading, body, lang=None, edited=True):
    run, _, _ = report_item(run_id, iid)
    lang = _lang(run, lang)
    sc = {'heading': ' '.join(str(heading or '').split())[:300], 'body': ' '.join(str(body or '').split())[:12000], 'edited': edited}
    _save(run_id, run, iid, lang, sc)
    return {**sc, 'lang': lang}


def _latinise(sc):
    """A Malayalam script with every English word that is written in Malayalam letters put back into English letters
    (സ്റ്റെപ്പി → Steppe, ലാംഗ്വേജ് → language), so the card shows English as English and the voice says it as English.
    Nothing else changes. Done once per script (`latin`). An unreadable reply leaves the script as it is."""
    try:
        raw = _latin_ask(sc)
    except shorts.ShortError as e:
        log.warning('latinise skipped: %s', e)
        return sc
    h, b = ' '.join(str(raw.get('heading') or '').split()), ' '.join(str(raw.get('body') or '').split())
    # A rewrite that lost much of the text is not trusted.
    if not b or len(b) < 0.6 * len(sc['body']):
        return sc
    return {**sc, 'heading': h or sc['heading'], 'body': b}


def _latin_ask(sc):
    return shorts._ask(
        'This is Malayalam text for a fact-check card. Some English words and names in it are written in Malayalam letters '
        '(for example സ്റ്റെപ്പി = Steppe, ലാംഗ്വേജ് = language, ഇയേഴ്സ് = years, ജീനോം = genome, തിയറി = theory). Rewrite '
        'ONLY those words in correct English spelling, in English letters, keeping any Malayalam ending joined with a hyphen '
        '(ജീനോമിൽ → genome-ൽ). Remove any bracket that only gives the meaning of an English term in Malayalam: '
        '"chronology (കാലക്രമം)" → "chronology", "Steppe ancestry (സ്റ്റെപ്പി വംശപരമ്പര)" → "Steppe ancestry". Keep every other '
        'Malayalam word, and keep brackets holding citations or timestamps. The names of Malayali people and of places in Kerala '
        'are Malayalam words: keep them in Malayalam letters (മൈത്രേയൻ, never Maitreyan) (Nishad, 2026-12-04, BUG-2152). '
        'Do not touch numbers or punctuation. Respond ONLY with JSON '
        '{"heading":"...","body":"..."}.\n\nHeading: ' + sc['heading'] + '\n\nBody: ' + sc['body'], 0.0)


HOST_RE = re.compile(r'Nishad|Kaippally|നിഷാദ്|കൈപ്പള്ളി', re.I)


def first_person(texts, lang):
    """The same texts with the host spoken of in the first person (reasoning.HOST_VOICE), nothing else changed; a text
    that does not name him comes back as it is, and so does one whose rewrite failed or lost much of it."""
    out = list(texts)
    for i, t in enumerate(texts):
        if not (t and HOST_RE.search(t)):
            continue
        try:
            raw = shorts._ask(f'This is {lang} text from a fact-check report. {reasoning.HOST_VOICE}\nRewrite ONLY the words that name '
                              'or refer to the host in the third person, with the verbs and endings that go with them; keep every other '
                              'word, every number, every timestamp and every English word in English letters exactly as it is. '
                              'Respond ONLY with JSON {"text":"..."}.\n\n' + t, 0.0)
        except shorts.ShortError as e:
            log.warning('first person skipped: %s', e)
            continue
        new = ' '.join(str(raw.get('text') or '').split()) if isinstance(raw, dict) else ''
        if new and len(new) >= 0.7 * len(t):
            out[i] = new
    return out


def _host_script(sc):
    h, b = first_person([sc.get('heading') or '', sc.get('body') or ''], sc.get('lang') or 'English')
    return {**sc, 'heading': h, 'body': b, 'host': 1}


def first_person_report(run_id):
    """A report written before HOST_VOICE, rewritten in place so the host speaks in the first person: the subtitle,
    summary, conclusion and every point's headline and text (speaker labels stay). The point scripts made from it are
    then stale and are made again on the next voice."""
    run = db.get_run(int(run_id))
    rep = json.loads(run['result'])
    lang = native(run)
    slots = [(rep, k) for k in ('title', 'subtitle', 'summary', 'conclusion') if isinstance(rep.get(k), str)]
    for sec in rep.get('sections') or []:
        slots += [(sec, k) for k in ('title', 'intro') if isinstance(sec.get(k), str)]
        slots += [(it, k) for it in sec.get('items') or [] for k in ('headline', 'text') if isinstance(it.get(k), str)]
    for (o, k), t in zip(slots, first_person([o[k] for o, k in slots], lang)):
        o[k] = t
    db.set_run_result(run["id"], rep)
    return sum(1 for o, k in slots if HOST_RE.search(o[k]))


# A video runs as long as its content (Nishad, 2026-12-04, replacing the ten-minute floor of 2026-12-02): a full video
# is 6–15 minutes, and one without enough content is a Short. Narration is never lengthened to reach a length; MAX_VIDEO
# only caps it. Malayalam measured 1.67–1.87 words/s.
MIN_VIDEO, MAX_VIDEO = 360.0, 900.0
WORDS_PER_SEC = {'English': 2.4, 'Malayalam': 1.8}
MIN_POINT_WORDS, MAX_POINT_WORDS = 75, 1500


def narration_words(p, lang):
    """The most words each point's narration may have so the whole video stays under MAX_VIDEO. A shorter narration is
    never lengthened to it (2026-12-04)."""
    r = p['report']
    n = len(r.get('itemIds') or [r['itemId']])
    # The segments, not p['length']: a render overwrites that with the finished video's length.
    clips = sum(s['range'][1] - s['range'][0] for s in p.get('segments') or []) + sum(float(g.get('dur') or 0) for g in p.get('groups') or [] if g.get('insert'))
    per = max(0.0, (MAX_VIDEO - clips) / n - LEAD - TAIL)
    return max(MIN_POINT_WORDS, min(MAX_POINT_WORDS, -int(-per * WORDS_PER_SEC.get(lang, 2.4) // 1)))


def _point_context(run_id, iid):
    """The transcript around a point, so a longer narration is written from what the video really says."""
    run, _, it = report_item(run_id, iid)
    t = _secs(it.get('t'))
    rec = db.get_record(run['record_id']) or {}
    if t is None:
        return ''
    te = _secs(it.get('tEnd')) or t
    # ±45 s, not ±3 min: on a reel ±3 min was the whole video for every point, so every narration retold it (P50).
    near = [l for l in rec.get('lines') or [] if t - 45 <= float(l['t']) <= te + 45]
    return '\n'.join(f'{analysis.ms_to_timecode(float(l["t"]) * 1000)} {l["text"]}' for l in near)[:12000]


def _fit_words(run_id, iid, body, language, words, others=()):
    # Gemini asked to lengthen writes about two thirds of the words asked for (S52: 146–178 of 239), so a short
    # text goes round again, from the longer version, until it is close.
    for _ in range(3):
        body = _fit_once(run_id, iid, body, language, words, others)
        if len(body.split()) >= 0.9 * words:
            break
    return body


def others_of(r, iid):
    """The other points of the short as their scripts stand, for a point being rewritten to see what is already said."""
    lang = r.get('lang') or r.get('language')
    out = []
    for y in r.get('itemIds') or [r['itemId']]:
        if y != iid:
            sc = script(r['runId'], y, lang)
            if sc.get('body'):
                out.append(f"{sc.get('heading') or ''}: {sc['body']}")
    return out


def _fit_once(run_id, iid, body, language, words, others=()):
    n = len(body.split())
    if n > words:
        task = (f'Shorten this analysis to about {words} words in {language}, keeping its verdict, its key facts and its tone')
    else:
        # Asked for N it stops near 0.75 N, so it is asked for a third more.
        task = (f'Rewrite this analysis as a narration of about {round(words * 1.35)} words in {language} — it is {n} words now, so write MORE. '
                'Add real substance: why the claim is wrong, the actual science, history or evidence, the studies that settle it, '
                'what the speaker said around it (the transcript below), and concrete named things a viewer can be SHOWN — '
                'places, countries, organisms, people, landmarks, objects, events. Never invent a quote, a number or a study, and '
                'never pad by repeating yourself. Keep its verdict and its tone')
    ctx = _point_context(run_id, iid) if n <= words else ''
    raw = shorts._ask(f"{task} — critical and sarcastic about the claim and the peddler's conduct, dry wit and irony with a cutting last line, never angry or abusive: no insults, no words of contempt or rage (never പുച്ഛം, അമർഷം, ദേഷ്യം, രോഷം), never their body, family or caste; plain sentences for a narrator, no timestamps, no lists; English names and technical terms stay in English "
                      f'letters, never respelled in Malayalam script and never followed by their meaning in brackets. The narrator talks about a video, '
                      f'never a record or a transcript: never say what was not found or unclear — if the video does not say it, say '
                      f'"the video does not say" or leave it out. This is ONE point inside one long video that runs point after point: '
                      f'never greet or welcome the viewer, never name or introduce the channel or the video, never retell the whole video — '
                      f'start straight on THIS point\'s claim (P50, 2026-12-04: every point opened "Kaipps Cafe-യിലേക്ക് എല്ലാവർക്കും സ്വാഗതം" '
                      f'with the same summary). {reasoning.HOST_VOICE}{lessons.guidance_text()}{lessons.examples(language)} Respond ONLY with JSON {{"text":"..."}}.\n\n{body}'
                      + (f'\n\nTRANSCRIPT AROUND THE POINT (for facts only, never quoted as a transcript):\n{ctx}' if ctx else '')
                      # Each point was padded on its own, so every one restated the whole thesis with the same openings and
                      # insults (P36 S61, BUG-2115): the rest of the short is shown so this point says only its own thing.
                      + ('\n\nTHE OTHER POINTS OF THIS SHORT, already narrated before or after this one. Do NOT repeat their '
                         'arguments, examples, studies, opening phrases or put-downs; say only what is particular to this point, '
                         'and open differently from all of them:\n' + '\n'.join(f'- {o[:600]}' for o in others) if others else ''), 0.3)
    return ' '.join(str(raw.get('text') or '').split()) or body


def spoken(sc):
    h = sc['heading'].strip()
    if h and h[-1] not in '.!?:;।':
        h += '.'
    return ' '.join(x for x in (h, sc['body'].strip()) if x)


def untagged(words):
    """The indexes of the timed words that are spoken text: everything inside [brackets] — an instruction to the voice
    engine such as [sarcastic] or [very angry], one word or several — is left out of what the screen shows; a word
    joined to a tag ("[pause]അല്ല") keeps its own letters (BUG-2158)."""
    out, inside = [], False
    for i, w in enumerate(words):
        seen = []
        for ch in str(w.get('w') or ''):
            if ch == '[':
                inside = True
            elif ch == ']':
                inside = False
            elif not inside:
                seen.append(ch)
        vis = ''.join(seen).strip()
        if vis:
            if vis != w.get('w'):
                words[i] = {**w, 'w': vis}
            out.append(i)
    return out


_LATIN, _MAL = re.compile(r'[A-Za-z]'), re.compile(r'[ഀ-ൿ]')


def _ml_lead(said, shown, counts):
    """A Malayalam title that opens with English words has those words SAID in Malayalam letters (ഉത്തരേന്ത്യ for "North
    India"): the voice takes its accent from the first words and read the whole title as American English (Nishad,
    2026-12-04, P23). The card still shows them as written. One small Gemini answer per opening, kept for good."""
    words, per, i = said.split(), [], 0
    for c in counts:
        per.append(' '.join(words[i:i + c]))
        i += c
    k = 0
    while k < len(per) and _LATIN.search(per[k]) and not _MAL.search(per[k]):
        k += 1
    if not k:
        return said, counts
    lead = per[:k]
    key = 'mlLead:' + ' '.join(lead)
    got = db.get_setting(key)
    if not (isinstance(got, list) and len(got) == k):
        if tts.dry():
            raise tts.Uncached('title opening not respelled yet')
        raw = shorts._ask('Respell each of these English words in Malayalam script exactly as a Malayali newsreader would SAY it in a '
                          'Malayalam sentence (a place or common word may take its Malayalam name, e.g. North India → ഉത്തരേന്ത്യ split '
                          'across the words). Return JSON {"words": [...]} with exactly one entry per input word, in order, Malayalam '
                          f'letters only, punctuation kept: {json.dumps(lead, ensure_ascii=False)}', temperature=0.1)
        got = [str(x).strip() for x in (raw.get('words') or [])] if isinstance(raw, dict) else []
        if len(got) != k or not all(got) or any(_LATIN.search(x) for x in got):
            log.info('title opening %r not respelled: %r', lead, got)
            return said, counts
        db.set_setting(key, got)
    per[:k] = got
    return ' '.join(per), [max(1, len(x.split())) for x in per]


def narrate(text, lang, opts, title=False):
    """→ {url, dur, words}: `text` read by the AI voice, one timed word per word of `text`. A Malayalam script is read
    by `voiceMl` when one is set and the provider has it (Nishad's own Malayalam clone, 2026-11-30), else by `voice`.
    `title`: a point's heading, read by the Gemini voice `titleVoice` whatever the engine, with no cue (Nishad,
    2026-12-03: titles in the generic Charon, the body in his ElevenLabs voice; Gemini reads any tone cue aloud)."""
    if title:
        said, shown, counts = (tts.malayalam_spoken if lang == 'Malayalam' else tts.english_spoken)(text)
        if lang == 'Malayalam':
            said, counts = _ml_lead(said, shown, counts)
        take = int(opts.get('titleTake') or 0)
        # The operator picks the titles' engine and voice in the Audio step (Nishad, 2026-12-04); ElevenLabs reads it
        # with no tone, so the cue is never heard on a title.
        if opts.get('titleEngine') == 'elevenlabs' and tts.eleven_key():
            v = tts._speak_eleven(said, opts.get('titleVoice'), opts.get('pace'), take=take)
        else:
            tv = next((v for v in tts.VOICES if v.lower() == str(opts.get('titleVoice') or '').lower()), DEFAULTS['titleVoice'])
            v = tts.speak(said, tv, opts.get('pace'), via='gemini', take=take)
        if tts.dry():
            return v
        ws = tts.regroup(v['words'], shown, counts)
        return {**v, 'words': [ws[i] for i in untagged(ws)]}
    # The plan's stored voice, resolved against the provider's list; a name the provider does not know (a Gemini name
    # on a plan made before ElevenLabs, BUG-2032) gives way to the CURRENT defaults — never to a random voice.
    cur = defaults()
    cands = ([opts.get('voiceMl'), cur.get('voiceMl')] if lang == 'Malayalam' else []) + [opts.get('voice'), cur.get('voice')]
    voice = next((tts.resolve_voice(c) for c in cands if c and tts.resolve_voice(c)), None) or opts.get('voice')
    # The voice says lakh/crore numbers (Malayalam) and the fixed pronunciations (both: "@kaippscafe" is said "Kaipps
    # Cafe"); the card still shows the script's digits, English and handle.
    said, shown, counts = (tts.malayalam_spoken if lang == 'Malayalam' else tts.english_spoken)(text)
    v = tts.speak(said, voice, opts.get('pace'), tone=opts.get('tone'))
    if tts.dry():
        return v
    ws = tts.regroup(v['words'], shown, counts)
    return {**v, 'words': [ws[i] for i in untagged(ws)]}


def voice(run_id, iid, opts=None, lang=None, closing=False, plug=False, words=None, others=()):
    """The point's voice-over in one language (made once per text/voice/pace). The point is first rewritten to about
    at most `words` words (narration_words: the cap that keeps the video under fifteen minutes; never lengthened), and that text is kept as the point's script
    so the card shows exactly what is read. `closing`: the short's last
    point ends by saying the studies it quotes are in the description (shown on the card too). `plug`: it then asks
    for the like, share and subscribe (PLUG — Nishad's standing closing line, 2026-11-30)."""
    opts = opts or defaults()
    sc = script(run_id, iid, lang, make=not tts.dry())
    words = words or MIN_POINT_WORDS
    if tts.dry() and (not sc or (not sc.get('edited') and sc.get('fit') != words and len(sc['body'].split()) > 1.1 * words)
                      or (sc['lang'] == 'Malayalam' and sc.get('latin') != 2)
                      or (not sc.get('host') and HOST_RE.search(f"{sc['heading']} {sc['body']}"))):
        raise tts.Uncached('script not final')
    # `fit`: already rewritten for this length — Gemini often stops short of it, and a refit every pass re-voiced the
    # whole short each time (P47, 2026-12-03).
    if not sc.get('edited') and sc.get('fit') != words and len(sc['body'].split()) > 1.1 * words:
        run = report_item(run_id, iid)[0]
        sc = {**sc, 'body': _fit_words(run_id, iid, sc['body'], sc['lang'], words, others), 'edited': False, 'fit': words}
        sc.pop('latin', None)
        sc.pop('host', None)
        _save(run_id, run, iid, sc['lang'], sc)
    if sc['lang'] == 'Malayalam' and sc.get('latin') != 2:
        run = report_item(run_id, iid)[0]
        sc = {**_latinise(sc), 'latin': 2}
        _save(run_id, run, iid, sc['lang'], sc)
    if not sc.get('host') and HOST_RE.search(f"{sc['heading']} {sc['body']}"):
        run = report_item(run_id, iid)[0]
        sc = _host_script(sc)
        _save(run_id, run, iid, sc['lang'], sc)
    text = sc['body'].strip()
    if closing:
        text = f'{text} {CLOSING.get(sc["lang"], CLOSING["English"])}'
    if plug:
        text = f'{text} {plug_line(sc["lang"])}'
    body = narrate(text, sc['lang'], opts)
    head = spoken({'heading': sc['heading'], 'body': ''})
    if not head:
        return {**body, 'heading': sc['heading'], 'body': sc['body'], 'lang': sc['lang'], 'nHeading': 0}
    title = narrate(head, sc['lang'], opts, title=True)
    if tts.dry():
        return {'url': title['url']}
    return {**body, **tts.join([title, body]), 'heading': sc['heading'], 'body': sc['body'], 'lang': sc['lang'],
            'nHeading': len(title['words'])}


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


def _line_at(lines, t):
    return max((k for k, l in enumerate(lines) if l['t'] <= t + 0.5), default=None)


IDEA_REACH = 120.0       # how far either side of a point Gemini may look for its setup and its landing


def idea_keep(rec, it, t, te, budget, skips=()):
    """The complete idea around a point, as ordered [from, to] runs of record-line indices: the question or setup that
    leads into the statement, the statement itself, and the reply or reasoning where it lands, with digressions and
    filler cut — at most `budget` seconds of speech. Gemini reads the lines within IDEA_REACH of the point, never
    across a preview or ad stretch; the answer is kept per record, point and budget. None when it could not be had or
    did not fit, and the caller cuts the fixed window instead (BUG-2041)."""
    lines = rec.get('lines') or []
    i0 = _line_at(lines, t)
    if i0 is None:
        return None
    i1 = max(i0, (_line_at(lines, te) if te else i0) or i0)
    key = f'idea:{rec["id"]}:{round(t, 1)}:{int(budget)}'
    have = db.get_setting(key)
    if have is not None:
        return have or None
    ends = shorts.ends_of(lines, rec.get('duration') or 0)
    lo = next(k for k in range(i0 + 1) if lines[i0]['t'] - lines[k]['t'] <= IDEA_REACH)
    hi = max(k for k in range(i1, len(lines)) if lines[k]['t'] - lines[i1]['t'] <= IDEA_REACH)
    for a, b, _ in skips:
        if b <= lines[i0]['t']:
            lo = max(lo, next((k for k in range(lo, i0 + 1) if lines[k]['t'] > b), i0))
        if a >= ends[i1]:
            hi = min(hi, max((k for k in range(i1, hi + 1) if ends[k] < a), default=i1))
    claim = ' '.join(x for x in (_clean(it.get('headline')), it.get('text')) if x)[:600]
    try:
        raw = shorts._ask(
            'Below is a numbered stretch of a video transcript, one line per row: [line index] time (duration) text. A fact-check '
            f'report picked out the statement on lines {i0}–{i1}: "{claim}". Choose the shortest "keep" list (ordered [from, to] '
            f'line-index ranges between {lo} and {hi}) that makes it a COMPLETE idea for a viewer who has seen nothing else: the '
            'question or setup that leads into it, the statement, and the reasoning or reply where the point lands. Never start on '
            'a line that leans on something said before it (a dangling "so", "and", a pronoun with nothing to point to); never end '
            'before the point lands. Cut digressions, repetition, false starts, filler and cross-talk, but never lines '
            f'{i0}–{i1} and never a line the statement depends on. Lines stay in their original order. The (duration) of the kept '
            f'lines MUST add up to at most {int(budget)} seconds — add them up before answering; when the whole idea cannot fit, '
            'keep the statement and the lines it most depends on. Respond ONLY with JSON {"keep":[[a,b],...]}.\n\n'
            + shorts._listing(lines, ends, lo, hi + 1), 0.2)
        keep = shorts.norm_keep(raw.get('keep') or [], [lo, hi], len(lines))
    except Exception as e:
        log.info('idea span for record %s at %.1f failed: %s', rec['id'], t, e)
        return None
    keep = shorts.norm_keep(keep + [[i0, i1]], [lo, hi], len(lines))
    length = shorts.edit(keep, lines, ends)[1]
    if length > budget + 5 or len(keep) > MAX_CLIPS:
        log.info('idea span for record %s at %.1f rejected: %.0f s in %d runs', rec['id'], t, length, len(keep))
        db.set_setting(key, [])
        return None
    db.set_setting(key, keep)
    return keep


def idea_ranges(keep, lines, opts, duration):
    """Kept line runs → [start, end] seconds each, padded before the first and after the last only, so the cuts
    inside the idea stay tight."""
    ends = shorts.ends_of(lines, duration or 0)
    out = [[float(lines[a]['t']), float(ends[b])] for a, b in keep]
    out[0][0] = max(0.0, out[0][0] - float(opts['padBefore']))
    out[-1][1] += float(opts['padAfter'])
    if duration:
        out[-1][1] = min(out[-1][1], float(duration))
    return [[round(a, 3), round(b, 3)] for a, b in out]


def _span(t, te, rec, opts, duration):
    """A moment of the video with the padding either side. Without an end, it runs to the end of the record line it
    starts in, and on through the next lines until it has at least 4 s of speech (never more than 20 s)."""
    if te is None or te <= t:
        lines = rec.get('lines') or []
        i = _line_at(lines, t)
        te = t + 6
        if i is not None:
            te = lines[i]['t'] + float(lines[i].get('d') or 4)
            while te - t < 4 and i + 1 < len(lines):
                i += 1
                te = lines[i]['t'] + float(lines[i].get('d') or 4)
        te = min(max(te, t + 3), t + 20)
    start = max(0.0, t - float(opts['padBefore']))
    end = te + float(opts['padAfter'])
    if duration:
        end = min(end, duration)
    return [round(start, 3), round(end, 3)]


def is_contradiction(tag):
    return bool(re.search(r'CONTRADICT', tag or '', re.I))


def _paired(run, it):
    """For a contradiction, the earlier moment the analysis paired it with (its `earlierT`), else None."""
    if not is_contradiction(it.get('tag')):
        return None
    t = _secs(it.get('t'))
    te = _secs(it.get('tEnd')) or t
    base = db.get_run(run['base_run']) if run.get('base_run') else None
    if not base:
        return None
    try:
        cons = json.loads(base['result']).get('contradictions') or []
    except ValueError:
        return None
    near = [c for c in cons if _secs(c.get('t')) is not None and _secs(c.get('earlierT')) is not None
            and t - 30 <= _secs(c['t']) <= te + 30]
    return _secs(min(near, key=lambda c: abs(_secs(c['t']) - t))['earlierT']) if near else None


MAX_CLIPS = 5
# A one-click debunk of a long-form video takes its five most ridiculous statements; a reel or a Short takes three.
# Nothing trims the finished video for length (Nishad, 2026-11-30: "don't worry about the length of the final video").
LONG_FORM = 180.0
MAX_CLIP_TIME = 110.0
MULTI_CLIP_TIME = 45.0
SHORT_SOURCE = 45.0      # a source this short plays ONCE in a multi-point short, then every narration back to back   # each point's clips in a several-point video (each point is its own chunk; no 3:00 limit)


def skip_ranges(rec):
    """[[from, to, kind]]: the stretches of the video that are not the programme (an opening hook or "coming up"
    preview montage, channel promos, sponsor reads, ads). Gemini reads the record once; the answer is kept per record."""
    key = f'skip:{rec["id"]}'
    have = db.get_setting(key)
    if have is not None:
        return have
    lines = rec.get('lines') or []
    listing = '\n'.join(f'[{report_html._clock(l["t"])}] {l["text"]}' for l in lines)[:200000]
    out = []
    try:
        raw = shorts._ask(
            'Below is the timed transcript of a video. Find every stretch that is NOT the programme itself: an opening hook or '
            '"coming up" preview (a montage of clips that are repeated later in the video), channel intros/promos, subscribe '
            'requests, sponsor reads and ads. Only list stretches you are sure of; most videos have none or one at the start. '
            'Respond ONLY with JSON {"skip":[{"from":"H:MM:SS","to":"H:MM:SS","kind":"preview|hook|promo|sponsor|ad"}]}.\n\n' + listing, 0.1)
        for x in raw.get('skip') or []:
            a, b = _secs(x.get('from')), _secs(x.get('to'))
            if a is not None and b is not None and b > a:
                out.append([a, b, str(x.get('kind') or '')])
    except Exception as e:
        log.info('skip ranges for record %s failed: %s', rec['id'], e)
        return []
    db.set_setting(key, out)
    return out


def _remap(t, rec, skips):
    """A time inside a preview/promo stretch → where the same words really happen later in the programme; None when
    they cannot be found (the moment exists only in the preview or the ad)."""
    if t is None:
        return None
    hit = next((s for s in skips if s[0] <= t <= s[1]), None)
    if not hit:
        return t
    import difflib
    lines = rec.get('lines') or []
    at = max((l for l in lines if l['t'] <= t + 0.5), key=lambda l: l['t'], default=None)
    if not at:
        return None
    norm = lambda s: ''.join(ch for ch in s.lower() if ch.isalnum())
    want = norm(at['text'])
    best = max(((difflib.SequenceMatcher(None, want, norm(l['text'])).ratio(), l['t']) for l in lines
                if l['t'] > hit[1] and not any(s[0] <= l['t'] <= s[1] for s in skips)), default=(0, None))
    return best[1] if best[0] >= 0.6 else None


def segments(run, it, rec, opts, duration, max_time=MAX_CLIP_TIME):
    """[{range, at}] in the order they play: every moment of the video the point refers to (its own, the earlier one a
    contradiction was paired with, and each time its text quotes), in time order, overlapping ones merged. With more
    than one, each is labelled with its time."""
    t = _secs(it.get('t'))
    if t is None:
        raise ReportShortError('This point has no time in the video.')
    skips = skip_ranges(rec)
    te = _secs(it.get('tEnd'))
    moved = _remap(t, rec, skips)
    if moved is not None and moved != t:
        te, t = (te - t + moved if te else None), moved
    # The point's own moment is the complete idea around it (setup → statement → where it lands), cut on the
    # transcript's lines with the filler out; the fixed window only when Gemini could not fit one (BUG-2041).
    keep = idea_keep(rec, it, t, te, max_time - float(opts['padBefore']) - float(opts['padAfter']), skips)
    if keep:
        mains = [{'range': r, 'at': t if k == 0 else r[0], 'main': True}
                 for k, r in enumerate(idea_ranges(keep, rec.get('lines') or [], opts, duration))]
    else:
        mains = [{'range': _span(t, te, rec, opts, duration), 'at': t, 'main': True}]
    paired = _remap(_paired(run, it), rec, skips)
    quoted = [_remap(_secs(x), rec, skips) for x in report_html.INLINE_TIME.findall(f'{it.get("headline") or ""} {it.get("text") or ""}')]
    moments = mains + [{'range': _span(x, None, rec, opts, duration), 'at': x, 'main': x == paired}
                        for x in dict.fromkeys(([paired] if paired is not None else []) + quoted)
                        if x is not None and (duration <= 0 or x < duration)]
    merged = []
    for m in sorted(moments, key=lambda m: m['range'][0]):
        if merged and m['range'][0] <= merged[-1]['range'][1]:
            last = merged[-1]
            last['range'] = [last['range'][0], max(last['range'][1], m['range'][1])]
            last['main'] = last.get('main') or m.get('main')
            continue
        merged.append(dict(m))
    # Too many or too long: keep the point's own moment (and a contradiction's pair) and the ones nearest to it.
    while len(merged) > 1 and (len(merged) > MAX_CLIPS or sum(m['range'][1] - m['range'][0] for m in merged) > max_time):
        droppable = [m for m in merged if not m.get('main')]
        if not droppable:
            break   # only the point's own moment and its pair are left; the cut below shortens them instead
        merged.remove(max(droppable, key=lambda m: abs(m['at'] - t)))
    # A moment that is itself longer than what is left (a long exchange) is cut short: it keeps its start.
    used, out = 0.0, []
    for m in merged:
        a, b = m['range']
        b = min(b, a + max(8.0, max_time - used - 8.0 * (len(merged) - len(out) - 1)))
        used += b - a
        out.append({'range': [a, round(b, 3)], 'at': m['at'] if len(merged) > 1 else None})
    return out


def _segs(p):
    return p.get('segments') or [{'range': p['range'], 'at': None}]


def find_plan(run_id, iid, lang):
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            if r.get('runId') == int(run_id) and r.get('itemId') == str(iid) and (r.get('lang') or r.get('language')) == lang:
                return v, p
    return None, None


def sequence_of(key):
    """A short's key, in play order: point ids ("1.0") and inserted videos ("v:<id>"), joined with "+"."""
    return [x for x in str(key).split('+') if x]


def is_insert(x):
    return str(x).startswith('v:')


def ids_of(key):
    """The report points of a short's key (the inserted videos left out)."""
    return [x for x in sequence_of(key) if not is_insert(x)]


SAME_MOMENT = 10.0


def distinct_moments(run_id, seq):
    """The sequence without a point whose moment in the video is within SAME_MOMENT seconds of an earlier one: a report's
    summary section ("Top 5") restates points from the sections above it, and a short that took both played the same
    clip twice (P36 S61, BUG-2115)."""
    out, seen = [], []
    for x in seq:
        if not is_insert(x):
            t = _secs(report_item(run_id, x)[2].get('t'))
            if t is not None and any(abs(t - s) < SAME_MOMENT for s in seen):
                continue
            if t is not None:
                seen.append(t)
        out.append(x)
    return out


# ── inserted videos: a vertical clip of the operator's own, placed anywhere among the points ──

INSERTS = SHORT_ASSETS / 'inserts'


def inserts():
    return db.get_setting('shortInserts') or {}


def insert(xid):
    """The inserted video for a "v:<id>" item, or None when its file is gone."""
    x = inserts().get(str(xid)[2:] if is_insert(xid) else str(xid))
    return x if x and _exists(x['path']) else None


def add_insert(filename, data):
    from pathlib import Path
    name = Path(filename or 'video.mp4').name
    if Path(name).suffix.lower() not in VIDEO_EXT:
        raise ReportShortError(f'Drop a {", ".join(VIDEO_EXT)} file.')
    INSERTS.mkdir(parents=True, exist_ok=True)
    xid = f'{int(time.time() * 1000)}'
    f = INSERTS / f'{xid}{Path(name).suffix.lower()}'
    f.write_bytes(data)
    w, h = shorts._dims(f)
    dur = _seconds(f)
    thumb = MEDIA / 'frames' / f'ins-{xid}.jpg'
    thumb.parent.mkdir(parents=True, exist_ok=True)
    paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{min(1.0, dur / 3):.2f}', '-i', str(f), '-frames:v', '1', '-vf', 'scale=320:-2', str(thumb)],
                   capture_output=True, creationflags=NO_WINDOW)
    entry = {'id': f'v:{xid}', 'name': Path(name).stem[:80], 'path': str(f), 'dur': round(dur, 2), 'w': w, 'h': h,
             'thumb': f'/media/frames/{thumb.name}' if thumb.exists() else '', 'at': time.time()}
    all_ = inserts()
    all_[xid] = entry
    db.set_setting('shortInserts', all_)
    return entry


# ── short numbers ─────────────────────────────────────────────────────────────
# Every report short has a number, S1, S2…, for talking about it ("S7's voice is off"). Given once, in the order the
# shorts were made, and kept when a short is remade.

def ensure_sids():
    """Numbers every report short that has none, oldest first, after the highest number given so far."""
    with db._lock:
        vids = db.list_videos()
        plans = [(p.get('at') or 0, v['id'], p) for v in vids for p in v.get('plans') or [] if p.get('report')]
        top = max([p['report'].get('sid') or 0 for _, _, p in plans] + [0])
        for _, vid, p in sorted((x for x in plans if not x[2]['report'].get('sid')), key=lambda x: x[0]):
            top += 1
            shorts.save_plan(vid, p['id'], report={**p['report'], 'sid': top})


def find_sid(sid):
    """(video, plan) for a short number like 7 or 'S7'."""
    n = int(str(sid).upper().lstrip('S'))
    for v in db.list_videos():
        for p in v.get('plans') or []:
            if (p.get('report') or {}).get('sid') == n:
                return v, p
    return None, None


def make(run_id, iid, force=False, lang=None, clips=None, book=None):
    """The point (or several points, joined with "+") as one short in one language, saved as a DRAFT: no voice, no
    thumbnail, no render until the upload wizard's Render step queues it (`rerender`). Nishad, 2026-12-01: rendering
    before the choices are made is wasted tokens and render time (BUG-2046). A short already made returns as it is
    unless `force`; one taken out of the queue before it rendered goes back to draft. `clips` ({itemId: [[t0, t1]…]})
    gives each point its clips as they are, no cut chosen by Gemini; `book` marks a short laid out by a slide book
    (from_book), which plays exactly those clips in that order."""
    seq = distinct_moments(run_id, sequence_of(iid))
    ids = [x for x in seq if not is_insert(x)]
    if not ids:
        raise ReportShortError('Pick at least one point of the report: an inserted video cannot be a short on its own.')
    missing = [x for x in seq if is_insert(x) and not insert(x)]
    if missing:
        raise ReportShortError('An inserted video is no longer on disk: take it out of the collection and add it again.')
    key = '+'.join(seq)
    found = [report_item(run_id, x) for x in ids]
    run, rep = found[0][0], found[0][1]
    lang = _lang(run, lang)
    v0, p0 = find_plan(run_id, key, lang)
    if p0 and not force:
        if not p0.get('renders') and not p0.get('queue'):
            shorts.save_plan(v0['id'], p0['id'], queue={'state': 'draft', 'error': '', 'at': time.time()})
            return db.get_video(v0['id']), shorts.get_plan(db.get_video(v0['id']), p0['id']), True
        return v0, p0, False
    opts = defaults()
    v, rec = video_for(run)
    duration = v['duration'] or rec.get('duration') or 0
    # Several points share one Short's three minutes: each one's clips get a share of the time.
    budget = MAX_CLIP_TIME if len(ids) == 1 else MULTI_CLIP_TIME
    point = {x: it for x, (_, _, it) in zip(ids, found)}
    groups = []
    for x in seq:
        if is_insert(x):
            ins = insert(x)
            groups.append({'itemId': x, 'insert': ins['path'], 'dur': ins['dur'], 'name': ins['name'], 'segments': []})
        else:
            it = point[x]
            groups.append({'itemId': x, 'tag': it.get('tag') or '', 'speaker': it.get('speaker') or '',
                           'segments': [{'range': [float(a), float(b)], 'at': None} for a, b in clips[x]] if clips is not None and x in clips
                           else segments(run, it, rec, opts, duration, budget)})
    segs = [sg for g in groups for sg in g['segments']]
    start, end = min(sg['range'][0] for sg in segs), max(sg['range'][1] for sg in segs)
    if p0:
        for x in p0.get('renders') or []:
            for u in {x['url'], x.get('tg') or x['url']}:
                if u.startswith('/media/shorts/'):
                    (MEDIA / u[len('/media/'):]).unlink(missing_ok=True)
        unexport(p0)
        import made
        made.snapshot(v0['id'], p0['id'])
        db.update_video(v0['id'], plans=[p for p in db.get_video(v0['id'])['plans'] if p['id'] != p0['id']])
        v = db.get_video(v['id'])
    lines = ((db.get_video(v['id'], full=True).get('transcript') or {}).get('lines')) or []
    idx = [i for i, l in enumerate(lines) if start - 0.5 <= float(l['t']) < end] or [0]
    it0 = found[0][2]
    title = (_clean(it0.get('headline')) or rep.get('title') or 'Report short')[:80] + (f' (+{len(ids) - 1})' if len(ids) > 1 else '')
    pid = int(time.time() * 1000)
    plan = {'id': pid, 'title': title, 'hook': '', 'idea': it0.get('tag') or '',
            'span': [idx[0], idx[-1]], 'keep': [[idx[0], idx[-1]]], 'virality': shorts._clean_virality({}), 'sfx': [],
            'layout': shorts.default_layout((rec.get('lang') or ''), ''), 'renders': [], 'thumbPrompt': '', 'subs': {}, 'edited': True,
            'at': time.time(), 'length': round(sum(x['range'][1] - x['range'][0] for x in segs), 2), 'range': [start, end],
            'segments': segs, 'groups': groups, **({'book': book} if book else {}),
            'report': {'runId': int(run_id), 'itemId': key, 'itemIds': ids, 'sequence': seq,
                       'tag': point[ids[0]].get('tag') or '', 'speaker': point[ids[0]].get('speaker') or '',
                       'language': native(run), 'lang': lang, 'recordId': rec['id'], 'opts': opts,
                       'thumb': thumb_state(run_id, key, lang).get('url') or '',
                       **({'sid': p0['report']['sid']} if p0 and (p0.get('report') or {}).get('sid') else {}),
                       # A remake keeps the title and description already written for this short.
                       **({'package': p0['report']['package']} if p0 and (p0.get('report') or {}).get('package') else {})},
            'queue': {'state': 'draft', 'error': '', 'at': time.time()}}
    # The work done on the remade short (its clip transcripts and speaker tracks) is reused, not done again.
    if p0:
        plan.update({k: p0[k] for k in ('clipSubsList', 'tracks', 'clipSubs', 'track') if p0.get(k)})
    with db._lock:
        db.update_video(v['id'], plans=[plan] + db.get_video(v['id'])['plans'])
    ensure_sids()
    plan = shorts.get_plan(db.get_video(v['id']), plan['id'])
    return db.get_video(v['id']), plan, True


DEBUNK_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['ids'],
                 'properties': {'ids': {'type': 'array', 'items': {'type': 'string'}}}}
BAD_TAG = re.compile(r'FALSE|FALLAC|DODGE|MISLEAD|WRONG|UNSUPPORTED|CONTRADICT|BASELESS|INVENTED', re.I)


def _rank(pts, count, run_id=None):
    """The `count` most ridiculous points: Claude's pick (Sonnet, one short call), else the tagged verdicts in report order."""
    import reasoning
    listing = '\n'.join(f"{p['id']} | {p.get('tag') or '-'} | {p.get('speaker') or '-'} | {_clean(p.get('headline'))} — {_clean(p.get('text'))[:300]}"
                        for p in pts)
    system = ('You pick the points of a fact-check report that make the best debunk video: the most ridiculous, indefensible or '
              'plainly false statements the speaker made — the ones an audience laughs or gasps at once the rebuttal is heard. '
              'Prefer clear factual falsehoods and named fallacies over mild or technical points; never pick a STRONG POINT or praise. '
              'Answer with the ids only.')
    have = {p['id'] for p in pts}
    try:
        r = reasoning.run(system, f'Pick the {count} best of these points (id | verdict | speaker | headline — text):\n{listing}',
                          reasoning.ASK_MODEL, schema=DEBUNK_SCHEMA, effort='low', timeout=180,
                          book={'label': 'picking the worst points', 'run': int(run_id) if run_id else None})
        ids = [x for x in dict.fromkeys(str(x) for x in (r['data'] or {}).get('ids') or []) if x in have][:count]
        if ids:
            return ids
    except reasoning.ClaudeError as e:
        log.warning('debunk ranking fell back to the verdict tags: %s', e)
    bad = [p['id'] for p in pts if BAD_TAG.search(p.get('tag') or '')]
    return (bad + [p['id'] for p in pts if p['id'] not in bad])[:count]


BOOK_KINDS = ('claim', 'fallacy', 'qa', 'contradiction')


def from_book(book_id):
    """The Slides tab's One-click debunk (Nishad, 2026-12-01, BUG-2063): the debunk short laid out exactly as the slide
    book is — each time segment's clip (the range set on the clip timeline, else the automatic one), then that
    segment's cards narrated, in book order; hidden slides are left out. The cards become a report run (no AI: their
    own headline and text) tied to the book, so the scripts, the progress report's numbers and the wizard all work
    from it. Saved as ONE draft for the upload wizard. → {videoId, planId, cards, segments}."""
    import core
    b = db.get_book(book_id)
    if not b:
        raise ReportShortError('No such book.')
    src = b.get('source') or {}
    url = src.get('url') or ''
    rec = db.get_record(src['recordId']) if src.get('recordId') else (db.latest_record(core.video_key(url)) if url else None)
    if not rec:
        raise ReportShortError('This book\'s video has no transcript record yet. Send the link for a debunk (or transcribe it) once first.')
    manifest = b['manifest']
    groups = core._seg_groups(manifest)
    pages = [(i, p) for i, p in enumerate(manifest) if p.get('kind') in BOOK_KINDS and not p.get('hidden') and (p.get('card') or {}).get('title')]
    if not pages:
        raise ReportShortError('This book has no claim or fallacy slides to narrate.')
    strip = lambda t: re.sub(r'<[^>]+>', '', str(t or '')).strip()
    clock = lambda t: f'{int(float(t)) // 60}:{int(float(t)) % 60:02d}' if t is not None else ''
    items, clips, seen = [], {}, set()
    for k, (i, p) in enumerate(pages):
        c = p['card']
        items.append({'headline': strip(c.get('title')), 'text': strip(c.get('body')), 'passage': strip(c.get('passage')),
                      'tag': (c.get('verdict') or ('FALLACY' if p['kind'] == 'fallacy' else p['kind'].upper())),
                      'speaker': c.get('speaker') or '', 't': clock(c.get('t')), 'tEnd': clock(c.get('tEnd')), 'page': i + 1})
        span = core._clip_span(b, i + 1) if groups[i] not in seen else None
        seen.add(groups[i])
        clips[f'0.{k}'] = [[span['t0'], span['t1']]] if span else []
    if not any(clips.values()):
        raise ReportShortError('None of the book\'s slides has a clip in the video.')
    first = next(x for x, cl in clips.items() if cl)
    if first != '0.0':
        clips['0.0'], clips[first] = clips[first], []   # the short opens on a clip
    language = src.get('language') or 'Malayalam'
    rep = {'title': b['title'], 'subtitle': 'From the slide book', 'summary': '', 'sections': [{'title': b['title'], 'items': items}],
           'conclusion': '', 'fromBook': book_id}
    run = db.add_run(rec['vkey'], rec['id'], 'report', f'From slide book {book_id}', 'slide-book', json.dumps(rep, ensure_ascii=False),
                     {'language': language, 'cost': 0}, book_id=book_id)
    ids = '+'.join(f'0.{k}' for k in range(len(items)))
    v, plan, _ = make(run['id'], ids, force=True, lang=language, clips=clips, book=book_id)
    return {'videoId': v['id'], 'planId': plan['id'], 'runId': run['id'], 'cards': len(items), 'segments': len(seen),
            'clips': [cl[0] for cl in clips.values() if cl]}


def debunk(run_id, chat_id=None, lang=None, count=None, ids=None, blur=None, parts=None):
    """A debunk video from the report, as ONE short in `lang` (default the report's own language): the points in
    `ids` when the operator picked them (the Mini App's checklist), else the `count` most ridiculous timed points
    (one-click debunk). Either way in the order they happen. `parts` splits the operator's points into episodes of a
    SERIES — one video each, one title and one thumbnail design for the set (Nishad, 2026-12-03). With `chat_id` the
    rendered file goes to that Telegram chat through StudioMate's bot (`_deliver`). Returns what was picked."""
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'])
    pts = [{'id': f'{si}.{ii}', **it} for si, s in enumerate(rep.get('sections') or [])
           for ii, it in enumerate(s.get('items') or []) if _secs(it.get('t')) is not None]
    if not pts:
        raise ReportShortError('This report has no point with a time in the video.')
    by = {p['id']: p for p in pts}
    parts = [[str(x) for x in part if str(x) in by] for part in (parts or []) if isinstance(part, list)]
    parts = [part for part in parts if part]
    if parts:
        ids = [x for part in parts for x in part]
    if ids:
        picked = [x for x in dict.fromkeys(str(x) for x in ids) if x in by]
        if not picked:
            raise ReportShortError('None of the picked points has a time in the video.')
    else:
        if not count:
            rec = db.get_record(run['record_id'])
            count = 5 if rec and float(rec.get('duration') or 0) > LONG_FORM else 3
        picked = _rank(pts, max(1, min(int(count), MAX_CLIPS, len(pts))), run_id)
    ids = sorted(picked, key=lambda x: _secs(by[x]['t']))
    lang = _lang(run, lang)
    made = []
    # Any number of points go in ONE video, in the order they happen (Nishad, 2026-12-02), unless the operator split them
    # into episodes (2026-12-03): each episode is its own video, its points in the order they happen.
    order = {x: k for k, x in enumerate(ids)}
    parts = [sorted(dict.fromkeys(part), key=order.get) for part in parts] if len(parts) > 1 else [ids]
    # Several shorts from one pick are a SERIES: one title and one thumbnail design with Ep 1, Ep 2… on each (Nishad,
    # 2026-11-30). The title is asked after the pick (series_title); until it is given no thumbnail is drawn.
    series_id = f'{run_id}-{int(time.time())}' if len(parts) > 1 else ''
    for k, part in enumerate(parts, 1):
        v, plan, _ = make(run_id, '+'.join(part), force=True, lang=lang)
        if series_id:
            shorts.save_plan(v['id'], plan['id'], report={**shorts.get_plan(db.get_video(v['id']), plan['id'])['report'],
                                                         'series': {'id': series_id, 'n': k, 'of': len(parts), 'title': ''}})
            plan = shorts.get_plan(db.get_video(v['id']), plan['id'])
        # The chat that asked gets the rendered video. Thumbnails are the wizard's, never drawn here (Nishad, 2026-12-03).
        if chat_id:
            shorts.save_plan(v['id'], plan['id'], report={**shorts.get_plan(db.get_video(v['id']), plan['id'])['report'], 'debunk': {'chatId': int(chat_id)}})
        if blur is not None:
            shorts.save_plan(v['id'], plan['id'], blur=bool(blur))
        made.append({'videoId': v['id'], 'planId': plan['id'], 'count': len(part), 'ids': part, 'lang': lang,
                     'headlines': [_clean(by[x].get('headline')) for x in part]})
    if series_id and chat_id:
        # The chat is asked for the series' one title (three suggestions as buttons, or a typed reply); the Mini App asks
        # too when the pick came from it — whichever answers first titles the episodes.
        try:
            sug = series_titles(run_id, series_id).get('suggestions') or []
        except Exception as e:
            log.info('series title suggestions failed: %s', e)
            sug = []
        import relay
        relay.post_sync({'type': 'slidebook-series', 'chatId': int(chat_id), 'runId': int(run_id), 'seriesId': series_id, 'of': len(parts), 'suggestions': sug})
    return {**made[0], 'shorts': made, 'videos': len(made), 'total': len(ids),
            **({'series': {'id': series_id, 'of': len(parts), 'runId': int(run_id)}} if series_id else {})}


# ── a series: one title, one thumbnail design, Ep 1…N ────────────────────────────────────────────────────────────────

def _series_plans(run_id, series_id):
    out = []
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            if r.get('runId') == int(run_id) and (r.get('series') or {}).get('id') == series_id:
                out.append((v, p))
    return sorted(out, key=lambda vp: vp[1]['report']['series']['n'])


def ep_title(title, n):
    return f'{title} — Ep {n}'


def series_state(run_id, series_id):
    eps = _series_plans(run_id, series_id)
    if not eps:
        raise ReportShortError('No such series.')
    first = eps[0][1]['report']['series']
    return {'id': series_id, 'runId': int(run_id), 'of': first['of'], 'title': first.get('title') or '', 'suggestions': first.get('suggestions') or [],
            'episodes': [{'n': p['report']['series']['n'], 'sid': p['report'].get('sid'), 'videoId': v['id'], 'planId': p['id'],
                          'points': len(p['report'].get('itemIds') or []), 'state': (p.get('queue') or {}).get('state') or ('done' if p.get('renders') else ''),
                          'title': (p['report'].get('package') or {}).get('title') or '',
                          'thumbs': thumb_brief(run_id, p['report']['itemId'], p['report'].get('lang') or p['report'].get('language'))} for v, p in eps]}


def series_titles(run_id, series_id):
    """Three series titles from every point of every episode (one Gemini call), in the report's language."""
    eps = _series_plans(run_id, series_id)
    if not eps:
        raise ReportShortError('No such series.')
    lang = eps[0][1]['report'].get('lang') or eps[0][1]['report'].get('language') or 'English'
    heads = []
    for v, p in eps:
        for x in p['report'].get('itemIds') or []:
            heads.append(_clean(report_item(run_id, x)[2].get('headline')))
    run = db.get_run(int(run_id))
    rep = json.loads(run['result']) if run else {}
    raw = shorts._ask(f'A fact-checking channel (Kaipps Cafe, Nishad Kaippally) is releasing {len(eps)} Shorts, Ep 1 to Ep {len(eps)}, debunking one '
                      f'video: "{rep.get("title") or ""}". Write THREE series titles in {lang} (for Malayalam, the way Kerala viewers talk; English '
                      'names and technical terms in English letters), at most 6 words each, sharp and mocking of the claim, no episode number '
                      '(it is added), no quotes, no emoji. They will be printed on the thumbnails. The points of the series:\n- '
                      + '\n- '.join(h for h in heads if h) + '\nRespond ONLY with JSON {"titles":["...","...","..."]}.', 0.7)
    titles = [' '.join(str(t).split()) for t in (raw.get('titles') or []) if str(t).strip()][:3]
    if not titles:
        raise ReportShortError('Gemini wrote no titles.')
    v, p = eps[0]
    r = shorts.get_plan(db.get_video(v['id']), p['id'])['report']
    shorts.save_plan(v['id'], p['id'], report={**r, 'series': {**r['series'], 'suggestions': titles}})
    return series_state(run_id, series_id)


def make_series(run_id, plan_ids):
    """Existing shorts of one report joined into a series, Ep 1… in the order given (a batch made before series existed)."""
    series_id = f'{run_id}-{int(time.time())}'
    plans = []
    for v in db.list_videos():
        for p in v.get('plans') or []:
            if p['id'] in plan_ids and (p.get('report') or {}).get('runId') == int(run_id):
                plans.append((v, p))
    plans.sort(key=lambda vp: plan_ids.index(vp[1]['id']))
    if len(plans) < 2:
        raise ReportShortError('A series needs at least two shorts of the same report.')
    for k, (v, p) in enumerate(plans, 1):
        r = shorts.get_plan(db.get_video(v['id']), p['id'])['report']
        shorts.save_plan(v['id'], p['id'], report={**r, 'series': {'id': series_id, 'n': k, 'of': len(plans), 'title': ''}})
    return series_state(run_id, series_id)


def stamp_episode(src, n, aspect):
    """The series picture with "Ep n" stamped on it by code (PIL), bottom-right, in a dark rounded badge — no model
    call. → the new file under media/thumbs."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(src).convert('RGB')
    w, h = im.size
    size = int(h * 0.055) if aspect == '9:16' else int(h * 0.085)
    try:
        font = ImageFont.truetype(str(paths.FONTS / f'{HEAD_FONT}.ttf'), size)
    except OSError:
        font = ImageFont.load_default()
    text = f'Ep {n}'
    d = ImageDraw.Draw(im, 'RGBA')
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
    tw, th = x1 - x0, y1 - y0
    pad = int(size * 0.45)
    m = int(h * 0.03)
    box = [w - m - tw - 2 * pad, h - m - th - 2 * pad, w - m, h - m]
    d.rounded_rectangle(box, radius=int(size * 0.35), fill=(0, 0, 0, 190), outline=(255, 210, 31, 255), width=max(2, size // 18))
    d.text((box[0] + pad - x0, box[1] + pad - y0), text, font=font, fill=(255, 255, 255, 255))
    THUMBS.mkdir(parents=True, exist_ok=True)
    out = THUMBS / f'{Path(src).stem}-ep{n}.jpg'
    im.save(out, 'JPEG', quality=92)
    return out


def series_picture(run_id, series_id, path, chat_id=None):
    """Nishad's own picture for the series (sent to the bot as a reply to the series question): kept as the series base;
    when the title is known the episodes are composed from it at once, else they wait for the title."""
    from PIL import Image
    src = Path(path)
    if not src.is_file():
        raise ReportShortError('That picture is not on disk.')
    eps = _series_plans(run_id, series_id)
    if not eps:
        raise ReportShortError('No such series.')
    THUMBS.mkdir(parents=True, exist_ok=True)
    base = THUMBS / f'series-{series_id}-base.jpg'
    Image.open(src).convert('RGB').save(base, 'JPEG', quality=95)
    for v, p in eps:
        r = shorts.get_plan(db.get_video(v['id']), p['id'])['report']
        shorts.save_plan(v['id'], p['id'], report={**r, 'series': {**r['series'], 'picture': f'/media/thumbs/{base.name}'}})
    st = series_state(run_id, series_id)
    if st.get('title'):
        return series_title(run_id, series_id, st['title'], chat_id)
    return st


def thumb_upload(vid, pid, aspect, data, chat_id=None):
    """Nishad's own picture as the short's thumbnail for `aspect` (a base64 image from the app or the desktop), cut to
    the aspect without distortion. For a series episode it is the series' picture for that aspect: every episode gets
    it with "Ep n" stamped on. No model call. → the short's wizard state."""
    import base64
    from PIL import Image
    aspect = _aspect(aspect)
    raw = str(data or '')
    if ',' in raw[:80] and raw[:5] == 'data:':
        raw = raw.split(',', 1)[1]
    try:
        blob = base64.b64decode(raw)
        im = Image.open(io.BytesIO(blob)).convert('RGB')
    except Exception:
        raise ReportShortError('That is not an image file.')
    w, h = (1080, 1920) if aspect == '9:16' else (1920, 1080)
    im = _fit(im, w, h)   # your own picture is never cropped (BUG-2070)
    THUMBS.mkdir(parents=True, exist_ok=True)
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    lang = r.get('lang') or r.get('language')
    ser = r.get('series') or {}
    key = f'own-{ser.get("id") or pid}'
    base = THUMBS / f'{key}-{"v" if aspect == "9:16" else "h"}-{int(time.time())}.jpg'
    im.save(base, 'JPEG', quality=94)
    # Your vertical and your landscape are one SET (BUG-2069): this upload is linked to the OTHER shape the short uses
    # NOW, when that is your own picture too — never to an older leftover upload, which made the studio show an old
    # vertical beside a new landscape as if both had changed (BUG-2077).
    p0 = shorts.get_plan(db.get_video(vid), pid)
    in_use = ((p0.get('report') or {}).get('thumbH' if aspect == '9:16' else 'thumb') or '').split('/')[-1]
    lay = {'aspect': aspect, 'own': True, 'merged': True}
    if in_use.startswith(key + '-') and (THUMBS / in_use).is_file():
        o = in_use[:-4]
        lay['pair'] = in_use
        _save_layers(o, {**_layers(o), 'aspect': '16:9' if aspect == '9:16' else '9:16', 'own': True, 'merged': True, 'pair': base.name})
    _save_layers(base.stem, lay)
    if ser.get('id'):
        title = ser.get('title') or ''
        for v2, p2 in _series_plans(r['runId'], ser['id']):
            r2 = shorts.get_plan(db.get_video(v2['id']), p2['id'])['report']
            n = r2['series']['n']
            out = stamp_episode(base, n, aspect)
            save_thumb(r2['runId'], r2['itemId'], lang, aspect, url=f'/media/thumbs/{out.name}', title=f'{title} Ep {n}'.strip(), prompt='own picture')
            shorts.save_plan(v2['id'], p2['id'], report={**r2, 'series': {**r2['series'], 'own': {**(r2['series'].get('own') or {}), aspect: f'/media/thumbs/{base.name}'}},
                                                          ('thumb' if aspect == '9:16' else 'thumbH'): f'/media/thumbs/{out.name}'})
            if chat_id:
                send_thumb(r2['runId'], r2['itemId'], lang, aspect, chat_id)
    else:
        save_thumb(r['runId'], r['itemId'], lang, aspect, url=f'/media/thumbs/{base.name}', title=(r.get('package') or {}).get('title') or '', prompt='own picture')
        shorts.patch_report(vid, pid, **{('thumb' if aspect == '9:16' else 'thumbH'): f'/media/thumbs/{base.name}'}, thumbAt=time.time())
        try:
            export(vid, pid)
        except Exception as e:
            log.info('project folder thumbnails for %s: %s', pid, e)
        sync_youtube(vid, pid)
        if chat_id:
            send_thumb(r['runId'], r['itemId'], lang, aspect, chat_id)
    return wizard_state(vid, pid)


def _fit(im, w, h):
    """The WHOLE picture in w×h, nothing cut (BUG-2070: an upload a little off 9:16 lost the edge of its title to a
    crop): scaled to fit, centred on a blurred, darkened cover of itself. A picture already in the shape fills it."""
    from PIL import Image, ImageEnhance, ImageFilter
    sw, sh = im.size
    if abs(sw / sh - w / h) < 0.01:
        return im.resize((w, h), Image.LANCZOS)
    back = ImageEnhance.Brightness(_cover(im, w, h).filter(ImageFilter.GaussianBlur(40))).enhance(0.6)
    k = min(w / sw, h / sh)
    fg = im.resize((max(1, round(sw * k)), max(1, round(sh * k))), Image.LANCZOS)
    back.paste(fg, ((w - fg.size[0]) // 2, (h - fg.size[1]) // 2))
    return back


def _cover(im, w, h):
    """The picture cut to w×h without distortion: scaled to cover, then centred."""
    from PIL import Image
    sw, sh = im.size
    k = max(w / sw, h / sh)
    im = im.resize((max(w, round(sw * k)), max(h, round(sh * k))), Image.LANCZOS)
    x, y = (im.size[0] - w) // 2, (im.size[1] - h) // 2
    return im.crop((x, y, x + w, y + h))


def compose_series_base(picture, title, aspect):
    """Nishad's picture, cut to the aspect, with the series title drawn across the top the way the drawn thumbnails
    carry theirs: bold, big, white with a dark shadow, wrapped to the width. → the file under media/thumbs."""
    from PIL import Image, ImageDraw, ImageFont
    w, h = (1080, 1920) if aspect == '9:16' else (1920, 1080)
    im = _cover(Image.open(picture).convert('RGB'), w, h)
    size = int(w * 0.085) if aspect == '9:16' else int(h * 0.095)
    font_file = paths.FONTS / f'{HEAD_FONT}.ttf'
    try:
        font = ImageFont.truetype(str(font_file), size)
    except OSError:
        font = ImageFont.load_default()
    width = int(w * 0.88)
    lines = [' '.join(x for _, x in ln) for ln in _wrap(title.split(), HEAD_FONT, size, width)] or [title]
    d = ImageDraw.Draw(im, 'RGBA')
    lh = int(size * 1.25)
    top = int(h * 0.06)
    # a soft dark band behind the words so they read on any picture
    band_h = lh * len(lines) + int(size * 0.9)
    band = Image.new('RGBA', (w, band_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    for i in range(band_h):
        a = int(150 * (1 - abs((i - band_h / 2) / (band_h / 2)) ** 2))
        bd.line([(0, i), (w, i)], fill=(0, 0, 0, a))
    im.paste(band, (0, max(0, top - int(size * 0.45))), band)
    d = ImageDraw.Draw(im, 'RGBA')
    y = top
    for ln in lines:
        x0, y0, x1, y1 = d.textbbox((0, 0), ln, font=font)
        x = (w - (x1 - x0)) // 2 - x0
        for dx, dy in ((3, 3), (-2, 2), (2, -2), (0, 4)):
            d.text((x + dx, y + dy - y0), ln, font=font, fill=(0, 0, 0, 200))
        d.text((x, y - y0), ln, font=font, fill=(255, 255, 255, 255))
        y += lh
    THUMBS.mkdir(parents=True, exist_ok=True)
    out = THUMBS / f'{Path(picture).stem}-{"v" if aspect == "9:16" else "h"}-{int(time.time())}.jpg'
    im.save(out, 'JPEG', quality=92)
    return out


def series_title(run_id, series_id, title, chat_id=None):
    """The one title of the series: ONE picture per aspect is drawn with the title (two Gemini image calls for the whole
    series, on episode 1), and every episode gets that picture with "Ep n" stamped on by code — Nishad, 2026-11-30:
    "a single image, vertical and horizontal, with only the episode number overlaid; separate thumbnails are expensive
    and useless". Every episode is titled "<title> — Ep n"; the chat gets each picture with the ✏️ button."""
    title = ' '.join(str(title or '').split())
    if not title:
        raise ReportShortError('Give the series a title first.')
    eps = _series_plans(run_id, series_id)
    if not eps:
        raise ReportShortError('No such series.')
    for v, p in eps:
        r = shorts.get_plan(db.get_video(v['id']), p['id'])['report']
        n = r['series']['n']
        shorts.save_plan(v['id'], p['id'], report={**r, 'series': {**r['series'], 'title': title},
                                                    'package': {**(r.get('package') or {}), 'title': ep_title(title, n), 'titles': [ep_title(title, n)]}})
    v1, p1 = eps[0]
    r1 = shorts.get_plan(db.get_video(v1['id']), p1['id'])['report']
    lang = r1.get('lang') or r1.get('language')
    own_each = {a: _media(((r1.get('series') or {}).get('own') or {}).get(a) or '') for a in ASPECTS}
    own = _media((r1.get('series') or {}).get('picture') or '')
    if all(own_each[a] and own_each[a].exists() for a in ASPECTS):
        base = own_each   # uploaded per aspect in the app: used as they are, only "Ep n" goes on
    elif own and own.exists():
        # Nishad's own picture: cut to both aspects with the title drawn on by code — no Gemini at all.
        base = {a: compose_series_base(own, title, a) for a in ASPECTS}
        for a in ASPECTS:
            save_thumb(run_id, r1['itemId'], lang, a, url=f'/media/thumbs/{base[a].name}', title=title, prompt=f"Nishad's picture, title '{title}'")
    else:
        # The series picture, drawn once per aspect on episode 1 (its own entry then holds the base; stamped copies follow).
        wizard_thumbs(v1['id'], p1['id'], title, None, keep_title=ep_title(title, 1))
        base = {a: _media(thumb_brief(run_id, r1['itemId'], lang)[a]['url']) for a in ASPECTS}
    for v, p in eps:
        r = shorts.get_plan(db.get_video(v['id']), p['id'])['report']
        n = r['series']['n']
        for aspect in ASPECTS:
            if not base[aspect] or not base[aspect].exists():
                continue
            try:
                out = stamp_episode(base[aspect], n, aspect)
            except Exception as e:
                log.warning('series %s ep %s %s stamp failed: %s', series_id, n, aspect, e)
                continue
            st1 = thumb_state(run_id, r1['itemId'], lang, aspect)
            save_thumb(run_id, r['itemId'], lang, aspect, url=f'/media/thumbs/{out.name}', title=f'{title} Ep {n}',
                       prompt=st1.get('prompt') or '', picks=st1.get('picks') or None)
            cur = shorts.get_plan(db.get_video(v['id']), p['id'])['report']
            shorts.save_plan(v['id'], p['id'], report={**cur, ('thumb' if aspect == '9:16' else 'thumbH'): f'/media/thumbs/{out.name}'})
            if chat_id:
                send_thumb(run_id, r['itemId'], lang, aspect, chat_id)
    return series_state(run_id, series_id)


def chunks_of(items, size):
    """Consecutive runs of at most `size`: 7 points → 5 + 2; 10 → 5 + 5; 3 → 3."""
    return [items[i:i + size] for i in range(0, len(items), size)] or [[]]


async def _send_voices(vid, pid):
    """Hear the narration before the video: the moment the voice stage is done, each narration goes to the chat that
    asked for the short, as audio, while the render carries on (Nishad, 2026-11-30: a wrong narration is then fixed
    and remade for the cost of one card, not a whole render that was never heard first)."""
    import relay
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    chat = (r.get('debunk') or {}).get('chatId')
    voices = r.get('voices') or []
    if not chat or not voices:
        return
    tag = short_tag(db.get_video(vid), r)
    for n, vo in enumerate(voices, 1):
        f = MEDIA / vo['url'][len('/media/'):] if (vo.get('url') or '').startswith('/media/') else None
        if not f or not f.exists():
            continue
        head = (vo.get('heading') or '').strip() or f'Point {n}'
        await relay.post({'type': 'slidebook-voice-file', 'chatId': chat, 'filePath': str(f),
                          'title': f'{n}/{len(voices)} {head}'[:64],
                          'caption': (f'🎙 Narration {n} of {len(voices)} — {head}\n{tag}\n{vo.get("voiceName") or ""} · {vo.get("dur", 0):.0f} s. '
                                      'The video follows in a few minutes; a wrong line is fixed in the app and remade for one card.')})


async def _deliver(vid, pid, rep, error=''):
    """One-click debunk: the rendered short (its under-50MB Telegram copy) — or why there is none — to the chat that
    asked, as the `slidebook-short-file` event StudioMate's bot already answers for a tap in the Mini App."""
    import relay
    chat = (rep.get('debunk') or {}).get('chatId')
    if not chat:
        return
    ev = {'type': 'slidebook-short-file', 'chatId': chat, 'videoId': vid, 'planId': pid}
    if error:
        await relay.post({**ev, 'error': error})
        return
    p = shorts.get_plan(db.get_video(vid), pid)
    r0 = (p.get('renders') or [None])[0] or {}
    tg = r0.get('tg') or r0.get('url')
    if not tg:
        await relay.post({**ev, 'error': 'the short has no render on disk'})
        return
    title = ((p.get('report') or {}).get('package') or {}).get('title') or p.get('title') or 'Debunk short'
    await relay.post({**ev, 'filePath': str(MEDIA / tg[len('/media/'):]), 'caption': f'🎯 {title}\n{short_tag(db.get_video(vid), p.get("report") or {})}\n{cost_line(vid)}'})


def cost_line(vid):
    """'💰 Gemini 412k tokens ≈ $0.31 · Claude $1.84 — this video so far': everything booked to the video (/api/cost)."""
    v = db.get_video(vid)
    if not v or not v.get('url'):
        return ''
    c = db.cost_for(core.video_key(v['url']))
    g = c['gemini']
    k = lambda n: f'{n / 1000:.0f}k' if n >= 1000 else str(n)
    # ElevenLabs rows sit in the same bucket, billed by character (tin): named apart so the token count stays Gemini's.
    el = {m: b for m, b in g['byModel'].items() if m.startswith('elevenlabs')}
    el_chars, el_usd = sum(b['tin'] for b in el.values()), sum(b['usd'] for b in el.values())
    gem = f"Gemini {k(g['tin'] + g['tout'] - el_chars)} tokens ≈ ${g['usd'] - el_usd:.2f}"
    voice = f" · ElevenLabs {k(el_chars)} chars ≈ ${el_usd:.2f}" if el else ''
    return f"💰 {gem}{voice} · Claude ${c['claude']['usd']:.2f} — this video so far"


def status(run_id):
    out = []
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            if r.get('runId') == int(run_id):
                rr = (p.get('renders') or [None])[0]
                out.append({'sid': r.get('sid'), 'itemId': r.get('itemId'), 'itemIds': r.get('itemIds') or ids_of(r.get('itemId') or ''),
                            'lang': r.get('lang') or r.get('language'), 'videoId': v['id'], 'planId': p['id'],
                            'title': (r.get('package') or {}).get('title') or p['title'],
                            'state': (p.get('queue') or {}).get('state') or ('done' if rr else ''),
                            'error': (p.get('queue') or {}).get('error') or '', 'url': rr['url'] if rr else '',
                            'thumbs': thumb_brief(r['runId'], r.get('itemId') or '+'.join(r.get('itemIds') or []), r.get('lang') or r.get('language')),
                            'series': r.get('series') or None,
                            'youtube': {k: (r.get('publish') or {}).get(k) for k in ('state', 'videoId', 'error')},
                            'instagram': {k: (r.get('instagram') or {}).get(k) for k in ('state', 'permalink', 'error')}})
    return out


# ── Instagram Reels: PUBLIC at once (the one exception to the never-public rule, BUG-2002) ──

CHAPTER_LINE = re.compile(r'^(?:\d+:)?\d{1,2}:\d{2} \S.*\n?', re.M)


def chapters_text(chapters):
    """YouTube chapters from the render's part starts: first at 0:00, each at least 10 s, three or more — else ''."""
    out = []
    for t, name in chapters or []:
        if out and float(t) - out[-1][0] < 10:
            continue
        out.append([0.0 if not out else float(t), ' '.join(str(name).split())[:80]])
    if len(out) < 3:
        return ''
    fmt = lambda t: f'{int(t // 3600)}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}' if t >= 3600 else f'{int(t // 60)}:{int(t % 60):02d}'
    return '\n'.join(f'{fmt(t)} {n}' for t, n in out)


def no_chapters(desc):
    """The description without its chapter lines: the teaser is a cut of the video, its times would point nowhere."""
    return re.sub(r'\n{3,}', '\n\n', CHAPTER_LINE.sub('', desc or '')).strip()


def _caption(r):
    """The Reel's caption: the title, the description, the hashtags — under Instagram's 2,200 characters."""
    pk = r.get('package') or {}
    if not (pk.get('title') or '').strip():
        raise ReportShortError('Choose a title first.')
    tags = [t for t in (pk.get('hashtags') or STANDARD_TAGS)]
    li = _listing(r)
    parts = [li['title'], yt_text(no_chapters(pk.get('description'))), ' '.join(tags), li.get('sourceTag') or '']
    cap = '\n\n'.join(x for x in parts if x)
    return cap if len(cap) <= 2200 else (cap[:2150].rsplit(' ', 1)[0] + ' …')


TEASER_MAX = 172.0     # the teaser's cut of the video; with the end card it stays under the 3:00 of a Reel and a Short
TEASER_END = 5.0       # the closing card that points to the full video (only when the short has no vertical thumbnail)
# The teaser ends on the vertical thumbnail with this said over it, then the outro (Nishad, 2026-12-04).
TEASER_SAY = {'Malayalam': 'ഈ വീഡിയോ പൂർണ്ണരൂപത്തിൽ കാണാൻ description-ലെ link-ൽ അമർത്തൂ.',
              'English': 'To watch the full video, tap the link in the description.'}
TEASER_LIMIT = 179.0   # a Reel and a Short stay under 3:00, end card and outro included
# Said by a woman's voice, slow and sultry (Nishad, 2026-12-04): ElevenLabs "Abrar Sabbah — Attractive and Smooth".
TEASER_VOICE, TEASER_PACE, TEASER_TONE = 'VwC51uc4PUblWEJSPzeo', 'normal', 'sultry'   # normal pace, warm and seductive (style 4)


def _shapes(r):
    """{'vertical': url, 'landscape': url} — the two thumbnails the short uses ('' when there is none)."""
    lang = r.get('lang') or r.get('language')
    return {'vertical': thumb_state(r['runId'], r['itemId'], lang).get('url') or r.get('thumb') or '',
            'landscape': thumb_state(r['runId'], r['itemId'], lang, '16:9').get('url') or r.get('thumbH') or ''}


def upload_thumbs(r):
    """The exact pictures the upload sends — the one place that decides, so the wizard shows what goes up (BUG-2049).
    A full video runs 6–15 minutes (Nishad, 2026-12-04), so the full video on YouTube takes the LANDSCAPE one; the
    teaser (the Instagram Reel and the YouTube Short) takes the vertical one. The other shape stands in when the chosen
    one is missing. Media URLs, '' when there is none."""
    sh = _shapes(r)
    return {'youtube': sh['landscape'] or sh['vertical'], 'teaser': sh['vertical'] or sh['landscape'],
            'instagram': sh['vertical'] or sh['landscape']}


def reviewed_ok(p):
    """Was the newest render watched and passed in the Upload wizard? A Reel is public at once, so nothing — the
    wizard, the Mini App, a script, an agent — posts one before that (Nishad, 2026-12-01, BUG-2048)."""
    rr = (p.get('renders') or [None])[0]
    rv = (p.get('report') or {}).get('reviewed') or {}
    # The pictures count too: a thumbnail changed after the review is something nobody has seen (BUG-2049).
    return (bool(rr) and rv.get('url') == rr.get('url') and float(rv.get('at') or -1) == float(rr.get('at') or 0)
            and rv.get('sends') == upload_thumbs(p.get('report') or {}))


def review(vid, pid, url, at):
    """The operator watched this render in the wizard and passed it. Refused for any render but the newest."""
    p = shorts.get_plan(db.get_video(vid), pid)
    rr = (p.get('renders') or [None])[0]
    if not rr or rr.get('url') != url or float(rr.get('at') or 0) != float(at or -1):
        raise ReportShortError('That is not the newest render — reopen the wizard and watch the current one.')
    r = p.get('report') or {}
    shorts.save_plan(vid, pid, report={**r, 'reviewed': {'url': rr['url'], 'at': rr.get('at') or 0, 'sends': upload_thumbs(r), 'when': time.time()}})
    return {'reviewed': True}


def _post_log(vid, pid, r, label, ok=True, error=''):
    """An upload step in the short's Log tab: sent, each state it reaches, the link when it is up, or why it failed (BUG-2059)."""
    db.log_activity('stage', label, vid=vid, pid=pid, run=r.get('runId'), item=r.get('itemId'), ok=ok, error=(error or '')[:400])


def publish_instagram(vid, pid, confirmed=False):
    """The short to Instagram Reels through StudioMate's Page token. It is public the moment Instagram has processed
    it, so the caller must have asked and must say `confirmed`. A Reel already up or going up is not sent twice."""
    if not confirmed:
        raise ReportShortError('An Instagram Reel is public at once: confirm it first.')
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    if not teaser_state(vid, pid)['reviewed'] and not ((r.get('instagram') or {}).get('state') in ('uploading', 'processing', 'publishing', 'done')):
        raise ReportShortError('Cut the teaser, watch it in the wizard and press “I watched it — looks right” first. '
                               'Instagram gets the teaser only, never the full video (2026-12-03), and nothing goes up unseen.')
    ig = r.get('instagram') or {}
    if ig.get('state') in ('uploading', 'processing', 'publishing') or (ig.get('state') == 'done' and ig.get('mediaId')):
        return instagram_status(vid, pid)
    saved = _teaser_file(r.get('teaser'))
    if not saved:
        raise ReportShortError('Cut the teaser first.')
    # The Reel's cover is the vertical thumbnail (StudioMate serves it to Instagram through the studio tunnel).
    cover = _media(upload_thumbs(r)['instagram'])
    link = _full_link(r)
    lang = r.get('lang') or r.get('language') or 'English'
    caption = (('മുഴുവൻ വീഡിയോ YouTube-ൽ: ' if lang == 'Malayalam' else 'Full video on YouTube: ') + link + '\n\n' + _caption(r))[:2200]
    out = _sm('/api/slidebook/instagram/upload', {'filePath': str(saved), 'caption': caption, 'confirmed': True,
                                                  **({'coverPath': str(cover)} if cover and cover.exists() else {})}, timeout=30)
    shorts.patch_report(vid, pid, instagram={'uploadId': out['uploadId'], 'state': 'uploading', 'at': time.time()})
    _post_log(vid, pid, r, 'Instagram: Reel sent to StudioMate — uploading')
    return instagram_status(vid, pid)


def instagram_status(vid, pid):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    ig = dict(r.get('instagram') or {})
    was = ig.get('state')
    if ig.get('uploadId') and ig.get('state') in ('uploading', 'processing', 'publishing'):
        try:
            got = _sm(f'/api/slidebook/instagram/upload/{ig["uploadId"]}', timeout=15)
            ig.update({k: got.get(k) for k in ('state', 'progress', 'mediaId', 'permalink', 'error', 'note') if got.get(k) is not None})
        except ReportShortError as e:
            ig.update(state='failed', error=str(e))
        shorts.patch_report(vid, pid, instagram=ig)
        if ig.get('state') != was:
            _post_log(vid, pid, r, {'processing': 'Instagram: uploaded, Instagram is processing it', 'publishing': 'Instagram: publishing',
                                    'done': f'Instagram: ✓ posted {ig.get("permalink") or ""}'.strip(), 'failed': 'Instagram: failed'}.get(ig.get('state'), f'Instagram: {ig.get("state")}'),
                      ok=ig.get('state') != 'failed', error=ig.get('error') or '')
    # A posted Reel deleted in the Instagram app: asked at most once a minute, and the post is offered again (BUG-2079),
    # as a short deleted on YouTube already is. "Could not ask" (null) changes nothing.
    elif ig.get('state') == 'done' and ig.get('mediaId') and time.time() - float(ig.get('checkedAt') or 0) > 60:
        try:
            exists = _sm(f'/api/slidebook/instagram/media/{ig["mediaId"]}', timeout=15).get('exists')
        except ReportShortError:
            exists = None
        if exists is False:
            shorts.patch_report(vid, pid, instagram={})
            _post_log(vid, pid, r, f'Instagram: the Reel {ig.get("permalink") or ""} was deleted on Instagram — the post is offered again'.replace('  ', ' '))
            return {}
        ig['checkedAt'] = time.time()
        shorts.patch_report(vid, pid, instagram=ig)
    return ig


# ── the teaser: up to 3:00 of the video, to Instagram as a Reel and to YouTube as a Short (Nishad, 2026-12-03) ──
# A full video runs 6–15 minutes. Instagram never gets the full video and YouTube's Shorts shelf never sees it:
# one teaser file, cut from the reviewed render and ending on a card that points to the full video, serves both.

TEASER_TEXT = {'English': (('Watch the full video', 'on YouTube'), '@kaippscafe'),
               'Malayalam': (('മുഴുവൻ വീഡിയോ', 'YouTube-ൽ കാണൂ'), '@kaippscafe')}


def _teaser_file(t):
    f = _media((t or {}).get('url'))
    return f if f and f.exists() else None


def teaser_state(vid, pid):
    """The teaser as the wizard shows it: its file, whether it was cut from the newest render (`current`), whether it
    was watched (`reviewed`), and both posts."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    t = dict(r.get('teaser') or {})
    rr = (p.get('renders') or [None])[0]
    have = _teaser_file(t)
    current = bool(have and rr and t.get('src') == rr.get('url') and float(t.get('srcAt') or 0) == float(rr.get('at') or 0)
                   and ('thumb' not in t or t['thumb'] in ('', upload_thumbs(r)['teaser'])))
    return {'url': t.get('url') if have else '', 'length': t.get('length') or 0, 'at': t.get('at') or 0, 'current': current,
            'reviewed': current and float(t.get('reviewed') or -1) == float(t.get('at') or 0),
            'youtube': teaser_youtube_status(vid, pid) if (t.get('youtube') or {}).get('uploadId') else {},
            'instagram': r.get('instagram') or {}, 'fullOnYouTube': ((r.get('publish') or {}).get('videoId') or '')}


def teaser_card(lang, w, h, cut):
    """The end card's subtitle file lines: "Watch the full video / on YouTube" and the handle, centred, from `cut` on."""
    line1, line2 = TEASER_TEXT.get(lang, TEASER_TEXT['English'])
    size = round(min(w, h) * 0.072)
    styles = [_style('A', HEAD_FONT, size, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), C('#000000', 120), 1, round(size * 0.08), 0),
              _style('B', HEAD_FONT, round(size * 0.8), C('#FACC15'), C('#FACC15'), C('#000000'), C('#000000', 120), 1, round(size * 0.07), 0)]
    a, b = shorts._ass_time(cut), shorts._ass_time(cut + TEASER_END + 1)
    return _ass_head(styles, (w, h)) + [f'Dialogue: 0,{a},{b},A,,0,0,0,,' + '\\N'.join(shorts._esc(x) for x in line1)
                                       + '\\N\\N{\\rB}' + shorts._esc(line2)]


TEASER_HOOK_MAX, TEASER_REMARK_MAX = 35.0, 30.0   # seconds of the nonsense clip and of the scathing remark
TEASER_PIC_S, TEASER_PICS = 0.7, 8               # the quick cuts: each picture's time, and how many at most
TEASER_WIPE = 0.25                               # each wipe or blend between two of them
TEASER_WIPES = ('wipeleft', 'slideup', 'circleopen', 'radial', 'diagtl', 'pixelize', 'zoomin', 'smoothright', 'hblur',
                'squeezeh', 'wipetr', 'dissolve')


def teaser_plan(p, r, rr):
    """Where the teaser's pieces are in the render (Nishad, 2026-12-04): the most nonsensical clip of the original
    video and the most scathing line of the explanation — one Gemini call picks both — and the pictures of the
    explanation for the quick cuts. → {hook: [a, b], remark: [a, b], pics: [Path]} on the render's clock, or None when
    the render's layout cannot be read (a merged clip, no chapters)."""
    if not rr or rr.get('oneClip') or rr.get('oneClip') is None and False:
        return None
    groups = _groups(p)
    chapters = r.get('chapters') or []
    voices = r.get('voices') or []
    if not chapters or not voices:
        return None
    names = [c[1] for c in chapters]
    score = 1 if names and names[-1] in ('സ്കോർ', 'The score') else 0
    off = len(chapters) - score - len(groups)
    if off not in (0, 1):
        return None
    rec = db.get_record(r['recordId']) or {}
    lines = rec.get('lines') or []
    pts, k = [], 0
    for gi, g in enumerate(groups):
        if g.get('insert'):
            continue
        vo = _voice_of(r, g['itemId'])
        start = float(chapters[off + gi][0])
        clips = sum(sg['range'][1] - sg['range'][0] for sg in g['segments'])
        titled = False   # no silent title break between a contradiction's clips (Nishad, 2026-12-04)
        said = ' '.join(str(ln.get('text') or '') for sg in g['segments'] for ln in lines if sg['range'][0] - 0.5 <= float(ln.get('t') or 0) < sg['range'][1])
        pts.append({'id': g['itemId'], 'start': start, 'clipEnd': start + clips, 'card': start + clips + (TITLE_HOLD if titled else 0),
                    'said': said, 'vo': vo, 'sentences': [x.strip() for x in re.split(r'(?<=[.!?])\s+', vo.get('body') or '') if len(x.split()) >= 4]})
    if not pts:
        return None
    listing = '\n\n'.join(f'POINT {x["id"]}\nTHE SPEAKER SAYS IN THE CLIP: {x["said"][:700]}\nTHE NARRATION, SENTENCE BY SENTENCE:\n'
                          + '\n'.join(f'  [{i}] {t}' for i, t in enumerate(x['sentences'])) for x in pts)
    raw = shorts._ask('You cut a teaser for a debunk video. From the points below pick (1) "hook": the point whose CLIP shows the most '
                      'nonsensical, absurd statement by the speaker, and (2) "remark": the single most scathing, witty sentence of the '
                      'narration (point id and sentence number) — sharp and funny, never abusive. Respond ONLY with JSON '
                      '{"hook":"<point id>","remark":{"id":"<point id>","n":0}}.\n\n' + listing, 0.2)
    raw = raw if isinstance(raw, dict) else {}
    by = {x['id']: x for x in pts}
    hook = by.get(str(raw.get('hook'))) or pts[0]
    rm = raw.get('remark') if isinstance(raw.get('remark'), dict) else {}
    rp = by.get(str(rm.get('id'))) or hook
    sents = rp['sentences']
    n = int(rm.get('n') or 0) if str(rm.get('n') or '0').isdigit() else 0
    sent = sents[min(n, len(sents) - 1)] if sents else ''
    # The sentence on the voice's clock: its first and last words found among the body's timed words.
    bw = body_words(rp['vo'])
    want = [_norm_word(w) for w in sent.split() if _norm_word(w)]
    remark = None
    if want and bw:
        norm = [_norm_word(w.get('w')) for w in bw]
        for i in range(len(norm)):
            if norm[i] and norm[i] == want[0] and norm[i + 1:i + 3] == want[1:3]:
                j = min(len(bw) - 1, i + len(want) - 1)
                a = rp['card'] + LEAD + float(bw[i]['s']) - 0.3
                b = rp['card'] + LEAD + float(bw[j]['e']) + 0.5
                remark = [round(a, 2), round(min(b, a + TEASER_REMARK_MAX), 2)]
                break
    if not remark:
        return None
    hook_span = [round(hook['start'], 2), round(min(hook['clipEnd'], hook['start'] + TEASER_HOOK_MAX), 2)]
    pics = []
    for vo in voices:
        for x in vo.get('pics') or []:
            f = shorts.pic_path(x.get('url') or '')
            if f and f not in pics:
                pics.append(f)
    return {'hook': hook_span, 'remark': remark, 'pics': pics[:TEASER_PICS], 'hookId': hook['id'], 'remarkText': sent}


def make_teaser(vid, pid):
    """Cut the teaser from the newest render: its opening (the first point's clip and its debunk), the sound faded out,
    then the VERTICAL THUMBNAIL with "watch the full video, the link is in the description" said over it, then the
    outro (Nishad, 2026-12-04). The whole stays under 3:00. A short with no vertical thumbnail ends on the old card."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    rr = (p.get('renders') or [None])[0]
    src = _media((rr or {}).get('url'))
    if not src or not src.exists():
        raise ReportShortError('Render the video first: the teaser is cut from it.')
    total = float(rr.get('length') or _seconds(src))
    lang = r.get('lang') or r.get('language') or 'English'
    opts = {**DEFAULTS, **(r.get('opts') or {})}
    thumb_url = upload_thumbs(r)['teaser']
    thumb = _media(thumb_url) if thumb_url else None
    thumb = thumb if thumb and thumb.exists() else None
    outro = asset('outros', opts.get('outro'))
    W, H = shorts._dims(src)
    out = MEDIA / 'shorts' / f'teaser-{pid}-{int(time.time())}.mp4'
    work = shorts.fresh_work(f'teaser-{pid}')
    try:
        if thumb:
            line = TEASER_SAY.get(lang, TEASER_SAY['English'])
            said, _shown, _counts = (tts.malayalam_spoken if lang == 'Malayalam' else tts.english_spoken)(line)
            say = tts.speak(said, TEASER_VOICE, TEASER_PACE, tone=TEASER_TONE) if tts.provider() == 'elevenlabs' else narrate(line, lang, {**defaults(), **(r.get('opts') or {})})
            voice_f = MEDIA / say['url'][len('/media/'):]
            end = round(LEAD + float(say['dur']) + 1.0, 2)
            odur = _seconds(outro) if outro else 0.0
            plan = None
            try:
                plan = teaser_plan(p, r, rr)
            except Exception as e:
                log.warning('teaser plan failed, the opening is used: %s', e)
            ins, g, seq, n = [], [], '', 0
            AU = 'aresample=48000,aformat=channel_layouts=stereo'
            VID = f'scale={W}:{H},setsar=1,fps=30,format=yuv420p'
            if plan:
                # The nonsense clip → the explanation's pictures in quick zooming cuts → the scathing remark.
                (ha, hb), (ra, rb) = plan['hook'], plan['remark']
                ins += ['-ss', f'{ha:.2f}', '-t', f'{hb - ha:.2f}', '-i', str(src)]
                g += [f'[{n}:v]{VID},fade=t=out:st={max(0.0, hb - ha - 0.25):.2f}:d=0.25[v{n}]', f'[{n}:a]{AU},afade=t=out:st={max(0.0, hb - ha - 0.4):.2f}:d=0.4[a{n}]']
                seq += f'[v{n}][a{n}]'; n += 1
                # The quick cuts: each picture zooming in, joined by MTV-style wipes and blends (Nishad, 2026-12-04), a
                # different one each time, over the background music.
                pics_ = plan['pics']
                if pics_:
                    T, D = TEASER_PIC_S + TEASER_WIPE, TEASER_WIPE
                    nf = round(T * 30)
                    first = n
                    for pf in pics_:
                        ins += ['-loop', '1', '-framerate', '30', '-t', f'{T:.2f}', '-i', str(pf)]
                        g.append(f'[{n}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},scale={W * 2}:{H * 2},'
                                 f"zoompan=z='1+0.2*on/{nf}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps=30,setsar=1,format=yuv420p,trim=duration={T:.2f},setpts=PTS-STARTPTS[p{n}]")
                        n += 1
                    cur = f'p{first}'
                    for q in range(1, len(pics_)):
                        nxt = f'x{q}' if q < len(pics_) - 1 else 'mvx'
                        g.append(f'[{cur}][p{first + q}]xfade=transition={TEASER_WIPES[(q - 1) % len(TEASER_WIPES)]}:duration={D:.2f}:offset={q * (T - D):.2f}[{nxt}]')
                        cur = nxt
                    L = len(pics_) * T - (len(pics_) - 1) * D
                    g.append(f'[{cur}]fade=t=in:d=0.15:color=white,fade=t=out:st={max(0.0, L - 0.15):.2f}:d=0.15:color=white[mv]')
                    music = asset('music', opts.get('music'))
                    if music:
                        ins += ['-stream_loop', '-1', '-i', str(music)]
                        g.append(f'[{n}:a]{AU},atrim=duration={L:.2f},afade=t=in:d=0.2,afade=t=out:st={max(0.0, L - 0.3):.2f}:d=0.3[ma]')
                        n += 1
                    else:
                        g.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={L:.2f}[ma]')
                    seq += '[mv][ma]'
                ins += ['-ss', f'{ra:.2f}', '-t', f'{rb - ra:.2f}', '-i', str(src)]
                g += [f'[{n}:v]{VID},fade=t=in:d=0.15[v{n}]', f'[{n}:a]{AU},afade=t=in:d=0.15,afade=t=out:st={max(0.0, rb - ra - 0.3):.2f}:d=0.3[a{n}]']
                seq += f'[v{n}][a{n}]'; n += 1
                cut = (hb - ha) + ((len(pics_) * (TEASER_PIC_S + TEASER_WIPE) - (len(pics_) - 1) * TEASER_WIPE) if pics_ else 0) + (rb - ra)
            else:
                cut = round(min(TEASER_LIMIT - end - odur, max(5.0, total)), 2)
                ins += ['-i', str(src)]
                g += [f'[{n}:v]trim=0:{cut},setpts=PTS-STARTPTS,{VID}[v{n}]',
                      f'[{n}:a]atrim=0:{cut},asetpts=PTS-STARTPTS,afade=t=out:st={max(0.0, cut - 1.5)}:d=1.5,{AU}[a{n}]']
                seq += f'[v{n}][a{n}]'; n += 1
            ins += ['-loop', '1', '-framerate', '30', '-t', f'{end:.2f}', '-i', str(thumb), '-i', str(voice_f)]
            g += [f'[{n}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,format=yuv420p,trim=duration={end:.2f},fade=t=in:d=0.4[t]',
                  f'[{n + 1}:a]{AU},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={end:.2f},atrim=duration={end:.2f}[ta]']
            seq += '[t][ta]'; n += 2
            if outro:
                ins += ['-i', str(outro)]
                oi = n; n += 1
                g.append(f'[{oi}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,fade=t=in:d=0.3[o]')
                g.append(f'[{oi}:a]{AU},apad=whole_dur={odur:.2f},atrim=duration={odur:.2f}[oa]' if _has_audio(outro)
                         else f'anullsrc=r=48000:cl=stereo,atrim=duration={odur:.2f}[oa]')
                seq += '[o][oa]'
            g.append(f'{seq}concat=n={seq.count("[") // 2}:v=1:a=1[v][au]')
            length = cut + end + odur
        else:
            cut = round(min(TEASER_MAX, max(5.0, total)), 2)
            f = shorts._font_file(HEAD_FONT)
            if f:
                shutil.copy2(f, work / f.name)
            (work / 'end.ass').write_text('\n'.join(teaser_card(lang, W, H, cut)) + '\n', encoding='utf-8')
            ins = ['-i', str(src)]
            g = [f"[0:v]trim=0:{cut},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={TEASER_END},split[a][b]",
                 f"[b]boxblur=24:2,eq=brightness=-0.3[bb];[a][bb]overlay=enable='gte(t,{cut})'[o]",
                 "[o]ass=filename=end.ass:fontsdir=.:shaping=complex[v]",
                 f"[0:a]atrim=0:{cut},asetpts=PTS-STARTPTS,afade=t=out:st={max(0.0, cut - 1.5)}:d=1.5,apad=pad_dur={TEASER_END}[au]"]
            length = cut + TEASER_END
        (work / 'graph.txt').write_text(';'.join(g), encoding='utf-8')
        done = paths_run([tool('ffmpeg'), '-y', '-v', 'error', *ins, '-/filter_complex', 'graph.txt', '-map', '[v]', '-map', '[au]',
                          '-t', f'{length:.2f}', *venc(20), '-pix_fmt', 'yuv420p',
                          '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', str(out)],
                         capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
        if done.returncode or not out.is_file():
            raise ReportShortError(f'The teaser could not be cut: {(done.stderr or b"").decode(errors="replace").strip()[-300:]}')
    finally:
        shutil.rmtree(work, ignore_errors=True)
    old = _teaser_file(r.get('teaser'))
    t = {'url': f'/media/shorts/{out.name}', 'length': round(length, 2), 'at': time.time(),
         'src': rr['url'], 'srcAt': rr.get('at') or 0, 'thumb': thumb_url if thumb else ''}
    shorts.patch_report(vid, pid, teaser=t)
    if old and old != out:
        old.unlink(missing_ok=True)
    _post_log(vid, pid, r, f'Teaser cut: {t["length"]:.0f} s from the newest render' + (', ending on the vertical thumbnail and the outro' if thumb else ''))
    return teaser_state(vid, pid)


def review_teaser(vid, pid, at):
    """The operator watched this teaser and passed it. Nothing goes to Instagram before that (BUG-2048)."""
    r = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
    t = r.get('teaser') or {}
    if not _teaser_file(t) or float(t.get('at') or 0) != float(at or -1):
        raise ReportShortError('That is not the current teaser — cut it again and watch it.')
    shorts.patch_report(vid, pid, teaser={**t, 'reviewed': t['at']})
    return teaser_state(vid, pid)


def _full_link(r):
    vid = (r.get('publish') or {}).get('videoId')
    if not vid or (r.get('publish') or {}).get('state') != 'done':
        raise ReportShortError('Upload the full video to YouTube first: the teaser points to it.')
    return f'https://youtu.be/{vid}'


def publish_teaser_youtube(vid, pid):
    """The teaser to YouTube as a Short — Private, like every upload — its description opening with the full video's link."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    t = r.get('teaser') or {}
    f = _teaser_file(t)
    if not f or not teaser_state(vid, pid)['current']:
        raise ReportShortError('Cut the teaser from the newest render first.')
    if (t.get('youtube') or {}).get('state') in ('uploading', 'verifying', 'done'):
        return teaser_state(vid, pid)
    link = _full_link(r)
    meta = _listing(r)
    lang = r.get('lang') or r.get('language') or 'English'
    lead = ('▶ മുഴുവൻ വീഡിയോ: ' if lang == 'Malayalam' else '▶ Full video: ') + link
    thumb = _media(upload_thumbs(r)['teaser'])
    out = _sm('/api/slidebook/youtube/upload', {
        'filePath': str(f), 'title': meta['title'], 'description': yt_text(f'{lead}\n\n{no_chapters(meta["description"])} #Shorts', 5000),
        'tags': meta['tags'] + ['Shorts'], 'thumbnailPath': str(thumb) if thumb and thumb.exists() else None,
        'privacy': 'private', 'publishAt': None, 'confirmed': True}, timeout=30)
    shorts.patch_report(vid, pid, teaser={**t, 'youtube': {'uploadId': out['uploadId'], 'state': 'uploading', 'at': time.time()}})
    _post_log(vid, pid, r, 'Teaser Short: sent to StudioMate — uploading (private)')
    return teaser_state(vid, pid)


def teaser_youtube_status(vid, pid):
    r = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
    t = r.get('teaser') or {}
    yt = dict(t.get('youtube') or {})
    if yt.get('uploadId') and yt.get('state') in ('uploading', 'verifying'):
        was = yt.get('state')
        try:
            got = _sm(f'/api/slidebook/youtube/upload/{yt["uploadId"]}', timeout=15)
            yt.update({k: got.get(k) for k in ('state', 'progress', 'videoId', 'error') if got.get(k) is not None})
        except ReportShortError as e:
            yt.update(state='failed', error=str(e))
        shorts.patch_report(vid, pid, teaser={**t, 'youtube': yt})
        if yt.get('state') != was:
            _post_log(vid, pid, r, {'done': f'Teaser Short: ✓ up — https://youtu.be/{yt.get("videoId") or ""}',
                                    'failed': 'Teaser Short: failed'}.get(yt.get('state'), f'Teaser Short: {yt.get("state")}'),
                      ok=yt.get('state') != 'failed', error=yt.get('error') or '')
    if yt.get('videoId'):
        yt['url'] = f'https://youtu.be/{yt["videoId"]}'
    return yt


# ── species pictures (BUG-2013) ───────────────────────────────────────────────
# Whatever a narration names that can be shown — an organism, a place, a landmark, a person, an object, an event — is
# shown while it is said: Gemini lists the mentions (the first word as written, and the English Wikipedia title), the
# article's lead picture is fetched once into media/pics, and the card shows it FULL SCREEN, vertical (Nishad,
# 2026-12-02: "rich with maps, full screen (vertical) images sourced from wikipedia"). Countries are the map's.

PIC_HOLD = 3.5
PIC_PX = 1600
WIKI_UA = 'SlideBook/0.1 (studio tool; local)'
WIKI_RETRY = 7 * 86400


def _norm_word(w):
    return re.sub(r'[^\w\u0d00-\u0d7f]+', '', str(w)).lower()


def body_words(vo):
    """The timed words of the card's BODY: the voice reads the heading first, and a picture whose word is also in the
    heading was shown while the title was read (Nishad, 2026-12-04: pictures only after the body starts)."""
    w = vo.get('words') or []
    n = vo['nHeading'] if isinstance(vo.get('nHeading'), int) else len((vo.get('heading') or '').split())
    return w[n:] if n < len(w) else w


def mention_time(words, mention):
    """When the first word of `mention` is spoken, from the card's timed words (None when it is not found). A Malayalam
    word is matched by its stem: the mention copies the text's own ending, the word list carries the same word."""
    head = _norm_word((mention or '').split()[0]) if (mention or '').split() else ''
    if not head:
        return None
    for w in words or []:
        n = _norm_word(w.get('w'))
        if n and (n.startswith(head) or (head.startswith(n) and len(n) >= 4)):
            return float(w['s'])
    return None


def wiki_picture(title):
    """The lead picture of the English Wikipedia article `title`, fetched once into media/pics (900 px, JPEG) →
    {url, title} or None. A miss is remembered for a week. A disambiguation or a missing page is resolved by search."""
    import requests
    from PIL import Image
    from urllib.parse import quote
    key = re.sub(r'\s+', '_', str(title).strip())
    cache = db.get_setting('wikiPics') or {}
    hit = cache.get(key)
    if hit:
        if hit.get('url') and hit.get('px') == PIC_PX and shorts.pic_path(hit['url']):
            return hit
        if not hit.get('url') and time.time() - float(hit.get('at') or 0) < WIKI_RETRY:
            return None
    hdr = {'User-Agent': WIKI_UA}
    found = {'url': None, 'at': time.time()}
    try:
        def summary(t):
            r = requests.get(f'https://en.wikipedia.org/api/rest_v1/page/summary/{quote(t)}', headers=hdr, timeout=20)
            return r.json() if r.status_code == 200 else {}
        j = summary(key)
        if not j or j.get('type') == 'disambiguation' or not (j.get('thumbnail') or {}).get('source'):
            r = requests.get('https://en.wikipedia.org/w/api.php', headers=hdr, timeout=20,
                             params={'action': 'query', 'list': 'search', 'srsearch': title, 'srlimit': 3, 'format': 'json'})
            for h in (r.json().get('query') or {}).get('search') or []:
                j = summary(h['title'].replace(' ', '_'))
                if (j.get('thumbnail') or {}).get('source') and j.get('type') != 'disambiguation':
                    break
        src = (j.get('thumbnail') or {}).get('source')
        if src:
            # A resized thumbnail URL made by hand is refused (400) for outside clients since 2025; the pageimages API
            # hands out a PIC_PX one itself. The summary's own 330 px thumbnail is the fallback.
            try:
                pi = requests.get('https://en.wikipedia.org/w/api.php', headers=hdr, timeout=20,
                                  params={'action': 'query', 'prop': 'pageimages', 'pithumbsize': PIC_PX, 'titles': j.get('title') or title,
                                          'format': 'json', 'redirects': 1}).json()
                big = next((((pg.get('thumbnail') or {}).get('source')) for pg in (pi.get('query') or {}).get('pages', {}).values()), None)
            except Exception:
                big = None
            data = requests.get(big or src, headers=hdr, timeout=60).content
            im = Image.open(io.BytesIO(data)).convert('RGB')
            im.thumbnail((PIC_PX, PIC_PX))
            shorts.PICS.mkdir(parents=True, exist_ok=True)
            f = shorts.PICS / f'wiki-{hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]}-{PIC_PX}.jpg'
            im.save(f, 'JPEG', quality=90)
            found = {'url': f'/media/pics/{f.name}', 'title': j.get('title') or title, 'at': time.time(), 'px': PIC_PX}
    except Exception as e:
        log.info('wikipedia picture for %r failed: %s', title, e)
    cache[key] = found
    db.set_setting('wikiPics', cache)
    return found if found.get('url') else None


def _pic_ratio(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.width / max(1, im.height)


def place_pic(vo, mention):
    """(from, to) on the card's clock for a picture shown when `mention` is said, or None when the word is not spoken."""
    at = mention_time(body_words(vo), mention)
    if at is None:
        return None
    a = round(at + LEAD, 3)
    b = round(min(a + PIC_HOLD, float(vo.get('dur') or 0) + LEAD), 3)
    return (a, b) if b - a >= 0.8 else None


def _countries_in(text):
    import maps
    try:
        return maps.detect(text or '')
    except Exception as e:
        log.info('country detection failed: %s', e)
        return []


def map_on(r, iid):
    """A point's map tour is OFF unless the operator switches it on (Nishad, 2026-12-04, BUG-2169: a zoom to every named
    country told the viewer nothing; a map must carry information — see the data map card). A point switched on or off
    by hand keeps that."""
    return bool((r.get('maps') or {}).get(iid, False))


def set_point_map(vid, pid, iid, on):
    """The point's map tour on or off (the Audio step's Show map). Takes effect at the next remake."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    if iid not in (r.get('itemIds') or [r['itemId']]):
        raise ReportShortError('That point is not in this short.')
    shorts.patch_report(vid, pid, maps={**(r.get('maps') or {}), iid: bool(on)})
    return audio_state(vid, pid)


def card_map(vo):
    """The map tour of one card (BUG-2090): the countries its narration names, each zoomed to at the second it is
    SAID. → {'url', 'from', 'to', 'countries'} on the card's clock, or None when no country is spoken."""
    import maps
    words = vo.get('words') or []
    cs = maps.detect(' '.join(w['w'] for w in words))
    stops = []
    for c in cs:
        at = mention_time(words, c['word'].split()[0])
        if at is not None:
            stops.append((c['iso'], c['name'], float(at)))
    if not stops:
        return None
    stops.sort(key=lambda x: x[2])
    a = max(0.0, stops[0][2] - 0.6)                         # the region shows a moment before the first name
    b = min(float(vo.get('dur') or 0), stops[-1][2] + 2.4)   # and the last country holds a little after it
    f = maps.tour([(iso, t - a) for iso, _, t in stops], [iso for iso, _, _ in stops], max(1.0, b - a))
    if not f:
        return None
    return {'url': f'/media/maps/{f.name}', 'from': round(a + LEAD, 3), 'to': round(b + LEAD, 3), 'countries': [n for _, n, _ in stops]}


# ── the queue stages ──────────────────────────────────────────────────────────

def _stage_voice(v, pid, progress):
    p = shorts.get_plan(v, pid)
    r = p['report']
    ids = r.get('itemIds') or [r['itemId']]
    progress('Looking up the studies it quotes')
    refs = references(v['id'], pid)
    # The scene plan first (BUG-2117): its intensity sets each point's tone before the voices are made.
    progress('Planning the visuals of each scene')
    scenes.plan(v['id'], pid)
    p = shorts.get_plan(db.get_video(v['id']), pid)
    r = p['report']
    # The progress report, when it is on and the video has a book, carries the closing line instead of the last point.
    srows = score_rows(r) if score_on(r, bool(p.get('renders'))) else []
    voices = []
    words = narration_words(p, r.get('lang') or r.get('language'))
    old = [vo.get('url') for vo in r.get('voices') or []]
    for n, x in enumerate(ids, 1):
        tag = f'Voice-over {n} of {len(ids)}' if len(ids) > 1 else 'Voice-over'
        progress(f'{tag}…')
        voices.append(point_voice(r, x, refs, srows, words))
        # Said as it happened (2026-12-04: "Writing the voice-over" was logged for voices that were only reused).
        progress(f'{tag}: reused, its text is unchanged' if voices[-1].get('url') in old else f'{tag}: made new')
    sv = None
    if srows:
        was = (r.get('scoreVoice') or {}).get('url')
        sv = score_voice(r, srows, {**defaults(), **(r.get('opts') or {})})
        progress('Progress report: reused' if sv.get('url') == was else 'Progress report: voiced new')
    # The voices may have rewritten the scripts to length: the plan follows the text as it is read, then every visual is found.
    scenes.resolve_all(v['id'], pid, progress)
    r = shorts.get_plan(db.get_video(v['id']), pid)['report']
    for x, vo in zip(ids, voices):
        point_pictures(r, x, vo)
    # Re-read before saving: this stage runs for minutes, and a series title, a package or a thumbnail saved meanwhile
    # must not be thrown away by a stale copy of the report (it happened to the series suggestions, 2026-12-01).
    cur = shorts.get_plan(db.get_video(v['id']), pid)['report']
    shorts.save_plan(v['id'], pid, report={**cur, 'voice': voices[0], 'voices': voices, 'plug': PLUG_V, 'plugText': plug_line(cur.get('lang') or cur.get('language')),
                                           'scoreVoice': sv, 'scoreFor': score_on(r, bool(p.get('renders')))})


def point_voice(r, x, refs, srows, words):
    """One point's voice-over exactly as the render makes it: the studies line and the closing line on the last point."""
    ids = r.get('itemIds') or [r['itemId']]
    last = x == ids[-1]
    return voice(r['runId'], x, voice_opts(r, x), r.get('lang') or r.get('language'), closing=bool(refs) and last,
                 plug=last and not srows, words=words, others=others_of(r, x))


def point_pictures(r, x, vo):
    """The pictures, the study or chart clip and the map tour on one point's card, written onto its voice-over: the
    pictures picked by hand, then the scene plan's visual (BUG-2117)."""
    vo['pics'], vo['clips'] = scenes.attach(scenes.scene_of(r, x), vo, (r.get('addPics') or {}).get(x) or [])
    vo['mapOn'] = map_on(r, x)
    vo['map'] = card_map(vo) if vo['mapOn'] else None   # the Audio step's Show map (BUG-2090)
    return vo


def voice_opts(r, iid):
    """The settings one point is voiced with — the ONE place both the render and the Audio step's Sample get them, so a
    sampled file is the file the render reuses: today's Settings, then the point's own tone if the operator chose one,
    else the tone the scene plan gave it from its intensity (BUG-2115)."""
    tone = (r.get('tones') or {}).get(iid) or (r.get('autoTones') or {}).get(iid)
    # "Keep this video's voice settings" (GAP-19): the settings it was made with win over a later change in Settings.
    base = {**defaults(), **(r.get('opts') or {})} if r.get('keepSettings') else {**(r.get('opts') or {}), **defaults()}
    take = (r.get('titleTakes') or {}).get(iid)
    return {**base, **({'tone': tone} if tone else {}), **({'titleTake': take} if take else {})}


def redo_titles(vid, pid, ids=None):
    """The points' titles voiced again, each a new Gemini take under a new name (Nishad, 2026-12-04: some titles were
    read wrong); the body voices and every other point are reused, and the next render rebuilds only these cards."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    all_ = r.get('itemIds') or [r['itemId']]
    ids = [x for x in (ids or all_) if x in all_]
    takes = dict(r.get('titleTakes') or {})
    for iid in ids:
        takes[iid] = int(takes.get(iid) or 0) + 1
    shorts.patch_report(vid, pid, titleTakes=takes)
    for iid in ids:
        sample_voice(vid, pid, iid)
    return audio_state(vid, pid)


def _cached(lst, rng):
    return next((x for x in lst or [] if x.get('range') == rng), None)


def pins(vid):
    """The faces the operator picked to follow in this video: [{t, x, y}], t in the video's seconds."""
    return db.get_setting(f'facePins:{vid}') or []


def _seg_pins(vid, rng):
    return [[round(q['t'] - rng[0], 3), q['x'], q['y']] for q in pins(vid) if rng[0] <= q['t'] <= rng[1]]


def set_pins(vid, rng, new):
    """Replaces the picks inside one clip's range with `new`."""
    keep = [q for q in pins(vid) if not (rng[0] <= q['t'] <= rng[1])]
    add = [{'t': round(float(q['t']), 3), 'x': float(q['x']), 'y': float(q['y'])} for q in new if rng[0] <= float(q['t']) <= rng[1]]
    db.set_setting(f'facePins:{vid}', sorted(keep + add, key=lambda q: q['t']))
    # The first pin also marks where this clip's speaker sits, for every other clip of the video.
    if add:
        for p in db.get_video(vid).get('plans') or []:
            for g in _groups(p) if p.get('report') else []:
                if any(sg.get('range') == list(rng) for sg in g.get('segments') or []):
                    set_speaker_seat(vid, g.get('speaker') or '', add[0]['x'])
    return _seg_pins(vid, rng)


def framing(run_id, iid, lang=None):
    """The clips a short of this point (or "+"-joined points) would play, each with the faces picked in it, so the
    operator can choose who the crop follows before or after it is made."""
    ids = ids_of(iid)
    found = [report_item(run_id, x) for x in ids]
    run = found[0][0]
    v, rec = video_for(run)
    opts = defaults()
    duration = v['duration'] or rec.get('duration') or 0
    budget = MAX_CLIP_TIME if len(ids) == 1 else MULTI_CLIP_TIME
    segs = [sg for _, _, it in found for sg in segments(run, it, rec, opts, duration, budget)]
    _, made = find_plan(run_id, '+'.join(sequence_of(iid)), _lang(run, lang))
    return {'videoId': v['id'], 'made': bool(made), 'ready': v['status'] == 'ready',
            'segments': [{'range': sg['range'], 'at': sg.get('at'), 'pins': [{'t': round(t + sg['range'][0], 3), 'x': x, 'y': y}
                                                                            for t, x, y in _seg_pins(v['id'], sg['range'])]} for sg in segs]}


def faces_at(vid, t):
    v = db.get_video(int(vid))
    if not v or v['status'] != 'ready':
        raise ReportShortError('The video is not downloaded yet.')
    src = videos._file(v)
    vw, vh = shorts._dims(src)
    jpg = MEDIA / 'frames' / f'faces-{v["id"]}-{int(round(float(t) * 10))}.jpg'
    jpg.parent.mkdir(parents=True, exist_ok=True)
    found = facetrack.faces(src, float(t), vw, vh, jpg)
    return {'url': f'/media/frames/{jpg.name}', 'faces': found}


# Where each speaker sits in a video's two-shots (x, a fraction of the frame): set by a face pin on any of that
# speaker's clips, and then used for every clip of that video, so the listener is never framed instead.

def speaker_seat(vid, speaker):
    return (db.get_setting('speakerSeats') or {}).get(f'{vid}|{(speaker or "").strip().lower()}')


def set_speaker_seat(vid, speaker, x):
    seats = db.get_setting('speakerSeats') or {}
    seats[f'{vid}|{(speaker or "").strip().lower()}'] = round(float(x), 3)
    db.set_setting('speakerSeats', seats)


def _stage_framing(v, pid, progress, only=None):
    """`only`: just these clip ranges (a point's preview); the other clips keep what they had."""
    p = shorts.get_plan(v, pid)
    track = p['report'].get('opts', {}).get('track', True)
    src = videos._file(v)
    vw, vh = shorts._dims(src)
    out = [x for x in p.get('tracks') or [] if x.get('range') not in only] if only is not None else []
    for g in (g for g in _groups(p) if not g.get('insert')):
        seat = speaker_seat(v['id'], g.get('speaker') or '')
        for sg in g['segments']:
            rng = sg['range']
            if only is not None and rng not in only:
                continue
            sp = _seg_pins(v['id'], rng)
            have = _cached(p.get('tracks'), rng)
            if have and have.get('v') == facetrack.TRACK_V and have.get('seat') == seat and (have.get('pins') or []) == sp and (have.get('path') or not (track or sp)):
                out.append(have)
                continue
            path = []
            if track or sp:
                progress('Following the face you picked' if sp else 'Finding the speaker')
                path = facetrack.track(src, rng[0], rng[1] - rng[0], vw, vh, sp, None if sp else seat)
            out.append({'range': rng, 'path': path, 'pins': sp, 'noFace': not path, 'v': facetrack.TRACK_V, 'seat': seat})
    shorts.save_plan(v['id'], pid, tracks=out)


def _clip_lines(v, pid, rng):
    work = shorts.fresh_work(f'rsubs-{v["id"]}-{pid}')
    try:
        clip = work / 'clip.m4a'
        paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{rng[0]:.3f}', '-t', f'{rng[1] - rng[0]:.3f}', '-i', str(videos._file(v)),
                        '-vn', '-ac', '1', '-c:a', 'aac', '-b:a', '96k', str(clip)], check=True, capture_output=True, creationflags=NO_WINDOW)
        lang = (shorts.get_plan(v, pid).get('report') or {}).get('lang') or (shorts.get_plan(v, pid).get('report') or {}).get('language')
        tr = analysis.gemini_transcribe(clip, language=lang)
        lines = [{'t': round(float(l['t']) + rng[0], 3), 'd': l.get('d'), 'text': l['text']} for l in tr.get('lines') or [] if l.get('text')]
        # A word still written in Tamil or another Indian script is put into Malayalam before it can be burned in (BUG-2151).
        if lang == 'Malayalam' and any(NOT_ML_EN.search(l['text']) for l in lines):
            for l, t in zip(lines, malayalam_only(*[l['text'] for l in lines])):
                l['text'] = t
            # Still not Malayalam/English after the repair: heard once more before it can be burned in.
            if any(NOT_ML_EN.search(l['text']) for l in lines):
                again = analysis.gemini_transcribe(clip, language=lang)
                lines = [{'t': round(float(l['t']) + rng[0], 3), 'd': l.get('d'), 'text': l['text']} for l in again.get('lines') or [] if l.get('text')] or lines
        return lines, ''
    except Exception as e:
        log.info('clip transcript failed for video %s short %s: %s', v['id'], pid, e)
        return [], str(e)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _stage_subs(v, pid, progress, only=None):
    """Each clip's own transcript for its subtitles: the record's lines can drift or skip a stretch of speech, a fresh
    listen to just these seconds does not. Falls back to the record's lines if Gemini fails."""
    p = shorts.get_plan(v, pid)
    out = [x for x in p.get('clipSubsList') or [] if x.get('range') not in only] if only is not None else []
    # The clips as they are played: a merged clip (BUG-2153) is transcribed as one, then cut tight.
    for sg in [sg for g in _groups(p) if not g.get('insert') for sg in g['segments']]:
        if only is not None and sg['range'] not in only:
            continue
        have = _cached(p.get('clipSubsList'), sg['range'])
        # A kept transcript with a line in Tamil or another script (made before the language was given, BUG-2151) is
        # never reused: the clip is heard again in its own language.
        if have and any(NOT_ML_EN.search(l.get('text') or '') for l in have.get('lines') or []):
            have = None
        if have and (not sg.get('merged') or 'keep' in have):
            out.append(have)
            continue
        if have:
            lines, err = have.get('lines') or [], have.get('error') or ''
        else:
            progress('Transcribing the clip for its subtitles')
            lines, err = _clip_lines(v, pid, sg['range'])
        row = {'range': sg['range'], 'lines': lines, 'error': err}
        if sg.get('merged') and lines:
            progress('Cutting the merged clip tight (fillers and pauses out)')
            row['keep'] = _tight_keep(lines, sg['range'])
        out.append(row)
    shorts.save_plan(v['id'], pid, clipSubsList=out)


TIGHT_PAD, TIGHT_GAP = 0.12, 0.3


def _tight_keep(lines, rng):
    """The stretches of a merged clip worth keeping (Nishad, 2026-12-04: "edit it tight, remove fillers"): every caption
    line but those Gemini calls a filler, a false start said again, or an aside; the pauses between lines cut down to
    TIGHT_GAP. → [[start, end], …] in the source's seconds, or [] to play the clip whole."""
    try:
        got = shorts._ask('These are the caption lines of one clip of a speaker, in order. List the numbers of the lines to CUT: '
                          'fillers (um, uh, ah, hesitation words), false starts the speaker then says again, and asides not meant for '
                          'the audience. Keep everything with meaning. Respond ONLY with JSON {"cut":[<line numbers>]}.\n\n'
                          + '\n'.join(f'{i}: {l.get("text") or ""}' for i, l in enumerate(lines)), 0.0)
        cut = {int(x) for x in (got.get('cut') or []) if str(x).lstrip('-').isdigit()}
    except Exception as e:
        log.info('tight cut failed, the clip plays whole: %s', e)
        return []
    spans = []
    for i, l in enumerate(lines):
        if i in cut:
            continue
        t = float(l.get('t') or 0)
        end = t + float(l['d']) if l.get('d') else (float(lines[i + 1]['t']) if i + 1 < len(lines) else rng[1])
        a, b = max(rng[0], t - TIGHT_PAD), min(rng[1], end + TIGHT_PAD)
        if b - a < 0.2:
            continue
        if spans and a - spans[-1][1] <= TIGHT_GAP:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([round(a, 3), round(b, 3)])
    kept = sum(b - a for a, b in spans)
    return spans if spans and kept < (rng[1] - rng[0]) - 0.5 else []


async def work(vid, pid):
    """One report short through its stages: [pictures, debunk only] → STAGES → done → Telegram copy → delivery
    (or failed, with the stage and the reason). Abort is checked between and inside stages."""
    v = db.get_video(vid)
    rep = shorts.get_plan(v, pid).get('report') or {}
    if v['status'] != 'ready':
        if v['status'] == 'failed':
            shorts.set_queue(vid, pid, 'failed', f'The video download failed: {v["error"]}')
            await _deliver(vid, pid, rep, error=f'the video download failed: {v["error"]}')
        else:
            await asyncio.sleep(3)
        await videos.publish(vid)
        return
    key = (vid, pid)
    log = lambda kind, label, ok=True, error='': db.log_activity(kind, label, vid=vid, pid=pid, run=rep.get('runId'), item=rep.get('itemId'), ok=ok, error=error)
    last = ['']

    def step(t):
        if t != last[0]:
            last[0] = t
            log('step', t)

    def abortable(fn):
        # Each progress report is also a point where an Abort takes effect; the ffmpeg running now is killed by abort().
        return lambda v, pid_, progress: paths.scoped(key, fn, v, pid_, lambda t: (paths.check_abort(), step(t), progress(t)))

    # A job a restart cut off picks up at its stage (BUG-2149); a Render press has no `resume` and starts at the top.
    q0 = shorts.get_plan(db.get_video(vid), pid).get('queue') or {}
    names = [s for s, _, _ in STAGES]
    at = names.index(q0['resume']) if q0.get('resume') in names else 0
    if q0.get('resume'):
        shorts.save_plan(vid, pid, queue={k: x for k, x in q0.items() if k != 'resume'})
    log('stage', f'Resumed at {shorts.LABELS[STAGES[at][1]]}' if at else 'Started')
    t0 = time.time()

    for state, kind, fn in STAGES[at:]:
        if key in paths.aborted:
            break
        shorts.set_queue(vid, pid, state)
        err = await shorts.run(db.get_video(vid), kind, abortable(fn), pid)
        if key in paths.aborted:
            break
        if err:
            log('stage', shorts.LABELS[kind], ok=False, error=err)
            shorts.set_queue(vid, pid, 'failed', f'{shorts.LABELS[kind]}: {err}')
            await _deliver(vid, pid, rep, error=f'{shorts.LABELS[kind]}: {err}')
            await videos.publish(vid)
            return
        if state == 'voice':
            await _send_voices(vid, pid)
    if key in paths.aborted:
        paths.aborted.discard(key)
        log('stage', 'Aborted by you', ok=False)
        shorts.set_queue(vid, pid, 'failed', 'Aborted by you')
        await videos.publish(vid)
        return
    log('stage', 'Rendered')
    # Every render keeps what it cost, and what the whole video had cost by then (Nishad, 2026-12-04).
    try:
        p_ = shorts.get_plan(db.get_video(vid), pid)
        rs_ = p_.get('renders') or []
        if rs_:
            vkey = core.video_key(db.get_video(vid)['url'])
            rs_[0] = {**rs_[0], 'usd': db.cost_since(vid, pid, t0), 'videoUsd': db.cost_breakdown(vkey)['total']}
            shorts.save_plan(vid, pid, renders=rs_)
            log('step', f'This render cost ${rs_[0]["usd"]:.3f} of AI; the whole video so far ${rs_[0]["videoUsd"]:.2f}')
    except Exception as e:
        log('step', f'Render cost not recorded: {e}', ok=False)
    shorts.set_queue(vid, pid, 'done')
    await videos.publish(vid)
    # The under-50MB copy the Telegram app sends for review, made now so a tap there sends at once.
    try:
        tg = await asyncio.to_thread(shorts.telegram_copy, vid, pid)
        log('step', f'Telegram copy ready ({(MEDIA / tg[len("/media/"):]).stat().st_size / 1048576:.1f} MB)')
    except Exception as e:
        log('stage', 'Telegram copy', ok=False, error=shorts.plain_os_error(e) if isinstance(e, OSError) else str(e)[-400:])
    await _deliver(vid, pid, rep)
    # The points collected for this short stay saved until it has rendered; now they can go.
    r = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
    if len(r.get('sequence') or r.get('itemIds') or []) > 1 and selection(r['runId']) == (r.get('sequence') or r['itemIds']):
        set_selection(r['runId'], [])
        await core.broadcast({'type': 'reportSelection', 'runId': r['runId'], 'items': []})
    await videos.publish(vid)


def selection(run_id):
    """The points being collected into one short for this report, in play order. Saved as they are ticked, so a
    reload, a crash or a power cut loses nothing; cleared when the short made from them has rendered."""
    return list(db.get_setting(f'sel:{int(run_id)}') or [])


def set_selection(run_id, items):
    ids = [str(x) for x in items or [] if str(x)]
    db.set_setting(f'sel:{int(run_id)}', ids)
    return ids


# ── the thumbnail (made before the render; never baked into the video, so it can be changed later) ──

THUMBS = MEDIA / 'thumbs'
WM_SIZE, WM_ALPHA, WM_MARGIN = 228, 0.2, 40   # 190 → 228, 20% larger (Nishad, 2026-12-02)
# Every card picture fades in while zooming in, holds still, then fades out while zooming back out (Nishad, 2026-12-04).
PIC_ZOOM_IN, PIC_ZOOM_HOLD = 0.5, 1.08         # seconds of each move; the size it holds at


def _media(url):
    return MEDIA / url[len('/media/'):] if str(url or '').startswith('/media/') else None


def frames(run_id):
    """Every picture the report already carries (each point's frame and the cover): the speaker photos to send."""
    rep = json.loads(db.get_run(int(run_id))['result'])
    urls = [it.get('image') for s in rep.get('sections') or [] for it in s.get('items') or []] + [rep.get('cover')]
    return [u for u in dict.fromkeys(urls) if u and _media(u) and _media(u).exists()]


def _item_frame(run_id, iid):
    """The point's own frame; a point without one gets a frame grabbed from the video at its time."""
    run, rep, it = report_item(run_id, iid)
    if it.get('image') and _media(it['image']) and _media(it['image']).exists():
        return it['image']
    rec = db.get_record(run['record_id']) or {}
    src = _media(rec.get('video'))
    t = _secs(it.get('t'))
    if not (src and src.exists() and t is not None):
        return (frames(run_id) or [''])[0]
    out = MEDIA / 'frames' / f'rs{run_id}-{str(iid).replace(".", "_")}.jpg'
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{t + 1:.2f}', '-i', str(src), '-frames:v', '1', '-q:v', '3', str(out)],
                       capture_output=True, creationflags=NO_WINDOW)
        # The frame feeds the thumbnail: a private-platform video's faces and numbers are blurred before any picture is made of it.
        if out.exists() and privacy.wanted(rec.get('url')):
            privacy.blur_image(out)
    return f'/media/frames/{out.name}' if out.exists() else ''


ASPECTS = ('9:16', '16:9')   # the Short's own (vertical) and a landscape one for YouTube / the report cover (BUG-2004)


def _aspect(a):
    return a if a in ASPECTS else '9:16'


def thumb_state(run_id, iid, lang=None, aspect='9:16'):
    ids = ids_of(iid)
    run = [report_item(run_id, x) for x in ids][0][0]
    lang = _lang(run, lang)
    s = _thumb_entry(_scripts(run_id), ids, lang, _aspect(aspect))
    url = s.get('url') if s.get('url') and _media(s['url']) and _media(s['url']).exists() else ''
    picks = _photos(s.get('picks') or ([s['ref']] if s.get('ref') else [])) or [x for x in (_item_frame(run_id, i) for i in ids) if x][:3]
    people = {u: who(run_id, u) for u in picks}
    cast = [[u, people[u]['name']] for u in picks]
    return {'lang': lang, 'aspect': _aspect(aspect), 'prompt': s.get('prompt') or '', 'title': s.get('title') or '', 'picks': picks, 'url': url, 'refs': frames(run_id),
            'names': _names(run_id), 'people': people,
            # The prompt was written for other photos or other names: it should be redrafted.
            'stale': bool(s.get('prompt')) and s.get('draftedFor') is not None and s.get('draftedFor') != cast}


def _photos(urls):
    """The picked photos that still exist, in order, at most 6 (what the image model is sent)."""
    return [u for u in dict.fromkeys(urls or []) if isinstance(u, str) and _media(u) and _media(u).exists()][:6]


def _thumb_key(ids, lang, aspect='9:16'):
    # The same points picked in another order are the same thumbnail: the key ignores the order. The landscape one
    # is its own entry (own prompt, own picture).
    return f'thumb:{"+".join(sorted(ids))}|{lang}' + ('|h' if aspect == '16:9' else '')


def _thumb_entry(s, ids, lang, aspect='9:16'):
    """The saved thumbnail work for these points: under the order-free key, else one saved before it existed
    (under the order the points were picked in)."""
    have = s.get(_thumb_key(ids, lang, aspect))
    if have or aspect == '16:9':
        return have or {}
    want = set(ids)
    return next((v for k, v in s.items() if k.startswith('thumb:') and k.endswith(f'|{lang}')
                 and set(k[len('thumb:'):-len(f'|{lang}')].split('+')) == want), {})


def save_thumb(run_id, iid, lang, aspect='9:16', **fields):
    ids = ids_of(iid)
    iid = '+'.join(ids)
    run, _, _ = report_item(run_id, ids[0])
    lang = _lang(run, lang)
    aspect = _aspect(aspect)
    s = _scripts(run_id)
    key = _thumb_key(ids, lang, aspect)
    s[key] = {**_thumb_entry(s, ids, lang, aspect), **{k: v for k, v in fields.items() if v is not None}}
    db.set_setting(f'rs:{run_id}', s)
    return thumb_state(run_id, iid, lang, aspect)


def auto_thumb(run_id, iid, lang=None, aspect='9:16', chat_id=None, progress=None):
    """One thumbnail with no questions asked: the prompt is drafted if there is none, the picture drawn (two Gemini
    calls), and the picture sent to the Telegram chat that asked. For the one-click debunk and the Mini App buttons."""
    aspect = _aspect(aspect)
    st = thumb_state(run_id, iid, lang, aspect)
    if not st['prompt'] or st.get('stale'):
        if progress:
            progress(f'Writing the {"landscape" if aspect == "16:9" else "vertical"} thumbnail prompt')
        st = draft_thumb(run_id, iid, st['lang'], aspect=aspect)
    if progress:
        progress(f'Drawing the {"landscape" if aspect == "16:9" else "vertical"} thumbnail')
    st = make_thumb(run_id, iid, st['lang'], aspect=aspect)
    if chat_id and st.get('url'):
        send_thumb(run_id, iid, st['lang'], aspect, chat_id, st)
    return st


def thumb_brief(run_id, iid, lang):
    """Both thumbnails of a short as the Mini App lists them: {'9:16': {url, title}, '16:9': {...}} — url '' when none
    was drawn yet. Read from the saved entries, no Gemini, no frames."""
    ids = ids_of(iid)
    s = _scripts(run_id)
    out = {}
    for aspect in ASPECTS:
        e = _thumb_entry(s, ids, lang, aspect)
        url = e.get('url') if e.get('url') and _media(e['url']) and _media(e['url']).exists() else ''
        lay = _layers(Path(url).stem) if url else {}
        # `layered`: the words sit on their own layer, so changing them keeps the picture (BUG-2043).
        out[aspect] = {'url': url, 'title': e.get('title') or given_title(e.get('prompt') or ''),
                       'layered': bool(lay.get('base')) and (THUMBS / lay['base']).is_file(), 'text': lay.get('text') or ''}
    return out


def thumb_use(vid, pid, aspect, url):
    """An existing thumbnail (any iteration in the Assets panel) chosen as the short's picture for `aspect` — no drawing."""
    aspect = _aspect(aspect)
    stem = _thumb_name(Path(str(url or '').split('?')[0]).name)
    url = f'/media/thumbs/{stem}.jpg'
    _ensure_merged(stem)   # a bare picture is never the short's thumbnail: its words go on first
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    lay = _layers(stem)
    save_thumb(r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect, url=url, title=' '.join((lay.get('text') or '').splitlines()) or None)
    shorts.patch_report(vid, pid, **{('thumb' if aspect == '9:16' else 'thumbH'): url}, thumbAt=time.time())   # when it was chosen (BUG-2076)
    try:
        export(vid, pid)   # the project folder gets the new picture too (BUG-2086)
    except Exception as e:
        log.info('project folder thumbnails for %s: %s', pid, e)
    sync_youtube(vid, pid)
    return wizard_state(vid, pid)


def send_thumb(run_id, iid, lang, aspect, chat_id, st=None, as_document=False):
    """The thumbnail to the chat, named well enough for the bot's ✏️ Change text button to come back here
    (`runId`, `itemId`, `lang`, `aspect`) with new title text — BUG-2018."""
    import relay
    st = st or thumb_state(run_id, iid, lang, aspect)
    if not st.get('url'):
        return
    title = (report_item(run_id, ids_of(iid)[0])[2].get('headline') or '')[:80]
    relay.post_sync({'type': 'slidebook-thumb', 'chatId': int(chat_id), 'imagePaths': [str(_media(st['url']))],
                     'caption': f'🖼 {"Landscape" if aspect == "16:9" else "Vertical"} thumbnail — {title}',
                     'runId': int(run_id), 'itemId': '+'.join(ids_of(iid)), 'lang': st['lang'], 'aspect': _aspect(aspect),
                     'title': st.get('title') or given_title(st.get('prompt') or ''), 'asDocument': bool(as_document)})


def retitle_thumb(run_id, iid, lang, aspect, text, chat_id=None):
    """The thumbnail drawn again with the title text the operator typed, exactly as typed (the prompt's own title line
    is overridden; `exact_title_line` pins the words). Sent to the chat when one is given."""
    text = ' '.join(str(text or '').split())
    if not text:
        raise ReportShortError('Type the text the thumbnail should carry.')
    st = thumb_state(run_id, iid, lang, aspect)
    stem = Path(st['url']).stem if st['url'] else ''
    if stem and _layers(stem).get('base') and (THUMBS / _layers(stem)['base']).is_file():
        # The picture is kept; only the words are laid on again (BUG-2043) — no Gemini call.
        _save_layers(stem, {**_layers(stem), 'text': text})
        merge_layers(stem)
        st = save_thumb(run_id, iid, st['lang'], aspect, title=text)
        if chat_id:
            send_thumb(run_id, iid, st['lang'], aspect, chat_id, st)
        return st
    if st['url']:
        # Never a silent redraw (Nishad, 2026-12-01): a redraw from the point's saved photos swapped the person he had
        # chosen for someone else. A picture with its words drawn in is replaced only from the studio, where the
        # reference photos are picked on screen.
        raise ReportShortError('This thumbnail has its words drawn into the picture, so they cannot be changed. In the upload '
                               'wizard\'s Thumbnails step, pick the reference photos and draw a new picture, then type the words on it.')
    if not st['prompt']:
        st = draft_thumb(run_id, iid, st['lang'], aspect=aspect)
    save_thumb(run_id, iid, st['lang'], aspect, title=text)
    st = make_thumb(run_id, iid, st['lang'], aspect=aspect)
    if chat_id:
        send_thumb(run_id, iid, st['lang'], aspect, chat_id, st)
    return st


def _palette(path, n=5):
    from PIL import Image
    im = Image.open(path).convert('RGB').resize((160, 90))
    q = im.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[:n * 3]
    counts = sorted(q.getcolors(), reverse=True)
    return ['#%02X%02X%02X' % tuple(pal[i * 3:i * 3 + 3]) for _, i in counts]


def _names(run_id):
    """Everyone the record names: the speaker labels' names and every point's speaker."""
    run = db.get_run(int(run_id))
    rec = db.get_record(run['record_id'], full=False) or {}
    rep = json.loads(run['result'])
    names = list((rec.get('names') or {}).values()) + [it.get('speaker') for s in rep.get('sections') or [] for it in s.get('items') or []]
    return [n for n in dict.fromkeys(x.strip() for x in names if x and x.strip()) if not re.fullmatch(r'(?i)speaker\s*\w+|moderator', n)]


def who(run_id, url):
    """{name, look}: the person a photo shows, named from the record's speakers, with a short description the image
    model can match. Asked once per photo and kept."""
    key = f'who:{url}'
    have = db.get_setting(key)
    if have:
        return have
    names = _names(run_id)
    # A face alone does not say who someone is; who was speaking when the frame was taken nearly always does.
    rep = json.loads(db.get_run(int(run_id))['result'])
    speaking = next((it.get('speaker') for s in rep.get('sections') or [] for it in s.get('items') or [] if it.get('image') == url), '')
    hint = (f' The frame was taken while {speaking} was speaking, so it most likely shows {speaking}, unless the camera is plainly on '
            'someone else (a listener, the other side, the audience).') if speaking else ''
    try:
        raw = shorts._ask('This is a frame from a recorded debate or talk. The people taking part are: '
                          f'{", ".join(names) or "unknown"}.{hint} Who is the main person in this frame? Answer with one of those '
                          'names, or "unknown", and a short description an artist could match (age, build, hair, beard, glasses, '
                          'clothing). Respond ONLY with JSON {"name":"...","look":"..."}.', 0.1, images=(_media(url).read_bytes(),))
        name = str(raw.get('name') or 'unknown').strip().rstrip('.')
        out = {'name': next((n for n in names if n.lower() == name.lower()), name), 'look': ' '.join(str(raw.get('look') or '').split())[:200]}
    except Exception as e:
        log.info('who is in %s failed: %s', url, e)
        return {'name': 'unknown', 'look': ''}
    db.set_setting(key, out)
    return out


def set_who(url, name):
    """The operator names the person in a photo; that name wins over Gemini's guess from then on."""
    have = db.get_setting(f'who:{url}') or {}
    out = {**have, 'name': ' '.join(str(name or 'unknown').split())[:80], 'byHand': True}
    db.set_setting(f'who:{url}', out)
    return out


def _people(run_id, picks):
    """The picked photos as [(number, name, look)], and the distinct people they show (the ones with a name)."""
    seen = [(n, who(run_id, u)) for n, u in enumerate(picks, 1)]
    rows = [(n, w['name'], w['look']) for n, w in seen]
    distinct = [x for x in dict.fromkeys(w['name'] for _, w in seen) if x and x.lower() != 'unknown']
    return rows, distinct


def draft_thumb(run_id, iid, lang=None, picks=None, aspect='9:16'):
    """Gemini writes the thumbnail prompt from the point(s): what the idea is and how to show it, vertical (or landscape
    for the YouTube/report cover), dramatic light in the video's own colours, and a title carrying the speaker's name.
    Kept, and editable before it is drawn."""
    ids = ids_of(iid)
    run, rep, it = report_item(run_id, ids[0])
    lang = _lang(run, lang)
    aspect = _aspect(aspect)
    shape = 'landscape 16:9 YouTube' if aspect == '16:9' else 'vertical 9:16 YouTube Shorts'
    picks = _photos(picks) or thumb_state(run_id, iid, lang, aspect)['picks']
    colours = ', '.join(_palette(_media(picks[0]))) if picks else 'the video\'s own colours'
    rows, people = _people(run_id, picks)
    people = people or [it.get('speaker') or 'the speaker']
    cast = ' and '.join(people) if len(people) < 3 else ', '.join(people[:-1]) + ' and ' + people[-1]
    photos = '; '.join(f'photo {n}: {name}' + (f' ({look})' if look else '') for n, name, look in rows)
    points = []
    for x in ids:
        sc = script(run_id, x, lang, make=True)
        points.append(f'verdict "{report_item(run_id, x)[2].get("tag") or ""}"; headline "{sc["heading"]}"; analysis "{sc["body"][:1200 // len(ids)]}"')
    raw = shorts._ask(
        f'You write prompts for an image model that makes {shape} thumbnails for a fact-checking channel. '
        + ('The point being made: ' + points[0] + '. ' if len(points) == 1 else
           f'The Short covers {len(points)} points, and the thumbnail must sum them up in one idea: ' + ' | '.join(points) + '. ') +
        f'The attached photos, in order, are {photos}. The thumbnail must show {"all of them: " if len(people) > 1 else ""}{cast}, '
        'each one recognisable from his photo(s), and use the photos for the setting and colours too. '
        f'Write ONE prompt (English, 100-170 words) that says: the idea in one sentence (what the thumbnail must make a viewer feel or '
        f'understand), then how: a composition with {cast} large in the frame{" (say where each one stands and refer to each by his photo number)" if len(people) > 1 else ""}, '
        f'expressions and gestures that fit the verdict, one simple visual metaphor for the point, {shape.split(" YouTube")[0]}, dramatic cinematic '
        f'lighting with strong contrast built from the video\'s colour palette ({colours}). Keep the upper third clear for a title that '
        'is laid on later, and draw no text, letters, logos or watermarks at all. '
        'Respond ONLY with JSON {"prompt":"..."}.', 0.6)
    prompt = ' '.join(str(raw.get('prompt') or '').split())
    if not prompt:
        raise ReportShortError('Gemini wrote no thumbnail prompt.')
    return save_thumb(run_id, iid, lang, aspect, prompt=prompt, picks=picks, draftedFor=[[u, who(run_id, u)['name']] for u in picks])


# ── a thumbnail title the operator gives is drawn exactly as given ───────────
_GIVEN = re.compile(r'(?:title|തലക്കെട്ട്|ടൈറ്റിൽ)\s*[:=\-–]?\s*["“”«‘\'](.+?)["“”»’\']', re.I | re.S)


def given_title(text):
    """The title the operator wrote into a prompt or a note ('title: "…"', 'title “…”'), else ''."""
    m = _GIVEN.search(text or '')
    return ' '.join(m.group(1).split()) if m else ''


def exact_title_line(title):
    """Added by code to the very end of an image prompt, after any rewriting, so the words cannot drift."""
    return (f' THE TITLE TEXT, EXACTLY AS WRITTEN, CHARACTER FOR CHARACTER (do not shorten, translate, correct, re-spell or '
            f'add to it): "{title}"') if title else ''


def make_thumb(run_id, iid, lang=None, prompt=None, picks=None, aspect='9:16'):
    """Draws the thumbnail with Gemini from the prompt and every picked photo, 9:16 (or 16:9)."""
    from PIL import Image
    aspect = _aspect(aspect)
    st = save_thumb(run_id, iid, lang, aspect, prompt=prompt, picks=_photos(picks) or None)
    if not st['prompt']:
        raise ReportShortError('Write the thumbnail prompt first.')
    if not st['picks']:
        raise ReportShortError('Pick at least one photo of the speaker.')
    stem, title = _picture_layer(run_id, iid, st, aspect)
    return save_thumb(run_id, iid, st['lang'], aspect, url=f'/media/thumbs/{stem}.jpg', title=title)


NO_TEXT_LINE = (' IMPORTANT, THIS OVERRIDES ANYTHING ABOVE ABOUT A TITLE OR TEXT: draw NO text at all — no letters, words, '
                'numbers, captions, labels, logos or watermarks anywhere in the picture. Keep the upper third calm and simple '
                '(sky, wall, soft background) because the title is laid over it afterwards.')


def _new_stem(run_id, iid, lang, aspect):
    return f'r{run_id}-{_iid_tag(iid)}-{lang[:2].lower()}{"-h" if aspect == "16:9" else ""}-{time.time_ns()}'


def _picture_layer(run_id, iid, st, aspect, text=None):
    """A new iteration: the picture drawn with no words (one Gemini image call) as `<stem>.base.png`, and `<stem>.jpg`
    with the title laid on by code at once — a picture is never usable without its words (project #15 went to render
    with a bare picture, 2026-12-01). Two layers (BUG-2043): a wrong letter is fixed by a merge, never a redraw.
    → (stem, the words it carries)."""
    from PIL import Image
    data = _draw_picture(_photo_parts(run_id, st['picks']), st['prompt'], aspect)
    THUMBS.mkdir(parents=True, exist_ok=True)
    stem = _new_stem(run_id, iid, st['lang'], aspect)
    im = Image.open(io.BytesIO(data)).convert('RGB')
    im.save(THUMBS / f'{stem}.base.png')
    im.save(THUMBS / f'{stem}.jpg', 'JPEG', quality=92)
    title = text or st.get('title') or given_title(st['prompt']) or _fallback_title(run_id, iid, st['lang'])
    _save_layers(stem, {'base': f'{stem}.base.png', 'text': title, 'style': thumb_style_default(), 'runId': int(run_id),
                        'itemId': '+'.join(ids_of(iid)), 'lang': st['lang'], 'aspect': aspect, 'merged': False})
    _ensure_merged(stem)
    return stem, title


def _ensure_merged(stem):
    """`<stem>.jpg` carries the words of its layers: merged now if it was not. A failure is raised, never hidden."""
    lay = _layers(stem)
    if lay.get('base') and (THUMBS / lay['base']).is_file() and not lay.get('merged'):
        merge_layers(stem)


def has_face(url):
    """Does this photo show a face? Kept per photo. A frame of a bowl, or one whose faces were pixelated because the
    video came from Facebook or Instagram (privacy.py), gives the image model nobody to draw — it then invents a
    stranger (2026-12-01, BUG-2050)."""
    key = f'faces:{url}'
    have = db.get_setting(key)
    if have is not None:
        return have > 0
    import facetrack
    try:
        n = facetrack.image_faces(_media(url))
    except Exception as e:
        log.info('face check of %s failed: %s', url, e)
        return True
    db.set_setting(key, n)
    return n > 0


def plan_thumb_refs(vid, pid, aspect):
    """The photos of the people in the video a new picture can be drawn from, the last ones used first — only those
    that show a face. `blurred`: the source is a Facebook / Instagram video, whose faces are pixelated on purpose."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    st = thumb_state(r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect)
    rec = db.get_record(r['recordId'], full=False) if r.get('recordId') else None
    blurred = bool(rec and privacy.wanted(rec.get('url')))
    # A Facebook / Instagram source's frames are pixelated for the shorts; the thumbnail draws from unblurred frames of
    # the original instead (Nishad, 2026-12-03) — the shorts themselves stay blurred.
    if blurred:
        cands = list(dict.fromkeys([u for u in st['picks'] if not u.startswith('/media/frames/rs')] + _raw_frames(r['runId'], rec)))
    else:
        cands = list(dict.fromkeys(st['picks'] + [u for u in st['refs'] if _media(u) and _media(u).exists()]))
    people = {u: who(r['runId'], u) for u in cands}
    refs = [u for u in cands if has_face(u) and not _nobody(people[u])]
    return {'refs': refs, 'picks': [u for u in st['picks'] if u in refs], 'people': {u: people[u] for u in refs}, 'blurred': blurred}


RAW_FRAMES = 12


def _raw_frames(run_id, rec):
    """Unblurred frames of a private-platform source at its report's points, for the thumbnail only."""
    src = _media((db.get_record(rec['id']) or {}).get('video'))
    if not (src and src.exists()):
        return []
    rep = json.loads(db.get_run(int(run_id))['result'])
    times = list(dict.fromkeys(t for s in rep.get('sections') or [] for it in s.get('items') or [] if (t := _secs(it.get('t'))) is not None))
    out = []
    for t in times[:RAW_FRAMES]:
        f = MEDIA / 'frames' / f'raw{run_id}-{int(t)}.jpg'
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{t + 1:.2f}', '-i', str(src), '-frames:v', '1', '-q:v', '3', str(f)],
                      capture_output=True, creationflags=NO_WINDOW)
        if f.exists():
            out.append(f'/media/frames/{f.name}')
    return out


def _nobody(person):
    """The vision check that names who is in a photo said there is no one in it."""
    return person.get('name') == 'unknown' and bool(re.search(r'no (person|people|one|human|face)s?|nobody', person.get('look') or '', re.I))


def _both(make):
    """`make(aspect) -> stem` for the vertical and the landscape at once (two Gemini calls side by side); the two are
    linked as a pair, so the studio shows them together and Finish works on both. → {aspect: stem}."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as ex:
        stems = dict(zip(ASPECTS, ex.map(make, ASPECTS)))
    for a, stem in stems.items():
        other = stems['16:9' if a == '9:16' else '9:16']
        _save_layers(stem, {**_layers(stem), 'pair': f'{other}.jpg'})
    return stems


def _pair_of(stem):
    """The other shape of a set, when it is still there."""
    try:
        return _thumb_name(_layers(stem).get('pair') or '')
    except ReportShortError:
        return ''   # never set, or deleted since: no pair (a missing one took the whole thumbnail list down, 2026-12-01)


HOST_KEY = 'thumb:host'


def _store_upload(image):
    """An uploaded picture (base64 or a data: URL) into the media store → its /media URL."""
    import base64
    raw = str(image)
    if raw[:5] == 'data:' and ',' in raw[:80]:
        raw = raw.split(',', 1)[1]
    try:
        ref, _ = core.write_image(base64.b64decode(raw), 'jpg')
    except Exception:
        raise ReportShortError('That is not an image file.')
    return f'/media/{ref}'


def _media_ok(u):
    return bool(u) and bool(_media(u)) and _media(u).exists()


CHAR_KEY = 'thumb:characters'


def characters_state():
    """The main-character pictures for the thumbnail step (Nishad, 2026-12-03): every one uploaded is kept for reuse in
    later videos, each with its own description. Which one a video uses is the wizard's choice per video; a photo
    picked from the video itself (the right panel) is never added here."""
    c = db.get_setting(CHAR_KEY) or {}
    photos = [u for u in dict.fromkeys(c.get('photos') or []) if _media_ok(u)]
    notes = c.get('notes') or {}
    return {'photos': photos, 'notes': {u: notes[u] for u in photos if notes.get(u)}}


def characters_save(image=None, note_url=None, note=None, remove=None):
    """`image`: a new picture added to the set (→ `added`). `note_url` + `note`: that picture's description.
    `remove`: taken out of the set."""
    c = db.get_setting(CHAR_KEY) or {}
    photos = list(dict.fromkeys(c.get('photos') or []))
    notes = dict(c.get('notes') or {})
    added = ''
    if image:
        added = _store_upload(image)
        photos.append(added)
    if note_url and note is not None and note_url in photos:
        notes[note_url] = ' '.join(str(note).split())[:2000]
    if remove:
        photos = [u for u in photos if u != remove]
        notes.pop(remove, None)
    db.set_setting(CHAR_KEY, {'photos': list(dict.fromkeys(photos)), 'notes': notes})
    return {**characters_state(), 'added': added}


def host_state():
    """The host's pictures and description for the thumbnail step (Nishad, 2026-12-02, BUG-2106): saved once for every
    video. Every picture ever uploaded is kept for reuse (`photos`, BUG-2123); `photo` is the one in use."""
    h = db.get_setting(HOST_KEY) or {}
    photos = [u for u in dict.fromkeys([*(h.get('photos') or []), h.get('photo') or '']) if _media_ok(u)]
    photo = h.get('photo') or ''
    return {'photo': photo if _media_ok(photo) else '', 'photos': photos, 'description': h.get('description') or ''}


def host_save(image=None, description=None, clear_photo=False, pick=None, remove=None):
    """`image`: a new picture, kept in the set and put in use. `pick`: one of the set put in use. `remove`: taken out of
    the set. `clear_photo`: none in use (the set stays)."""
    h = db.get_setting(HOST_KEY) or {}
    photos = [u for u in dict.fromkeys([*(h.get('photos') or []), h.get('photo') or '']) if u]
    if image:
        h['photo'] = _store_upload(image)
        photos.append(h['photo'])
    if pick and pick in photos:
        h['photo'] = pick
    if remove:
        photos = [u for u in photos if u != remove]
        if h.get('photo') == remove:
            h['photo'] = ''
    if clear_photo:
        h['photo'] = ''
    if description is not None:
        h['description'] = ' '.join(str(description).split())[:2000]
    h['photos'] = list(dict.fromkeys(photos))
    db.set_setting(HOST_KEY, h)
    return host_state()


def generate_set(vid, pid, name=None, photo=None, text='', prompt='', host=True, character='', subtitle='', text_style=None, photos=None):
    """The studio's one button (Nishad, 2026-12-01, BUG-2051): a vertical AND a landscape thumbnail, together, from the
    picture on the canvas — a thumbnail already made (`name`) or a reference photo of the people (`photo`) — changed
    as `prompt` asks. Gemini makes the picture only; the words in `text` are their own layer, laid on by code and
    restyled in the wizard (Nishad, 2026-12-03, replacing BUG-2053's drawn letters). The two are a set. → {names}."""
    text = '\n'.join(' '.join(ln.split()) for ln in str(text or '').splitlines() if ln.strip())
    prompt = ' '.join(str(prompt or '').split())
    if not text:
        raise ReportShortError('Type the words for the thumbnail first.')
    v, plans = _video_plans(vid)
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    lang = _lang(report_item(r['runId'], ids_of(r['itemId'])[0])[0], r.get('lang') or r.get('language'))
    if name:
        stem = _thumb_name(name)
        if not (THUMBS / f'{stem}.jpg').is_file():
            raise ReportShortError('That thumbnail is no longer on disk.')
        own = _layers(stem).get('aspect') or ('16:9' if '-h-' in stem else '9:16')
    elif photo and _media(photo) and _media(photo).exists():
        if not has_face(photo):
            raise ReportShortError('That photo shows no face, so the picture would show a stranger. Pick a photo with a person, or upload your own.')
        stem, own = None, None
    else:
        raise ReportShortError('Pick a picture first: a thumbnail on the left or a photo on the right.')
    src = {'runId': int(r['runId']), 'itemId': '+'.join(ids_of(r['itemId'])), 'lang': lang}
    ask = prompt or 'Keep the picture as it is'
    # The title and subtitle say what the picture is about (Nishad, 2026-12-04); they are laid on later, never drawn.
    sub = ' '.join(str(subtitle or '').split())
    # Gemini letters the words (Nishad, 2026-12-04); `text_style` None keeps the code-drawn words of before.
    letters = {'title': text, 'subtitle': sub, 'style': ' '.join(str(text_style).split())} if text_style is not None else None
    if not letters:
        ask += f'. The video it is for is titled "{" ".join(text.split())}"' + (f' — {sub}' if sub else '') + '; show that subject and its mood, without writing any of it'
    hs = host_state() if host else {'photo': '', 'description': ''}
    h_pic = _media(hs['photo']) if hs['photo'] else None
    h = (h_pic, hs['description']) if h_pic or hs['description'] else None
    cs = characters_state()
    c = (_media(character), cs['notes'].get(character, '')) if character and character in cs['photos'] else None
    # More people from the video, picked together on the right (Nishad, 2026-12-04, BUG-2138): each goes along as a
    # reference picture of someone who must be in the thumbnail too.
    extra = [m for m in (_media(u) for u in dict.fromkeys(str(x) for x in photos or []) if u != photo) if m and m.exists()][:4]

    def one(a):
        if stem:
            # Each shape starts from that shape's own picture when the set has one, else from this one, re-framed.
            p_stem = stem if a == own else (_pair_of(stem) or stem)
            p_lay = _layers(p_stem)
            p_pic = THUMBS / p_lay['base'] if p_lay.get('base') and (THUMBS / p_lay['base']).is_file() else THUMBS / f'{p_stem}.jpg'
            same = (p_lay.get('aspect') or own) == a
            return _picture_one(p_pic, src, f'{p_stem}.jpg', ask, text, a, not same, host=h, character=c, own=prompt, letters=letters, extra=extra)
        return _picture_one(_media(photo), src, photo, ask + '. Make it an eye-catching YouTube thumbnail picture of this person',
                             text, a, True, host=h, character=c, own=prompt, letters=letters, extra=extra)
    stems = _both(one)
    # What was just generated IS the short's set — no "Use this set" step (Nishad, 2026-12-01, BUG-2054).
    for a, x in stems.items():
        thumb_use(vid, pid, a, f'/media/thumbs/{x}.jpg')
    return {'names': {a: f'{x}.jpg' for a, x in stems.items()}}


def plan_new_picture(vid, pid, aspect, picks=None, text=None):
    """The studio's "Draw a new picture": from the chosen people photos, no words, added to the collection."""
    aspect = _aspect(aspect)
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    lang = r.get('lang') or r.get('language')
    picks = [u for u in _photos(picks) if has_face(u)]
    if not picks:
        raise ReportShortError('None of the picked photos shows a face, so there is nobody to draw and the picture would show a '
                               'stranger. Upload your own photo instead (it takes words like a drawn picture).')
    words = ' '.join(str(text or '').split()) or None

    def one(a):
        save_thumb(r['runId'], r['itemId'], lang, a, picks=picks)
        st = thumb_state(r['runId'], r['itemId'], lang, a)
        if not st['prompt'] or st.get('stale'):
            st = draft_thumb(r['runId'], r['itemId'], st['lang'], aspect=a)
        return _picture_layer(r['runId'], r['itemId'], st, a, text=words)[0]
    # Always a set: the vertical and the landscape picture together (Nishad, 2026-12-01, BUG-2051).
    stems = _both(one)
    return {'name': f'{stems[aspect]}.jpg', 'url': f'/media/thumbs/{stems[aspect]}.jpg', 'names': {a: f'{x}.jpg' for a, x in stems.items()}}


def finish_thumb(vid, name, text, style, gemini=False):
    """Finish this picture and the other shape of its set with the same words and style (Nishad, 2026-12-01: the
    vertical and the landscape are always a set, BUG-2051). → the finished one of this shape, plus `names`."""
    stem = _thumb_name(name)
    pair = _pair_of(stem)
    if not pair:
        return _finish_one(vid, name, text, style, gemini)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as ex:
        mine, theirs = ex.map(lambda n: _finish_one(vid, n, text, style, gemini), (f'{stem}.jpg', f'{pair}.jpg'))
    a, b = _thumb_name(mine['name']), _thumb_name(theirs['name'])
    _save_layers(a, {**_layers(a), 'pair': f'{b}.jpg'})
    _save_layers(b, {**_layers(b), 'pair': f'{a}.jpg'})
    return {**mine, 'names': {(_layers(a).get('aspect') or '9:16'): mine['name'], (_layers(b).get('aspect') or '16:9'): theirs['name']}}


def _finish_one(vid, name, text, style, gemini=False):
    """A finished thumbnail as a NEW iteration in the collection: the picture of `name` with the words laid on by code,
    exactly as typed; with `gemini`, that picture is then handed to Gemini to work the lettering into the scene in the
    chosen style, every letter held as it is. The bare picture stays, so the words can be changed again."""
    stem = _thumb_name(name)
    _, plans = _video_plans(vid)
    lay = _layers(stem)
    if not (lay.get('base') and (THUMBS / lay['base']).is_file()):
        if not stem.startswith('own-'):
            raise ReportShortError('This thumbnail has its words drawn into the picture. Draw a new picture from the reference photos first.')
        shutil.copy2(THUMBS / f'{stem}.jpg', THUMBS / f'{stem}.base.png')
        lay = {**lay, 'base': f'{stem}.base.png'}
    src = _thumb_src(plans, stem) or {}
    aspect = lay.get('aspect') or src.get('aspect') or ('16:9' if '-h-' in stem else '9:16')
    new = _new_stem(src['runId'], src['itemId'], src['lang'], aspect) if src else re.sub(r'-\d+$', '', stem) + f'-{time.time_ns()}'
    shutil.copy2(THUMBS / lay['base'], THUMBS / f'{new}.base.png')
    text = '\n'.join(' '.join(ln.split()) for ln in str(text or '').splitlines() if ln.strip())
    style = ' '.join(str(style or '').split()) or thumb_style_default()
    db.set_setting('thumb:style', style)
    _save_layers(new, {**lay, **src, 'aspect': aspect, 'base': f'{new}.base.png', 'text': text, 'style': style,
                       'from': f'{stem}.jpg'})
    merge_layers(new)
    return {'name': f'{new}.jpg', 'url': f'/media/thumbs/{new}.jpg'}


def edit_thumb(vid, name, prompt, aspect=None):
    """The studio's "Change the picture": Gemini edits the picture of `name` (its bare layer, or your own photo) as the
    operator asks — a toothpaste in his hand, a smile — with no words drawn. A NEW iteration in the collection, carrying
    the same words and style, laid on by code. Both shapes at once, as a set (BUG-2051)."""
    prompt = ' '.join(str(prompt or '').split())
    if not prompt:
        raise ReportShortError('Say how the picture should change.')
    stem = _thumb_name(name)
    _, plans = _video_plans(vid)
    lay = _layers(stem)
    src = _thumb_src(plans, stem) or {}
    # The shape the operator chose in the studio (Vertical / Landscape), else the picture's own: a landscape picture can
    # be re-framed as a vertical cover (BUG-2050).
    own = lay.get('aspect') or src.get('aspect') or ('16:9' if '-h-' in stem else '9:16')
    aspect = aspect if aspect in ASPECTS else own

    def one(aspect):
        # Each shape starts from that shape's own picture when the set has one, else from this one, re-framed.
        p_stem = stem if aspect == own else (_pair_of(stem) or stem)
        p_lay = _layers(p_stem)
        p_pic = THUMBS / p_lay['base'] if p_lay.get('base') and (THUMBS / p_lay['base']).is_file() else THUMBS / f'{p_stem}.jpg'
        return _edit_one(p_pic, p_lay, src, stem, prompt, aspect, (p_lay.get('aspect') or own) != aspect)
    stems = _both(one)
    return {'name': f'{stems[aspect]}.jpg', 'url': f'/media/thumbs/{stems[aspect]}.jpg', 'names': {a: f'{x}.jpg' for a, x in stems.items()}}


def _edit_one(pic, lay, src, stem, prompt, aspect, reframe):
    from google.genai import types
    from PIL import Image
    data = _image_call([types.Part.from_bytes(data=pic.read_bytes(), mime_type='image/png' if pic.suffix == '.png' else 'image/jpeg'),
                        'Edit this picture: ' + prompt + '. Keep the same person, recognisable, the same setting and light unless '
                        'told otherwise. Remove any text already in the picture.'
                        + (f' Re-frame it as a {"vertical 9:16" if aspect == "9:16" else "landscape 16:9"} picture.' if reframe else '')
                        + NO_TEXT_LINE], aspect)
    new = (_new_stem(src['runId'], src['itemId'], src['lang'], aspect) if src
           else re.sub(r'(-h)?-\d+$', '', stem) + ('-h' if aspect == '16:9' else '') + f'-{time.time_ns()}')
    im = Image.open(io.BytesIO(data)).convert('RGB')
    im.save(THUMBS / f'{new}.base.png')
    im.save(THUMBS / f'{new}.jpg', 'JPEG', quality=92)
    _save_layers(new, {**lay, **src, 'aspect': aspect, 'base': f'{new}.base.png', 'merged': False, 'edit': prompt, 'changePrompt': prompt, 'from': f'{stem}.jpg',
                       'text': lay.get('text') or '', 'style': lay.get('style') or thumb_style_default()})
    _ensure_merged(new)
    return new


# What the code adds to the operator's thumbnail prompt — never shown back in his box: the saved prompt once carried them
# and every generation added them again (Nishad, 2026-12-04: the prompt doubled).
_ADDED = (re.compile(r'\.?\s*Make it an eye-catching YouTube thumbnail picture of this person\.?', re.I),
          re.compile(r'\.?\s*The video it is for is titled ".*?"(?: — [^;]*)?; show that subject and its mood, without writing any of it\.?', re.I | re.S),
          re.compile(r'^Keep the picture as it is\.?\s*', re.I))


def own_prompt(text):
    t = str(text or '')
    for rx in _ADDED:
        t = rx.sub('', t)
    return ' '.join(t.split()).strip(' .,') + ('' if not t.strip() else '')


def _letters_ok(data, letters):
    """Gemini reads the lettering in the picture back; True when the title (and subtitle) are there letter for letter."""
    norm = lambda t: re.sub(r'[\W_]+', '', str(t or '')).casefold()
    try:
        got = shorts._ask('Read every word of text written in this picture, exactly as it is spelled there, letter for letter and sign for sign '
                          '(do not correct anything; Malayalam in Malayalam letters). Respond ONLY with JSON {"text":"..."}.', 0.0, images=(data,))
    except Exception as e:
        log.info('lettering check failed: %s', e)
        return True
    seen = norm(got.get('text') if isinstance(got, dict) else '')
    return norm(letters['title']) in seen and (not letters.get('subtitle') or norm(letters['subtitle']) in seen)


def _picture_one(pic, src, origin, prompt, text, aspect, reframe, host=None, character=None, own=None, letters=None, extra=()):
    """One thumbnail: Gemini makes the PICTURE only, changed as `prompt` asks — never a letter in it (Nishad, 2026-12-03:
    the text is rendered over the picture so it stays editable). The words go on their own layer, laid on by code at
    once (`merge_layers`) and restyled in the wizard's text editor with Thumbnail Maker's styles."""
    from google.genai import types
    from PIL import Image
    frame = f' Frame it as a {"vertical 9:16" if aspect == "9:16" else "landscape 16:9"} picture.'
    # Where the words go (Nishad, 2026-12-04, after a channel thumbnail he liked): a landscape keeps the people on the
    # right and the left half dark and plain for a large title column; a vertical keeps the upper third clear.
    room = (' Put the people in the right half of the picture, large and close; keep the left half darker and uncluttered — a dramatic, '
            'glowing background — for a large title column that is added later.' if aspect == '16:9'
            else ' Leave clear, uncluttered space in the upper third for a title that is added later.')
    no_text = NO_TEXT_LINE
    if letters:
        # Gemini letters the title again (Nishad, 2026-12-04), in the operator's own text-style prompt, kept for every video.
        sub_ = f' and under it, smaller: "{letters["subtitle"]}"' if letters.get('subtitle') else ''
        room = (' Put the people in the right half of the picture, large and close; the left half carries the title.' if aspect == '16:9'
                else ' The upper third carries the title.')
        no_text = (f' Write this title on the picture EXACTLY as given, letter for letter — Malayalam script spelled exactly, every vowel sign '
                   f'and conjunct as written, English words in English letters: "{letters["title"]}"{sub_}. '
                   + (f'Lettering style: {letters["style"]}. ' if letters.get('style') else 'Bold, high-contrast thumbnail lettering. ')
                   + ('Set it large in the left half, each line as wide as the column. ' if aspect == '16:9' else 'Set it large across the upper third. ')
                   + 'Keep every letter fully inside the picture, never cut off at an edge. No other text, numbers, logos or watermarks.')
    photo = types.Part.from_bytes(data=pic.read_bytes(), mime_type='image/png' if pic.suffix == '.png' else 'image/jpeg')
    plain = re.sub(r'\.?\s*Make it an eye-catching YouTube thumbnail picture of this person', '', prompt)
    # The host (BUG-2106): his saved photo rides as a second picture and his saved description joins the prompt.
    h_pic, h_desc = host or (None, '')
    h_part = [types.Part.from_bytes(data=h_pic.read_bytes(), mime_type='image/png' if h_pic.suffix == '.png' else 'image/jpeg')] if h_pic else []
    c_pic, c_desc = character or (None, '')
    c_part = (['The next picture is the main-character reference photo.',
               types.Part.from_bytes(data=c_pic.read_bytes(), mime_type='image/png' if c_pic.suffix == '.png' else 'image/jpeg')] if c_pic else [])
    c_text = (' The main person in the picture is the one in the main-character reference photo' + (f': {c_desc}' if c_desc else '')
              + '. Keep that face recognisable.') if c_pic else ''
    e_part = (['The next pictures are more people from the same video.',
               *[types.Part.from_bytes(data=x.read_bytes(), mime_type='image/png' if x.suffix == '.png' else 'image/jpeg') for x in extra]] if extra else [])
    e_text = (f' {"These " + str(len(extra)) + " people" if len(extra) > 1 else "That person"} from the extra pictures must be in the '
              'thumbnail too, each recognisable, together with the person of the first picture.') if extra else ''
    c_text += e_text
    c_part += e_part
    h_text = ''
    if host:
        h_text = (" The channel's host, Nishad Kaippally, is also in the picture" + (', looking as he does in the host photo given last' if h_pic else '')
                  + (f': {h_desc}' if h_desc else '') + '. Draw him recognisably, as a separate person from anyone in the main picture.')
    # Gemini declines some photo edits outright (IMAGE_OTHER, BUG-2067): then the photo is only a reference, and last the
    # picture is drawn from the prompt alone.
    def draw(room_, no_text_):
        tries = [
            [photo, *c_part, *h_part, 'Make the first picture into one finished, professional YouTube thumbnail picture. ' + prompt + '.' + c_text + h_text
             + ' Keep the same person, recognisable, the same setting and light unless told otherwise. Remove any text already in the picture.'
             + (frame if reframe else '') + room_ + no_text_],
            [photo, *c_part, *h_part, 'Use the first picture only as a reference for the subject, the setting and the colours, and draw a new, finished, '
             'professional YouTube thumbnail picture. ' + plain + '.' + c_text + h_text + frame + room_ + no_text_],
            [*c_part, *h_part, 'Draw a finished, professional YouTube thumbnail picture. ' + plain + '.' + c_text + h_text + frame + room_ + no_text_],
        ]
        err = None
        for contents in tries:
            try:
                return _image_call(contents, aspect)
            except ReportShortError as e:
                err = e
                if 'IMAGE_OTHER' not in str(e) and 'no picture came back' not in str(e):
                    raise
        raise err

    data = draw(room, no_text)
    # Gemini's lettering is read back and must match the words exactly (Nishad, 2026-12-04: "even the English spelling
    # is wrong"; the subtitle Analysis came out as ആനിലിസിസ്). Two more tries, then the picture is drawn without words
    # and the words are laid on by code, which always spells them exactly.
    if letters:
        for _ in range(2):
            if _letters_ok(data, letters):
                break
            data = draw(room, no_text)
        else:
            if not _letters_ok(data, letters):
                log.info('thumbnail lettering wrong three times: the words go on by code')
                letters = None
                data = draw(' Put the people in the right half of the picture, large and close; keep the left half darker and uncluttered for a '
                            'title added later.' if aspect == '16:9' else ' Leave clear, uncluttered space in the upper third for a title added later.',
                            NO_TEXT_LINE)
    new = _new_stem(src['runId'], src['itemId'], src['lang'], aspect)
    Image.open(io.BytesIO(data)).convert('RGB').save(THUMBS / f'{new}.base.png')
    _save_layers(new, {**src, 'aspect': aspect, 'base': f'{new}.base.png', 'text': text, 'style': thumb_style_default(),
                       'changePrompt': prompt if own is None else own, 'from': origin, 'merged': bool(letters),
                       **({'lettered': True, 'subtitle': letters.get('subtitle') or '', 'textStyle': letters.get('style') or ''} if letters else {})})
    if letters:
        Image.open(THUMBS / f'{new}.base.png').convert('RGB').save(THUMBS / f'{new}.jpg', 'JPEG', quality=92)
    else:
        merge_layers(new)
    _logo_mark(Image.open(THUMBS / f'{new}.jpg').convert('RGB')).save(THUMBS / f'{new}.jpg', 'JPEG', quality=92)
    return new


def _logo_mark(im):
    """The Kaipps Cafe logo as a watermark, laid by code so it is the same every time (Nishad, 2026-12-01): bottom right,
    tilted 10°, 30% opaque, a quarter of it running off the corner. Sized from the picture's short side."""
    from PIL import Image
    side = round(min(im.size) * 0.28)
    logo = Image.open(LOGO_PNG).convert('RGBA').resize((side, side), Image.LANCZOS).rotate(10, expand=True, resample=Image.BICUBIC)
    logo.putalpha(logo.getchannel('A').point(lambda a: round(a * 0.3)))
    w, h = im.size
    out = im.copy()
    out.paste(logo, (w - round(logo.width * 0.75), h - round(logo.height * 0.75)), logo)
    return out


def _image_call(contents, aspect):
    from google.genai import types
    client = analysis.gemini_client()
    err = 'no picture came back'
    # Gemini now and then answers an image call with no picture at all (the same call draws on the next try,
    # 2026-12-01): three tries, a short pause between.
    for n in range(3):
        if n:
            time.sleep(2 * n)
        try:
            r = client.models.generate_content(
                model=shorts.IMAGE_MODEL, contents=contents,
                config=types.GenerateContentConfig(response_modalities=['IMAGE'], image_config=types.ImageConfig(aspect_ratio=aspect)))
            got = r.candidates[0].content.parts if r.candidates and r.candidates[0].content else None
            data = next((x.inline_data.data for x in got or [] if x.inline_data and x.inline_data.data), None)
            if data:
                return data
            err = _refusal(r)
            if any(w in err.upper() for w in ('SAFETY', 'PROHIBITED', 'IMAGE_OTHER')):
                break   # a refusal is not luck: asking again the same way is refused again and costs a call
        except Exception as e:
            err = str(e)
    log.warning('image call refused: %s', err)
    raise ReportShortError(f'Gemini drew no picture: {err[:300]}')


def _refusal(r):
    """Why an image call came back without a picture, in words (BUG-2065): the block reason or finish reason Gemini
    gives — a SAFETY / PROHIBITED_CONTENT block is what a sexual-health or violent topic gets — and any text it sent."""
    why = []
    fb = getattr(r, 'prompt_feedback', None)
    if fb is not None and getattr(fb, 'block_reason', None):
        why.append(f'the prompt was blocked ({getattr(fb.block_reason, "name", fb.block_reason)})')
    c = r.candidates[0] if r.candidates else None
    fr = getattr(getattr(c, 'finish_reason', None), 'name', None) if c else None
    if fr and fr not in ('STOP', 'FINISH_REASON_UNSPECIFIED'):
        why.append(f'Gemini stopped: {fr}')
    text = ' '.join(x.text for x in ((c.content.parts if c and c.content else None) or []) if getattr(x, 'text', None)).strip()
    if text:
        why.append(f'it said: “{text[:160]}”')
    if any(w in ' '.join(why).upper() for w in ('SAFETY', 'PROHIBITED', 'BLOCKLIST', 'SPII')):
        why.append('this topic or these words trip Gemini\'s safety filter — soften the words on the picture or the prompt, or upload your own picture')
    return '; '.join(why) or 'no picture came back'


def _iid_tag(iid):
    return str(iid).replace('.', '_').replace('+', '-')[:40]


def _draw_picture(parts, prompt, aspect):
    """One Gemini image call: the labelled photos and the prompt, with every word forbidden. → image bytes."""
    return _image_call([*parts, prompt + NO_TEXT_LINE], aspect)


def _photo_parts(run_id, picks):
    from google.genai import types
    rows, _ = _people(run_id, picks)
    out = []
    for (n, name, look), u in zip(rows, picks):
        out += [f'Image {n}: {name if name.lower() != "unknown" else "a person in the video"}' + (f' ({look})' if look else '') + '.',
                types.Part.from_bytes(data=_media(u).read_bytes(), mime_type='image/jpeg')]
    return out + ['Keep every named person recognisable from his image. Now make this thumbnail:']


def _fallback_title(run_id, iid, lang):
    try:
        return (script(run_id, ids_of(iid)[0], lang) or {}).get('heading') or ''
    except Exception:
        return report_item(run_id, ids_of(iid)[0])[2].get('headline') or ''


# ── a thumbnail's layers (BUG-2043): the picture (`<stem>.base.png`, no words) + the text and its style
# (`<stem>.json`), merged by code into `<stem>.jpg` — the file every short, upload and chat uses. ────────────────

THUMB_STYLE = ('Big bold letters in the upper part of the picture, centred. The first line bright yellow, the rest white. '
               'A thick black outline and a soft dark shadow so the words read on any picture.')


def thumb_style_default():
    return db.get_setting('thumb:style') or THUMB_STYLE


def _thumb_name(name):
    name = str(name or '')
    if not re.fullmatch(r'[\w\-]+\.jpg', name) or not (THUMBS / name).is_file():
        raise ReportShortError('That thumbnail is not on disk any more.')
    return name[:-4]


def _layers(stem):
    f = THUMBS / f'{stem}.json'
    try:
        return json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}
    except ValueError:
        return {}


def _save_layers(stem, lay):
    (THUMBS / f'{stem}.json').write_text(json.dumps(lay, ensure_ascii=False, indent=1), encoding='utf-8')
    return lay


def thumb_styles():
    """[{id, name, style}] — the Thumbnail Maker's saved text styles, read from StudioMate ([] when it is not answering)."""
    try:
        raw = (_sm('/api/ui/settings', timeout=10) or {}).get('thambi.text_styles') or '[]'
        out = json.loads(raw) if isinstance(raw, str) else raw
    except (ReportShortError, ValueError):
        return []
    return [x for x in out if isinstance(x, dict) and x.get('style')]


def save_canvas(vid, name, image, layer):
    """The thumbnail as the wizard's canvas drew it: the words over the bare picture, in a Thumbnail Maker style. Written
    over `<stem>.jpg` (the logo mark added), the layer kept so the editor opens it again exactly as it was."""
    import base64
    from PIL import Image
    stem = _thumb_name(name)
    lay = _layers(stem)
    if not (lay.get('base') and (THUMBS / lay['base']).is_file()):
        raise ReportShortError('This thumbnail has no bare picture to put words on. Generate a new picture first.')
    head, _, b64 = str(image).partition(',')
    if not head.startswith('data:image/') or not b64:
        raise ReportShortError('No picture came from the editor.')
    im = Image.open(io.BytesIO(base64.b64decode(b64))).convert('RGB')
    base = Image.open(THUMBS / lay['base'])
    if im.size != base.size:
        im = im.resize(base.size, Image.LANCZOS)
    _logo_mark(im).save(THUMBS / f'{stem}.jpg', 'JPEG', quality=92)
    text = '\n'.join(' '.join(ln.split()) for ln in str(layer.get('text') or '').splitlines() if ln.strip())
    _save_layers(stem, {**lay, 'text': text, 'canvas': {k: layer.get(k) for k in ('style', 'styleName', 'subtitle', 'x', 'y', 'scale', 'angle', 'width', 'font')},
                        'merged': True, 'by': 'canvas', 'at': time.time()})
    _, plans = _video_plans(vid)
    for p in plans:
        r = p.get('report') or {}
        if f'/media/thumbs/{stem}.jpg' in (r.get('thumb'), r.get('thumbH')):
            shorts.patch_report(vid, p['id'], thumbAt=time.time())
    return {'name': f'{stem}.jpg', 'url': f'/media/thumbs/{stem}.jpg', 'at': time.time()}


def _thumb_src(plans, stem):
    """Which report point a thumbnail was drawn for: its layers say, else the file name matched against the shorts."""
    lay = _layers(stem)
    if lay.get('runId') and lay.get('itemId'):
        return {k: lay[k] for k in ('runId', 'itemId', 'lang', 'aspect')}
    for p in plans:
        r = p.get('report') or {}
        lang = r.get('lang') or r.get('language') or ''
        for iid in dict.fromkeys(x for x in ('+'.join(r.get('itemIds') or []), r.get('itemId')) if x):
            pre = f'r{r["runId"]}-{_iid_tag(iid)}-{lang[:2].lower()}-'
            if stem.startswith(pre) and re.fullmatch(r'(h-)?\d+', stem[len(pre):]):
                return {'runId': r['runId'], 'itemId': iid, 'lang': lang, 'aspect': '16:9' if stem[len(pre):].startswith('h-') else '9:16'}
    return None


def _video_plans(vid):
    v = db.get_video(vid, full=True)
    if not v:
        raise ReportShortError('No such video.')
    return v, [p for p in v.get('plans') or [] if (p.get('report') or {}).get('runId')]


def thumb_layers_brief(plans, stem):
    lay = _layers(stem)
    base = bool(lay.get('base')) and (THUMBS / lay['base']).is_file()
    return {'base': base, 'baseUrl': f'/media/thumbs/{lay["base"]}' if base else '', 'text': lay.get('text') or '', 'style': lay.get('style') or '', 'merged': bool(lay.get('merged')),
            'canRebuild': _thumb_src(plans, stem) is not None, 'canText': base or stem.startswith('own-'),
            'change': own_prompt(lay.get('changePrompt') or lay.get('edit') or ''), 'pair': (_pair_of(stem) + '.jpg') if _pair_of(stem) else '',
            # The wizard's text editor reopens a thumbnail exactly as it left it (2026-12-03).
            'canvas': lay.get('canvas') or None, 'aspect': lay.get('aspect') or ('16:9' if '-h-' in stem else '9:16')}


def _rebuild_src(vid, name):
    stem = _thumb_name(name)
    _, plans = _video_plans(vid)
    src = _thumb_src(plans, stem)
    if not src:
        raise ReportShortError('This picture was not drawn from a report point (your own picture or a series picture): there is nothing to redraw.')
    return stem, plans, src


def thumb_refs(vid, name):
    """The photos of people from the video Rebuild can use as references: every frame the report carries, the ones
    picked last time first, each with who it shows."""
    _, _, src = _rebuild_src(vid, name)
    st = thumb_state(src['runId'], src['itemId'], src['lang'], src['aspect'])
    refs = list(dict.fromkeys(st['picks'] + [u for u in st['refs'] if _media(u) and _media(u).exists()]))
    return {'refs': refs, 'picks': st['picks'], 'people': {u: who(src['runId'], u) for u in refs}}


def rebuild_thumb(vid, name, picks=None):
    """The picture drawn again with no words (one Gemini image call), from the point's thumbnail prompt and the chosen
    reference photos. The tile shows the bare picture until Merge lays the words on."""
    from PIL import Image
    stem, plans, src = _rebuild_src(vid, name)
    if _photos(picks):
        save_thumb(src['runId'], src['itemId'], src['lang'], src['aspect'], picks=_photos(picks))
    st = thumb_state(src['runId'], src['itemId'], src['lang'], src['aspect'])
    if not st['prompt'] or st.get('stale'):
        st = draft_thumb(src['runId'], src['itemId'], st['lang'], aspect=src['aspect'])
    if not st['picks']:
        raise ReportShortError('Pick at least one photo of the speaker.')
    data = _draw_picture(_photo_parts(src['runId'], st['picks']), st['prompt'], src['aspect'])
    im = Image.open(io.BytesIO(data)).convert('RGB')
    im.save(THUMBS / f'{stem}.base.png')
    im.save(THUMBS / f'{stem}.jpg', 'JPEG', quality=92)
    lay = _layers(stem)
    _save_layers(stem, {**lay, **src, 'base': f'{stem}.base.png', 'merged': False,
                        'text': lay.get('text') or st.get('title') or given_title(st['prompt']) or _fallback_title(src['runId'], src['itemId'], st['lang']),
                        'style': lay.get('style') or thumb_style_default()})
    _ensure_merged(stem)
    return thumb_layers_brief(plans, stem)


def set_thumb_text(vid, name, text, style, change=None):
    """The words, their style and the "change the picture" prompt kept ON the picture — saved as they are typed in the
    studio, so each picture keeps its own (Nishad, 2026-12-01: switching pictures lost them)."""
    stem = _thumb_name(name)
    _, plans = _video_plans(vid)
    text = '\n'.join(' '.join(ln.split()) for ln in str(text or '').splitlines() if ln.strip())
    style = ' '.join(str(style or '').split()) or thumb_style_default()
    lay = _layers(stem)
    _save_layers(stem, {**lay, 'text': text, 'style': style, **({'changePrompt': ' '.join(str(change).split())} if change is not None else {}),
                        'merged': False if (lay.get('text'), lay.get('style')) != (text, style) else lay.get('merged', False)})
    db.set_setting('thumb:style', style)   # the next thumbnail starts from the last style used
    return thumb_layers_brief(plans, stem)


def merge_thumb(vid, name):
    stem = _thumb_name(name)
    _, plans = _video_plans(vid)
    lay = _layers(stem)
    if not (lay.get('base') and (THUMBS / lay['base']).is_file()):
        if not stem.startswith('own-'):
            raise ReportShortError('This thumbnail has its words drawn into the picture. Press Rebuild first: it draws the picture without words.')
        shutil.copy2(THUMBS / f'{stem}.jpg', THUMBS / f'{stem}.base.png')   # your own picture is its own base
        lay = _save_layers(stem, {**lay, 'base': f'{stem}.base.png', 'text': lay.get('text') or '', 'style': lay.get('style') or thumb_style_default()})
    merge_layers(stem)
    src = _thumb_src(plans, stem)
    if src and lay.get('text'):
        e = _thumb_entry(_scripts(src['runId']), ids_of(src['itemId']), src['lang'], src['aspect'])
        if e.get('url') == f'/media/thumbs/{stem}.jpg':
            save_thumb(src['runId'], src['itemId'], src['lang'], src['aspect'], title=lay['text'].replace('\n', ' '))
    return thumb_layers_brief(plans, stem)


def delete_thumb(vid, name):
    """The thumbnail and its layers. A short that used it as its cover or YouTube picture is left without one."""
    stem = _thumb_name(name)
    v, plans = _video_plans(vid)
    url = f'/media/thumbs/{stem}.jpg'
    for p in plans:
        r = p['report']
        drop = {k: None for k in ('thumb', 'thumbH') if r.get(k) == url}
        if drop:
            shorts.save_plan(vid, p['id'], report={**r, **drop})
    for rid in {p['report']['runId'] for p in plans}:
        s = _scripts(rid)
        hit = [k for k, e in s.items() if k.startswith('thumb:') and isinstance(e, dict) and e.get('url') == url]
        if hit:
            for k in hit:
                s[k] = {**s[k], 'url': ''}
            db.set_setting(f'rs:{rid}', s)
    for f in (f'{stem}.jpg', f'{stem}.base.png', f'{stem}.json'):
        (THUMBS / f).unlink(missing_ok=True)
    return {'deleted': f'{stem}.jpg'}


def _style_spec(style):
    """The operator's words about the look, turned once into numbers the code draws with (kept per style text). The
    words of the title never pass through the model."""
    key = 'thumbspec:' + hashlib.sha1(style.encode('utf-8')).hexdigest()[:16]
    have = db.get_setting(key)
    if have:
        return have
    fonts = sorted(p.stem for p in paths.FONTS.glob('*.ttf'))
    raw = shorts._ask(
        'Turn this description of how a thumbnail title should look into drawing settings. The description: "' + style + '". '
        f'Fonts available (pick the closest; for Indian-script text prefer the NotoSansMalayalam family, Black or ExtraBold for '
        f'heavy titles): {", ".join(fonts)}. Respond ONLY with JSON: {{"font":"<one font from the list>","align":"top|middle|bottom",'
        '"size":<1.0 = normal big title, 0.6 small … 1.5 huge>,"lines":[{"color":"#RRGGBB","scale":<size of this line relative, 1.0>}, '
        '… one entry per line the description distinguishes, the last one repeats for any further lines],"outline":"#RRGGBB",'
        '"outlineWidth":<0-14 pixels at 1080 wide>,"shadow":<0-10>,"box":"#RRGGBB or empty for no box behind the words",'
        '"boxOpacity":<0-1>}', 0.1)
    spec = {'font': raw.get('font') if raw.get('font') in fonts else 'NotoSansMalayalam-Black',
            'align': raw.get('align') if raw.get('align') in ('top', 'middle', 'bottom') else 'top',
            'size': min(1.6, max(0.4, float(raw.get('size') or 1))),
            'lines': [{'color': str(x.get('color') or '#FFFFFF'), 'scale': min(2.0, max(0.4, float(x.get('scale') or 1)))}
                      for x in (raw.get('lines') or []) if isinstance(x, dict)] or [{'color': '#FFFFFF', 'scale': 1.0}],
            'outline': str(raw.get('outline') or '#000000'), 'outlineWidth': min(16, max(0, float(raw.get('outlineWidth') or 0))),
            'shadow': min(12, max(0, float(raw.get('shadow') or 0))), 'box': str(raw.get('box') or ''),
            'boxOpacity': min(1, max(0, float(raw.get('boxOpacity') or 0.6)))}
    db.set_setting(key, spec)
    return spec


def lettered(data, text, aspect, prefix):
    """A picture with no words (bytes from the image model) and `text` laid on by code in the default thumbnail style →
    JPEG bytes, the two layers kept under THUMBS as `<prefix>-<ns>` so the words can change later. For the thumbnails
    made outside the wizard (news, explainers): Gemini never draws the letters (Nishad, 2026-12-03)."""
    from PIL import Image
    stem = f'{prefix}-{time.time_ns()}'
    Image.open(io.BytesIO(data)).convert('RGB').save(THUMBS / f'{stem}.base.png')
    _save_layers(stem, {'base': f'{stem}.base.png', 'text': text, 'style': thumb_style_default(), 'aspect': aspect, 'merged': False})
    merge_layers(stem)
    return (THUMBS / f'{stem}.jpg').read_bytes()


def merge_layers(stem):
    """`<stem>.base.png` + the text in its style → `<stem>.jpg`. Drawn by libass with complex shaping (the same path as
    the shorts' subtitles), because Pillow here cannot join Malayalam letters."""
    from PIL import Image
    lay = _layers(stem)
    base = THUMBS / lay['base']
    lines = [ln.strip() for ln in (lay.get('text') or '').splitlines() if ln.strip()]
    if not lines:
        Image.open(base).convert('RGB').save(THUMBS / f'{stem}.jpg', 'JPEG', quality=92)
        _save_layers(stem, {**lay, 'merged': True})
        return
    spec = _style_spec(lay.get('style') or thumb_style_default())
    w, h = Image.open(base).size
    k = w / 1080 if h > w else h / 1080
    size = round((w * 0.095 if h > w else h * 0.11) * spec['size'])
    fam, bold = shorts._font_name(spec['font'])
    an = {'top': 8, 'middle': 5, 'bottom': 2}[spec['align']]
    box = spec['box'] if re.fullmatch(r'#?[0-9A-Fa-f]{6}', spec['box'] or '') else ''
    outc = C(box, round(255 * (1 - spec['boxOpacity']))) if box else C(spec['outline'])
    outline = round((18 if box else spec['outlineWidth']) * k)
    m = round(w * 0.06)
    head = [x.replace('WrapStyle: 2', 'WrapStyle: 0') for x in _ass_head(
        [f'Style: T,{fam},{size},&H00FFFFFF,&H00FFFFFF,{outc},&H96000000,{-1 if bold else 0},0,0,0,100,100,0,0,'
         f'{3 if box else 1},{outline},{round(spec["shadow"] * k)},{an},{m},{m},{round(h * 0.05)},1'], (w, h))]
    body = '\\N'.join(f'{{\\c{C(ls["color"])}&\\fs{round(size * ls["scale"])}}}{shorts._esc(ln)}'
                      for ln, ls in ((ln, spec['lines'][min(i, len(spec['lines']) - 1)]) for i, ln in enumerate(lines)))
    work = shorts.fresh_work(f'thumbtext-{stem[-19:]}')
    try:
        f = shorts._font_file(spec['font'])
        if f:
            shutil.copy2(f, work / f.name)
        shutil.copy2(base, work / 'base.png')
        (work / 't.ass').write_text('\n'.join(head + [f'Dialogue: 0,0:00:00.00,0:00:05.00,T,,0,0,0,,{body}']) + '\n', encoding='utf-8')
        out = paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', 'base.png', '-vf', 'ass=filename=t.ass:fontsdir=.:shaping=complex',
                         '-frames:v', '1', '-q:v', '2', 'out.jpg'], capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
        if out.returncode or not (work / 'out.jpg').is_file():
            raise ReportShortError(f'The words could not be laid on: {(out.stderr or b"").decode(errors="replace").strip()[-300:]}')
        shutil.copy2(work / 'out.jpg', THUMBS / f'{stem}.jpg')
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _save_layers(stem, {**lay, 'merged': True})


# ── render ────────────────────────────────────────────────────────────────────

def _has_audio(path):
    out = paths_run([tool('ffprobe'), '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    return bool(out.stdout.strip())


def _seconds(path):
    return analysis._media_seconds(path) or tts._duration(path)


def _ass_head(styles, size=None):
    w, h = size or (W, H)
    return ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {w}', f'PlayResY: {h}', 'WrapStyle: 2', 'ScaledBorderAndShadow: yes', '',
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
    lines, cur = [], []
    for w in ws:
        if cur and (len(cur) >= most or (face and face.getlength(' '.join(cur + [w])) > width)):
            lines.append(cur)
            cur = []
        cur.append(w)
    lines.append(cur)
    # Two lines on screen at a time (Nishad, 2026-12-04): each subtitle is a pair of lines; `brk` is where the second starts.
    groups = [(lines[i] + (lines[i + 1] if i + 1 < len(lines) else []), len(lines[i]) if i + 1 < len(lines) else 0)
              for i in range(0, len(lines), 2)]
    total = sum(len(w) + 1 for w in ws)
    out, t = [], t0
    for g, brk in groups:
        d = (t1 - t0) * sum(len(w) + 1 for w in g) / total
        out.append((t, t + d, g, brk))
        t += d
    return out


def seg_ass(path, rec_lines, start, end, opts, stamp=''):
    """The clip's subtitles: the record's lines inside the range, a few words at a time, the spoken word lit. With
    `stamp`, the moment's time in the video sits in a box just above them for the whole clip."""
    size, y = int(opts['subSize']), float(opts['subY'])
    rows = _ass_head([_style('Sub', SUB_FONT, size, C(opts['highlight']), C('#FFFFFF'), C('#000000'), '&H80000000', 1, max(3, round(size * 0.08)), 1),
                      _style('Stamp', HEAD_FONT, 42, C('#FFFFFF'), C('#FFFFFF'), C('#000000', 0x40), C('#000000', 0x40), 3, 12, 0)])
    pos = f'{{\\pos({W // 2},{int(y * H)})}}'
    if stamp:
        rows.append(f'Dialogue: 1,{shorts._ass_time(0)},{shorts._ass_time(end - start)},Stamp,,0,0,0,,'
                    f'{{\\pos({W // 2},{int(y * H - size * 1.6)})}}{shorts._esc(stamp)}')
    for i, l in enumerate(rec_lines):
        t0 = float(l['t'])
        t1 = t0 + float(l.get('d') or 3)
        if i + 1 < len(rec_lines):
            t1 = min(t1, float(rec_lines[i + 1]['t'])) if float(rec_lines[i + 1]['t']) > t0 else t1
        a, b = max(t0, start), min(t1, end)
        if b - a < 0.2:
            continue
        for p0, p1, words, brk in _phrases(l['text'], a - start, b - start, size):
            n = sum(len(w) + 1 for w in words)
            body = ''.join(('\\N' if brk and j == brk else (' ' if j else '')) + f'{{\\k{max(1, round((p1 - p0) * 100 * (len(w) + 1) / n))}}}{shorts._esc(w)}'
                           for j, w in enumerate(words))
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


def short_tag(v, r):
    """'FB 1124345660578699 · P22 · S19': the video being debunked and this short's number, on the card, in every
    caption and in the upload title (BUG-2009)."""
    t = core.source_tag(v.get('url') or '', r.get('recordId'))
    return f'{t} · S{r["sid"]}' if r.get('sid') else t


def card_ass(path, vo, tag, speaker, dur, opts, source=''):
    """The analysis: verdict badge, the headline in bold and the body in condensed type, every word lit as the voice
    reaches it, the body scrolling smoothly to keep the spoken line in view."""
    # Instructions to the voice engine in [brackets] are acted, never shown (BUG-2158); a voice made before the filter
    # still carries them in its timed words.
    keep = untagged(vo['words'])
    nh = sum(1 for i in keep if i < vo.get('nHeading', 0))
    vw_ = [vo['words'][i] for i in keep]
    words = [w['w'] for w in vw_]
    # The headline and narration sizes are settings now (`cardHead`, `cardBody`, the Audio step's sliders, BUG-2082).
    hs, bs = int(opts.get('cardHead') or 70), int(opts.get('cardBody') or 56)
    times = [(w['s'] + LEAD, w['e'] + LEAD) for w in vw_]
    hl = C(opts['highlight'])
    accent = report_html._color(tag).lstrip('#')
    acc = C('#' + accent)
    rows = _ass_head([
        _style('Badge', HEAD_FONT, int(opts.get('badgeSize') or 40), C('#FFFFFF'), C('#FFFFFF'), acc, acc, 3, round(int(opts.get('badgeSize') or 40) * 0.35), 0),
        _style('Who', BODY_FONT, 40, C('#CBD5E1'), C('#CBD5E1'), C('#000000'), '&H80000000', 1, 0, 0),
        _style('Head', HEAD_FONT, hs, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 2, 2),
        _style('Body', BODY_FONT, bs, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 1, 1),
        _style('Bar', HEAD_FONT, 10, acc, acc, acc, acc, 1, 0, 0, 7),
        _style('Src', BODY_FONT, 30, C('#94A3B8'), C('#94A3B8'), C('#000000'), '&H80000000', 1, 0, 0),
    ])
    end = shorts._ass_time(dur)
    if source:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Src,,0,0,0,,{{\\pos({W // 2},1870)\\fad(250,0)}}{shorts._esc(source)}')
    y = 250
    if tag:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Badge,,0,0,0,,{{\\pos({W // 2},{y})\\fad(250,0)}}{shorts._esc(tag.upper())}')
        y += int(opts.get('badgeSize') or 40) + 40
    if speaker:
        # The name as the channel writes it (usage dictionary: Maitreyan -> മൈത്രേയൻ, BUG-2152); the plan keeps the name the
        # face framing knows the speaker by.
        import usage
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Who,,0,0,0,,{{\\pos({W // 2},{y})\\fad(250,0)}}{shorts._esc(usage.apply(speaker))}')
        y += 60
    head_lh, body_lh, width = round(hs * 88 / 70), round(bs * 80 / 56), 930
    cols = (C('#FFFFFF'), hl, C('#FFFFFF'))
    y += 30
    for line in _wrap(words[:nh], HEAD_FONT, hs, width):
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Head,,0,0,0,,{{\\pos({W // 2},{y + head_lh // 2})\\fad(250,0)}}{_lit(line, times, 0, cols)}')
        y += head_lh
    rows.append(f'Dialogue: 1,0:00:00.00,{end},Bar,,0,0,0,,{{\\pos({W // 2 - 70},{y + 22})\\p1\\fad(250,0)}}m 0 0 l 140 0 140 8 0 8{{\\p0}}')
    top, bottom = y + 40, 1820
    view = bottom - top
    body = [[(i + nh, w) for i, w in line] for line in _wrap(words[nh:], BODY_FONT, bs, width)]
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


def title_ass(path, tag, heading, dur, opts):
    """The blackout between a contradiction's two moments: its verdict badge and its title, fading in and out."""
    acc = C(report_html._color(tag))
    rows = _ass_head([_style('Badge', HEAD_FONT, 44, C('#FFFFFF'), C('#FFFFFF'), acc, acc, 3, 14, 0),
                      _style('Head', HEAD_FONT, 72, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 2, 2)])
    lines = _wrap(heading.split(), HEAD_FONT, 72, 930)
    lh = 92
    y = H // 2 - (len(lines) * lh) // 2 + 40
    end = shorts._ass_time(dur)
    fx = f'\\fad(300,300)'
    if tag:
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Badge,,0,0,0,,{{\\pos({W // 2},{y - 90}){fx}}}{shorts._esc(tag.upper())}')
    for line in lines:
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Head,,0,0,0,,{{\\pos({W // 2},{y + lh // 2}){fx}}}{shorts._esc(" ".join(w for _, w in line))}')
        y += lh
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')


def _fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')).hexdigest()


def _stat(p):
    return [str(p), p.stat().st_size, int(p.stat().st_mtime)] if p and p.exists() else None


TITLE_HOLD = 2.6    # the blackout carrying a contradiction's title
# Every clip, title and card of a short is a saved module (named by what made it), so a change re-renders only the
# modules it touches and the join. Raise MODULE_V when the way a module is drawn changes.
MODULES = MEDIA / 'modules'
MODULE_V = 2
FADE = 0.45         # every part fades in from and out to black


def _groups(p):
    """The short's points in play order, each with its clips: [{itemId, tag, speaker, segments}]. Points whose clips
    overlap are played as one merged clip followed by each point's explanation (BUG-2153)."""
    r = p['report']
    gs = p.get('groups')
    if gs:
        return gs if p.get('book') else _merge_overlaps(gs)
    return [{'itemId': r['itemId'], 'tag': r.get('tag') or '', 'speaker': r.get('speaker') or '', 'segments': _segs(p)}]


def _merge_overlaps(groups):
    """Nishad, 2026-12-04: one moment of the video is played ONCE. Points whose clips overlap (00:05-00:10 and 00:06-00:12)
    form a cluster: the first of them plays the union of the cluster's clips (00:05-00:12, cut tight in the subtitles
    stage), and the others follow it at once with their own explanations and no clip of their own. A later point of a
    cluster moves up next to the first. Inserted videos keep the short exactly as laid out."""
    if any(g.get('insert') for g in groups):
        return groups
    n = len(groups)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a in range(n):
        for b in range(a + 1, n):
            if any(x['range'][0] < y['range'][1] and y['range'][0] < x['range'][1] for x in groups[a]['segments'] for y in groups[b]['segments']):
                parent[find(b)] = find(a)
    out, done = [], set()
    for i in range(n):
        c = find(i)
        if c in done:
            continue
        done.add(c)
        members = [j for j in range(n) if find(j) == c]
        if len(members) == 1:
            out.append(groups[i])
            continue
        merged = []
        for a, b in sorted(list(sg['range']) for j in members for sg in groups[j]['segments']):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        out.append({**groups[members[0]], 'segments': [{'range': [round(a, 3), round(b, 3)], 'at': a, 'merged': True} for a, b in merged]})
        out += [{**groups[j], 'segments': []} for j in members[1:]]
    return out


def _voice_of(r, iid):
    """A point's voice-over by its id: the voices are kept in the report's point order, the play order can differ."""
    ids = r.get('itemIds') or [r['itemId']]
    vs = r.get('voices') or []
    return vs[ids.index(iid)] if iid in ids and ids.index(iid) < len(vs) else {}


PREVIEW_W, PREVIEW_H = 540, 960
WELCOME = 'welcome'   # Point 0: the operator's own welcome, recorded on camera, played before the first clip


def render(v, pid, progress, preview=None):
    """`preview` = {itemId, voice, score}: only that point (its clips, card, pictures, map, the progress report when it
    is the last point), at 540x960, without outro, music or watermark, into media/previews → its path. Nothing of the
    short's renders changes (Nishad, 2026-12-03: a quick look at each point before the real render).

    The short is made of saved modules, then joined. Each point is its clips (tracked crop, subtitles, and with
    several clips each one's time; a contradiction gets a titled blackout after its first clip), then its analysis
    card, every part fading in from and out to black. The join puts the outro last, lays the
    score under everything but the outro and the Kaipps Cafe watermark over it all. One point is a Short and must stay
    under 3:00; several points make a longer vertical video, as long as they need."""
    W, H = (PREVIEW_W, PREVIEW_H) if preview else (shorts.W, shorts.H)
    p = shorts.get_plan(v, pid)
    r = p['report']
    opts = {**DEFAULTS, **(r.get('opts') or {})}
    groups = _groups(p)
    said = r.get('voices') or ([r['voice']] if r.get('voice') else [])
    points = [g for g in groups if not g.get('insert')]
    if preview:
        voices = [preview['voice'] if not g.get('insert') and g.get('itemId') == preview['itemId'] else None for g in groups]
    else:
        if len(said) != len(points):
            raise ReportShortError('The voice-over is missing.')
        # Each point's voice-over, by its point id: merged clips can change the play order (BUG-2153).
        vmap = dict(zip(r.get('itemIds') or [r['itemId']], said))
        voices = [None if g.get('insert') else vmap.get(g.get('itemId')) for g in groups]
    skip = lambda g: bool(preview) and (bool(g.get('insert')) or g.get('itemId') != preview['itemId'])
    voice_fs = [MEDIA / vo['url'][len('/media/'):] if vo else None for vo in voices]
    for g in groups:
        if g.get('insert') and not _exists(g['insert']):
            raise ReportShortError(f'The inserted video "{g.get("name") or ""}" is no longer on disk.')
    rec = db.get_record(r['recordId']) or {}
    src = videos._file(v)
    if opts.get('fullRes') and not preview:
        try:
            src = shorts.full_source(v, progress)
        except Exception as e:
            log.info('full-resolution source unavailable for video %s, using the preview copy: %s', v['id'], e)
    vw, vh = shorts._dims(src)
    cw = shorts._even(min(vw, vh * 9 / 16))
    ch = shorts._even(min(vh, cw * 16 / 9))
    cy = int((vh - ch) / 2)
    single = len(groups) == 1 and len(groups[0]['segments']) == 1

    def path_of(sg):
        hit = _cached(p.get('tracks'), sg['range']) or (p.get('track') if single else None) or {}
        return hit.get('path') or []

    def lines_of(sg):
        hit = _cached(p.get('clipSubsList'), sg['range']) or (p.get('clipSubs') if single else None) or {}
        return hit.get('lines') or rec.get('lines') or []

    def keep_of(sg):
        """A merged clip's tight cut (BUG-2153): the stretches kept, in the source's seconds; [] = the clip whole."""
        return (_cached(p.get('clipSubsList'), sg['range']) or {}).get('keep') or [] if sg.get('merged') else []

    def seg_len(sg):
        k = keep_of(sg)
        return sum(b - a for a, b in k) if k else sg['range'][1] - sg['range'][0]

    outro = asset('outros', opts.get('outro'))
    music = asset('music', opts.get('music'))
    cards = [LEAD + vo['dur'] + TAIL if vo else 0.0 for vo in voices]
    # A point can play its approved camera take in place of its card and AI voice (BUG-2103).
    import takes
    take_fs = [None if g.get('insert') else takes.used(r, g.get('itemId')) for g in groups]
    cards = [_seconds(take_fs[gi]) if take_fs[gi] else c for gi, c in enumerate(cards)]
    welcome_f = None if preview else takes.used(r, WELCOME)
    wdur = _seconds(welcome_f) if welcome_f else 0.0
    sv = (preview.get('score') if preview else r.get('scoreVoice') if r.get('scoreFor') else None)
    sv_f = MEDIA / sv['url'][len('/media/'):] if sv else None
    sv = sv if sv_f and sv_f.exists() else None
    sdur = LEAD + sv['dur'] + TAIL if sv else 0.0
    titled = [False for _ in groups]   # no silent title break between a contradiction's clips (Nishad, 2026-12-04)
    # A short source, or points whose clips are the same seconds over again: the clip plays ONCE (the span of every
    # point's moments), then every point's narration back to back (Nishad, 2026-11-30, BUG-2010). Repeating the same
    # ten seconds before each card wasted the viewer's time.
    segs_all = sorted((sg for g in groups if not g.get('insert') for sg in g['segments']), key=lambda sg: sg['range'][0])
    union = [segs_all[0]['range'][0], max(sg['range'][1] for sg in segs_all)] if segs_all else None
    vdur = float(v.get('duration') or rec.get('duration') or 0)
    # A short laid out by a slide book plays the book's clips exactly as given, so it never merges them (BUG-2063).
    one_clip = bool(union) and len(points) > 1 and not p.get('book') and not any(g.get('insert') for g in groups) and (
        (0 < vdur <= SHORT_SOURCE) or sum(sg['range'][1] - sg['range'][0] for sg in segs_all) > 1.3 * (union[1] - union[0]))
    if one_clip:
        union[1] = min(union[1], union[0] + MAX_CLIP_TIME)
        titled = [False for _ in groups]
        lengths = [cards[gi] for gi, g in enumerate(groups)]
        lengths[0] += union[1] - union[0]
    else:
        lengths = [float(g['dur']) if g.get('insert') else
                   sum(seg_len(sg) for sg in g['segments']) + (TITLE_HOLD if titled[gi] else 0) + cards[gi]
                   for gi, g in enumerate(groups)]
    odur = _seconds(outro) if outro else 0.0
    main = wdur + sum(lengths) + sdur
    total = main + odur
    if len(groups) == 1 and total > shorts.LIMIT and not preview:
        raise ReportShortError(f'This short would run {total:.0f} s: shorten the script or the range (a Short is under 3:00).')

    # A preview works in its own folder: one shared with the render (or another preview) was emptied under it when the
    # other started ("seg4_0.ass: No such file", P50 point 5, 2026-12-04).
    pv = f'-pv-{str(preview["itemId"]).replace(".", "_")}' if preview else ''
    work = shorts.fresh_work(f'rshort-{v["id"]}-{pid}{pv}')
    for stem in {SUB_FONT, HEAD_FONT, BODY_FONT}:
        f = shorts._font_file(stem)
        if f:
            shutil.copy2(f, work / f.name)
    for gi, g in enumerate(groups):
        if g.get('insert') or skip(g):
            continue
        many = len(g['segments']) > 1
        for si, sg in enumerate(g['segments']):
            seg_ass(work / f'seg{gi}_{si}.ass', lines_of(sg), sg['range'][0], sg['range'][1], opts,
                    report_html._clock(sg['at']) if many and sg.get('at') is not None else '')
        card_ass(work / f'card{gi}.ass', voices[gi], g['tag'], g['speaker'], cards[gi], opts, short_tag(v, r))
        if titled[gi]:
            title_ass(work / f'title{gi}.ass', g['tag'], voices[gi].get('heading') or p['title'], TITLE_HOLD, opts)
    # Faces and phone numbers pixelated in every clip of a private-platform video (privacy.py, BUG-1999): each segment
    # becomes a blurred copy at the source's size and rate, kept with the modules, and the clip module reads that.
    blur = privacy.blur_on(p, v)

    def blurred(s0, sd):
        out = MODULES / f'blur-{_fingerprint({"src": _stat(src), "range": [s0, sd], "v": 1})[:24]}.mp4'
        if not (out.is_file() and out.stat().st_size):
            MODULES.mkdir(parents=True, exist_ok=True)
            privacy.blur_clip(src, s0, sd, out, progress)
        return out

    # The original's background music taken out of every clip (Nishad, 2026-12-01; `stripMusic`, on by default):
    # Demucs keeps the voice, the picture is untouched. A clip is cut (and blurred first when asked) into a cached
    # module; without Demucs the clip is used as it is and the log says so.
    strip = bool(opts.get('stripMusic', True))

    def voc(s0, sd):
        """The clip's music-free module path, and the cut (or blurred copy) it is made from."""
        base = blurred(s0, sd) if blur else None
        out = MODULES / f'voc-{_fingerprint({"src": _stat(base or src), "range": None if base else [s0, sd], "v": 1})[:24]}.mp4'
        if out.is_file() and out.stat().st_size:
            return out, None
        MODULES.mkdir(parents=True, exist_ok=True)
        cut = base
        if not cut:
            cut = MODULES / f'cut-{_fingerprint({"src": _stat(src), "range": [s0, sd], "v": 1})[:24]}.mp4'
            if not (cut.is_file() and cut.stat().st_size):
                paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{s0:.3f}', '-t', f'{sd:.3f}', '-i', str(src), *venc(14),
                           '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', str(cut)], check=True, capture_output=True, creationflags=NO_WINDOW)
        return out, cut

    def clean_all():
        """Every clip this render plays, its music taken out in ONE Demucs run (BUG-2147). A failure here is logged and
        each clip then tries on its own, as before."""
        ranges = [(union[0], union[1] - union[0])] if one_clip else [
            (sg['range'][0], sg['range'][1] - sg['range'][0]) for g in groups if not g.get('insert') and not skip(g) for sg in g['segments']]
        pairs = [(cut, out) for out, cut in (voc(s0, sd) for s0, sd in dict.fromkeys(ranges)) if cut]
        try:
            privacy.strip_music_many(pairs, progress)
        except Exception as e:
            log.warning('music not removed in one run (%d clips): %s', len(pairs), e)

    def clean(s0, sd):
        out, cut = voc(s0, sd)
        if not cut:
            return out
        try:
            privacy.strip_music(cut, out, progress)
        except Exception as e:
            log.warning('music not removed from %s: %s', cut.name, e)
            db.log_activity('stage', 'Remove music', vid=v['id'], pid=pid, ok=False, error=str(e)[:300])
            return cut
        return out

    def clip_input(s0, sd):
        if strip:
            return ['-i', str(clean(s0, sd))]
        return ['-i', str(blurred(s0, sd))] if blur else ['-ss', f'{s0:.3f}', '-t', f'{sd:.3f}', '-i', str(src)]

    if one_clip:
        seg_ass(work / 'union.ass', lines_of(segs_all[0]), union[0], union[1], opts, '')
    fp = _fingerprint({'src': _stat(src), 'groups': [[sg['range'] for sg in g['segments']] for g in groups], 'crop': [cw, ch], 'blur': blur, 'oneClip': union if one_clip else None,
                       'tracks': [path_of(sg) for g in groups for sg in g['segments']], 'voices': [_stat(f) for f in voice_fs if f], 'inserts': [_stat(Path(g['insert'])) for g in groups if g.get('insert')],
                       'takes': [_stat(f) for f in take_fs if f], **({'welcome': _stat(welcome_f)} if welcome_f else {}),
                       'ass': sorted((f.name, f.read_text(encoding='utf-8')) for f in work.glob('*.ass')),
                       'outro': _stat(outro), 'music': _stat(music), 'logo': _stat(LOGO_PNG), 'opts': opts, 'v': 7,
                       'score': [_stat(sv_f), sv['rows'], sv['at']] if sv else None})
    same = None if preview else next((x for x in p.get('renders') or [] if x.get('hash') == fp and (MEDIA / x['url'][len('/media/'):]).exists()), None)
    if same:
        # Nothing that goes into the video changed: the existing render is the current one — no encode, no error.
        shutil.rmtree(work, ignore_errors=True)
        progress(f'Nothing changed since the render of {time.strftime("%d %b %H:%M", time.localtime(same["at"]))} — kept')
        shorts.save_plan(v['id'], pid, renders=[same] + [x for x in p.get('renders') or [] if x is not same])
        return
    if strip:
        clean_all()

    norm = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    full = bool(opts.get('fullRes'))
    ff = [tool('ffmpeg'), '-y', '-loglevel', 'error']

    # ── the modules: every clip, title and card is its own saved file, reused while its inputs are unchanged ──
    # A preview's modules live apart, so the render's clean-up of unused modules never takes them.
    mod_dir = MODULES / 'preview' if preview else MODULES
    mod_dir.mkdir(parents=True, exist_ok=True)
    enc = [*venc(30 if preview else 12, 'ultrafast' if preview else 'veryfast'), '-pix_fmt', 'yuv420p', '-r', '30', '-c:a', 'pcm_s16le']
    made, reused = [], []
    part_at = [None, (0, 0)]   # the part being worked on and the counts when it started

    def said_part():
        # Each part says whether it was made new or reused from the last render (2026-12-04).
        if part_at[0] is None or preview or len(groups) < 2:
            return
        m, u = len(made) - part_at[1][0], len(reused) - part_at[1][1]
        progress(f'Part {part_at[0] + 1} of {len(groups)}: ' + ('reused from the last render' if not m else f'{m} piece{"s" if m != 1 else ""} made new' + (f', {u} reused' if u else '')))
        part_at[0] = None

    def module(kind, key, inputs, graph, before=None):
        out = mod_dir / f'{kind}-{_fingerprint({"key": key, "graph": graph, "v": MODULE_V})[:24]}.mov'
        if out.is_file() and out.stat().st_size:
            reused.append(out.name)
            return out
        if before:
            before()
        gf = work / f'{out.stem}.txt'
        gf.write_text(graph, encoding='utf-8')
        part = work / f'{out.stem}.part.mov'
        paths_run([*ff, *inputs, '-/filter_complex', gf.name, '-map', '[vc]', '-map', '[ac]', *enc, str(part)],
                  check=True, capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
        part.replace(out)
        made.append(out.name)
        return out

    ass = lambda name: (work / name).read_text(encoding='utf-8')

    def take_graph(dur):
        return (f'[0:v]trim=duration={dur:.3f},split[b][f];[b]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,eq=brightness=-0.15[bg];'
                f'[f]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p,'
                f'fade=t=in:d={FADE:.3f},fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE:.3f}[vc];'
                f'[0:a]{norm},afade=t=in:d=0.05,afade=t=out:st={max(0.0, dur - 0.2):.3f}:d=0.2,apad=whole_dur={dur:.3f},atrim=duration={dur:.3f}[ac]')

    parts_of = []
    if welcome_f:
        parts_of.append(module('take', {'src': _stat(welcome_f), 'dur': wdur}, ['-i', str(welcome_f)], take_graph(wdur)))
    lseg = None   # the clip a card without its own (the rest of a book segment) takes its frame from
    for gi, g in enumerate(groups):
        if skip(g):
            lseg = segs_all[0] if one_clip else (g['segments'][-1] if g.get('segments') else lseg)
            continue
        said_part()
        part_at[0], part_at[1] = gi, (len(made), len(reused))
        progress('Rendering the preview' if preview else f'Part {gi + 1} of {len(groups)}…' if len(groups) > 1 else 'Rendering the report short')
        if g.get('insert'):
            ins = Path(g['insert'])
            dur = float(g['dur'])
            audio = (f'[0:a]{norm},afade=t=in:d=0.12,afade=t=out:st={max(0.0, dur - 0.35):.3f}:d=0.35,apad=whole_dur={dur:.3f},atrim=duration={dur:.3f}[ac]'
                     if _has_audio(ins) else f'anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f}[ac]')
            graph = (f'[0:v]trim=duration={dur:.3f},split[b][f];[b]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,eq=brightness=-0.15[bg];'
                     f'[f]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p,'
                     f'fade=t=in:d={FADE:.3f},fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE:.3f}[vc];{audio}')
            parts_of.append(module('insert', {'src': _stat(ins), 'dur': dur}, ['-i', str(ins)], graph))
            continue
        if one_clip:
            if gi == 0 or preview:
                u0, u1 = union
                ud = u1 - u0
                graph = (f"[0:v]crop=w={cw}:h={ch}:x='{facetrack.crop_x_expr(path_of(segs_all[0]), vw, cw)}':y={cy},scale={W}:{H},setsar=1,fps=30,"
                         f"format=yuv420p,ass=filename=union.ass:fontsdir=.:shaping=complex,"
                         f"fade=t=in:d={FADE:.3f},fade=t=out:st={max(0.0, ud - FADE):.3f}:d={FADE:.3f}[vc];"
                         f'[0:a]{norm},afade=t=in:d=0.12,afade=t=out:st={max(0.0, ud - 0.35):.3f}:d=0.35[ac]')
                clip_in = clip_input(u0, ud)
                parts_of.append(module('clip', {'src': _stat(src), 'range': [u0, u1], 'ass': ass('union.ass'), 'blur': blur, 'strip': strip}, clip_in, graph))
            segs = []
        else:
            segs = g['segments']
        for si, sg in enumerate(segs):
            s0, s1 = sg['range']
            keep = keep_of(sg)
            sd = seg_len(sg)
            # The tight cut of a merged clip: hard cuts AFTER the face crop and the subtitles, which follow the source's clock.
            sel = '+'.join(f'between(t,{a - s0:.3f},{b - s0:.3f})' for a, b in keep)
            vcut = f"select='{sel}',setpts=N/FRAME_RATE/TB," if keep else ''
            acut = f"aselect='{sel}',asetpts=N/SR/TB," if keep else ''
            graph = (f"[0:v]crop=w={cw}:h={ch}:x='{facetrack.crop_x_expr(path_of(sg), vw, cw)}':y={cy},scale={W}:{H},setsar=1,fps=30,"
                     f"format=yuv420p,ass=filename=seg{gi}_{si}.ass:fontsdir=.:shaping=complex,{vcut}"
                     f"fade=t=in:d={FADE:.3f},fade=t=out:st={max(0.0, sd - FADE):.3f}:d={FADE:.3f}[vc];"
                     f'[0:a]{acut}{norm},afade=t=in:d=0.12,afade=t=out:st={max(0.0, sd - 0.35):.3f}:d=0.35[ac]')
            clip_in = clip_input(s0, s1 - s0)
            parts_of.append(module('clip', {'src': _stat(src), 'range': [s0, s1], **({'keep': keep} if keep else {}), 'ass': ass(f'seg{gi}_{si}.ass'), 'blur': blur, 'strip': strip},
                                   clip_in, graph))
            if titled[gi] and si == 0:
                graph = (f'color=c=black:s={W}x{H}:r=30:d={TITLE_HOLD:.3f},format=yuv420p,ass=filename=title{gi}.ass:fontsdir=.:shaping=complex[vc];'
                         f'anullsrc=r=48000:cl=stereo,atrim=duration={TITLE_HOLD:.3f}[ac]')
                parts_of.append(module('title', {'ass': ass(f'title{gi}.ass')}, [], graph))
        lseg = segs_all[0] if one_clip else (g['segments'][-1] if g['segments'] else lseg)
        last = union if one_clip else lseg['range']
        still = work / f'last{gi}.png'
        card = cards[gi]
        at = max(0.0, last[1] - 0.08)
        left = int(facetrack.left_at(path_of(lseg), last[1] - last[0], vw, cw))
        bg = (at, left)
        if take_fs[gi]:
            tf = take_fs[gi]
            parts_of.append(module('take', {'src': _stat(tf), 'dur': card}, ['-i', str(tf)], take_graph(card)))
            continue
        # The Wikipedia pictures (BUG-2013): each one an input looped for its hold, faded in and out through its alpha,
        # shifted to its moment and filling the whole vertical screen OVER the text, under the fade. A tall picture is
        # cropped to fill; a wide one sits whole across the middle over a blurred, screen-filling copy of itself.
        pics = [x for x in (voices[gi].get('pics') or []) if shorts.pic_path(x['url']) and x['to'] > x['from']]
        # The map tour (BUG-2090) is drawn FIRST and the pictures and charts over it (Nishad, 2026-12-04, BUG-2159: four
        # pictures placed during a map, one shown — they used to give way to it).
        mp = voices[gi].get('map') if voices[gi] else None
        mp_f = _media(mp['url']) if mp else None
        mp = mp if mp_f and mp_f.exists() else None
        # The scene plan's study paper cut or chart (BUG-2117): a full-frame clip with its own alpha, over the text.
        clips = [x for x in (voices[gi].get('clips') or []) if _media(x['url']) and _media(x['url']).exists() and x['to'] > x['from']]
        # A picture ends where the next begins, so two never sit on top of each other.
        pics = sorted(pics, key=lambda x: x['from'])
        pics = [{**x, 'to': min(x['to'], pics[j + 1]['from'])} if j + 1 < len(pics) else x for j, x in enumerate(pics)]
        pics = [x for x in pics if x['to'] - x['from'] >= 0.8]
        pic_in, pic_g, cur, cred_in = [], [], 'c0', []
        if mp:
            k = 2 + len(pics) + len(clips)
            mscale = f'scale={W}:-2,' if preview else ''
            pic_g.append(f'[{k}:v]{mscale}format=rgba,fade=t=in:st=0:d=0.25:alpha=1,setpts=PTS-STARTPTS+{mp["from"]:.3f}/TB[mp]')
            pic_g.append(f'[{cur}][mp]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass:format=auto[cm]')
            cur = 'cm'
        for j, x in enumerate(pics):
            d = x['to'] - x['from']
            pic_in += ['-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', str(shorts.pic_path(x['url']))]
            cover = f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1'
            if _pic_ratio(shorts.pic_path(x['url'])) <= 0.9:
                fill = f'[{2 + j}:v]{cover},'
            else:
                fill = (f'[{2 + j}:v]split[pa{j}][pb{j}];[pa{j}]{cover},gblur=sigma=40,eq=brightness=-0.25[pg{j}];'
                        f'[pb{j}]scale={W}:-2,setsar=1[pf{j}];[pg{j}][pf{j}]overlay=0:(H-h)/2,')
            # Upscaled 2x first so zoompan's whole-pixel steps don't make the slow zoom judder.
            nf = max(1, round(d * 30))
            ef = max(1, min(round(PIC_ZOOM_IN * 30), nf // 3))
            zz = PIC_ZOOM_HOLD - 1
            zoom = (f"scale={W * 2}:{H * 2},zoompan=z='if(lt(on,{ef}),1+{zz:.4f}*on/{ef},if(gt(on,{nf - ef}),1+{zz:.4f}*max(0,{nf}-on)/{ef},{PIC_ZOOM_HOLD}))':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps=30,")
            fd = ef / 30
            pic_g.append(f'{fill}{zoom}format=rgba,fade=t=in:st=0:d={fd:.3f}:alpha=1,fade=t=out:st={max(0.0, d - fd):.3f}:d={fd:.3f}:alpha=1,'
                         f'setpts=PTS-STARTPTS+{x["from"]:.3f}/TB[p{j}]')
            pic_g.append(f'[{cur}][p{j}]overlay=x=0:y=0:eof_action=pass:format=auto[c{j + 1}]')
            cur = f'c{j + 1}'
        # Each picture's credit, small at the bottom while it shows.
        for j, x in enumerate(pics):
            cf = credit_png(work / f'credit{gi}_{j}.png', pic_credit(x['url']), W)
            if not cf:
                continue
            k = 2 + len(pics) + len(clips) + (1 if mp else 0) + len(cred_in)
            cred_in.append((cf, x['to'] - x['from']))
            pic_g.append(f'[{k}:v]format=rgba,fade=t=in:st=0:d=0.3:alpha=1,fade=t=out:st={max(0.0, x["to"] - x["from"] - 0.3):.3f}:d=0.3:alpha=1,'
                         f'setpts=PTS-STARTPTS+{x["from"]:.3f}/TB[cr{j}]')
            pic_g.append(f'[{cur}][cr{j}]overlay=x=0:y=H-h-{round(H * 0.035)}:eof_action=pass:format=auto[ck{j}]')
            cur = f'ck{j}'
        for j, x in enumerate(clips):
            k, d = 2 + len(pics) + j, x['to'] - x['from']
            pic_in += ['-i', str(_media(x['url']))]
            pic_g.append(f'[{k}:v]scale={W}:{H},trim=duration={d:.3f},format=rgba,fade=t=in:st=0:d=0.3:alpha=1,'
                         f'fade=t=out:st={max(0.0, d - 0.4):.3f}:d=0.4:alpha=1,setpts=PTS-STARTPTS+{x["from"]:.3f}/TB[q{j}]')
            pic_g.append(f'[{cur}][q{j}]overlay=x=0:y=0:eof_action=pass:format=auto[d{j}]')
            cur = f'd{j}'
        if mp:
            pic_in += ['-i', str(mp_f)]   # its input sits after the pictures and clips; the graph overlays it first
        for cf, d in cred_in:
            pic_in += ['-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', str(cf)]
        graph = (f'[0:v]crop={cw}:{ch}:{left}:{cy},scale={W}:{H},setsar=1,gblur=sigma=30,eq=brightness=-0.30:saturation=0.7,fps=30,'
                 f'format=yuv420p,ass=filename=card{gi}.ass:fontsdir=.:shaping=complex[c0];' + ''.join(g_ + ';' for g_ in pic_g) +
                 f'[{cur}]format=yuv420p,fade=t=in:d={FADE:.3f},fade=t=out:st={card - FADE:.3f}:d={FADE:.3f}[vc];'
                 f'[1:a]{norm},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={card:.3f},atrim=duration={card:.3f}[ac]')
        parts_of.append(module('card', {'src': _stat(src), 'still': at, 'voice': _stat(voice_fs[gi]), 'ass': ass(f'card{gi}.ass'),
                                        'pics': [[_stat(shorts.pic_path(x['url'])), x['from'], x['to'], pic_credit(x['url'])] for x in pics],
                                        'clips': [[_stat(_media(x['url'])), x['from'], x['to']] for x in clips],
                                        'map': [_stat(mp_f), mp['from']] if mp else None},
                               ['-loop', '1', '-framerate', '30', '-t', f'{card:.3f}', '-i', str(still), '-i', str(voice_fs[gi]), *pic_in], graph,
                               before=lambda at=at, still=still: paths_run([*ff, '-ss', f'{at:.3f}', '-i', str(src), '-frames:v', '1', str(still)],
                                                                           check=True, capture_output=True, creationflags=NO_WINDOW)))
    # The progress report (BUG-2057): the last point's frame blurred behind the report card, the sarcastic voice, and a
    # ding for each number as it is said.
    if sv:
        at, left = bg
        still = work / 'score.png'
        score_ass(work / 'score.ass', sv, sdur)
        # The ding: the sound and its level chosen in the Audio step (`scoreDing`, `scoreDingDb`, BUG-2066); '' = none.
        ding = shorts.sfx_path(opts['scoreDing']) if opts.get('scoreDing') else None
        ding_db = float(opts.get('scoreDingDb') or 0)
        dings = [LEAD + max(0.0, a - 0.05) for a in sv['at']] if ding else []
        graph = (f'[0:v]crop={cw}:{ch}:{left}:{cy},scale={W}:{H},setsar=1,gblur=sigma=34,eq=brightness=-0.38:saturation=0.6,fps=30,'
                 f'format=yuv420p,ass=filename=score.ass:fontsdir=.:shaping=complex,fade=t=in:d={FADE:.3f},fade=t=out:st={sdur - FADE:.3f}:d={FADE:.3f}[vc];'
                 f'[1:a]{norm},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={sdur:.3f},atrim=duration={sdur:.3f}[sv]')
        if dings:
            graph += (f';[2:a]{norm},volume={ding_db:.1f}dB,asplit={len(dings)}' + ''.join(f'[d{k}]' for k in range(len(dings))) + ';'
                      + ''.join(f'[d{k}]adelay={int(t * 1000)}:all=1[e{k}];' for k, t in enumerate(dings))
                      + '[sv]' + ''.join(f'[e{k}]' for k in range(len(dings)))
                      + f'amix=inputs={len(dings) + 1}:duration=first:normalize=0,atrim=duration={sdur:.3f}[ac]')
        else:
            graph = graph.replace('[sv]', '[ac]')
        parts_of.append(module('score', {'src': _stat(src), 'still': at, 'voice': _stat(sv_f), 'ass': ass('score.ass'), 'dings': dings, 'ding': _stat(ding) if ding else None},
                               ['-loop', '1', '-framerate', '30', '-t', f'{sdur:.3f}', '-i', str(still), '-i', str(sv_f),
                                *(['-i', str(ding)] if dings else [])], graph,
                               before=lambda at=at, still=still: paths_run([*ff, '-ss', f'{at:.3f}', '-i', str(src), '-frames:v', '1', str(still)],
                                                                           check=True, capture_output=True, creationflags=NO_WINDOW)))
    said_part()
    log.info('report short %s: %d modules made, %d reused', pid, len(made), len(reused))
    # Shown in the Render log: only what changed is made again; the rest comes from the last render.
    progress(f'Joining: {len(made)} part{"s" if len(made) != 1 else ""} made new, {len(reused)} reused from the last render')

    # ── the join: every chunk, outro; score and watermark over it ──
    progress('Joining the parts' if len(groups) > 1 else 'Finishing the report short')
    inputs, g_, parts = [], [], 0

    def add(*args):
        inputs.extend(args)
        return sum(1 for x in inputs if x == '-i') - 1

    for c in parts_of:
        k = add('-i', str(c))
        g_.append(f'[{k}:v]setsar=1,fps=30,format=yuv420p[v{parts}]')
        g_.append(f'[{k}:a]{norm}[a{parts}]')
        parts += 1
    if preview:
        outro = music = None
        total = main
    if outro:
        k = add('-i', str(outro))
        g_.append(f'[{k}:v]split[ob][of];[ob]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30,'
                  f'eq=brightness=-0.15[obg];[of]scale={W}:{H}:force_original_aspect_ratio=decrease[ofg];'
                  f'[obg][ofg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p,fade=t=in:d={FADE:.3f}[v{parts}]')
        g_.append(f'[{k}:a]{norm},apad=whole_dur={odur:.3f},atrim=duration={odur:.3f}[a{parts}]' if _has_audio(outro)
                  else f'anullsrc=r=48000:cl=stereo,atrim=duration={odur:.3f}[a{parts}]')
        parts += 1
    g_.append(''.join(f'[v{i}][a{i}]' for i in range(parts)) + f'concat=n={parts}:v=1:a=1[vc][ac]')
    vmap = '[vc]'
    if opts.get('watermark', True) and LOGO_PNG.exists() and not preview:
        k = add('-loop', '1', '-i', str(LOGO_PNG))
        g_.append(f'[{k}:v]crop=746:746:143:128,scale={WM_SIZE}:-1,format=rgba,colorchannelmixer=aa={WM_ALPHA}[wm];'
                  f'[vc][wm]overlay=W-w-{WM_MARGIN}:{WM_MARGIN}:shortest=1:format=auto,format=yuv420p[vw]')
        vmap = '[vw]'
    amap = '[ac]'
    if music:
        k = add('-stream_loop', '-1', '-i', str(music))
        mdur = main + (odur if opts.get('musicUnderOutro') else 0)
        g_.append(f'[{k}:a]{norm},atrim=duration={mdur:.3f},volume={float(opts["musicGain"]):.1f}dB,afade=t=in:d=0.8,'
                  f'afade=t=out:st={max(0.0, mdur - 1.5):.3f}:d=1.5,apad=whole_dur={total:.3f}[mus]')
        if opts.get('duck', True):
            g_.append('[ac]asplit[am][asc];[mus][asc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[md];'
                      '[am][md]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        else:
            g_.append('[ac][mus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]')
        amap = '[aout]'
    (work / 'graph.txt').write_text(';\n'.join(g_), encoding='utf-8')
    out_dir = MEDIA / ('previews' if preview else 'shorts')
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (f'v{v["id"]}-p{pid}-{re.sub(r"[^0-9.]", "", preview["itemId"])}-{int(time.time())}.mp4' if preview
                     else f'v{v["id"]}-r{pid}-{int(time.time())}.mp4')
    # The GPU (BUG-2150): a 35-minute join took 7.5 min on NVENC against ~50 on the CPU at -preset medium.
    quality = venc(30, 'veryfast', ':0') if preview else venc(19, 'medium', ':0') if full else venc(21, 'veryfast', ':0')
    paths_run([*ff, *inputs, '-/filter_complex', 'graph.txt',
                    '-map', vmap, '-map', amap, *quality,
                    '-pix_fmt:v:0', 'yuv420p', '-r:v:0', '30', '-c:a', 'aac', '-b:a', '128k' if preview else '192k', '-movflags', '+faststart', str(out)],
                   check=True, capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
    shutil.rmtree(work, ignore_errors=True)
    if preview:
        return out
    p = shorts.get_plan(db.get_video(v['id']), pid)
    renders = [{'url': f'/media/shorts/{out.name}', 'length': round(total, 2), 'saved': '', 'at': time.time(), 'full': full, 'oneClip': bool(one_clip),
                'source': f'{vw}x{vh}', 'hash': fp, 'blur': bool(blur), 'modules': [x.name for x in parts_of], 'takes': [_stat(f) for f in take_fs if f],
                'welcome': _stat(welcome_f) if welcome_f else None}] + (p.get('renders') or [])
    shorts.save_plan(v['id'], pid, renders=renders, length=round(total, 2))
    # Where each part starts in the finished video: the description's YouTube chapters (Nishad, 2026-12-04).
    chapters, at = ([[0.0, (r.get('welcome') or {}).get('heading') or 'Intro']] if wdur else []), wdur
    for gi, g in enumerate(groups):
        name = (g.get('name') or 'Video') if g.get('insert') else ((voices[gi] or {}).get('heading') or g.get('tag') or f'Point {gi + 1}')
        chapters.append([round(at, 2), name])
        at += lengths[gi]
    if sdur:
        chapters.append([round(at, 2), 'സ്കോർ' if (r.get('lang') or r.get('language')) == 'Malayalam' else 'The score'])
    # renderLen decides the YouTube thumbnail's shape (BUG-2088)
    shorts.patch_report(v['id'], pid, renderLen=round(total, 2), chapters=chapters)
    # Modules no render uses any more are deleted (renders are made one at a time, so none is mid-use).
    used = {m for vv in db.list_videos() for pp in vv.get('plans') or [] for rr in pp.get('renders') or [] for m in rr.get('modules') or []}
    for f in MODULES.glob('*.mov'):
        if f.name not in used:
            f.unlink(missing_ok=True)
    try:
        export(v['id'], pid)
    except Exception as e:
        log.warning('could not copy short %s into its project folder: %s', pid, e)


# The render pipeline, in order (docs/RENDER_PIPELINE.md). Every stage skips what has not changed — its cache key is
# named in the doc — so a re-render redoes only the work whose inputs moved. A new stage goes in this list and the doc.
STAGES = (('voice', 'voice', _stage_voice),            # scripts → voices (+ studies, closing line, species pictures)
          ('subtitles', 'subtitles', _stage_subs),     # each clip's own transcript
          ('framing', 'framing', _stage_framing),      # the face the vertical crop follows
          ('rendering', 'reportrender', render))       # cards + clips + score + outro → the MP4 (fingerprinted)


# ── the project folder and the upload package ─────────────────────────────────
# Every rendered report short is also kept in its report's project folder in the K-Ai-Repo checkout:
# reports/<date>-<videoId>-<en|ml>-r<run>/shorts/. That subfolder is gitignored there, and StudioMate's publisher
# leaves it in place when it rebuilds a report, so the videos never reach the public repo. Beside each video goes
# its package: the chosen title and the description with hashtags, for uploading to YouTube and Instagram by hand.

STANDARD_TAGS = ['#KaippsCafe', '#NishadKaippally']


def project_dir(run_id):
    """The report's own folder (the same name StudioMate's publisher gives it), and its shorts/ inside."""
    run = db.get_run(int(run_id))
    rec = db.get_record(run['record_id'], full=False) or {}
    vid = analysis.youtube_id(rec.get('url') or '') or 'video'
    lang = 'ml' if (run.get('usage') or {}).get('language') == 'Malayalam' else 'en'
    day = time.strftime('%Y-%m-%d', time.gmtime(run['created_at']))
    return REPORTS_REPO / 'reports' / f'{day}-{vid}-{lang}-r{run["id"]}' / 'shorts'


def _stem(p):
    r = p['report']
    title = ((r.get('package') or {}).get('title') or p['title'] or 'short')
    lang = 'ML' if (r.get('lang') or r.get('language')) == 'Malayalam' else 'EN'
    return f'{videos._safe_name(title)[:70].strip()} - {lang} - {p["id"]}'


def _owned(d, pid):
    """This short's files in the folder: they all end in its plan id (the title part may have changed since)."""
    return [f for f in d.glob(f'* - {pid}.*')] if d.exists() else []


def export(vid, pid):
    """Copies the short's newest render, and writes its package, into the report's project folder. The previous
    copy under another title is replaced. Returns the video's path there ('' when there is no render yet)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report')
    if not r:
        return ''
    d = project_dir(r['runId'])
    d.mkdir(parents=True, exist_ok=True)
    stem = _stem(p)
    # The thumbnails the short uses go beside it (BUG-2086): '<title> - ML - vertical - <id>.jpg' and '… landscape …',
    # named to end in the plan id like the rest, so a retitle and a project delete find them.
    base = stem.rsplit(' - ', 1)[0]
    thumbs = {'vertical': f'{base} - vertical - {pid}', 'landscape': f'{base} - landscape - {pid}'}
    for f in _owned(d, pid):
        if f.stem != stem and f.stem not in thumbs.values():
            f.unlink(missing_ok=True)
    for shape, url in _shapes(r).items():
        src, dest = _media(url) if url else None, d / f'{thumbs[shape]}.jpg'
        if src and src.exists():
            if not dest.exists() or dest.stat().st_size != src.stat().st_size or dest.stat().st_mtime < src.stat().st_mtime:
                shutil.copy2(src, dest)
        else:
            dest.unlink(missing_ok=True)
    saved = ''
    render = (p.get('renders') or [None])[0]
    if render and _media(render['url']) and _media(render['url']).exists():
        dest = d / f'{stem}.mp4'
        src = _media(render['url'])
        if not dest.exists() or dest.stat().st_size != src.stat().st_size or dest.stat().st_mtime < src.stat().st_mtime:
            shutil.copy2(src, dest)
        saved = str(dest)
        if render.get('saved') != saved:
            renders = [{**render, 'saved': saved}] + (p.get('renders') or [])[1:]
            shorts.save_plan(vid, pid, renders=renders)
    pk = r.get('package') or {}
    if pk.get('title') or pk.get('description'):
        tags = ' '.join(pk.get('hashtags') or STANDARD_TAGS)
        (d / f'{stem}.txt').write_text(
            f'TITLE\n{pk.get("title") or ""}\n\nDESCRIPTION\n{pk.get("description") or ""}\n\n{tags}\n'
            + (f'\nOTHER TITLES\n' + '\n'.join(t for t in pk.get('titles') or [] if t != pk.get('title')) + '\n' if pk.get('titles') else ''),
            encoding='utf-8')
    return saved


def unexport(p):
    r = p.get('report')
    if r:
        for f in _owned(project_dir(r['runId']), p['id']):
            f.unlink(missing_ok=True)


def export_all():
    """Every report short already rendered, into its project folder (once, for shorts made before this existed)."""
    n = 0
    for v in db.list_videos():
        for p in v.get('plans') or []:
            if p.get('report') and p.get('renders'):
                try:
                    if export(v['id'], p['id']):
                        n += 1
                except Exception as e:
                    log.info('export of short %s failed: %s', p['id'], e)
    return n


# ── the studies a short quotes ────────────────────────────────────────────────
# Every citation in the short's points ("(Shinde et al. 2019, Cell)", "(Clarkson 2017)") gets a DOI proposed by Gemini,
# and is kept only when Crossref's record for that DOI has the cited first author and year. A proposal that does not
# check out is dropped: no reference reaches a description from a model's memory alone.

CLOSING = {'Malayalam': 'ഈ വീഡിയോയിൽ ഉദ്ധരിച്ചിരിക്കുന്ന എല്ലാ പഠനങ്ങളും description-ൽ നൽകിയിട്ടുണ്ട്.',
           'English': 'All the studies quoted in this video are listed in the description.'}
REF_HEAD = {'Malayalam': 'ഈ വീഡിയോയിൽ ഉദ്ധരിച്ച പഠനങ്ങൾ:', 'English': 'Studies quoted in this video:'}
# The closing line of every short's narration (Nishad, 2026-11-30), after the studies line; the handle is shown on the
# card and said as the channel's name (tts.PRONOUNCE). PLUG_V on a plan's report says its voices carry it; the upload
# wizard re-renders a short whose voices were made before it.
PLUG = {'English': 'If you like the content, please like, share and subscribe. AI is not cheap! Support the channel @kaippscafe!!',
        'Malayalam': 'ഈ content ഇഷ്ടപ്പെട്ടെങ്കിൽ like ചെയ്യൂ, share ചെയ്യൂ, subscribe ചെയ്യൂ. AI cheap അല്ല! Channel-നെ support ചെയ്യൂ — @kaippscafe!!'}
PLUG_V = 1


def plug_line(lang):
    """The closing line as Nishad set it in Settings → Voice, else the built-in one."""
    own = (db.get_setting('plug') or {}).get(lang) or ''
    return ' '.join(own.split()) or PLUG.get(lang, PLUG['English'])


# ── the progress report (BUG-2057): the original video's bullshit counted, said sarcastically before the closing line ──
# The numbers are the fact-check book's (analysis.report_tally), summed over the speakers; only the bad verdicts count.
SCORE_ROWS = (('FALSE', 'False claims', 'തെറ്റായ അവകാശവാദങ്ങൾ'), ('MISLEADING', 'Misleading', 'തെറ്റിദ്ധരിപ്പിക്കുന്നവ'),
              ('UNPROVEN', 'Unproven', 'തെളിവില്ലാത്തവ'), ('FALLACY', 'Fallacies', 'ന്യായവൈകല്യങ്ങൾ'),
              ('DODGED', 'Dodged questions', 'ഒഴിഞ്ഞുമാറിയ ചോദ്യങ്ങൾ'), ('CONTRADICTION', 'Contradictions', 'സ്വയം വിരുദ്ധം'))
SCORE_TEXT = {'English': {'title': 'PROGRESS REPORT', 'total': 'Total',
                          'intro': 'Before you go, the progress report for this masterpiece.',
                          'outro': 'That is {n} problems in one single video. {closer}'},
              'Malayalam': {'title': 'പ്രോഗ്രസ് റിപ്പോർട്ട്', 'total': 'ആകെ',
                            'intro': 'പോകുന്നതിന് മുമ്പ്, ഈ മഹത്തായ വീഡിയോയുടെ progress report.',
                            'outro': 'ഒറ്റ വീഡിയോയിൽ ആകെ {n} പ്രശ്നങ്ങൾ. {closer}'}}
SCORE_TONE = 'sarcastic'
# The score's last line, one per video and never one of the last few used (Nishad, 2026-12-04: "ഗംഭീര പ്രകടനം" in every
# video). Read in the sarcastic tone; dry, never abusive.
SCORE_CLOSERS = {
    'Malayalam': ['കൊള്ളാം, നന്നായിരിക്കുന്നു.', 'വളരെ മികച്ച പ്രകടനം.', 'സ്വാഭാവികം.', 'Fantastic മച്ചാനേ!', 'വീണ്ടും വരില്ലേ ഇതുവഴി?',
                  'ഗംഭീര പ്രകടനം. അഭിനന്ദനങ്ങൾ.', 'ഇതൊരു record ആണോ എന്ന് ഒന്ന് നോക്കണം.', 'അടുത്ത വീഡിയോയ്ക്കായി കാത്തിരിക്കുന്നു.',
                  'Nobel സമ്മാനം ഉടൻ പ്രതീക്ഷിക്കാം.', 'ഇത്രയും ഒറ്റ വീഡിയോയിൽ ഒതുക്കിയതിന് ഒരു കൈയടി.', 'ശാസ്ത്രം ഇത്രയും ചിരിച്ചിട്ടില്ല.',
                  'Consistency-ക്ക് ഫുൾ മാർക്ക്.'],
    'English': ['Truly outstanding work. Take a bow.', 'A new personal best.', 'Nobel committee, take note.', 'Same time next week?',
                'Science thanks you for the material.', 'Remarkable consistency.', 'We cannot wait for the sequel.', 'Full marks for effort.'],
}
RECENT_CLOSERS = 6


def score_closer(r, lang):
    """This video's closing line: the one it already has while it is still on the list, else one not used lately."""
    import random
    pool = SCORE_CLOSERS.get(lang) or SCORE_CLOSERS['English']
    had = (r.get('scoreVoice') or {}).get('closer')
    if had in pool:
        return had
    recent = db.get_setting(f'scoreClosers:{lang}') or []
    pick = random.choice([c for c in pool if c not in recent] or pool)
    db.set_setting(f'scoreClosers:{lang}', (recent + [pick])[-RECENT_CLOSERS:])
    return pick


def score_rows(r):
    """[(key, label, n)] for the bad verdicts that are not zero, in a fixed order; [] when the video has no book."""
    run = db.get_run(int(r['runId'])) if r.get('runId') else None
    rec = db.get_record(run['record_id'], full=False) if run else None
    tally = analysis.report_tally(run, rec or {}) if run else None
    if not tally:
        return []
    ml = (r.get('lang') or r.get('language')) == 'Malayalam'
    return [(k, ml_l if ml else en, n) for k, en, ml_l in SCORE_ROWS if (n := sum(int(t.get(k) or 0) for t in tally))]


def score_on(r, rendered):
    """Is the progress report in this short? Its own switch; a short rendered before the switch existed keeps going
    without it until someone ticks it, a new one has it."""
    return bool(r['scorecard']) if 'scorecard' in r else not rendered


def score_voice(r, rows, opts):
    """The progress report read out, sarcastic, ending with the closing line. Each row's number is found in the timed
    words so its card line and its ding land as it is said."""
    lang = r.get('lang') or r.get('language') or 'English'
    t = SCORE_TEXT.get(lang, SCORE_TEXT['English'])
    lines = [f'{label}: {n}.' for _, label, n in rows]
    closer = score_closer(r, lang)
    text = ' '.join([t['intro'], *lines, t['outro'].format(n=sum(n for *_, n in rows), closer=closer), plug_line(lang)])
    v = narrate(text, lang, {**opts, 'tone': SCORE_TONE})
    words = v.get('words') or []
    at, i = [], 0
    for _, _, n in rows + [(None, None, sum(n for *_, n in rows))]:
        while i < len(words) and not re.match(rf'^\D*{n}\b', words[i]['w']):
            i += 1
        at.append(words[i]['s'] if i < len(words) else None)
        i += 1
    step = v['dur'] / (len(rows) + 2)
    at = [a if a is not None else step * (k + 1) for k, a in enumerate(at)]
    return {**v, 'rows': [[k, label, n] for k, label, n in rows], 'at': at, 'lang': lang, 'closer': closer}


def score_ass(path, sv, dur):
    """The report card: the title, then each row's number popping in as it is said, the total last in the highlight."""
    t = SCORE_TEXT.get(sv['lang'], SCORE_TEXT['English'])
    rows = _ass_head([
        _style('STitle', HEAD_FONT, 84, C('#FFD21F'), C('#FFD21F'), C('#000000'), '&H80000000', 1, 4, 2),
        _style('SLabel', BODY_FONT, 60, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 2, 1, 4),
        _style('SNum', HEAD_FONT, 96, C('#FF4D4D'), C('#FF4D4D'), C('#000000'), '&H80000000', 1, 4, 2, 6),
        _style('STotal', HEAD_FONT, 110, C('#FFD21F'), C('#FFD21F'), C('#000000'), '&H80000000', 1, 5, 2, 6),
    ])
    end = shorts._ass_time(dur)
    gap = 150
    y = max(520, (H - (len(sv['rows']) * gap + 40)) // 2)   # the rows and the total centred, the title above them
    rows.append(f'Dialogue: 2,0:00:00.00,{end},STitle,,0,0,0,,{{\\pos({W // 2},{y - 220})\\fad(300,0)}}{shorts._esc(t["title"])}')
    pop = '\\fscx40\\fscy40\\t(0,180,\\fscx115\\fscy115)\\t(180,320,\\fscx100\\fscy100)'
    for (_, label, n), a in zip(sv['rows'], sv['at']):
        s = shorts._ass_time(LEAD + max(0.0, a - 0.15))
        rows.append(f'Dialogue: 1,{s},{end},SLabel,,0,0,0,,{{\\pos(110,{y})\\fad(200,0)}}{shorts._esc(label)}')
        rows.append(f'Dialogue: 1,{s},{end},SNum,,0,0,0,,{{\\pos({W - 110},{y}){pop}}}{n}')
        y += gap
    s = shorts._ass_time(LEAD + max(0.0, sv['at'][-1] - 0.15))
    rows.append(f'Dialogue: 1,{s},{end},SLabel,,0,0,0,,{{\\pos(110,{y + 40})\\fad(200,0)}}{shorts._esc(t["total"])}')
    rows.append(f'Dialogue: 1,{s},{end},STotal,,0,0,0,,{{\\pos({W - 110},{y + 40}){pop}}}{sum(r[2] for r in sv["rows"])}')
    path.write_text('\n'.join(rows) + '\n', encoding='utf-8')
# Under the studies in every description.
DISCLAIMER = {'English': ('Disclaimer: clips of the original video are quoted for commentary, criticism and fact-checking (fair use). '
                          'Nothing here is medical, legal or financial advice. The opinions are Nishad Kaippally\'s own.'),
              'Malayalam': ('Disclaimer: യഥാർത്ഥ വീഡിയോയുടെ ഭാഗങ്ങൾ commentary, criticism, fact-checking എന്നിവയ്ക്കായി (fair use) ഉദ്ധരിച്ചതാണ്. '
                            'ഇതിലൊന്നും medical, legal, financial advice അല്ല. അഭിപ്രായങ്ങൾ Nishad Kaippally-യുടെ സ്വന്തം.')}
_CITE = re.compile(r"([A-Z][A-Za-z'\-]+)(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z'\-]+)?,?\s+((?:19|20)\d{2})[a-z]?(?:\s*,\s*([A-Za-z][^;,)\]]{1,60}))?")


def citations(text):
    """[(surname, year, journal or '', the words before it)] for every citation in brackets in `text`."""
    out = []
    for m in re.finditer(r'\(([^()]*\b(?:19|20)\d{2}\b[^()]*)\)', text or ''):
        before = text[max(0, m.start() - 160):m.start()]
        for part in m.group(1).split(';'):
            c = _CITE.search(part)
            if c:
                out.append((c.group(1), int(c.group(2)), (c.group(3) or '').strip(), before))
    return out


def _crossref_doi(doi):
    """Crossref's record for one DOI (None when Crossref does not know it), at most one request a second."""
    import time as _t
    import urllib.error
    import urllib.parse
    import urllib.request
    global _last_crossref
    wait = 1.0 - (_t.time() - _last_crossref)
    if wait > 0:
        _t.sleep(wait)
    _last_crossref = _t.time()
    req = urllib.request.Request(f'https://api.crossref.org/works/{urllib.parse.quote(doi)}',
                                 headers={'User-Agent': 'SlideBook/1.0 (reference check)'})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.load(resp)['message']
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


_last_crossref = 0.0


def _verified(cite, doi):
    """The reference for `doi` when Crossref's record really is the cited paper: its first author (or a group author)
    has the cited surname and its year is the cited year (or one either side, for online-first)."""
    surname, year = cite[0], cite[1]
    m = _crossref_doi(doi)
    if not m or not (m.get('title') or []):
        return None
    authors = m.get('author') or []
    names = [(a.get('family') or a.get('name') or '') for a in authors]
    if not names or surname.lower() not in names[0].lower():
        return None
    years = {p[0][0] for k in ('published-print', 'published-online', 'issued') for p in [(m.get(k) or {}).get('date-parts') or [[None]]] if p and p[0] and p[0][0]}
    if not any(abs(y - year) <= 1 for y in years):
        return None
    return {'cite': f'{names[0]}{" et al." if len(authors) > 1 else ""} {year}', 'title': ' '.join(m['title'][0].split()),
            'journal': ' '.join(m.get('container-title') or []), 'year': year, 'doi': m['DOI'], 'url': f'https://doi.org/{m["DOI"]}'}


def _propose_dois(cites):
    """Gemini's DOI for each citation (blank when it is not sure). Only a proposal: _verified() checks every one."""
    rows = '\n'.join(f'{n}. {a} {y}{", " + j if j else ""} — context: {" ".join(ctx.split())[-160:]}'
                     for n, (a, y, j, ctx) in enumerate(cites, 1))
    raw = shorts._ask('These citations appear in a fact-check of a debate. For each one give the DOI of the peer-reviewed '
                      'paper it refers to (first author, year and journal as cited; the context says what it is about). '
                      'If you are not certain of the exact DOI, give "" — never guess. '
                      'Respond ONLY with JSON {"dois":["10....", "", ...]} in the same order.\n\n' + rows, 0.0)
    out = [str(d or '').strip() for d in raw.get('dois') or []]
    return (out + [''] * len(cites))[:len(cites)]


def _crossref_search(cite):
    """Crossref's bibliographic search for a citation — the fallback when Gemini has no DOI or its DOI does not check
    out. The candidates are still put through _verified, so a wrong hit is dropped, never listed."""
    import time as _t
    import urllib.parse
    import urllib.request
    global _last_crossref
    surname, year, journal, ctx = cite
    wait = 1.0 - (_t.time() - _last_crossref)
    if wait > 0:
        _t.sleep(wait)
    _last_crossref = _t.time()
    q = urllib.parse.urlencode({'query.author': surname, 'query.bibliographic': f'{surname} {year} {journal}'.strip(), 'rows': 5,
                                'filter': f'from-pub-date:{year - 1},until-pub-date:{year + 1}'})
    req = urllib.request.Request(f'https://api.crossref.org/works?{q}', headers={'User-Agent': 'SlideBook/1.0 (reference check)'})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return [m.get('DOI') for m in json.load(resp)['message'].get('items') or [] if m.get('DOI')]
    except Exception as e:
        log.info('crossref search failed for %s %s: %s', surname, year, e)
        return []


RETRY_FAILED_REFS = 7 * 86400


def references(vid, pid):
    """The peer-reviewed studies the short quotes, each confirmed against its DOI's Crossref record, kept on the short
    as report.references. A found study is cached for good; a lookup that found nothing is retried after a week
    (BUG-2010: a None cached for ever meant a study was never listed once a first attempt failed). Gemini's DOI is
    tried first, then Crossref's own search, every candidate verified against the cited author and year."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    lang = r.get('lang') or r.get('language')
    cites, seen = [], set()
    for x in r.get('itemIds') or [r['itemId']]:
        try:
            text = report_item(r['runId'], x)[2].get('text') or ''
            text += ' ' + (script(r['runId'], x, lang).get('body') or '')
        except analysis.AnalysisError:
            continue
        for c in citations(text):
            if (c[0].lower(), c[1]) not in seen:
                seen.add((c[0].lower(), c[1]))
                cites.append(c)
    cache = db.get_setting('referenceCache') or {}
    key = lambda c: f'{c[0]}|{c[1]}|{c[2]}'.lower()

    def stale(v):
        return v is None or (isinstance(v, dict) and v.get('failedAt') and time.time() - v['failedAt'] > RETRY_FAILED_REFS)

    todo = [c for c in cites if key(c) not in cache or stale(cache.get(key(c)))]
    if todo:
        proposed = _propose_dois(todo)
        for c, doi in zip(todo, proposed):
            found = None
            for cand in [d for d in [doi] + _crossref_search(c) if d]:
                try:
                    found = _verified(c, cand)
                except Exception as e:
                    log.info('crossref check failed for %s %s (%s): %s', c[0], c[1], cand, e)
                if found:
                    break
            cache[key(c)] = found or {'failedAt': time.time()}
        db.set_setting('referenceCache', cache)
    found = []
    for c in cites:
        ref = cache.get(key(c))
        if ref and ref.get('doi') and ref['doi'] not in {f['doi'] for f in found}:
            found.append(ref)
    # A named source that is one of the listed studies ("Cochrane review 2010" beside the Cochrane DOI) is not said twice.
    listed = ' '.join(f'{f.get("cite", "")} {f.get("journal", "")} {f.get("title", "")}' for f in found).lower()
    mentions = [m for m in _mentions(vid, pid)
                if not any(w in listed for w in re.findall(r'[a-z]{5,}|\d{4}', m.lower()) if w not in ('review', 'study', 'guideline', 'report'))]
    shorts.save_plan(vid, pid, report={**shorts.get_plan(db.get_video(vid), pid)['report'], 'references': found, 'mentions': mentions,
                                       'mentionLinks': mention_links(mentions, ' '.join((vo.get('heading') or '') + ' ' + (vo.get('body') or '')
                                                                                         for vo in (r.get('voices') or [])))})
    return found


def _opens(url):
    import requests
    try:
        r = requests.get(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}, timeout=15, allow_redirects=True, stream=True)
        r.close()
        return r.status_code < 400
    except Exception:
        return False


def mention_links(mentions, context=''):
    """A link for each named source (Nishad, 2026-12-02: Re-check studies should show the links). Gemini, searching Google,
    proposes the primary page — the report, the law, the survey's own site; a proposal that does not open is dropped and
    the source stays unlinked (a Wikipedia search fallback picked wrong pages: GATS → a basketball team). Cached once found."""
    from google.genai import types
    cache = db.get_setting('mentionLinkCache') or {}
    todo = [m for m in mentions if not cache.get(m.lower())]
    if todo:
        proposed = {}
        try:
            client = analysis.gemini_client()
            r = client.models.generate_content(
                model=analysis.DEFAULT_MODEL, config={'temperature': 0.0, 'tools': [types.Tool(google_search=types.GoogleSearch())]},
                contents='Search the web and give, for each source below, the URL of its primary page: the organisation’s own page for '
                         'the report, guideline, survey or law, or the paper itself. Only a URL you found in the search results; "" when '
                         'there is none. Respond ONLY with JSON {"urls":["https://...", "", ...]} in the same order.\n\n'
                         + '\n'.join(f'{n}. {m}' for n, m in enumerate(todo, 1))
                         + (f'\n\nThe narration that names them, for context:\n{context[:4000]}' if context else ''))
            urls = json.loads(shorts._escape_stray_quotes(analysis._strip(r.text or '')) or '{}').get('urls') or []
            proposed = {m: str(u or '').strip() for m, u in zip(todo, urls)}
        except Exception as e:
            log.info('mention links search failed: %s', e)
        for m in todo:
            u = proposed.get(m)
            if u and u.startswith('http') and 'vertexaisearch' not in u and _opens(u):
                cache[m.lower()] = u
        db.set_setting('mentionLinkCache', cache)
    return {m: cache[m.lower()] for m in mentions if cache.get(m.lower())}


def _mentions(vid, pid):
    """The sources the narration names WITHOUT an author-year citation — a WHO guideline, a CDC advisory, a Cochrane
    review named by body and year — as the narration names them (no link is invented). Listed under the studies so the
    description says everything the voice said (BUG-2010)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    text = ' '.join((vo.get('heading') or '') + ' ' + (vo.get('body') or '') for vo in (r.get('voices') or []))
    if not text.strip():
        return []
    try:
        raw = shorts._ask('From this narration, list every institutional or named source it relies on or discusses that is NOT an author-year '
                          'citation, AND every study the VIDEO itself cited that the narration names ("the 2016 mouse study the video quotes", '
                          '"a 20-person pilot trial in Pune" — say in brackets what tier it is when the narration says so). The author-year-free '
                          'sources are guidelines, advisories, reviews, reports (e.g. "WHO 2015 guideline on sugars", "CDC advice on '
                          'infant botulism", "Cochrane review 2010"). Name each exactly as the narration does, in English, with the '
                          'year when the narration gives one; never add a source the narration does not name and never add links. '
                          'Respond ONLY with JSON {"sources":["...", "..."]}.\n\n' + text[:6000], 0.0)
        return [' '.join(str(x).split())[:160] for x in (raw.get('sources') or []) if str(x).strip()][:8]
    except Exception as e:
        log.info('mentions lookup failed: %s', e)
        return []


def refresh_references(vid, pid):
    """Recompute the studies and the named sources for a short and rewrite the block in its saved description, keeping
    everything the operator wrote above it (BUG-2010). Returns the package."""
    refs = references(vid, pid)
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    lang = r.get('lang') or r.get('language') or 'English'
    pk = r.get('package') or {}
    desc = pk.get('description') or ''
    for head in REF_HEAD.values():
        i = desc.find(head)
        if i >= 0:
            desc = desc[:i].rstrip()
    desc += _ref_lines(refs, lang, r.get('mentions'), r.get('mentionLinks'))
    _save_package(vid, pid, description=desc)
    return package_state(vid, pid)


def yt_text(text, max_bytes=None):
    """Text YouTube accepts (2026-12-04, P50: "invalid video description"): no HTML — a study title from the journal
    database came as "<i>Planck</i> … Astronomy &amp; Astrophysics" — and no < or > at all, entities read back to letters,
    and under its byte limit (5000 bytes for a description: Malayalam is 3 bytes a letter, so characters are not the measure)."""
    import html as _html
    t = _html.unescape(re.sub(r'<[^>]{0,200}>', '', str(text or ''))).replace('<', '‹').replace('>', '›')
    if max_bytes:
        b = t.encode('utf-8')
        if len(b) > max_bytes:
            t = b[:max_bytes].decode('utf-8', 'ignore').rsplit('\n', 1)[0]
    return t


def _ref_lines(refs, lang, mentions=None, links=None):
    """The numbered studies, then the named sources, under one heading — '' when there is nothing to say."""
    mentions = [m for m in (mentions or []) if m]
    if not refs and not mentions:
        return ''
    rows = [f'{n}. {x["cite"]}. {x["title"]}. {x["journal"]}. {x["url"]}' for n, x in enumerate(refs, 1)]
    rows += [f'• {m}' + (f' — {(links or {})[m]}' if (links or {}).get(m) else '') for m in mentions]
    return f'\n\n{REF_HEAD.get(lang, REF_HEAD["English"])}\n' + '\n'.join(rows)


def _context(p):
    """What the rendered video holds, for writing its title and description (Nishad, 2026-12-04: written from the video
    as made): the welcome, then per point the speaker's own words in its clips and the narration as voiced, and the
    progress report's numbers."""
    r = p['report']
    lang = r.get('lang') or r.get('language') or 'English'
    run = db.get_run(r['runId'])
    rec = db.get_record(run['record_id']) or {}
    lines = rec.get('lines') or []
    voices = r.get('voices') or []
    rows = []
    w = r.get('welcome') or {}
    import takes
    # What he SAID in the approved take, never the teleprompter text; the text only when no take is used.
    said = ((r.get('takes') or {}).get(WELCOME) or {}).get('said') if takes.used(r, WELCOME) else None
    if said or (w.get('body') or '').strip():
        rows.append(f'Welcome (the host on camera): {(said or w["body"]).strip()[:500]}')
    k = 0
    for g in _groups(p):
        if g.get('insert'):
            rows.append(f'- An inserted video: {g.get("name") or ""}')
            continue
        vo = _voice_of(r, g['itemId'])
        try:
            sc = script(r['runId'], g['itemId'], lang)
        except analysis.AnalysisError:
            sc = {}
        said = ' '.join(str(ln.get('text') or '') for sg in g.get('segments') or [] for ln in lines
                        if sg['range'][0] - 0.5 <= float(ln.get('t') or 0) < sg['range'][1])
        rows.append(f'- [{g["tag"]}] {g["speaker"]} says in the clip: "{said[:500]}"\n  The narration: '
                    f'{vo.get("heading") or sc.get("heading") or ""} — {(vo.get("body") or sc.get("body") or "")[:900]}')
    if r.get('scoreFor'):
        sr = score_rows(r)
        if sr:
            rows.append('The progress report at the end: ' + ', '.join(f'{n} {label}' for _k, label, n in sr))
    return lang, {x: rec.get(x) for x in ('title', 'url')}, '\n'.join(rows)


def package_state(vid, pid):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    pk = r.get('package') or {}
    d = project_dir(r['runId']) if r else None
    return {'titles': pk.get('titles') or [], 'title': pk.get('title') or '', 'description': pk.get('description') or '',
            'hashtags': pk.get('hashtags') or STANDARD_TAGS, 'standard': STANDARD_TAGS, 'lang': r.get('lang') or r.get('language') or '',
            'folder': str(d) if d else '', 'file': str(d / f'{_stem(p)}.txt') if d and (d / f'{_stem(p)}.txt').exists() else '',
            'video': ((p.get('renders') or [{}])[0]).get('saved') or ''}


def video_assets(vid):
    """Everything made for this video, for the Assets panel (BUG-2031): the production number, the reports, every
    thumbnail iteration, the voice-overs and stitched narrations, the pictures (frames, species, own), the clips
    (source, renders, Telegram copies, outro, music, logo) and the rest (subtitles, package text, modules)."""
    v = db.get_video(vid, full=True)
    if not v:
        raise ReportShortError('No such video.')
    plans = [p for p in v.get('plans') or [] if (p.get('report') or {}).get('runId')]
    rec = None
    for p in plans:
        if p['report'].get('recordId'):
            rec = db.get_record(p['report']['recordId'], full=False)
            break
    run_ids = sorted({p['report']['runId'] for p in plans})

    def stat(path, url=None, **extra):
        f = Path(path)
        if not f.exists():
            return None
        try:
            rel = f.resolve().relative_to(MEDIA.resolve()).as_posix()
        except ValueError:
            rel = ''
        return {'name': f.name, 'url': url if url is not None else (f'/media/{rel}' if rel else ''), 'bytes': f.stat().st_size,
                'at': int(f.stat().st_mtime), **extra}

    out = {'production': rec['id'] if rec else None, 'videoId': vid, 'title': v.get('title') or '', 'url': v.get('url') or '',
           'reports': [], 'thumbnails': [], 'voices': [], 'images': [], 'clips': [], 'other': []}
    seen = set()

    def add(kind, item):
        if item and item['name'] not in seen:
            seen.add(item['name'])
            out[kind].append(item)

    if rec:
        for run in db.list_runs(rec['vkey'], 'report'):
            try:
                usage, result = json.loads(run.get('usage') or '{}'), json.loads(run.get('result') or '{}')
            except (TypeError, ValueError):
                usage, result = {}, {}
            out['reports'].append({'runId': run['id'], 'language': usage.get('language') or '', 'at': int(run['created_at']),
                                   'html': f'/report.html?run={run["id"]}', 'title': result.get('title') or f'Report {run["id"]}'})
    for rid in run_ids:
        for f in sorted([*THUMBS.glob(f'r{rid}-*.jpg'), *(g for q in plans if q['report']['runId'] == rid for g in THUMBS.glob(f'own-{q["id"]}-*.jpg'))],
                        key=lambda f: f.stat().st_mtime):
            add('thumbnails', stat(f, aspect='16:9' if '-h-' in f.name else '9:16', run=rid))
        for u in frames(rid):
            add('images', stat(_media(u), u, what='frame'))
    for p in plans:
        r = p['report']
        for u in (r.get('thumb'), r.get('thumbH'), (r.get('series') or {}).get('picture'), *((r.get('series') or {}).get('own') or {}).values()):
            if u:
                add('thumbnails', stat(_media(u), u, aspect='16:9' if ('-h-' in u or u.endswith('-h.jpg')) else '9:16', sid=r.get('sid')))
        ids = r.get('itemIds') or ([r['itemId']] if r.get('itemId') else [])
        lang = r.get('lang') or r.get('language')
        for k, vo in enumerate(r.get('voices') or []):
            if vo.get('url'):
                iid = ids[k] if k < len(ids) else ''
                # The text as prepared for the voice: the script (editable in the Assets tab) and what the voice is sent.
                said = ''
                try:
                    sc = script(r['runId'], iid, lang) if iid else None
                    text = spoken(sc) if sc else ' '.join(w['w'] for w in vo.get('words') or [])
                    said = (tts.malayalam_spoken if lang == 'Malayalam' else tts.english_spoken)(text)[0]
                except Exception:
                    sc = None
                add('voices', stat(_media(vo['url']), vo['url'], sid=r.get('sid'), heading=vo.get('heading') or '', dur=vo.get('dur'), voice=vo.get('voiceName') or '',
                                   runId=r['runId'], itemId=iid, lang=lang, body=(sc or {}).get('body') or vo.get('body') or '',
                                   scriptHeading=(sc or {}).get('heading') or vo.get('heading') or '', spoken=said))
            for pic in vo.get('pics') or []:
                add('images', stat(_media(pic['url']), pic['url'], what='species', title=pic.get('title') or ''))
        for f in tts.VOICE_DIR.glob(f'narration-{p["id"]}-*.mp3'):
            add('voices', stat(f, sid=r.get('sid'), heading='Stitched narration for review'))
        for rr in p.get('renders') or []:
            for u in dict.fromkeys([rr.get('url'), rr.get('tg')]):
                if u:
                    add('clips', stat(_media(u), u, what='render' if u == rr.get('url') else 'telegram copy', sid=r.get('sid'), dur=rr.get('dur') or rr.get('length')))
            for m in rr.get('modules') or []:
                if isinstance(m, str):
                    add('other', stat(MODULES / m, what='module', sid=r.get('sid')))
        d = project_dir(r['runId'])
        if d and d.exists():
            for f in d.glob(f'*{p["id"]}*.txt'):
                add('other', stat(f, '', what='package text', sid=r.get('sid')))
        for lang, sub in (p.get('subs') or {}).items():
            if isinstance(sub, dict):
                for u in (sub.get('srt'), sub.get('vtt')):
                    if u:
                        add('other', stat(_media(u), u, what=f'subtitles {lang}', sid=r.get('sid')))
    if v.get('video'):
        add('clips', stat(_media(v['video']), v['video'], what='source video', dur=v.get('duration')))
    o = defaults()
    for kind, key in (('outros', 'outro'), ('music', 'music')):
        a = asset(kind, o.get(key))
        if a:
            add('clips', stat(a, '', what='outro' if kind == 'outros' else 'music', title=a.stem))
    if LOGO_PNG and Path(LOGO_PNG).exists():
        add('images', stat(LOGO_PNG, '', what='logo'))
    used = {u for q in plans for u in ((q['report'].get('thumb')), q['report'].get('thumbH')) if u}
    for t in out['thumbnails']:
        t['layers'] = thumb_layers_brief(plans, Path(t['name']).stem)
        t['inUse'] = t['url'] in used
    return out


# ── deleting a whole video project (BUG-2056) ─────────────────────────────────────────────────────────────────────────

def _project(vid):
    """The video, its records' keys, every run of them, and every file only this project uses. Shared things never count:
    the outros, the music, the logo, and any file another video, record or slide book still names."""
    v = db.get_video(vid, full=True)
    if not v:
        raise ReportShortError('No such video.')
    plans = v.get('plans') or []
    recs = {p['report']['recordId'] for p in plans if (p.get('report') or {}).get('recordId')}
    vkeys = {r['vkey'] for r in (db.get_record(x, full=False) for x in recs) if r}
    records = [r for r in db.list_records() if r['vkey'] in vkeys]
    runs = [run for k in vkeys for run in db.list_runs(k)]
    run_ids = sorted({run['id'] for run in runs} | {p['report']['runId'] for p in plans if (p.get('report') or {}).get('runId')})
    files = set()
    url = lambda u: _media(u) if isinstance(u, str) and u.startswith('/media/') else None
    for rid in run_ids:
        files |= set(THUMBS.glob(f'r{rid}-*'))
        files |= {url(u) for u in frames(rid)}
    for p in plans:
        r = p.get('report') or {}
        files |= set(THUMBS.glob(f'own-{p["id"]}-*'))
        files |= set(tts.VOICE_DIR.glob(f'narration-{p["id"]}-*'))
        for u in (r.get('thumb'), r.get('thumbH'), (r.get('series') or {}).get('picture'), *((r.get('series') or {}).get('own') or {}).values()):
            if url(u):
                files |= set(THUMBS.glob(f'{url(u).stem}.*'))
        files |= {url((r.get('teaser') or {}).get('url'))}
        for vo in r.get('voices') or []:
            files |= {url(vo.get('url'))} | {url(x.get('url')) for x in [*(vo.get('pics') or []), *(vo.get('clips') or [])]}
        for rr in p.get('renders') or []:
            files |= {url(rr.get('url')), url(rr.get('tg'))} | {MODULES / m for m in rr.get('modules') or [] if isinstance(m, str)}
        files |= {url(im.get('url')) for im in p.get('images') or []}
        for sub in (p.get('subs') or {}).values():
            if isinstance(sub, dict):
                files |= {url(sub.get('srt')), url(sub.get('vtt'))}
        if r.get('runId'):
            files |= set(_owned(project_dir(r['runId']), p['id']))
            d = project_dir(r['runId'])
            files |= set(d.glob(f'*{p["id"]}*.txt')) if d.exists() else set()
    files |= set(videos.files_of(v)) | {url(v.get('video')), url(v.get('full'))} | {url(r.get('video')) for r in records}
    # Anything another video, record or slide book still names stays, whatever this project thinks it owns.
    with db._lock:
        others = ' '.join(str(x[0]) for x in db._con.execute(
            'SELECT plans || shorts || subtitles || video || full || thumb FROM videos WHERE id<>?', (vid,)).fetchall())
        others += ' '.join(str(x[0]) for x in db._con.execute('SELECT manifest || source || styles FROM books').fetchall())
    others += ' '.join(r.get('video') or '' for r in db.list_records() if r['vkey'] not in vkeys)
    shared = {str(a) for kind in ('outros', 'music') for a in (asset(kind, x['id']) for x in assets().get(kind) or []) if a}
    roots = [DATA.resolve(), REPORTS_REPO.resolve()]
    keep = []
    for f in files:
        if not f or not f.is_file() or str(f) in shared or f.resolve() == Path(LOGO_PNG).resolve() or f.name in others:
            continue
        if any(root in f.resolve().parents for root in roots):
            keep.append(f)
    return v, plans, vkeys, run_ids, recs | {r['id'] for r in records}, sorted(set(keep))


def project_survey(vid):
    """What Delete would remove, said before it happens."""
    v, plans, vkeys, run_ids, recs, files = _project(vid)
    return {'title': v.get('title') or v.get('url') or '', 'files': len(files), 'bytes': sum(f.stat().st_size for f in files),
            'shorts': sum(1 for p in plans if p.get('report') or p.get('renders')), 'reports': len(run_ids)}


def delete_project(vid):
    """The whole video project out of SlideBook: rows and files (BUG-2056). Nothing on YouTube or Instagram is touched.
    The record of every video it made stays (made.py), and so do the HTML and PDF reports in K-Ai-Repo.
    Refused while anything of it is rendering or being worked on."""
    v, plans, vkeys, run_ids, recs, files = _project(vid)
    if videos.busy.get(vid) or any((p.get('queue') or {}).get('state') in ('waiting', 'ready', 'pictures', 'voice', 'subtitles', 'framing', 'rendering') for p in plans):
        raise ReportShortError('Something of this video is rendering or being worked on. Wait for it to finish, then delete.')
    n, size = len(files), sum(f.stat().st_size for f in files)
    import made
    for p in plans:
        made.snapshot(vid, p['id'])   # the video records stay: titles, series, YouTube ids, thumbnails (BUG-2097)
    db.delete_project_rows(vid, vkeys, run_ids, recs, {v.get('url')} | {r['url'] for r in db.list_records() if r['vkey'] in vkeys} - {None})
    videos._unlink(files)
    log.info('project of video %s deleted: %d files, %.1f MB', vid, n, size / 1048576)
    return {'files': n, 'bytes': size}


# ── the report editor (BUG-2033) ──────────────────────────────────────────────────────────────────────────────────────

REPORT_ITEM_FIELDS = ('headline', 'text', 'tag', 'speaker', 't', 'tEnd')


def report_editable(run_id):
    """The report as the editor shows it: title, subtitle, summary lines, conclusion, and every section's heading, intro
    and items (headline, text, tag, speaker, times). Fields the editor does not show (frames, images, cover) stay as
    they are on save."""
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'] or '{}')
    return {'runId': int(run_id), 'title': rep.get('title') or '', 'subtitle': rep.get('subtitle') or '',
            'summary': rep.get('summary') if isinstance(rep.get('summary'), list) else ([rep['summary']] if rep.get('summary') else []),
            'conclusion': rep.get('conclusion') or '',
            'sections': [{'heading': s.get('heading') or '', 'intro': s.get('intro') or '',
                          'items': [{k: it.get(k) or '' for k in REPORT_ITEM_FIELDS} for it in s.get('items') or []]}
                         for s in rep.get('sections') or []]}


def save_report(run_id, edit):
    """The edited report written back over the run: the shown fields replaced, everything else kept. A point whose
    headline or text changed loses its derived scripts (not a hand-edited one) so the next voice reads the new words.
    Shorts already rendered keep their files; the public page is stale until it is published again."""
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'] or '{}')
    clean = lambda v, n=4000: ' '.join(str(v or '').split())[:n]
    rep['title'] = clean(edit.get('title'), 300)
    rep['subtitle'] = clean(edit.get('subtitle'), 300)
    rep['summary'] = [clean(x, 1000) for x in (edit.get('summary') or []) if clean(x)]
    rep['conclusion'] = clean(edit.get('conclusion'), 4000)
    old_sections = rep.get('sections') or []
    changed = []
    new_sections = []
    for si, s in enumerate(edit.get('sections') or []):
        old_s = old_sections[si] if si < len(old_sections) else {}
        old_items = old_s.get('items') or []
        items = []
        for ii, it in enumerate(s.get('items') or []):
            old_it = old_items[ii] if ii < len(old_items) else {}
            new_it = {**old_it, **{k: clean(it.get(k), 4000 if k == 'text' else 300) for k in REPORT_ITEM_FIELDS}}
            if (new_it.get('headline'), new_it.get('text')) != (old_it.get('headline'), old_it.get('text')):
                changed.append(f'{si}.{ii}')
            items.append(new_it)
        new_sections.append({**old_s, 'heading': clean(s.get('heading'), 300), 'intro': clean(s.get('intro'), 2000), 'items': items})
    rep['sections'] = new_sections
    db.set_run_result(run_id, rep)
    if changed:
        s = _scripts(run_id)
        drop = [k for k in s if any(k.startswith(f'{x}|') or k == x for x in changed) and not (s[k] or {}).get('edited')]
        for k in drop:
            del s[k]
        db.set_setting(f'rs:{run_id}', s)
    return {**report_editable(run_id), 'changed': changed}


def save_item_text(run_id, iid, headline, text):
    """One point of the report reworded (the report page's ✎ Edit): its headline and text replaced in the run, the point's
    derived scripts dropped (a hand-edited one kept) so the next voice reads the new words."""
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'] or '{}')
    si, ii = (int(x) for x in str(iid).split('.'))
    try:
        it = rep['sections'][si]['items'][ii]
    except (IndexError, KeyError, TypeError):
        raise ReportShortError('No such point.')
    it['headline'] = ' '.join(str(headline or '').split())[:300]
    it['text'] = ' '.join(str(text or '').split())[:4000]
    db.set_run_result(run_id, rep)
    s = _scripts(run_id)
    for k in [k for k in s if (k == iid or k.startswith(f'{iid}|')) and not (s[k] or {}).get('edited')]:
        del s[k]
    db.set_setting(f'rs:{run_id}', s)
    return {'id': iid, 'headline': it['headline'], 'text': it['text']}


def narration_audio(vid, pid, gap=0.7):
    """Every narration of the short, one after the other with a short gap, as ONE mp3 under media/voice — the audio
    alone, for review before (or without) the video (Nishad, 2026-12-01). → {url, dur, parts}."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    voices = [vo for vo in (r.get('voices') or []) if (vo.get('url') or '').startswith('/media/')]
    files = [MEDIA / vo['url'][len('/media/'):] for vo in voices]
    files = [f for f in files if f.exists()]
    if not files:
        raise ReportShortError('This short has no narration yet.')
    key = hashlib.sha1('|'.join(f'{f.name}:{f.stat().st_mtime_ns}' for f in files).encode()).hexdigest()[:16]
    out = tts.VOICE_DIR / f'narration-{pid}-{key}.mp3'
    if not out.exists():
        inputs = []
        for f in files:
            inputs += ['-i', str(f)]
        chain = ''.join(f'[{i}:a]aresample=48000,aformat=channel_layouts=mono[a{i}];' for i in range(len(files)))
        joined = ''.join(f'[a{i}]' + (f'[g{i}]' if i < len(files) - 1 else '') for i in range(len(files)))
        gaps = ''.join(f'anullsrc=r=48000:cl=mono,atrim=duration={gap:.2f}[g{i}];' for i in range(len(files) - 1))
        graph = chain + gaps + joined + f'concat=n={2 * len(files) - 1}:v=0:a=1[out]'
        paths_run([tool('ffmpeg'), '-y', '-v', 'error', *inputs, '-filter_complex', graph, '-map', '[out]', '-c:a', 'libmp3lame', '-q:a', '3', str(out)],
                  check=True, capture_output=True, creationflags=NO_WINDOW)
    return {'url': f'/media/voice/{out.name}', 'dur': round(tts._duration(out), 2), 'parts': len(files),
            'path': str(out), 'headings': [vo.get('heading') or '' for vo in voices]}


# ── the wizard's Audio step: the report's corrections carried into the voice (Nishad, 2026-12-01) ─────────────────
# A script, once translated, condensed or latinised, is kept — so an edit to the report never reached the voice. Here
# each point's script is compared with the report as it stands; "take from the report" drops the kept script, and the
# render remakes it (translation, condensing, English letters) and the voice from the corrected text.

def audio_state(vid, pid):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    lang = r.get('lang') or r.get('language')
    ids = r.get('itemIds') or [r['itemId']]
    voices = r.get('voices') or []
    s = _scripts(r['runId'])
    good = lessons.good_ids(vid, pid)
    out = []
    for k, iid in enumerate(ids):
        run, _, it = report_item(r['runId'], iid)
        kept = s.get(_key(run, iid, _lang(run, lang)))
        sc = kept or script(r['runId'], iid, lang)
        vo = voices[k] if k < len(voices) else {}
        state = ('report' if not kept else 'stale' if kept.get('src') and kept['src'] != _src_hash(it)
                 else 'unknown' if not kept.get('src') else 'current')
        out.append({'itemId': iid, 'reportHeading': _clean(it.get('headline')), 'reportText': _clean(it.get('text')),
                    'heading': sc.get('heading') or '', 'body': sc.get('body') or '', 'edited': bool((kept or {}).get('edited')),
                    'state': state, 'good': iid in good, 'tone': (r.get('tones') or {}).get(iid) or '', 'voice': vo.get('url') or '',
                    'picPrompt': (r.get('picPrompts') or {}).get(iid) or '',
                    'pics': [{**x, 'at': (lambda t: t[0] if t else None)(place_pic(vo, x['mention'])) if vo else None}
                             for x in (r.get('addPics') or {}).get(iid) or []], 'dur': vo.get('dur'), 'voiceHeading': vo.get('heading') or '',
                    'voiceBody': vo.get('body') or '',
                    # A voice already made for the text and tone as they stand (Sample is free), or not (BUG-2164).
                    'voiceReady': _voice_ready(vid, pid, p, r, iid, sc),
                    # The countries the text names (the map toggle shows only then), and whether the map is on (BUG-2090).
                    'countries': [c['name'] for c in _countries_in(' '.join(x for x in (sc.get('heading'), sc.get('body')) if x))],
                    'map': map_on(r, iid),
                    # What the scene plan shows on this point and the tone it rated (BUG-2117, BUG-2115).
                    'scene': scenes.brief(r, iid), 'autoTone': (r.get('autoTones') or {}).get(iid) or ''})
    w = r.get('welcome') or {}
    if not (w.get('body') or '').strip() and out:
        try:
            w = welcome_draft(vid, pid)
        except Exception as e:
            log.warning('intro draft for %s/%s failed: %s', vid, pid, e)
    return {'lang': lang, 'runId': r['runId'], 'points': out, 'settings': settings_diff(r), 'tones': list(tts.TONES),
            # Point 0: the welcome the operator records on camera, played before the first clip; its teleprompter text.
            'welcome': {'itemId': WELCOME, 'heading': w.get('heading') or '', 'body': w.get('body') or ''},
            'previews': r.get('previews') or {},
            'defaultTone': defaults().get('tone') or 'plain', 'toneWorks': tts.provider() == 'elevenlabs' and tts.eleven_model() in tts.ELEVEN_TAGS}


LOOK_KEYS = ('subSize', 'subY', 'highlight', 'badgeSize', 'cardHead', 'cardBody', 'scoreDing', 'scoreDingDb')
SETTING_LABELS = {'voice': 'Voice (English)', 'voiceMl': 'Voice (Malayalam)', 'titleVoice': 'Title voice', 'pace': 'Pace', 'tone': 'Tone',
                  'music': 'Background score', 'musicGain': 'Score level (dB)', 'duck': 'Score dips under the voice',
                  'outro': 'Outro', 'subSize': 'Subtitle size', 'highlight': 'Subtitle highlight', 'watermark': 'Watermark'}


def settings_diff(r):
    """What the next render takes from today's Settings, against what the short was last made with."""
    now, was = defaults(), {**DEFAULTS, **(r.get('opts') or {})}
    names = {x['id']: x['name'] for kind in ('outros', 'music') for x in assets().get(kind) or []}
    # A voice by its name, never its ElevenLabs id (BUG-2085).
    vnames = {x['id']: x['name'].strip() for x in tts.voices()}
    show = lambda k, v: (names.get(v, v) if k in ('music', 'outro') else vnames.get(v, v) if k in ('voice', 'voiceMl', 'titleVoice') and v
                         else ('—' if v in ('', None) else v))
    return [{'key': k, 'label': lab, 'was': show(k, was.get(k)), 'now': show(k, now.get(k)), 'changed': was.get(k) != now.get(k)}
            for k, lab in SETTING_LABELS.items()]


def _voice_key(r, iid, sc):
    """What a point's voice is made from, as far as the operator can change it here: its words, its tone, the voice."""
    o = voice_opts(r, iid)
    return hashlib.sha1('|'.join(str(x) for x in (sc.get('heading'), sc.get('body'), o.get('tone'), o.get('voice'), o.get('voiceMl'),
                                                  o.get('pace'), o.get('titleTake'), o.get('titleVoice'), o.get('titleEngine'))).encode('utf-8')).hexdigest()[:16]


def _voice_ready(vid, pid, p, r, iid, sc):
    """True when every file the point's voice needs is already made for its text, tone and take as they stand — the
    render's own voice or a sample. Asked of the files themselves with nothing generated (BUG-2164: a point with its
    own tone or a title take was reported unvoiced, and its Play re-billed a voice that existed)."""
    if (r.get('sampled') or {}).get(iid) == _voice_key(r, iid, sc):
        return True
    ids = r.get('itemIds') or [r['itemId']]
    last = iid == ids[-1]
    lang = r.get('lang') or r.get('language')
    tts._DRY.on = True
    try:
        voice(r['runId'], iid, voice_opts(r, iid), lang, closing=bool(references(vid, pid)) if last else False,
              plug=last, words=narration_words(p, lang), others=others_of(r, iid))
        return True
    except tts.Uncached:
        return False
    except Exception as e:
        log.info('voice check for %s failed: %s', iid, e)
        return False
    finally:
        tts._DRY.on = False


def sample_voice(vid, pid, iid):
    """One point's voice exactly as the next render will make it — the saved script, the studies and closing lines on
    the last point, today's Settings — so the file is the one the remake reuses (same text → same cached audio)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    ids = r.get('itemIds') or [r['itemId']]
    if iid not in ids:
        raise ReportShortError('That point is not in this short.')
    last = iid == ids[-1]
    refs = references(vid, pid) if last else []
    vo = voice(r['runId'], iid, voice_opts(r, iid), r.get('lang') or r.get('language'), closing=bool(refs), plug=last,
               words=narration_words(p, r.get('lang') or r.get('language')), others=others_of(r, iid))
    # The card's words and their times too, so the Audio step's preview can light them as the sample plays (BUG-2071).
    tag = (report_item(r['runId'], iid)[2].get('tag') or '').strip()
    # The map tour too when the point's map is on, so the preview plays it in time with the voice (BUG-2091). Its
    # times are on the voice's own clock here (the card's minus LEAD), as the words are.
    mp = None
    if map_on(r, iid):
        m = card_map(vo)
        if m:
            import maps
            web = maps.preview(_media(m['url']))
            mp = {'url': f'/media/maps/{web.name}', 'from': round(m['from'] - LEAD, 3), 'to': round(m['to'] - LEAD, 3)}
    out = {'url': vo['url'], 'dur': vo.get('dur'), 'words': vo.get('words') or [], 'nHeading': vo.get('nHeading', 0),
           'tag': tag, 'color': report_html._color(tag), 'map': mp, 'visuals': sample_visuals(r, iid, vo)}
    # Kept whole, so a green Sample plays it back at once with nothing worked out again (BUG-2164).
    cur = shorts.get_plan(db.get_video(vid), pid)['report']
    key = _voice_key(cur, iid, script(r['runId'], iid, r.get('lang') or r.get('language')))
    shorts.patch_report(vid, pid, sampled={**(cur.get('sampled') or {}), iid: key}, samples={**(cur.get('samples') or {}), iid: {'key': key, 'out': out}})
    return out


def kept_sample(vid, pid, iid):
    """The sample made for the point's text and tone as they stand, as it was returned then — or None."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    k = (r.get('samples') or {}).get(iid) or {}
    sc = script(r['runId'], iid, r.get('lang') or r.get('language'))
    out = k.get('out') or {}
    if k.get('key') != _voice_key(r, iid, sc) or not out.get('url') or not _media(out['url']) or not _media(out['url']).exists():
        return None
    return out


def sample_visuals(r, iid, vo):
    """What the card shows while this voice plays, on the voice's clock, for the Audio step to play live without a render
    (BUG-2163): pictures by url; charts and study papers as the card page's kind and data, which the browser draws."""
    try:
        sc = scenes.scene_of(r, iid)
        pics, clips = scenes.attach(sc, vo, (r.get('addPics') or {}).get(iid) or [])
    except Exception as e:
        log.info('sample visuals for %s failed: %s', iid, e)
        return []
    by_clip = {}
    for x in [sc or {}, *((sc or {}).get('beats') or [])]:
        a = x.get('asset') or {}
        if a.get('clip'):
            by_clip[a['clip']] = (a.get('card') or x.get('kind'), a.get('data') or a.get('info'))
    out = [{'type': 'picture', 'url': q['url'], 'from': round(q['from'] - LEAD, 3), 'to': round(q['to'] - LEAD, 3)} for q in pics]
    for q in clips:
        kind, data = by_clip.get(q['url'], (q.get('kind'), None))
        if data:
            out.append({'type': 'card', 'kind': kind, 'data': data, 'from': round(q['from'] - LEAD, 3), 'to': round(q['to'] - LEAD, 3)})
    return sorted(out, key=lambda x: x['from'])


def set_point_tone(vid, pid, iid, tone):
    """The point's own narration tone (a tts.TONES key); '' goes back to the Settings tone."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    if iid not in (r.get('itemIds') or [r['itemId']]):
        raise ReportShortError('That point is not in this short.')
    if tone and tone not in tts.TONES:
        raise ReportShortError(f'Unknown tone: {tone}')
    lessons.log_edit('tone', (r.get('tones') or {}).get(iid) or (r.get('autoTones') or {}).get(iid) or 'settings default', tone or 'settings default',
                     vid, pid, iid, context=script(r['runId'], iid, r.get('lang') or r.get('language')).get('heading') or '')
    tones = {k: v for k, v in (r.get('tones') or {}).items() if k != iid}
    if tone:
        tones[iid] = tone
    shorts.save_plan(vid, pid, report={**r, 'tones': tones})
    return audio_state(vid, pid)


def _point(vid, pid, iid):
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    if iid not in (r.get('itemIds') or [r['itemId']]):
        raise ReportShortError('That point is not in this short.')
    return r


# Every narration picture carries its credit, drawn small at the bottom while it shows (Nishad, 2026-12-04): Commons
# pictures name their author and licence, a pasted link its website. Kept per picture file as setting `credit:<url>`.
def set_credit(url, text):
    text = ' '.join(re.sub(r'<[^>]+>', ' ', str(text or '')).split())[:140]
    if text:
        db.set_setting(f'credit:{url}', text)


def pic_credit(url):
    """The credit line for a picture; an older Commons picture without one is credited to Commons."""
    have = db.get_setting(f'credit:{url}')
    if have:
        return str(have)
    return 'Wikimedia Commons' if Path(str(url)).name.startswith('cm-') else ''


def _commons_credit(meta):
    meta = meta or {}
    artist = ' '.join(re.sub(r'<[^>]+>', ' ', str((meta.get('Artist') or {}).get('value') or '')).split())[:60]
    lic = str((meta.get('LicenseShortName') or {}).get('value') or '')
    return ' · '.join(x for x in (artist, lic, 'Wikimedia Commons') if x)


def credit_png(out, text, width):
    """The credit line as a transparent strip: small light text with a soft shadow, right-aligned. None without text."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    text = ' '.join(str(text or '').split())
    if not text:
        return None
    size = max(14, round(width * 0.02))
    f = shorts._font_file('NotoSansMalayalam-Bold') or shorts._font_file(BODY_FONT)
    font = ImageFont.truetype(str(f), size) if f else ImageFont.load_default()
    label = f'Image: {text}'
    h = round(size * 1.8)
    im = Image.new('RGBA', (width, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = d.textlength(label, font=font)
    x, y = max(8, width - w - round(width * 0.04)), round(size * 0.3)
    shadow = Image.new('RGBA', im.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((x + 2, y + 2), label, font=font, fill=(0, 0, 0, 230))
    im = Image.alpha_composite(im, shadow.filter(ImageFilter.GaussianBlur(2)))
    ImageDraw.Draw(im).text((x, y), label, font=font, fill=(235, 235, 235, 235))
    im.save(out)
    return out


def _commons(query, n=6):
    """Up to `n` pictures from Wikimedia Commons for `query`, fetched into media/pics (900 px JPEG) → [{url, title}]."""
    import requests
    from PIL import Image
    out = []
    # A throttled Commons answers 429/5xx with a plain-text page, not JSON (BUG-2052): wait and ask again, twice.
    j, why = None, ''
    for wait in (0, 3, 8):
        time.sleep(wait)
        try:
            r = requests.get('https://commons.wikimedia.org/w/api.php', headers={'User-Agent': WIKI_UA}, timeout=20, params={
                'action': 'query', 'generator': 'search', 'gsrsearch': f'{query} filetype:bitmap', 'gsrnamespace': 6, 'gsrlimit': n + 4,
                'prop': 'imageinfo', 'iiprop': 'url|mime|extmetadata', 'iiextmetadatafilter': 'Artist|LicenseShortName', 'iiurlwidth': 900, 'format': 'json'})
            if r.status_code == 200 and 'json' in (r.headers.get('content-type') or ''):
                j = r.json()
                break
            why = f'HTTP {r.status_code}' + (' (too many requests, try again in a minute)' if r.status_code == 429 else '')
        except Exception as e:
            why = str(e)
    if j is None:
        raise ReportShortError(f'Wikimedia Commons did not answer: {why}')
    pages = sorted(((j.get('query') or {}).get('pages') or {}).values(), key=lambda pg: pg.get('index', 0))
    for pg in pages:
        ii = (pg.get('imageinfo') or [{}])[0]
        src = ii.get('thumburl') or ii.get('url')
        if not src or ii.get('mime') not in ('image/jpeg', 'image/png', 'image/webp'):
            continue
        f = shorts.PICS / f'cm-{hashlib.sha1(src.encode("utf-8")).hexdigest()[:16]}.jpg'
        try:
            if not f.is_file():
                im = Image.open(io.BytesIO(requests.get(src, headers={'User-Agent': WIKI_UA}, timeout=40).content)).convert('RGB')
                im.thumbnail((900, 900))
                shorts.PICS.mkdir(parents=True, exist_ok=True)
                im.save(f, 'JPEG', quality=90)
        except Exception as e:
            log.info('commons picture %s failed: %s', src, e)
            continue
        set_credit(f'/media/pics/{f.name}', _commons_credit(ii.get('extmetadata')))
        out.append({'url': f'/media/pics/{f.name}', 'title': re.sub(r'^File:|\.\w+$', '', pg.get('title') or '')})
        if len(out) >= n:
            break
    return out


def _candidates(query):
    """The Wikipedia article's own picture first (logos and portraits live there, not on Commons), then Commons."""
    lead = wiki_picture(query)
    if lead and not db.get_setting(f'credit:{lead["url"]}'):
        set_credit(lead['url'], 'Wikipedia')
    return ([{'url': lead['url'], 'title': f"{lead['title']} (Wikipedia)"}] if lead else []) + [c for c in _commons(query) if not lead or c['url'] != lead['url']]


URL_RE = re.compile(r'https?://\S+')


def _url_picture(url):
    """The exact picture behind a pasted link (Nishad, 2026-12-01): a Commons or Wikipedia File: page, an
    upload.wikimedia.org file, a direct image from any site, or a web page's og:image — fetched into media/pics
    (900 px JPEG) → {url, title}."""
    import requests
    from PIL import Image
    from urllib.parse import unquote, urlparse
    hdr = {'User-Agent': WIKI_UA}
    u = urlparse(url)
    page = unquote(u.path + ('#' + u.fragment if u.fragment else ''))
    m = re.search(r'(File:[^#?/]+)$', page)
    src, title = url, ''
    if m and ('wikimedia.org' in u.netloc or 'wikipedia.org' in u.netloc):
        title = m.group(1).replace('_', ' ')
        j = requests.get('https://commons.wikimedia.org/w/api.php', headers=hdr, timeout=20, params={
            'action': 'query', 'titles': title, 'prop': 'imageinfo', 'iiprop': 'url|extmetadata', 'iiextmetadatafilter': 'Artist|LicenseShortName',
            'iiurlwidth': 1200, 'format': 'json'}).json()
        ii = next(((pg.get('imageinfo') or [{}])[0] for pg in ((j.get('query') or {}).get('pages') or {}).values()), {})
        src = ii.get('thumburl') or ii.get('url')
        if not src:
            raise ReportShortError(f'Commons has no file {title}.')
    r = requests.get(src, headers=hdr, timeout=40)
    if r.status_code != 200:
        raise ReportShortError(f'That link answered HTTP {r.status_code}.')
    site = ''
    if 'html' in (r.headers.get('content-type') or ''):
        sn = (re.search(r'''<meta[^>]+property=["']og:site_name["'][^>]+content=["']([^"']+)''', r.text)
              or re.search(r'''<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:site_name''', r.text))
        site = sn.group(1) if sn else ''
        og = (re.search(r'''<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)''', r.text)
              or re.search(r'''<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image''', r.text))
        if not og:
            raise ReportShortError('That page has no picture to take (no og:image).')
        r = requests.get(og.group(1).replace('&amp;', '&'), headers=hdr, timeout=40)
    try:
        im = Image.open(io.BytesIO(r.content)).convert('RGB')
    except Exception:
        raise ReportShortError('That link is not a picture.')
    im.thumbnail((900, 900))
    shorts.PICS.mkdir(parents=True, exist_ok=True)
    f = shorts.PICS / f'url-{hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]}.jpg'
    im.save(f, 'JPEG', quality=90)
    name = title or Path(unquote(urlparse(src).path)).name or u.netloc
    set_credit(f'/media/pics/{f.name}', _commons_credit(ii.get('extmetadata')) if title else (site or u.netloc.removeprefix('www.')))
    return {'url': f'/media/pics/{f.name}', 'title': re.sub(r'^File:|\.\w+$', '', name)[:120]}


def picture_search(vid, pid, iid, prompt):
    """The Audio step's picture prompt for one point: Gemini reads it with the narration and says what to search and
    at which spoken word each picture goes; Commons is searched and the results come back to be picked from. The
    prompt is kept on the short. Nothing is added until the operator picks."""
    prompt = ' '.join(str(prompt or '').split())
    r = _point(vid, pid, iid)
    lang = r.get('lang') or r.get('language')
    sc = script(r['runId'], iid, lang)
    text = ' '.join(x for x in (sc.get('heading'), sc.get('body')) if x)
    # A pasted link is that exact picture: fetched now, and Gemini only decides the word it appears at.
    linked, failed = {}, []
    def _link(m):
        try:
            got = _url_picture(m.group(0))
        except ReportShortError as e:
            failed.append(str(e))
            return ''
        except Exception as e:
            failed.append(f'Could not fetch that link: {e}')
            return ''
        key = f'[picture: {got["title"]}]'
        linked[key] = got
        return key
    asked = URL_RE.sub(_link, prompt)
    if not linked and failed and not URL_RE.sub('', prompt).strip():
        raise ReportShortError(failed[0])
    # An empty box (Nishad, 2026-12-04): Gemini reads the narration itself and picks what a viewer should SEE — a citation
    # is no picture (a journal's figures are not on Commons), so it is turned into the thing the study is about.
    want = ('The operator asks: "' + asked + '". ' if asked else
            'Nobody said what to show: choose it from the narration — the concrete things a viewer should SEE while it is said '
            '(an anatomical diagram, an organism, a named person, a place, an object, a historical photograph). A study or '
            'paper named in it is not a picture: show what the study is about instead (e.g. "vertebrate and octopus eye '
            'diagram", not the journal). ')
    raw = shorts._ask(
        'A narrated video card gets pictures on screen while the voice speaks. ' + want +
        'The narration (in ' + str(lang) + '): "' + text[:3000] + '". For each picture asked for, give "query": a short English '
        'search for Wikimedia Commons that finds that exact thing (a named person, logo, building, document, object), and '
        '"mention": the word of the narration, copied exactly as it is written there (one word, the first word of the phrase), '
        'when the picture should appear. If the operator names the moment, use it; otherwise the first time the thing is '
        'spoken about. A "[picture: …]" in the request is a picture already chosen: give it as its own item with "query" '
        'set to that bracket text exactly. At most 4.' + lessons.pick_hints() + ' Respond ONLY with JSON {"pictures":[{"query":"...","mention":"..."}]}', 0.2)
    # Gemini sometimes answers with the bare list instead of {"pictures": [...]} (2026-12-04, after the picture hints joined the prompt).
    items = raw if isinstance(raw, list) else (raw.get('pictures') if isinstance(raw, dict) else None) or []
    asks = [x for x in items if isinstance(x, dict) and x.get('query')][:4]
    for k in linked:   # a linked picture Gemini left out still comes back, to be placed by hand
        if not any(str(x.get('query')) == k for x in asks):
            asks.append({'query': k, 'mention': ''})
    if not asks:
        raise ReportShortError('Gemini found nothing to search for in that prompt.')
    vo = next((v_ for x, v_ in zip(r.get('itemIds') or [r['itemId']], r.get('voices') or []) if x == iid), {})
    out = []
    for x in asks:
        mention = ' '.join(str(x.get('mention') or '').split()[:1])
        # One search that fails costs only its own pictures, not the others' (BUG-2052).
        try:
            got = linked.get(str(x['query']))
            cands = [got] if got else _candidates(str(x['query']))
        except ReportShortError as e:
            cands = []
            failed.append(str(e))
        out.append({'query': str(x['query'])[:120], 'mention': mention,
                    'spoken': mention_time(body_words(vo), mention) is not None if vo else None,
                    'candidates': cands})
    if failed and not any(x['candidates'] for x in out):
        raise ReportShortError(failed[0])
    cur = _point(vid, pid, iid)
    if prompt:
        shorts.save_plan(vid, pid, report={**cur, 'picPrompts': {**(cur.get('picPrompts') or {}), iid: prompt}})
    return {'results': out}


def picture_paste(vid, pid, iid, image):
    """A picture pasted from the clipboard (Nishad, 2026-12-04): saved into media/pics, then one Gemini look at it with
    the narration gives its title, the BODY word it belongs at, and any credit printed on it. Returned like a search
    result, to be clicked onto the card."""
    import base64
    from PIL import Image
    head, _, b64 = str(image or '').partition(',')
    if not head.startswith('data:image/') or not b64:
        raise ReportShortError('The clipboard holds no picture.')
    raw_bytes = base64.b64decode(b64)
    try:
        im = Image.open(io.BytesIO(raw_bytes)).convert('RGB')
    except Exception:
        raise ReportShortError('That is not a picture.')
    im.thumbnail((PIC_PX, PIC_PX) if isinstance(PIC_PX, int) else (1200, 1200))
    shorts.PICS.mkdir(parents=True, exist_ok=True)
    f = shorts.PICS / f'paste-{hashlib.sha1(raw_bytes).hexdigest()[:16]}.jpg'
    im.save(f, 'JPEG', quality=90)
    url = f'/media/pics/{f.name}'
    r = _point(vid, pid, iid)
    sc = script(r['runId'], iid, r.get('lang') or r.get('language'))
    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=85)
    try:
        got = shorts._ask('This picture will be shown on a narrated video card while the voice reads the BODY below. Give "title": a '
                          'short English description of the picture; "mention": the one word of the BODY, copied exactly as written there, '
                          'at which it should appear (where the body first speaks about what the picture shows — never a word of the heading); '
                          '"credit": the author, artist or website printed on the picture as a credit or watermark, else "". '
                          'Respond ONLY with JSON {"title":"","mention":"","credit":""}.\n\nHEADING: ' + (sc.get('heading') or '')
                          + '\nBODY: ' + (sc.get('body') or '')[:3000], 0.1, images=(buf.getvalue(),))
    except Exception as e:
        log.warning('pasted picture look failed: %s', e)
        got = {}
    if isinstance(got, list):
        got = next((x for x in got if isinstance(x, dict)), {})
    title = ' '.join(str(got.get('title') or 'Pasted picture').split())[:120]
    mention = ' '.join(str(got.get('mention') or '').split()[:1])
    credit = ' '.join(str(got.get('credit') or '').split())[:140]
    vo = next((v_ for x, v_ in zip(r.get('itemIds') or [r['itemId']], r.get('voices') or []) if x == iid), {})
    return {'query': f'Pasted: {title}', 'mention': mention, 'credit': credit,
            'spoken': mention_time(body_words(vo), mention) is not None if vo and mention else None,
            'candidates': [{'url': url, 'title': title}]}


def picture_pick(vid, pid, iid, url, title, mention, credit=None):
    """A picked search result goes on the point's card at `mention` from the next remake on."""
    if credit is not None and str(credit).strip():
        set_credit(str(url or ''), credit)
    if not shorts.pic_path(str(url or '')):
        raise ReportShortError('That picture is not on disk.')
    mention = ' '.join(str(mention or '').split()[:1])
    if not mention:
        raise ReportShortError('Say at which word the picture appears.')
    r = _point(vid, pid, iid)
    have = [x for x in (r.get('addPics') or {}).get(iid) or [] if x.get('url') != url]
    asked = {**(r.get('addPics') or {}), iid: have + [{'url': url, 'title': str(title or '')[:120], 'mention': mention}]}
    shorts.save_plan(vid, pid, report={**r, 'addPics': asked})
    body = script(r['runId'], iid, r.get('lang') or r.get('language')).get('body') or ''
    at = body.find(mention)
    lessons.remember_pick(body[max(0, at - 60): at + 60] if at >= 0 else mention, title, (r.get('picPrompts') or {}).get(iid) or '')
    return audio_state(vid, pid)


def scene_plan(vid, pid, force=False):
    """The Audio step opens on the scene plan (BUG-2117): one Gemini call over the whole script says what each scene shows,
    in place of the point-by-point noun picker that illustrated "in front of the camera" with a camera (BUG-2108).
    `force` plans again from scratch, the tones too."""
    scenes.plan(vid, pid, force=force)
    return audio_state(vid, pid)


def scene_edit(vid, pid, iid, kind=None, query=None):
    """The Audio step's change to one scene's visual: its kind and what to look for; found again at once."""
    old = next((x for x in (scenes.current(shorts.get_plan(db.get_video(vid), pid)['report']) or {}).get('scenes') or [] if x['itemId'] == iid), {})
    p = scenes.edit(vid, pid, iid, kind, query)
    new = next((x for x in p['scenes'] if x['itemId'] == iid), {})
    lessons.log_edit('scene visual', f'{old.get("kind") or ""}: {old.get("query") or old.get("study") or old.get("data") or ""}',
                     f'{new.get("kind") or ""}: {new.get("query") or new.get("study") or new.get("data") or ""}', vid, pid, iid,
                     context=old.get('reason') or '')
    s = next(x for x in p['scenes'] if x['itemId'] == iid)
    if s['kind'] in scenes.VISUAL:
        r = shorts.get_plan(db.get_video(vid), pid)['report']
        sc = script(r['runId'], iid, r.get('lang') or r.get('language'))
        scenes.resolve(s, ' '.join(x for x in (sc.get('heading'), sc.get('body')) if x))
        shorts.patch_report(vid, pid, scenes=p)
    return audio_state(vid, pid)


def beat_edit(vid, pid, iid, action, index=None, kind=None, what='', mention='', paper=None):
    """The Audio step's ✕ / ↻ / ＋ / ✎ Paper on a point's beats (BUG-2155, BUG-2165)."""
    try:
        scenes.beat_edit(vid, pid, iid, action, index, kind, what, mention, paper)
    except ValueError as e:
        raise ReportShortError(str(e))
    return audio_state(vid, pid)


SCENE_LOGS = {}   # (video, plan) → {running, lines: [[time, text]]}: what Find all visuals is doing, read back by the Audio step


def scenes_find(vid, pid):
    """Every visual of the plan found now (the render does it too), so the Audio step can show them before rendering.
    Each step goes to SCENE_LOGS, so the panel shows it again after the operator changed tab (Nishad, 2026-12-04)."""
    st = {'running': True, 'lines': [], 'at': time.time()}
    SCENE_LOGS[(int(vid), int(pid))] = st
    say = lambda m: st['lines'].append([time.time(), str(m)])
    say('Started: looking up every visual scene that changed')
    try:
        p = scenes.resolve_all(vid, pid, progress=say)
        vis = [s for s in p['scenes'] if s['kind'] in scenes.VISUAL]
        ok_ = sum(1 for s in vis if (s.get('asset') or {}).get('url') or (s.get('asset') or {}).get('clip'))
        say(f'Done: {ok_} of {len(vis)} visuals ready')
    except Exception as e:
        say(f'Failed: {e}')
        raise
    finally:
        st['running'] = False
    return audio_state(vid, pid)


def scenes_log(vid, pid):
    return SCENE_LOGS.get((int(vid), int(pid))) or {'running': False, 'lines': []}


# ── review of each point in the Mini App (BUG-2131) ──────────────────────────────────────────────────────────────────
# Debunk voices every point and finds every visual (the voice stage itself, which the render then reuses by cache), and
# each point waits for the owner's OK or Redo. A Redo note may change what is said, what is shown, or both. Review
# never blocks a render: the wizard warns about points not yet OK'd and asks once (Nishad, 2026-12-04).

REDO_RULES = """You correct ONE point of a debunk video, following the owner's note. The point has a narration (heading +
body, read aloud) and one visual shown with it. Return JSON only:
{"heading": string or null, "body": string or null, "kind": "picture"|"incident"|"study"|"chart"|"text" or null,
 "query": string or null, "reply": string}
- heading/body: the FULL corrected text, only when the note asks to change what is said; otherwise null. Keep the
  language, the length and the voice of the original. English terms stay in English letters. Never add a bracketed meaning.
- kind/query: only when the note is about what is shown; otherwise null. query is what to look for — picture: the search
  for the picture; incident: the event and the country; study: the study as cited (authors, year, title); chart: the
  figures to chart and their source. text means no visual (the text scrolls).
- reply: one short sentence telling the owner what you changed."""


def review_ids(r):
    return r.get('itemIds') or [r['itemId']]


def unreviewed(r):
    """Points not yet OK'd, counted only on a short that was sent for review."""
    rv = r.get('review')
    return 0 if not rv else sum(1 for iid in review_ids(r) if (rv.get(iid) or {}).get('state') != 'ok')


def prepare_review(vid, pid, progress=lambda m: None):
    """After Debunk: every point voiced, every visual found, every point waiting for review."""
    _stage_voice(db.get_video(vid), pid, progress)
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    shorts.patch_report(vid, pid, review={iid: {'state': 'pending', 'at': time.time()} for iid in review_ids(r)})


def review_state(vid, pid):
    st = audio_state(vid, pid)
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    rv = r.get('review') or {}
    for pt in st['points']:
        pt['review'] = rv.get(pt['itemId']) or {'state': 'pending'}
    return {**st, 'title': (r.get('package') or {}).get('title') or '', 'unreviewed': unreviewed(r)}


def review_ok(vid, pid, iid, ok=True):
    r = _point(vid, pid, iid)
    rv = dict(r.get('review') or {})
    rv[iid] = {**(rv.get(iid) or {}), 'state': 'ok' if ok else 'pending', 'at': time.time()}
    shorts.patch_report(vid, pid, review=rv)
    return review_state(vid, pid)


def _review_mark(vid, pid, iid, **fields):
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    rv = dict(r.get('review') or {})
    rv[iid] = {**(rv.get(iid) or {}), **fields, 'at': time.time()}
    shorts.patch_report(vid, pid, review=rv)


def review_redo(vid, pid, iid, note):
    """The owner's correction, applied in the background: one Gemini call reads the note against the point, the script
    and/or the visual change, the point is voiced again, and it comes back for review."""
    note = ' '.join(str(note or '').split())[:2000]
    if not note:
        raise ReportShortError('Say what to correct.')
    _point(vid, pid, iid)
    _review_mark(vid, pid, iid, state='redoing', note=note, reply='', error='')
    threading.Thread(target=_redo, args=(vid, pid, iid, note), daemon=True).start()
    return review_state(vid, pid)


def _redo(vid, pid, iid, note):
    try:
        r = shorts.get_plan(db.get_video(vid), pid)['report']
        lang = r.get('lang') or r.get('language')
        sc = script(r['runId'], iid, lang)
        s = scenes.brief(r, iid) or {}
        pics = ', '.join(f'{x.get("title")} (at "{x.get("mention")}")' for x in (r.get('addPics') or {}).get(iid) or [])
        got = shorts._ask(f'{REDO_RULES}\n\nLANGUAGE: {lang}\nHEADING: {sc.get("heading") or ""}\nBODY: {sc.get("body") or ""}\n'
                          f'VISUAL: {s.get("kind") or "text"} — {s.get("look") or ""} ({s.get("reason") or ""})\n'
                          f'PICTURES: {pics or "none"}\n\nOWNER\'S NOTE: {note}', 0.2)
        if got.get('heading') or got.get('body'):
            set_point_script(vid, pid, iid, got.get('heading') or sc.get('heading') or '', got.get('body') or sc.get('body') or '')
            scenes.plan(vid, pid)
        if got.get('kind') in scenes.KINDS or got.get('query'):
            scene_edit(vid, pid, iid, got.get('kind') if got.get('kind') in scenes.KINDS else None, got.get('query'))
        else:
            scenes.resolve_all(vid, pid)
        vo = sample_voice(vid, pid, iid)
        _review_mark(vid, pid, iid, state='pending', reply=str(got.get('reply') or 'Done.')[:400], voice=vo['url'])
    except Exception as e:
        log.warning('review redo %s/%s %s failed: %s', vid, pid, iid, e)
        _review_mark(vid, pid, iid, state='failed', error=str(e)[:300])


def picture_remove(vid, pid, iid, url):
    r = _point(vid, pid, iid)
    asked = {**(r.get('addPics') or {}), iid: [x for x in (r.get('addPics') or {}).get(iid) or [] if x.get('url') != url]}
    shorts.save_plan(vid, pid, report={**r, 'addPics': asked})
    return audio_state(vid, pid)


def welcome_draft(vid, pid):
    """Point 0's teleprompter text written from the short's own content, so every short has an intro ready whether
    Nishad records it or not (Nishad, 2026-12-04, P51). Kept as an automatic draft until he edits it."""
    import usage
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    lang = r.get('lang') or r.get('language') or 'Malayalam'
    v = db.get_video(vid) or {}
    pts = []
    for n, iid in enumerate(r.get('itemIds') or [r['itemId']], 1):
        sc = script(r['runId'], iid, lang)
        pts.append(f'{n}. {sc.get("heading") or ""} — {(sc.get("body") or "")[:220]}')
    raw = shorts._ask(
        f'Write the reminder notes Nishad Kaippally glances at while he improvises the intro of a Kaipps Cafe debunk video '
        f'to camera. He speaks freely; the notes only remind him of each point (Nishad, 2026-12-04). In {lang}; English names '
        'and technical terms in English letters. 4–6 bullets, each a short fragment of 3–8 words, never a full sentence: whose '
        'video and what it is about, then the two or three most striking claims checked below (the claim, not the answer), '
        'then what the viewer will see. No greeting bullet (he welcomes them himself). Never invent a claim that is not in the '
        f'points.{usage.prompt_block()}\n\nThe video: {v.get("title") or ""}\nThe speaker: '
        f'{next((g.get("speaker") for g in p.get("groups") or [] if g.get("speaker")), "")}\n\nThe points checked:\n' + '\n'.join(pts) +
        '\n\nRespond ONLY with JSON {"bullets":["...","..."]}', 0.5)
    items = raw.get('bullets') if isinstance(raw, dict) else raw
    bullets = [' '.join(str(x).lstrip('•-* ').split()) for x in items or [] if str(x).strip()][:6]
    if not bullets:
        raise ReportShortError('Gemini wrote no intro notes.')
    if lang == 'Malayalam':
        bullets = malayalam_only(*bullets)
    body = '\n'.join(f'• {usage.apply(x)}' for x in bullets)
    w = {'heading': '', 'body': body, 'auto': True}   # no heading: spoken straight to camera; its chapter is "Intro"
    shorts.patch_report(vid, pid, welcome=w)
    return w


def set_point_script(vid, pid, iid, heading, body):
    """The Audio step's edit: the point's script in the short's language, marked edited by hand."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    if iid == WELCOME:
        w = {'heading': '', 'body': str(body or '').strip()[:12000]}   # the intro has no title (Nishad, 2026-12-04)
        shorts.patch_report(vid, pid, welcome=w)
        return w
    if iid not in (r.get('itemIds') or [r['itemId']]):
        raise ReportShortError('That point is not in this short.')
    lang = r.get('lang') or r.get('language')
    was = script(r['runId'], iid, lang)
    lessons.log_edit('narration', f'{was.get("heading") or ""}\n{was.get("body") or ""}', f'{heading or ""}\n{body or ""}', vid, pid, iid, lang or '')
    return set_script(r['runId'], iid, heading, body, lang)


def refresh_scripts(vid, pid, ids=None, include_edited=False):
    """Drops the kept scripts of these points (all of the short's when none are given), so the next voice is made from
    the report as it stands now. A script edited by hand is kept unless `include_edited`."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    lang = r.get('lang') or r.get('language')
    want = [x for x in (r.get('itemIds') or [r['itemId']]) if not ids or x in ids]
    s = _scripts(r['runId'])
    for iid in want:
        run = report_item(r['runId'], iid)[0]
        key = _key(run, iid, _lang(run, lang))
        if key in s and (include_edited or not s[key].get('edited')):
            del s[key]
    db.set_setting(f'rs:{r["runId"]}', s)
    return audio_state(vid, pid)


# ── the upload wizard (BUG-2022): title → both thumbnails → description → render → upload ─────────────────────────────

def wizard_state(vid, pid):
    """Where a short stands for the upload wizard: its package, both thumbnails, whether its render is current (voices
    made with the closing PLUG) and the queue state."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    rr = (p.get('renders') or [None])[0]
    q = p.get('queue') or {}
    busy = q.get('state') in ('waiting', 'ready', 'pictures', 'voice', 'subtitles', 'framing', 'rendering')
    lang = r.get('lang') or r.get('language')
    son, srows = score_on(r, bool(rr)), score_rows(r)
    # The progress report switched since the voices were made (or its numbers changed in the book): render again.
    # The look set in the Audio step (sizes, highlight, badge, ding) differs from what the render was made with (BUG-2083).
    now_opts, made = defaults(), {**DEFAULTS, **(r.get('opts') or {})}
    look_new = bool(rr) and any(now_opts.get(k) != made.get(k) for k in LOOK_KEYS)
    vs = r.get('voices') or []
    map_new = bool(rr) and any(map_on(r, x) != (lambda vo: vo.get('mapOn', bool(vo.get('map'))))(vs[k] if k < len(vs) else {})
                               for k, x in enumerate(r.get('itemIds') or [r['itemId']]))
    import takes
    take_new = bool(rr) and [_stat(f) for f in (takes.used(r, x) for x in r.get('itemIds') or [r['itemId']]) if f] != (rr.get('takes') or [])
    wf = takes.used(r, WELCOME)
    take_new = take_new or (bool(rr) and (_stat(wf) if wf else None) != rr.get('welcome'))
    stale = bool(rr) and bool(srows) and (son != bool(r.get('scoreFor')) or
                                          (son and [list(x) for x in srows] != (r.get('scoreVoice') or {}).get('rows')))
    blur_now = privacy.blur_on(p, db.get_video(vid))
    blur_new = render_blur_changed(p, rr, db.get_video(vid))
    # A render from before its cost was kept: the draft's AI spend since the render before it.
    rlist = p.get('renders') or []
    hist = []
    for i, x in enumerate(rlist):
        usd = x.get('usd')
        if usd is None and x.get('at'):
            prev = rlist[i + 1].get('at') if i + 1 < len(rlist) else 0
            usd = round(db.cost_since(vid, pid, prev or 0) - db.cost_since(vid, pid, x['at']), 4)
        hist.append({'at': x.get('at'), 'length': x.get('length'), 'usd': usd, 'videoUsd': x.get('videoUsd'), 'estimated': x.get('usd') is None})
    return {'renders': hist, 'blur': blur_now, 'blurDefault': privacy.wanted((db.get_video(vid) or {}).get('url')), 'blurChanged': blur_new,
            'package': package_state(vid, pid), 'thumbs': thumb_brief(r['runId'], r['itemId'], r.get('lang') or r.get('language')),
            'score': {'on': son, 'available': bool(srows), 'rows': [list(x) for x in srows], 'stale': stale},
            # The project (the video's record) and short numbers, so the wizard's title names the short (BUG-2075).
            'project': r.get('recordId'), 'sid': r.get('sid'), 'lookChanged': look_new, 'mapChanged': map_new,
            # Points not yet OK'd in the Mini App review (BUG-2131): the render warns, never blocks.
            'unreviewed': unreviewed(r), 'reviewing': bool(r.get('review')),
            # Each picture's own change time, for the page to put on its address: a picture rewritten under the same name then
            # shows at once (BUG-2078).
            'sendsAt': {k: int(f.stat().st_mtime) if (f := _media(u)) and f.exists() else 0 for k, u in upload_thumbs(r).items()},
            # The newest render, shown in the last step for review before anything goes up (BUG-2046).
            'video': (rr or {}).get('url') or '', 'renderedAt': (rr or {}).get('at') or 0, 'reviewed': reviewed_ok(p),
            'sends': upload_thumbs(r),
            'rendered': bool(rr), 'needsRender': not rr or stale or blur_new or look_new or map_new or take_new or r.get('plug') != PLUG_V or r.get('plugText', plug_line(lang)) != plug_line(lang),
            # The closing line changed in Settings since the voices were made: the wizard offers the render again.
            'plugChanged': bool(rr) and r.get('plugText', plug_line(lang)) != plug_line(lang), 'state': q.get('state') or ('done' if rr else ''),
            'busy': busy, 'error': q.get('error') or '', 'youtube': r.get('publish') or {}, 'instagram': r.get('instagram') or {}}


def preflight(vid, pid, keep_settings=None):
    """What the next render will do, before anything is spent (GAP-18): the planned length against the 6–15 minute range,
    per point what is redone (translate, lengthen, latinise, voice), the clips still to transcribe, a call count and a
    dollar estimate from the ledger's recent means, and what blocks the render (no title, no thumbnail)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    lang = r.get('lang') or r.get('language') or 'English'
    ids = r.get('itemIds') or [r['itemId']]
    keep = bool(r.get('keepSettings')) if keep_settings is None else bool(keep_settings)
    words = narration_words(p, lang)
    rate = WORDS_PER_SEC.get(lang, 2.4)
    voices = r.get('voices') or []
    now = {**defaults(), **(r.get('opts') or {})} if keep else {**(r.get('opts') or {}), **defaults()}
    was = {**DEFAULTS, **(r.get('opts') or {})}
    voice_changed = any(now.get(k) != was.get(k) for k in ('voice', 'voiceMl', 'pace', 'tone'))
    points, said = [], 0
    calls = {'Translate the script': 0, 'fit once': 0, 'latin ask': 0, 'transcribe part': 0}
    tts_chars = 0
    for k, iid in enumerate(ids):
        sc = script(r['runId'], iid, lang)
        translate = bool(sc.get('untranslated'))
        body = sc.get('body') or ''
        n = len(body.split())
        fit = not sc.get('edited') and (translate or n > 1.1 * words)
        latin = lang == 'Malayalam' and sc.get('latin') != 2
        vo = voices[k] if k < len(voices) else {}
        text_same = bool(vo) and vo.get('body') == body and vo.get('heading') == (sc.get('heading') or '')
        revoice = fit or translate or latin or not vo.get('url') or not text_same or voice_changed
        pics = scenes.scene_of(r, iid) is None   # the scene plan is made again for this point's text
        target = words if fit else n
        said += target / rate + LEAD + TAIL
        calls['Translate the script'] += translate
        calls['fit once'] += 2 if fit else 0      # measured: it usually goes round twice to reach the length
        calls['latin ask'] += latin
        tts_chars += round(target * 6.5) if revoice else 0
        points.append({'itemId': iid, 'heading': sc.get('heading') or '', 'translate': translate, 'lengthen': fit, 'latinise': latin, 'voice': revoice, 'pictures': pics,
                       'words': target})
    clips = sum(s['range'][1] - s['range'][0] for s in p.get('segments') or [])
    inserts = sum(float(g.get('dur') or 0) for g in p.get('groups') or [] if g.get('insert'))
    outro = asset('outros', now.get('outro'))
    planned = clips + inserts + said + (_seconds(outro) if outro else 0)
    subs = sum(1 for s in _segs(p) if not _cached(p.get('clipSubsList'), s['range']))
    calls['transcribe part'] = subs
    means = db.mean_cost(list(calls) + ['Voice-over (speech)'])
    usd = sum(n * means.get(label, (0, 0))[0] for label, n in calls.items())
    if tts_chars:
        per = means.get('Voice-over (speech)')
        usd += (per[0] if per else 0) * sum(1 for x in points if x['voice'])
    rr = (p.get('renders') or [None])[0]
    blur_new = render_blur_changed(p, rr, db.get_video(vid))
    nothing = bool(rr) and not any(x['voice'] for x in points) and not subs and not blur_new
    pk = r.get('package') or {}
    # Title, thumbnails and description are written from the render now (Nishad, 2026-12-04): nothing blocks it.
    blocking = []
    return {'plannedSec': round(planned), 'floorSec': int(MIN_VIDEO), 'maxSec': int(MAX_VIDEO), 'underFloor': planned < MIN_VIDEO - 5, 'points': points,
            'clipsToTranscribe': subs, 'calls': {k: v for k, v in calls.items() if v}, 'voices': sum(1 for x in points if x['voice']),
            'ttsChars': tts_chars, 'usd': round(usd, 2), 'keepSettings': keep, 'voiceSettingsChanged': voice_changed,
            'nothingChanged': nothing, 'blurChanged': blur_new, 'blocking': blocking}


def set_score(vid, pid, on):
    """The progress report in or out of this short (the wizard's checkbox). Takes effect at the next render."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    shorts.save_plan(vid, pid, report={**r, 'scorecard': bool(on)})
    return wizard_state(vid, pid)


def wizard_thumbs(vid, pid, title, chat_id=None, keep_title=None):
    """Both thumbnails drawn with the chosen title on them (two Gemini image calls; the prompts drafted first when
    missing), recorded on the short, sent to the chat when one is given. `keep_title`: the package title to record
    when the words on the picture differ from it (a series episode: "Title Ep 2" on the picture, "Title — Ep 2" as the title)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    title = ' '.join(str(title or '').split())
    if not title:
        raise ReportShortError('Choose the title first.')
    lang = r.get('lang') or r.get('language')
    _save_package(vid, pid, title=keep_title or title)
    for aspect in ASPECTS:
        st = retitle_thumb(r['runId'], r['itemId'], lang, aspect, title, chat_id)
        cur = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
        shorts.patch_report(vid, pid, **{('thumb' if aspect == '9:16' else 'thumbH'): st['url']}, thumbAt=time.time())
    return wizard_state(vid, pid)


def rerender(vid, pid, keep_settings=None):
    """The short through its stages again in place (same plan, same package): the voices are remade with the current
    closing line and only the cards that changed are re-rendered (the modules are cached). The short takes today's
    Settings first — narration voice, pace and tone, background score, outro, subtitle look (Nishad, 2026-12-01: a
    re-render picks up everything new); it kept the ones it was created with before."""
    p = shorts.get_plan(db.get_video(vid), pid)
    q = p.get('queue') or {}
    if q.get('state') in ('waiting', 'ready', 'pictures', 'voice', 'subtitles', 'framing', 'rendering'):
        return wizard_state(vid, pid)
    r = p['report']
    keep = bool(r.get('keepSettings')) if keep_settings is None else bool(keep_settings)
    # Today's Settings, unless the operator keeps this video's own (GAP-19: a Settings change re-voices every point).
    opts = {**defaults(), **(r.get('opts') or {})} if keep else {**(r.get('opts') or {}), **defaults()}
    shorts.save_plan(vid, pid, report={**r, 'opts': opts, 'keepSettings': keep}, queue={'state': 'waiting', 'error': '', 'at': time.time()})
    return wizard_state(vid, pid)


def _save_package(vid, pid, **fields):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    if (r.get('lang') or r.get('language')) == 'Malayalam':
        keys = [k for k in ('title', 'description') if isinstance(fields.get(k), str)]
        if fields.get('titles'):
            fields['titles'] = malayalam_only(*fields['titles'])
        for k, v in zip(keys, malayalam_only(*(fields[k] for k in keys))):
            fields[k] = v
    shorts.save_plan(vid, pid, report={**r, 'package': {**(r.get('package') or {}), **fields}})


def package_titles(vid, pid):
    """Three titles, each from a different angle, in the short's language."""
    p = shorts.get_plan(db.get_video(vid), pid)
    lang, rec, ctx = _context(p)
    raw = shorts._ask(
        f'You title vertical videos for "Kaipps Cafe", a fact-checking channel, for YouTube and Instagram. Write THREE titles in '
        f'{lang} (for Malayalam, write it the way Kerala viewers talk; English names and technical terms stay in English, written in English letters, never respelled in Malayalam script and never followed by their meaning in brackets; call a contradiction '
        '"ഇരട്ടത്താപ്പ്"). Each at most 70 '
        'characters, each from a different angle: (1) the verdict stated plainly, (2) a curiosity hook that makes people want to '
        'watch, (3) a sharp short quote or contrast from the video. Name the speaker in at least one. No hashtags, no emojis, no '
        'clickbait that the video does not deliver. Respond ONLY with JSON {"titles":["...","...","..."]}.'
        + lessons.guidance_text() + lessons.title_examples(lang) + '\n\n'
        f'Original video: {rec.get("title") or ""}\nWhat the short shows:\n{ctx}', 0.7)
    titles = [' '.join(str(t).split())[:100] for t in raw.get('titles') or [] if str(t).strip()][:3]
    if not titles:
        raise ReportShortError('Gemini wrote no titles.')
    _save_package(vid, pid, titles=titles, title=(p['report'].get('package') or {}).get('title') or titles[0])
    return package_state(vid, pid)


def package_description(vid, pid, title=None):
    """The description and hashtags for the chosen title, in the short's language. The two standard tags always lead."""
    p = shorts.get_plan(db.get_video(vid), pid)
    lang, rec, ctx = _context(p)
    title = title or (p['report'].get('package') or {}).get('title') or p['title']
    raw = shorts._ask(
        f'Write the description for a vertical video titled "{title}" on the fact-checking channel "Kaipps Cafe" by Nishad '
        f'Kaippally, for YouTube and Instagram, in {lang} (for Malayalam, the way Kerala viewers talk; English names and technical terms '
        'stay in English, written in English letters, never respelled in Malayalam script; call a contradiction "ഇരട്ടത്താപ്പ്"). 60-120 words in 2-4 short paragraphs: a first line that hooks, what the video shows and the verdict on '
        'each point, a fair one-line note that the clip is quoted for commentary and fact-checking, and an invitation to follow '
        'Kaipps Cafe. Plain text, no hashtags inside the text, no links, no emojis except at most one. Then 6-10 topical hashtags '
        '(no spaces inside a tag; English or Malayalam), not including #KaippsCafe or #NishadKaippally. '
        'If the video relied on evidence that is not tier one — a lab or animal study, a small or pilot trial, a survey, a preprint, '
        'a predatory journal, an unnamed "research shows" — add one more short paragraph headed (in the same language) "Why this '
        'evidence is not enough": the study as the video cites it, what tier it is, and that a human health claim needs randomised '
        'controlled trials and a systematic review of them (tier-one evidence). Leave that paragraph out when nothing of the kind was cited. '
        'Respond ONLY with JSON {"description":"...","hashtags":["#...","#..."]}.' + lessons.guidance_text() + '\n\n'
        f'Original video: {rec.get("title") or ""} ({rec.get("url") or ""})\nWhat the short shows:\n{ctx}', 0.6)
    desc = str(raw.get('description') or '').strip()
    if not desc:
        raise ReportShortError('Gemini wrote no description.')
    yt = analysis.youtube_id(rec.get('url') or '')
    if yt or rec.get('url'):
        desc += f'\n\nOriginal video: {f"https://www.youtube.com/watch?v={yt}" if yt else rec["url"]}'
    # The production number: the record's sequential id, on every video made from it (Nishad, 2026-12-01), with the short.
    r0 = p.get('report') or {}
    if r0.get('recordId'):
        desc += f'\nKaipps Cafe production P{r0["recordId"]}' + (f' · S{r0["sid"]}' if r0.get('sid') else '') + (f' · Ep {r0["series"]["n"]}/{r0["series"]["of"]}' if r0.get('series') else '')
    refs = p['report'].get('references')
    refs = references(vid, pid) if refs is None else refs
    r1 = shorts.get_plan(db.get_video(vid), pid)['report']
    desc += _ref_lines(refs, lang, r1.get('mentions'), r1.get('mentionLinks'))
    desc += '\n\n' + DISCLAIMER.get(lang, DISCLAIMER['English'])
    ch = chapters_text(r1.get('chapters'))
    if ch:
        desc = desc.replace('\n\n', '\n\n' + ch + '\n\n', 1) if '\n\n' in desc else desc + '\n\n' + ch
    tags = _tags(raw.get('hashtags') or [])   # the full video is never a Short (2026-12-03); the teaser adds #Shorts
    _save_package(vid, pid, title=title, description=desc, hashtags=tags)
    return package_state(vid, pid)


def _tags(tags, short=False):
    """`short`: the teaser's Short on YouTube carries #Shorts; the full video never does."""
    out = list(STANDARD_TAGS) + (['#Shorts'] if short else [])
    for t in tags:
        t = '#' + re.sub(r'\s+', '', str(t)).lstrip('#')
        if len(t) > 1 and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[:15]


def save_package(vid, pid, title=None, description=None, hashtags=None, titles=None):
    """The operator's edits, then the package (and the video) into the project folder."""
    pk0 = (shorts.get_plan(db.get_video(vid), pid)['report'].get('package') or {})
    if title is not None and ' '.join(str(title).split()) not in (pk0.get('titles') or []):
        lessons.log_edit('title', ' | '.join(pk0.get('titles') or []) or pk0.get('title') or '', title, vid, pid, context='the AI suggested the titles in BEFORE')
    if description is not None:
        lessons.log_edit('description', pk0.get('description') or '', description, vid, pid)
    fields = {}
    if title is not None:
        fields['title'] = ' '.join(str(title).split())[:100]
    if description is not None:
        fields['description'] = str(description).strip()[:5000]
    if hashtags is not None:
        items = hashtags.split() if isinstance(hashtags, str) else hashtags
        fields['hashtags'] = _tags(items)
    if isinstance(titles, list):
        fields['titles'] = [' '.join(str(t).split())[:100] for t in titles if str(t).strip()][:3]
    if fields:
        _save_package(vid, pid, **fields)
    export(vid, pid)
    return package_state(vid, pid)


# ── publishing to YouTube (through StudioMate's stored Google account) ────────

STUDIOMATE_API = 'https://localhost:4000'
# Report shorts go to YouTube as Private only (Nishad, 2026-11-28); he makes them public on YouTube himself.
PRIVACIES = ('private',)


def _sm(path, body=None, timeout=60):
    """A call to StudioMate's server on this PC (self-signed TLS)."""
    import ssl
    import urllib.error
    import urllib.request
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(STUDIOMATE_API + path, method='POST' if body is not None else 'GET',
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return json.loads(r.read().decode('utf-8') or 'null')
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode('utf-8')).get('error') or str(e)
        except Exception:
            msg = str(e)
        if 'invalid_grant' in msg:
            msg = 'StudioMate\'s Google sign-in has expired: sign in to Google again in StudioMate, then try again.'
        raise ReportShortError(msg)
    except OSError as e:
        raise ReportShortError(f'StudioMate is not answering on {STUDIOMATE_API}: {e}')


def youtube_videos(page=None):
    return _sm('/api/slidebook/youtube/videos' + (f'?pageToken={page}' if page else ''))


def publish_prefs():
    return {'privacy': 'private', 'at': '', **(db.get_setting('publishPrefs') or {})}


def publish(vid, pid, privacy, publish_at='', confirmed=False):
    """Uploads the short's video with its chosen title, description, hashtags and thumbnail. The visibility (and a
    scheduled time) is remembered for next time."""
    if privacy not in PRIVACIES:
        raise ReportShortError('Report shorts are uploaded as Private only.')
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    saved = export(vid, pid)
    if not saved:
        raise ReportShortError('This short has no render yet.')
    meta = _listing(r)
    db.set_setting('publishPrefs', {**publish_prefs(), 'privacy': privacy, **({'at': publish_at} if publish_at else {})})
    out = _sm('/api/slidebook/youtube/upload', {
        'filePath': saved, **{k: meta[k] for k in ('title', 'description', 'tags', 'thumbnailPath')},
        'privacy': privacy, 'publishAt': publish_at or None, 'confirmed': bool(confirmed)}, timeout=30)
    shorts.patch_report(vid, pid, publish={'uploadId': out['uploadId'], 'privacy': privacy, 'publishAt': publish_at,
                                           'state': 'uploading', 'at': time.time(), 'uploaded': _sent(meta)})
    _post_log(vid, pid, r, f'YouTube: sent to StudioMate — uploading ({privacy})')
    return publish_status(vid, pid)


def _listing(r):
    """What goes to YouTube for this short, from its package: title, the description with the hashtags under it, the
    tags, and the thumbnail file (when there is one)."""
    pk = r.get('package') or {}
    if not (pk.get('title') or '').strip():
        raise ReportShortError('Choose a title first.')
    tags = [t for t in (pk.get('hashtags') or STANDARD_TAGS)]
    desc = (pk.get('description') or '').strip()
    # YouTube takes the landscape thumbnail (made for every debunk short; `thumbH`), the vertical one only when there
    # is no landscape — the Short's own cover stays the vertical picture.
    thumb = _media(upload_thumbs(r)['youtube'])
    rec = db.get_record(r['recordId'], full=False) if r.get('recordId') else None
    tag = short_tag({'url': rec['url']}, r) if rec else ''
    # The source tag ([FB … · P28 · S26]) is the description's last line, never in the title (Nishad, 2026-12-01);
    # a title saved with it from before loses it here.
    title = pk['title'].strip()
    if tag:
        title = title.replace(f'[{tag}]', '').strip()
    return {'title': yt_text(title)[:100], 'description': yt_text('\n\n'.join(x for x in (desc, ' '.join(tags), tag) if x), 5000),
            'tags': [t.lstrip('#') for t in tags], 'sourceTag': tag,
            'thumbnailPath': str(thumb) if thumb and thumb.exists() else None}


def _sent(meta):
    """The listing as it was last sent to YouTube — the panel compares the package to this to offer an Update."""
    return {'title': meta['title'], 'description': meta['description'], 'tags': meta['tags'], 'thumb': meta['thumbnailPath'] or ''}


def push_youtube_thumb(vid, pid, force=False):
    """The short's YouTube thumbnail set to what upload_thumbs says now (the vertical one for a Short), and nothing
    else — title and description untouched (BUG-2088). Skipped when YouTube already has exactly this picture, unless
    forced. → 'sent' | 'same' | 'none' (no thumbnail or not on YouTube)."""
    r = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
    pub = dict(r.get('publish') or {})
    f = _media(upload_thumbs(r)['youtube'])
    if not (pub.get('state') == 'done' and pub.get('videoId')) or not (f and f.exists()):
        return 'none'
    sent = (pub.get('uploaded') or {}).get('thumb') or ''
    if not force and sent == str(f) and f.stat().st_mtime <= float(pub.get('thumbSentAt') or pub.get('updatedAt') or pub.get('at') or 0):
        return 'same'
    _sm('/api/slidebook/youtube/thumbnail', {'videoId': pub['videoId'], 'thumbnailPath': str(f)}, timeout=60)
    pub['uploaded'] = {**(pub.get('uploaded') or {}), 'thumb': str(f)}
    pub['thumbSentAt'] = time.time()
    shorts.patch_report(vid, pid, publish=pub)
    _post_log(vid, pid, r, f'YouTube: thumbnail updated ({"vertical" if f.name == (_shapes(r)["vertical"] or "").split("/")[-1] else "landscape"}) — https://youtu.be/{pub["videoId"]}')
    return 'sent'


def sync_youtube(vid, pid):
    """A short already on YouTube gets its new thumbnail at once, in the background, when the picture YouTube shows
    changes (BUG-2087/2088). Only the thumbnail; nothing for a short not on YouTube."""
    def run():
        try:
            push_youtube_thumb(vid, pid)
        except Exception as e:
            r = shorts.get_plan(db.get_video(vid), pid).get('report') or {}
            _post_log(vid, pid, r, 'YouTube: the new thumbnail could not be sent', ok=False, error=str(e))
    threading.Thread(target=run, daemon=True).start()


def sync_all_youtube_thumbs():
    """Every short on YouTube gets the thumbnail upload_thumbs picks for it now — the vertical one for a Short — as one
    step (BUG-2088). → [{sid, project, videoId, result, error?}]."""
    out = []
    for v in db.list_videos():
        for p in v.get('plans') or []:
            r = p.get('report') or {}
            pub = r.get('publish') or {}
            if not (pub.get('state') == 'done' and pub.get('videoId')):
                continue
            row = {'sid': r.get('sid'), 'project': r.get('recordId'), 'videoId': pub['videoId']}
            try:
                row['result'] = push_youtube_thumb(v['id'], p['id'])
            except Exception as e:
                row.update(result='failed', error=str(e)[:200])
            out.append(row)
    return out


def publish_update(vid, pid):
    """The title, description, hashtags and thumbnail of a short already on YouTube, changed there to what the package
    says now (BUG-2000). Privacy is not touched."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    pub = dict(r.get('publish') or {})
    if not pub.get('videoId'):
        raise ReportShortError('This short is not on YouTube yet.')
    meta = _listing(r)
    out = _sm('/api/slidebook/youtube/update', {'videoId': pub['videoId'], **meta}, timeout=60)
    pub.update({'uploaded': _sent(meta), 'updatedAt': time.time(), 'error': out.get('warning') or ''})
    shorts.patch_report(vid, pid, publish=pub)
    _post_log(vid, pid, r, 'YouTube: title, description and thumbnail updated', ok=not out.get('warning'), error=out.get('warning') or '')
    return publish_status(vid, pid)


def publish_redo(vid, pid, confirmed=False):
    """Delete the short's video on YouTube and upload the current render in its place, Private (BUG-2081) — the way to
    put up a new render (a new thumbnail at its start, say), since YouTube cannot replace a video's file. Refused unless
    confirmed, while a render is owed (the old one would go up again) or while anything of it is rendering."""
    if not confirmed:
        raise ReportShortError('Deleting the YouTube video must be confirmed.')
    st = wizard_state(vid, pid)
    if st['busy'] or not st['rendered'] or st['needsRender']:
        raise ReportShortError('Render the video first: the new render is what goes up in place of the old one.')
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    pub = r.get('publish') or {}
    if pub.get('state') in ('uploading', 'verifying'):
        raise ReportShortError('An upload to YouTube is still going on.')
    if pub.get('videoId'):
        out = _sm('/api/slidebook/youtube/delete', {'videoId': pub['videoId'], 'confirmed': True}, timeout=60)
        _post_log(vid, pid, r, f'YouTube: deleted https://youtu.be/{pub["videoId"]} to upload the new version' + (f' ({out["note"]})' if out.get('note') else ''))
    shorts.patch_report(vid, pid, publish={})
    return publish_private(vid, pid)


def publish_private(vid, pid):
    """One click: upload the short as Private with its title, description, hashtags and thumbnail. A title or description
    not written yet is written first (the first suggested title). An upload already made or under way is not repeated."""
    p = shorts.get_plan(db.get_video(vid), pid)
    pub = (p.get('report') or {}).get('publish') or {}
    if pub.get('state') in ('uploading', 'verifying') or (pub.get('state') == 'done' and pub.get('videoId')):
        return publish_status(vid, pid)
    pk = (p.get('report') or {}).get('package') or {}
    if not (pk.get('title') or '').strip():
        package_titles(vid, pid)
    pk = (shorts.get_plan(db.get_video(vid), pid).get('report') or {}).get('package') or {}
    if not (pk.get('description') or '').strip():
        package_description(vid, pid, pk.get('title'))
    return publish(vid, pid, 'private')


_YT_SEEN = {}   # videoId → (exists, checked at): one YouTube call per video per ten minutes


def _on_youtube(video_id):
    """Does this upload still exist on YouTube? True when it cannot be told (StudioMate down, quota): never forget an
    upload on a guess."""
    have = _YT_SEEN.get(video_id)
    if have and time.time() - have[1] < 600:
        return have[0]
    try:
        ok = video_id in (_sm(f'/api/slidebook/youtube/exists?ids={video_id}', timeout=15).get('exists') or [])
    except Exception:
        return True
    _YT_SEEN[video_id] = (ok, time.time())
    return ok


def publish_status(vid, pid):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    pub = dict(r.get('publish') or {})
    was = pub.get('state')
    if pub.get('uploadId') and pub.get('state') in ('uploading', 'verifying'):
        try:
            got = _sm(f'/api/slidebook/youtube/upload/{pub["uploadId"]}', timeout=15)
            pub.update({k: got.get(k) for k in ('state', 'progress', 'videoId', 'error', 'status', 'publishAt') if got.get(k) is not None})
        except ReportShortError as e:
            pub.update(state='failed', error=str(e))
        shorts.patch_report(vid, pid, publish=pub)
        if pub.get('state') != was:
            _post_log(vid, pid, r, {'verifying': 'YouTube: uploaded, checking it on YouTube', 'done': f'YouTube: ✓ up — https://youtu.be/{pub.get("videoId") or ""}',
                                    'failed': 'YouTube: failed'}.get(pub.get('state'), f'YouTube: {pub.get("state")}'),
                      ok=pub.get('state') != 'failed', error=pub.get('error') or '')
    if pub.get('videoId') and pub.get('state') == 'done' and not _on_youtube(pub['videoId']):
        # Deleted on YouTube (Nishad removes a short with a wrong pronunciation there): the record goes, and the wizard
        # offers the upload again (BUG-2049).
        shorts.patch_report(vid, pid, publish={})
        _post_log(vid, pid, r, 'YouTube: the video was deleted on YouTube — the upload is offered again')
        return {'gone': pub['videoId']}
    if pub.get('videoId'):
        pub['url'] = f'https://youtu.be/{pub["videoId"]}'
        # Changed since it went up? (An upload made before this was recorded has no snapshot and counts as changed.)
        try:
            meta = _listing(r)
            # A thumbnail rewritten under the same name (words laid on again, a retitle) counts too (BUG-2087).
            tp = meta['thumbnailPath']
            redrawn = bool(tp) and os.path.exists(tp) and os.path.getmtime(tp) > float(pub.get('updatedAt') or pub.get('at') or 0)
            pub['stale'] = _sent(meta) != (pub.get('uploaded') or None) or redrawn
        except ReportShortError:
            pub['stale'] = False
    return pub


def mark_good(vid, pid, iid, good):
    """A point marked Good (iid set) keeps its final narration as an example; iid '' marks the whole video: every point
    and its title (Nishad, 2026-12-04)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
    lang = r.get('lang') or r.get('language') or ''
    tags = {g.get('itemId'): g.get('tag') for g in _groups(p) if not g.get('insert')}
    ids = [iid] if iid else (r.get('itemIds') or [r['itemId']])
    for x in ids:
        sc = script(r['runId'], x, lang)
        lessons.mark_good(vid, pid, x, good, lang, sc.get('heading') or '', sc.get('body') or '', tags.get(x) or '')
    if not iid:
        lessons.mark_good(vid, pid, '', good, lang, title=(r.get('package') or {}).get('title') or p.get('title') or '')
    return lessons.state(vid, pid)


def render_blur_changed(p, rr, v):
    """Was the pixelation switched since the render `rr`? A render from before it was recorded counts as made with the
    source's default (2026-12-04: P50's switch went unseen)."""
    if not rr:
        return False
    return bool(rr.get('blur', privacy.wanted((v or {}).get('url')))) != privacy.blur_on(p, v)


def set_blur(vid, pid, on):
    """The short's own pixelation switch (faces, phone numbers, handles, links, addresses in the source clips; BUG-1999),
    on the Screenplay step (Nishad, 2026-12-04). Takes effect at the next render: the clips are made again."""
    shorts.save_plan(vid, pid, blur=bool(on))
    return wizard_state(vid, pid)


def thumb_sets(vid, pid):
    """Every thumbnail set made for this draft, newest first (Nishad, 2026-12-04: a picker in the Telegram Mini App after
    the wrong set went up): [{vertical, landscape, at, inUse}], each picture a /media URL ('' when a shape is missing)."""
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    tag = _iid_tag('+'.join(ids_of(r['itemId'])))
    use = {r.get('thumb'), r.get('thumbH')}
    seen, out = set(), []
    for f in sorted(THUMBS.glob(f'r{r["runId"]}-{tag}-*.jpg'), key=lambda x: x.stat().st_mtime, reverse=True):
        stem = f.stem
        if stem in seen or stem.endswith('.base'):
            continue
        pair = _pair_of(stem)
        seen.update({stem, pair})
        shapes = {('16:9' if '-h-' in s else '9:16'): f'/media/thumbs/{s}.jpg' for s in (stem, pair) if s and (THUMBS / f'{s}.jpg').is_file()}
        out.append({'vertical': shapes.get('9:16', ''), 'landscape': shapes.get('16:9', ''), 'at': int(f.stat().st_mtime),
                    'inUse': bool(use & set(shapes.values()))})
    pub = (r.get('publish') or {}).get('videoId') or ''
    return {'sets': out[:24], 'onYouTube': pub}


def thumb_pick(vid, pid, vertical='', landscape=''):
    """A set from thumb_sets becomes the short's thumbnails; a video already on YouTube gets the new thumbnail there at
    once (title and description re-sent as they are)."""
    for aspect, url in (('9:16', vertical), ('16:9', landscape)):
        if url:
            thumb_use(vid, pid, aspect, url)
    r = shorts.get_plan(db.get_video(vid), pid)['report']
    note = ''
    if (r.get('publish') or {}).get('videoId'):
        try:
            publish_update(vid, pid)
            note = 'The YouTube thumbnail was replaced.'
        except Exception as e:
            note = f'Chosen, but YouTube was not updated: {e}'
    return {**thumb_sets(vid, pid), 'note': note}
