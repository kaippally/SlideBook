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
import time
from pathlib import Path

import analysis
import core
import db
import facetrack
import privacy
import report_html
import shorts
import tts
import videos
import paths
from paths import DATA, LOGO_PNG, MEDIA, REPORTS_REPO, SHORT_ASSETS, STUDIOMATE, tool, run as paths_run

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
            'voice': 'Charon', 'voiceMl': '', 'pace': 'normal', 'tone': 'mocking', 'padBefore': 2.0, 'padAfter': 2.0,
            'subSize': 62, 'subY': 0.75, 'highlight': '#FFD21F', 'track': True, 'fullRes': True, 'watermark': True,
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
                      'keep every sneer, put-down and rhetorical jab of the original at full strength — the narrator holds the claim in open contempt and says so; '
                      'English names and technical terms stay in English, written in English letters, never respelled in Malayalam script and never followed by their meaning in brackets. No timestamps. '
                      f'Respond ONLY with JSON {{"heading":"...","body":"..."}}.\n\nHeading: {sc["heading"]}\n\nBody: {sc["body"]}', 0.3)
    h, b = ' '.join(str(raw.get('heading') or '').split()), ' '.join(str(raw.get('body') or '').split())
    if not b:
        raise ReportShortError(f'Gemini did not translate the point into {lang}.')
    return {'heading': h or sc['heading'], 'body': b}


def script(run_id, iid, lang=None, make=False):
    """{heading, body, lang}: what the analysis card shows and the voice reads, in either language. The report's own
    language starts from the point itself; the other is translated once by Gemini (only when `make`) and kept. An
    edit by hand is kept per language."""
    run, rep, it = report_item(run_id, iid)
    lang = _lang(run, lang)
    have = _scripts(run_id).get(_key(run, iid, lang))
    if have:
        return {**have, 'lang': lang}
    base = {'heading': _clean(it.get('headline')), 'body': _clean(it.get('text')), 'edited': False}
    if lang == native(run):
        return {**base, 'lang': lang}
    if not make:
        return {'heading': '', 'body': '', 'edited': False, 'lang': lang, 'untranslated': True}
    sc = {**_translate(base, lang), 'edited': False}
    _save(run_id, run, iid, lang, sc)
    return {**sc, 'lang': lang}


def _save(run_id, run, iid, lang, sc):
    import usage
    if lang == 'Malayalam':
        sc = {**sc, 'heading': usage.apply(sc.get('heading') or ''), 'body': usage.apply(sc.get('body') or '')}
    s = _scripts(run_id)
    s[_key(run, iid, lang)] = {k: sc[k] for k in ('heading', 'body', 'edited', 'latin') if k in sc}
    db.set_setting(f'rs:{run_id}', s)


def set_script(run_id, iid, heading, body, lang=None, edited=True):
    run, _, _ = report_item(run_id, iid)
    lang = _lang(run, lang)
    sc = {'heading': ' '.join(str(heading or '').split())[:300], 'body': ' '.join(str(body or '').split())[:3000], 'edited': edited}
    _save(run_id, run, iid, lang, sc)
    return {**sc, 'lang': lang}


def _latinise(sc):
    """A Malayalam script with every English word that is written in Malayalam letters put back into English letters
    (സ്റ്റെപ്പി → Steppe, ലാംഗ്വേജ് → language), so the card shows English as English and the voice says it as English.
    Nothing else changes. Done once per script (`latin`)."""
    raw = shorts._ask(
        'This is Malayalam text for a fact-check card. Some English words and names in it are written in Malayalam letters '
        '(for example സ്റ്റെപ്പി = Steppe, ലാംഗ്വേജ് = language, ഇയേഴ്സ് = years, ജീനോം = genome, തിയറി = theory). Rewrite '
        'ONLY those words in correct English spelling, in English letters, keeping any Malayalam ending joined with a hyphen '
        '(ജീനോമിൽ → genome-ൽ). Remove any bracket that only gives the meaning of an English term in Malayalam: '
        '"chronology (കാലക്രമം)" → "chronology", "Steppe ancestry (സ്റ്റെപ്പി വംശപരമ്പര)" → "Steppe ancestry". Keep every other '
        'Malayalam word, and keep brackets holding citations or timestamps. Do not touch numbers or punctuation. Respond ONLY with JSON '
        '{"heading":"...","body":"..."}.\n\nHeading: ' + sc['heading'] + '\n\nBody: ' + sc['body'], 0.0)
    h, b = ' '.join(str(raw.get('heading') or '').split()), ' '.join(str(raw.get('body') or '').split())
    # A rewrite that lost much of the text is not trusted.
    if not b or len(b) < 0.6 * len(sc['body']):
        return sc
    return {**sc, 'heading': h or sc['heading'], 'body': b}


def _condense(body, language):
    raw = shorts._ask(f'Shorten this analysis to at most 75 words in {language}, keeping its verdict, its key facts and its '
                      f"tone — openly contemptuous and mocking of the claim and the peddler's conduct (keep the sharpest put-down and the cutting last line), never their body, family or caste; plain sentences for a narrator, no timestamps, no lists; English names and technical terms stay in English "
                      f'letters, never respelled in Malayalam script and never followed by their meaning in brackets. The narrator talks about a video, '
                      f'never a record or a transcript: never say what was not found or unclear — if the video does not say it, say '
                      f'"the video does not say" or leave it out. Respond ONLY with JSON {{"text":"..."}}.\n\n{body}', 0.3)
    return ' '.join(str(raw.get('text') or '').split()) or body


def spoken(sc):
    h = sc['heading'].strip()
    if h and h[-1] not in '.!?:;।':
        h += '.'
    return ' '.join(x for x in (h, sc['body'].strip()) if x)


def narrate(text, lang, opts):
    """→ {url, dur, words}: `text` read by the AI voice, one timed word per word of `text`. A Malayalam script is read
    by `voiceMl` when one is set and the provider has it (Nishad's own Malayalam clone, 2026-11-30), else by `voice`."""
    # The plan's stored voice, resolved against the provider's list; a name the provider does not know (a Gemini name
    # on a plan made before ElevenLabs, BUG-2032) gives way to the CURRENT defaults — never to a random voice.
    cur = defaults()
    cands = ([opts.get('voiceMl'), cur.get('voiceMl')] if lang == 'Malayalam' else []) + [opts.get('voice'), cur.get('voice')]
    voice = next((tts.resolve_voice(c) for c in cands if c and tts.resolve_voice(c)), None) or opts.get('voice')
    # The voice says lakh/crore numbers (Malayalam) and the fixed pronunciations (both: "@kaippscafe" is said "Kaipps
    # Cafe"); the card still shows the script's digits, English and handle.
    said, shown, counts = (tts.malayalam_spoken if lang == 'Malayalam' else tts.english_spoken)(text)
    v = tts.speak(said, voice, opts.get('pace'), tone=opts.get('tone'))
    return {**v, 'words': tts.regroup(v['words'], shown, counts)}


def voice(run_id, iid, opts=None, lang=None, closing=False, plug=False):
    """The point's voice-over in one language (made once per text/voice/pace). A long point is condensed first, and the
    condensed text is kept as the point's script so the card shows exactly what is read. `closing`: the short's last
    point ends by saying the studies it quotes are in the description (shown on the card too). `plug`: it then asks
    for the like, share and subscribe (PLUG — Nishad's standing closing line, 2026-11-30)."""
    opts = opts or defaults()
    sc = script(run_id, iid, lang, make=True)
    if not sc.get('edited') and len(sc['body'].split()) > 85:
        sc = set_script(run_id, iid, sc['heading'], _condense(sc['body'], sc['lang']), sc['lang'], edited=False)
    if sc['lang'] == 'Malayalam' and sc.get('latin') != 2:
        run = report_item(run_id, iid)[0]
        sc = {**_latinise(sc), 'latin': 2}
        _save(run_id, run, iid, sc['lang'], sc)
    text = spoken(sc)
    if closing:
        text = f'{text} {CLOSING.get(sc["lang"], CLOSING["English"])}'
    if plug:
        text = f'{text} {plug_line(sc["lang"])}'
    v = narrate(text, sc['lang'], opts)
    return {**v, 'heading': sc['heading'], 'body': sc['body'], 'lang': sc['lang'], 'nHeading': len(sc['heading'].split())}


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


def make(run_id, iid, force=False, lang=None):
    """The point (or several points, joined with "+") as one short in one language, saved as a DRAFT: no voice, no
    thumbnail, no render until the upload wizard's Render step queues it (`rerender`). Nishad, 2026-12-01: rendering
    before the choices are made is wasted tokens and render time (BUG-2046). A short already made returns as it is
    unless `force`; one taken out of the queue before it rendered goes back to draft."""
    seq = sequence_of(iid)
    ids = ids_of(iid)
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
                           'segments': segments(run, it, rec, opts, duration, budget)})
    segs = [sg for g in groups for sg in g['segments']]
    start, end = min(sg['range'][0] for sg in segs), max(sg['range'][1] for sg in segs)
    if p0:
        for x in p0.get('renders') or []:
            for u in {x['url'], x.get('tg') or x['url']}:
                if u.startswith('/media/shorts/'):
                    (MEDIA / u[len('/media/'):]).unlink(missing_ok=True)
        unexport(p0)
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
            'segments': segs, 'groups': groups,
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
    import reasoning, time as _t
    listing = '\n'.join(f"{p['id']} | {p.get('tag') or '-'} | {p.get('speaker') or '-'} | {_clean(p.get('headline'))} — {_clean(p.get('text'))[:300]}"
                        for p in pts)
    system = ('You pick the points of a fact-check report that make the best debunk video: the most ridiculous, indefensible or '
              'plainly false statements the speaker made — the ones an audience laughs or gasps at once the rebuttal is heard. '
              'Prefer clear factual falsehoods and named fallacies over mild or technical points; never pick a STRONG POINT or praise. '
              'Answer with the ids only.')
    have = {p['id'] for p in pts}
    t0 = _t.time()
    try:
        r = reasoning.run(system, f'Pick the {count} best of these points (id | verdict | speaker | headline — text):\n{listing}',
                          reasoning.ASK_MODEL, schema=DEBUNK_SCHEMA, effort='low', timeout=180)
        u = r.get('usage') or {}
        db.log_activity('ai', 'picking the worst points', run=int(run_id) if run_id else None, model=f'claude:{r["model"]}',
                        tin=u.get('input_tokens', 0), tout=u.get('output_tokens', 0), usd=r.get('cost') or 0, ms=(_t.time() - t0) * 1000)
        ids = [x for x in dict.fromkeys(str(x) for x in (r['data'] or {}).get('ids') or []) if x in have][:count]
        if ids:
            return ids
    except reasoning.ClaudeError as e:
        db.log_activity('ai', 'picking the worst points', run=int(run_id) if run_id else None, model='claude', ok=False, error=str(e), ms=(_t.time() - t0) * 1000)
        log.warning('debunk ranking fell back to the verdict tags: %s', e)
    bad = [p['id'] for p in pts if BAD_TAG.search(p.get('tag') or '')]
    return (bad + [p['id'] for p in pts if p['id'] not in bad])[:count]


def debunk(run_id, chat_id=None, lang=None, count=None, ids=None, blur=None, thumbs=None):
    """A debunk video from the report, as ONE short in `lang` (default the report's own language): the points in
    `ids` when the operator picked them (the Mini App's checklist), else the `count` most ridiculous timed points
    (one-click debunk). Either way in the order they happen. With `chat_id` the rendered file goes to that Telegram
    chat through StudioMate's bot (`_deliver`). Returns what was picked, for the bot's message."""
    run = db.get_run(int(run_id))
    if not run or run['kind'] != 'report':
        raise ReportShortError('No such report.')
    rep = json.loads(run['result'])
    pts = [{'id': f'{si}.{ii}', **it} for si, s in enumerate(rep.get('sections') or [])
           for ii, it in enumerate(s.get('items') or []) if _secs(it.get('t')) is not None]
    if not pts:
        raise ReportShortError('This report has no point with a time in the video.')
    by = {p['id']: p for p in pts}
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
    thumbs = [a for a in (thumbs or []) if a in ASPECTS]
    made = []
    # Any number of points: they become as many shorts as it takes, MAX_CLIPS to a short, in the order they happen
    # (Nishad, 2026-11-30: "I should be allowed to add any number; multiple shorts of 5 each"). Each short is its own
    # plan through the same stages — narrations first, thumbnails, the closing line, delivery to the chat.
    parts = chunks_of(ids, MAX_CLIPS)
    # Several shorts from one pick are a SERIES: one title and one thumbnail design with Ep 1, Ep 2… on each (Nishad,
    # 2026-11-30). The title is asked after the pick (series_title); until it is given no thumbnail is drawn.
    series_id = f'{run_id}-{int(time.time())}' if len(parts) > 1 else ''
    for k, part in enumerate(parts, 1):
        v, plan, _ = make(run_id, '+'.join(part), force=True, lang=lang)
        if series_id:
            shorts.save_plan(v['id'], plan['id'], report={**shorts.get_plan(db.get_video(v['id']), plan['id'])['report'],
                                                         'series': {'id': series_id, 'n': k, 'of': len(parts), 'title': ''}})
            plan = shorts.get_plan(db.get_video(v['id']), plan['id'])
        # `thumbs`: the thumbnails to draw before the voice (each two Gemini calls), sent to the chat and, for the
        # vertical one, used as the short's cover — the one-click debunk's options (BUG-2004).
        if chat_id or thumbs:
            shorts.save_plan(v['id'], plan['id'], report={**plan['report'], 'debunk': {**({'chatId': int(chat_id)} if chat_id else {}), 'thumbs': thumbs}})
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
    im = _cover(im, w, h)
    THUMBS.mkdir(parents=True, exist_ok=True)
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    lang = r.get('lang') or r.get('language')
    ser = r.get('series') or {}
    base = THUMBS / f'own-{ser.get("id") or pid}-{"v" if aspect == "9:16" else "h"}-{int(time.time())}.jpg'
    im.save(base, 'JPEG', quality=94)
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
        shorts.save_plan(vid, pid, report={**r, ('thumb' if aspect == '9:16' else 'thumbH'): f'/media/thumbs/{base.name}'})
        if chat_id:
            send_thumb(r['runId'], r['itemId'], lang, aspect, chat_id)
    return wizard_state(vid, pid)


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

def _caption(r):
    """The Reel's caption: the title, the description, the hashtags — under Instagram's 2,200 characters."""
    pk = r.get('package') or {}
    if not (pk.get('title') or '').strip():
        raise ReportShortError('Choose a title first.')
    tags = [t for t in (pk.get('hashtags') or STANDARD_TAGS)]
    parts = [_listing(r)['title'], (pk.get('description') or '').strip(), ' '.join(tags)]
    cap = '\n\n'.join(x for x in parts if x)
    return cap if len(cap) <= 2200 else (cap[:2150].rsplit(' ', 1)[0] + ' …')


def publish_instagram(vid, pid, confirmed=False):
    """The short to Instagram Reels through StudioMate's Page token. It is public the moment Instagram has processed
    it, so the caller must have asked and must say `confirmed`. A Reel already up or going up is not sent twice."""
    if not confirmed:
        raise ReportShortError('An Instagram Reel is public at once: confirm it first.')
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    ig = r.get('instagram') or {}
    if ig.get('state') in ('uploading', 'processing', 'publishing') or (ig.get('state') == 'done' and ig.get('mediaId')):
        return instagram_status(vid, pid)
    saved = export(vid, pid)
    if not saved:
        raise ReportShortError('This short has no render yet.')
    # The Reel's cover is the vertical thumbnail (StudioMate serves it to Instagram through the studio tunnel).
    tall = thumb_state(r['runId'], r['itemId'], r.get('lang') or r.get('language'))
    cover = _media(tall.get('url') or r.get('thumb'))
    out = _sm('/api/slidebook/instagram/upload', {'filePath': saved, 'caption': _caption(r), 'confirmed': True,
                                                  **({'coverPath': str(cover)} if cover and cover.exists() else {})}, timeout=30)
    shorts.save_plan(vid, pid, report={**r, 'instagram': {'uploadId': out['uploadId'], 'state': 'uploading', 'at': time.time()}})
    return instagram_status(vid, pid)


def instagram_status(vid, pid):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    ig = dict(r.get('instagram') or {})
    if ig.get('uploadId') and ig.get('state') in ('uploading', 'processing', 'publishing'):
        try:
            got = _sm(f'/api/slidebook/instagram/upload/{ig["uploadId"]}', timeout=15)
            ig.update({k: got.get(k) for k in ('state', 'progress', 'mediaId', 'permalink', 'error') if got.get(k) is not None})
        except ReportShortError as e:
            ig.update(state='failed', error=str(e))
        shorts.save_plan(vid, pid, report={**r, 'instagram': ig})
    return ig


# ── species pictures (BUG-2013) ───────────────────────────────────────────────
# A plant, animal or other organism named in a narration is shown for two seconds while it is said: Gemini lists
# the mentions (the first word as written, and the English Wikipedia title), the article's lead picture is fetched
# once into media/pics, and the card overlays it in the middle of the screen (Nishad, 2026-11-30: the middle, not the bottom).

PIC_HOLD = 2.0
PIC_W = 640
WIKI_UA = 'SlideBook/0.1 (studio tool; local)'
WIKI_RETRY = 7 * 86400


def _species_in(text):
    raw = shorts._ask('List every plant, animal, fungus, microbe or other living organism, species or kind that this narration names — a '
                      'crop, a fruit, a vegetable, a seed, a spice, a herb, a fish, a bird, a bacterium — but not people, places, products, '
                      'dishes or diseases. For each give "mention": the FIRST word of the mention exactly as it is written in the text '
                      '(copy it unchanged, in whatever script, with any ending it carries), and "wiki": the English Wikipedia article '
                      'title for that organism ("Peanut", "Chili pepper", "Cassava", "Chlorella", "Hibiscus sabdariffa"). At most 4, in '
                      'the order mentioned, each organism once. Respond ONLY with JSON {"species":[{"mention":"...","wiki":"..."}]} — '
                      '{"species":[]} when there is none.\n\n' + text, 0.1)
    items = raw.get('species') if isinstance(raw, dict) else raw
    return [x for x in items or [] if isinstance(x, dict) and x.get('mention') and x.get('wiki')][:4]


def _norm_word(w):
    return re.sub(r'[^\w\u0d00-\u0d7f]+', '', str(w)).lower()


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
        if hit.get('url') and shorts.pic_path(hit['url']):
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
            # hands out an 800 px one itself. The summary's own 330 px thumbnail is the fallback.
            try:
                pi = requests.get('https://en.wikipedia.org/w/api.php', headers=hdr, timeout=20,
                                  params={'action': 'query', 'prop': 'pageimages', 'pithumbsize': 800, 'titles': j.get('title') or title,
                                          'format': 'json', 'redirects': 1}).json()
                big = next((((pg.get('thumbnail') or {}).get('source')) for pg in (pi.get('query') or {}).get('pages', {}).values()), None)
            except Exception:
                big = None
            data = requests.get(big or src, headers=hdr, timeout=60).content
            im = Image.open(io.BytesIO(data)).convert('RGB')
            im.thumbnail((900, 900))
            shorts.PICS.mkdir(parents=True, exist_ok=True)
            f = shorts.PICS / f'wiki-{hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]}.jpg'
            im.save(f, 'JPEG', quality=90)
            found = {'url': f'/media/pics/{f.name}', 'title': j.get('title') or title, 'at': time.time()}
    except Exception as e:
        log.info('wikipedia picture for %r failed: %s', title, e)
    cache[key] = found
    db.set_setting('wikiPics', cache)
    return found if found.get('url') else None


def species_pics(vo):
    """[{url, title, mention, from, to}] for one card's voice-over: every organism named, shown PIC_HOLD seconds from
    the moment it is said (on the card's clock, LEAD included), never two at once."""
    text = ' '.join(x for x in (vo.get('heading'), vo.get('body')) if x)
    if not text.strip() or not vo.get('words'):
        return []
    try:
        found = _species_in(text)
    except Exception as e:
        log.info('species lookup failed: %s', e)
        return []
    out, last = [], -1.0
    for sp in found:
        at = mention_time(vo['words'], sp['mention'])
        if at is None or at < last:
            continue
        pic = wiki_picture(sp['wiki'])
        if not pic:
            continue
        a = round(at + LEAD, 3)
        b = round(min(a + PIC_HOLD, float(vo.get('dur') or 0) + LEAD), 3)
        if b - a < 0.8:
            continue
        out.append({'url': pic['url'], 'title': pic['title'], 'mention': sp['mention'], 'from': a, 'to': b})
        last = b
    return out


# ── the queue stages ──────────────────────────────────────────────────────────

def _stage_voice(v, pid, progress):
    p = shorts.get_plan(v, pid)
    r = p['report']
    ids = r.get('itemIds') or [r['itemId']]
    progress('Looking up the studies it quotes')
    refs = references(v['id'], pid)
    r = shorts.get_plan(db.get_video(v['id']), pid)['report']
    voices = []
    for n, x in enumerate(ids, 1):
        progress('Writing the voice-over' + (f' {n} of {len(ids)}' if len(ids) > 1 else ''))
        voices.append(voice(r['runId'], x, r.get('opts'), r.get('lang') or r.get('language'), closing=bool(refs) and n == len(ids), plug=n == len(ids)))
    progress('Looking up the species it names')
    for vo in voices:
        vo['pics'] = species_pics(vo)
    # Re-read before saving: this stage runs for minutes, and a series title, a package or a thumbnail saved meanwhile
    # must not be thrown away by a stale copy of the report (it happened to the series suggestions, 2026-12-01).
    cur = shorts.get_plan(db.get_video(v['id']), pid)['report']
    shorts.save_plan(v['id'], pid, report={**cur, 'voice': voices[0], 'voices': voices, 'plug': PLUG_V})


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


def _stage_framing(v, pid, progress):
    p = shorts.get_plan(v, pid)
    track = p['report'].get('opts', {}).get('track', True)
    src = videos._file(v)
    vw, vh = shorts._dims(src)
    out = []
    for g in (g for g in _groups(p) if not g.get('insert')):
        seat = speaker_seat(v['id'], g.get('speaker') or '')
        for sg in g['segments']:
            rng = sg['range']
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
        tr = analysis.gemini_transcribe(clip)
        return [{'t': round(float(l['t']) + rng[0], 3), 'd': l.get('d'), 'text': l['text']} for l in tr.get('lines') or [] if l.get('text')], ''
    except Exception as e:
        log.info('clip transcript failed for video %s short %s: %s', v['id'], pid, e)
        return [], str(e)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _stage_subs(v, pid, progress):
    """Each clip's own transcript for its subtitles: the record's lines can drift or skip a stretch of speech, a fresh
    listen to just these seconds does not. Falls back to the record's lines if Gemini fails."""
    p = shorts.get_plan(v, pid)
    out = []
    for sg in _segs(p):
        have = _cached(p.get('clipSubsList'), sg['range'])
        if have:
            out.append(have)
            continue
        progress('Transcribing the clip for its subtitles')
        lines, err = _clip_lines(v, pid, sg['range'])
        out.append({'range': sg['range'], 'lines': lines, 'error': err})
    shorts.save_plan(v['id'], pid, clipSubsList=out)


async def work(vid, pid):
    """One report short through its stages: voice → framing → rendering → done (or failed, with the reason)."""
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

    log('stage', 'Started')

    # Both thumbnails first (vertical = cover + Instagram, landscape = YouTube): they go to the chat on their own.
    if rep.get('debunk') is not None:
        shorts.set_queue(vid, pid, 'pictures')
        await asyncio.to_thread(_short_thumbs, db.get_video(vid), pid, step)
        rep = shorts.get_plan(db.get_video(vid), pid).get('report') or {}

    for state, kind, fn in (('voice', 'voice', _stage_voice), ('subtitles', 'subtitles', _stage_subs), ('framing', 'framing', _stage_framing),
                            ('rendering', 'reportrender', render)):
        if key in paths.aborted:
            break
        shorts.set_queue(vid, pid, state)
        err = await shorts.run(db.get_video(vid), kind, abortable(fn), pid)
        if key in paths.aborted:
            break
        if err and not err.startswith('Already rendered'):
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


# ── the thumbnail (made before the render; it opens the short for its first 3 s) ──

THUMBS = MEDIA / 'thumbs'
WM_SIZE, WM_ALPHA, WM_MARGIN = 190, 0.2, 40
THUMB_HOLD = 3.0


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
        out[aspect] = {'url': url, 'title': e.get('title') or given_title(e.get('prompt') or '')}
    return out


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
    if not st['prompt']:
        st = draft_thumb(run_id, iid, st['lang'], aspect=aspect)
    save_thumb(run_id, iid, st['lang'], aspect, title=text)
    st = make_thumb(run_id, iid, st['lang'], aspect=aspect)
    if chat_id:
        send_thumb(run_id, iid, st['lang'], aspect, chat_id, st)
    return st


def _short_thumbs(v, pid, progress):
    """Both thumbnails of a debunk short, made before its voice and kept: the vertical one is the short's cover and the
    Instagram Reel's cover (`report.thumb`), the landscape one goes to YouTube (`report.thumbH`) — Nishad, 2026-11-30:
    "generate a 16:9 version and keep it available; push it by default to YouTube, the vertical to Instagram". Each goes
    to the chat. A thumbnail that fails does not stop the short — it is logged and the short goes on without it."""
    r = shorts.get_plan(v, pid).get('report') or {}
    d = r.get('debunk') or {}
    have = thumb_brief(r['runId'], r['itemId'], r.get('lang') or r.get('language'))
    if r.get('series') and not (r['series'].get('title') or '').strip():
        return   # a series episode: its thumbnails carry the series title and Ep n, drawn when the title is given
    for aspect in ASPECTS:
        if have[aspect]['url']:
            continue   # drawn already (the wizard, the app, an earlier run): a re-render never redraws a thumbnail
        try:
            st = auto_thumb(r['runId'], r['itemId'], r.get('lang') or r.get('language'), aspect, d.get('chatId'), progress)
            if st.get('url'):
                cur = shorts.get_plan(db.get_video(v['id']), pid).get('report') or {}
                shorts.save_plan(v['id'], pid, report={**cur, ('thumb' if aspect == '9:16' else 'thumbH'): st['url']})
        except Exception as e:
            log.warning('debunk short %s: %s thumbnail failed: %s', pid, aspect, e)
            db.log_activity('stage', f'{aspect} thumbnail', vid=v['id'], pid=pid, ok=False, error=str(e)[:400])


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
        f'lighting with strong contrast built from the video\'s colour palette ({colours}). It must render a short bold title of at most '
        f'8 words in {lang} that includes {"the names" if len(people) > 1 else "the name"} {cast}, placed in the upper third, large and '
        'readable on a phone, and no other text, logos or watermarks. '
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
    from google.genai import types
    from PIL import Image
    import io
    aspect = _aspect(aspect)
    st = save_thumb(run_id, iid, lang, aspect, prompt=prompt, picks=_photos(picks) or None)
    if not st['prompt']:
        raise ReportShortError('Write the thumbnail prompt first.')
    if not st['picks']:
        raise ReportShortError('Pick at least one photo of the speaker.')
    # Each photo goes in labelled, so the image model knows whose face each one is whatever the prompt says.
    rows, _ = _people(run_id, st['picks'])
    photos = []
    for (n, name, look), u in zip(rows, st['picks']):
        photos += [f'Image {n}: {name if name.lower() != "unknown" else "a person in the video"}' + (f' ({look})' if look else '') + '.',
                   types.Part.from_bytes(data=_media(u).read_bytes(), mime_type='image/jpeg')]
    photos.append('Keep every named person recognisable from his image. Now make this thumbnail:')
    client = analysis.gemini_client()
    err = 'no picture came back'
    for _ in range(2):
        try:
            r = client.models.generate_content(
                model=shorts.IMAGE_MODEL,
                contents=[*photos, st['prompt'] + exact_title_line(st.get('title') or given_title(st['prompt']))],
                config=types.GenerateContentConfig(response_modalities=['IMAGE'], image_config=types.ImageConfig(aspect_ratio=aspect)))
            parts = r.candidates[0].content.parts if r.candidates and r.candidates[0].content else None
            data = next((x.inline_data.data for x in parts or [] if x.inline_data and x.inline_data.data), None)
            if data:
                THUMBS.mkdir(parents=True, exist_ok=True)
                f = THUMBS / f'r{run_id}-{str(iid).replace(".", "_").replace("+", "-")[:40]}-{st["lang"][:2].lower()}{"-h" if aspect == "16:9" else ""}-{time.time_ns()}.jpg'
                Image.open(io.BytesIO(data)).convert('RGB').save(f, 'JPEG', quality=92)
                # Earlier iterations are kept: the Assets panel lists every thumbnail ever drawn for the video (BUG-2031).
                return save_thumb(run_id, iid, st['lang'], aspect, url=f'/media/thumbs/{f.name}')
        except Exception as e:
            err = str(e)
    raise ReportShortError(f'Gemini drew no thumbnail: {err[:200]}')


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
    groups, cur = [], []
    for w in ws:
        if cur and (len(cur) >= most or (face and face.getlength(' '.join(cur + [w])) > width)):
            groups.append(cur)
            cur = []
        cur.append(w)
    groups.append(cur)
    total = sum(len(w) + 1 for w in ws)
    out, t = [], t0
    for g in groups:
        d = (t1 - t0) * sum(len(w) + 1 for w in g) / total
        out.append((t, t + d, g))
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
        for p0, p1, words in _phrases(l['text'], a - start, b - start, size):
            n = sum(len(w) + 1 for w in words)
            body = ' '.join(f'{{\\k{max(1, round((p1 - p0) * 100 * (len(w) + 1) / n))}}}{shorts._esc(w)}' for w in words)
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
    """'FB 1124345660578699 · #22 · S19': the video being debunked and this short's number, on the card, in every
    caption and in the upload title (BUG-2009)."""
    t = core.source_tag(v.get('url') or '', r.get('recordId'))
    return f'{t} · S{r["sid"]}' if r.get('sid') else t


def card_ass(path, vo, tag, speaker, dur, opts, source=''):
    """The analysis: verdict badge, the headline in bold and the body in condensed type, every word lit as the voice
    reaches it, the body scrolling smoothly to keep the spoken line in view."""
    words = [w['w'] for w in vo['words']]
    times = [(w['s'] + LEAD, w['e'] + LEAD) for w in vo['words']]
    nh = vo.get('nHeading', 0)
    hl = C(opts['highlight'])
    accent = report_html._color(tag).lstrip('#')
    acc = C('#' + accent)
    rows = _ass_head([
        _style('Badge', HEAD_FONT, 40, C('#FFFFFF'), C('#FFFFFF'), acc, acc, 3, 14, 0),
        _style('Who', BODY_FONT, 40, C('#CBD5E1'), C('#CBD5E1'), C('#000000'), '&H80000000', 1, 0, 0),
        _style('Head', HEAD_FONT, 70, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 2, 2),
        _style('Body', BODY_FONT, 56, C('#FFFFFF'), C('#FFFFFF'), C('#000000'), '&H80000000', 1, 1, 1),
        _style('Bar', HEAD_FONT, 10, acc, acc, acc, acc, 1, 0, 0, 7),
        _style('Src', BODY_FONT, 30, C('#94A3B8'), C('#94A3B8'), C('#000000'), '&H80000000', 1, 0, 0),
    ])
    end = shorts._ass_time(dur)
    if source:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Src,,0,0,0,,{{\\pos({W // 2},1870)\\fad(250,0)}}{shorts._esc(source)}')
    y = 250
    if tag:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Badge,,0,0,0,,{{\\pos({W // 2},{y})\\fad(250,0)}}{shorts._esc(tag.upper())}')
        y += 80
    if speaker:
        rows.append(f'Dialogue: 2,0:00:00.00,{end},Who,,0,0,0,,{{\\pos({W // 2},{y})\\fad(250,0)}}{shorts._esc(speaker)}')
        y += 60
    head_lh, body_lh, width = 88, 80, 930
    cols = (C('#FFFFFF'), hl, C('#FFFFFF'))
    y += 30
    for line in _wrap(words[:nh], HEAD_FONT, 70, width):
        rows.append(f'Dialogue: 1,0:00:00.00,{end},Head,,0,0,0,,{{\\pos({W // 2},{y + head_lh // 2})\\fad(250,0)}}{_lit(line, times, 0, cols)}')
        y += head_lh
    rows.append(f'Dialogue: 1,0:00:00.00,{end},Bar,,0,0,0,,{{\\pos({W // 2 - 70},{y + 22})\\p1\\fad(250,0)}}m 0 0 l 140 0 140 8 0 8{{\\p0}}')
    top, bottom = y + 40, 1820
    view = bottom - top
    body = [[(i + nh, w) for i, w in line] for line in _wrap(words[nh:], BODY_FONT, 56, width)]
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
MODULE_V = 1
FADE = 0.45         # every part fades in from and out to black


def _groups(p):
    """The short's points in play order, each with its clips: [{itemId, tag, speaker, segments}]."""
    r = p['report']
    return p.get('groups') or [{'itemId': r['itemId'], 'tag': r.get('tag') or '', 'speaker': r.get('speaker') or '', 'segments': _segs(p)}]


def render(v, pid, progress):
    """The short is made of saved modules, then joined. Each point is its clips (tracked crop, subtitles, and with
    several clips each one's time; a contradiction gets a titled blackout after its first clip), then its analysis
    card, every part fading in from and out to black. The join puts the thumbnail first and the outro last, lays the
    score under everything but the outro and the Kaipps Cafe watermark over it all. One point is a Short and must stay
    under 3:00; several points make a longer vertical video, as long as they need."""
    p = shorts.get_plan(v, pid)
    r = p['report']
    opts = {**DEFAULTS, **(r.get('opts') or {})}
    groups = _groups(p)
    said = r.get('voices') or ([r['voice']] if r.get('voice') else [])
    points = [g for g in groups if not g.get('insert')]
    if len(said) != len(points):
        raise ReportShortError('The voice-over is missing.')
    # Each point's voice-over, lined up with the groups (an inserted video has none).
    it_said = iter(said)
    voices = [None if g.get('insert') else next(it_said) for g in groups]
    voice_fs = [MEDIA / vo['url'][len('/media/'):] if vo else None for vo in voices]
    for g in groups:
        if g.get('insert') and not _exists(g['insert']):
            raise ReportShortError(f'The inserted video "{g.get("name") or ""}" is no longer on disk.')
    rec = db.get_record(r['recordId']) or {}
    src = videos._file(v)
    if opts.get('fullRes'):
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

    outro = asset('outros', opts.get('outro'))
    music = asset('music', opts.get('music'))
    thumb = _media(r.get('thumb'))
    thumb = thumb if thumb and thumb.exists() else None
    cards = [LEAD + vo['dur'] + TAIL if vo else 0.0 for vo in voices]
    titled = [not g.get('insert') and len(g['segments']) > 1 and is_contradiction(g['tag']) for g in groups]
    # A short source, or points whose clips are the same seconds over again: the clip plays ONCE (the span of every
    # point's moments), then every point's narration back to back (Nishad, 2026-11-30, BUG-2010). Repeating the same
    # ten seconds before each card wasted the viewer's time.
    segs_all = sorted((sg for g in groups if not g.get('insert') for sg in g['segments']), key=lambda sg: sg['range'][0])
    union = [segs_all[0]['range'][0], max(sg['range'][1] for sg in segs_all)] if segs_all else None
    vdur = float(v.get('duration') or rec.get('duration') or 0)
    one_clip = bool(union) and len(points) > 1 and not any(g.get('insert') for g in groups) and (
        (0 < vdur <= SHORT_SOURCE) or sum(sg['range'][1] - sg['range'][0] for sg in segs_all) > 1.3 * (union[1] - union[0]))
    if one_clip:
        union[1] = min(union[1], union[0] + MAX_CLIP_TIME)
        titled = [False for _ in groups]
        lengths = [cards[gi] for gi, g in enumerate(groups)]
        lengths[0] += union[1] - union[0]
    else:
        lengths = [float(g['dur']) if g.get('insert') else
                   sum(sg['range'][1] - sg['range'][0] for sg in g['segments']) + (TITLE_HOLD if titled[gi] else 0) + cards[gi]
                   for gi, g in enumerate(groups)]
    odur = _seconds(outro) if outro else 0.0
    main = (THUMB_HOLD if thumb else 0.0) + sum(lengths)
    total = main + odur
    if len(groups) == 1 and total > shorts.LIMIT:
        raise ReportShortError(f'This short would run {total:.0f} s: shorten the script or the range (a Short is under 3:00).')

    work = shorts.fresh_work(f'rshort-{v["id"]}-{pid}')
    for stem in {SUB_FONT, HEAD_FONT, BODY_FONT}:
        f = shorts._font_file(stem)
        if f:
            shutil.copy2(f, work / f.name)
    for gi, g in enumerate(groups):
        if g.get('insert'):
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

    def clean(s0, sd):
        base = blurred(s0, sd) if blur else None
        out = MODULES / f'voc-{_fingerprint({"src": _stat(base or src), "range": None if base else [s0, sd], "v": 1})[:24]}.mp4'
        if out.is_file() and out.stat().st_size:
            return out
        MODULES.mkdir(parents=True, exist_ok=True)
        cut = base
        if not cut:
            cut = MODULES / f'cut-{_fingerprint({"src": _stat(src), "range": [s0, sd], "v": 1})[:24]}.mp4'
            if not (cut.is_file() and cut.stat().st_size):
                paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-ss', f'{s0:.3f}', '-t', f'{sd:.3f}', '-i', str(src), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14',
                           '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', str(cut)], check=True, capture_output=True, creationflags=NO_WINDOW)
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
                       'ass': sorted((f.name, f.read_text(encoding='utf-8')) for f in work.glob('*.ass')),
                       'outro': _stat(outro), 'music': _stat(music), 'thumb': _stat(thumb), 'logo': _stat(LOGO_PNG), 'opts': opts, 'v': 6})
    same = next((x for x in p.get('renders') or [] if x.get('hash') == fp and (MEDIA / x['url'][len('/media/'):]).exists()), None)
    if same:
        shutil.rmtree(work, ignore_errors=True)
        raise ReportShortError(f'Already rendered exactly like this on {time.strftime("%d %b %H:%M", time.localtime(same["at"]))}.')

    norm = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    full = bool(opts.get('fullRes'))
    ff = [tool('ffmpeg'), '-y', '-loglevel', 'error']

    # ── the modules: every clip, title and card is its own saved file, reused while its inputs are unchanged ──
    MODULES.mkdir(parents=True, exist_ok=True)
    enc = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-pix_fmt', 'yuv420p', '-r', '30', '-c:a', 'pcm_s16le']
    made, reused = [], []

    def module(kind, key, inputs, graph, before=None):
        out = MODULES / f'{kind}-{_fingerprint({"key": key, "graph": graph, "v": MODULE_V})[:24]}.mov'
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
    parts_of = []
    for gi, g in enumerate(groups):
        progress(f'Rendering part {gi + 1} of {len(groups)}' if len(groups) > 1 else 'Rendering the report short')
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
            if gi == 0:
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
            sd = s1 - s0
            graph = (f"[0:v]crop=w={cw}:h={ch}:x='{facetrack.crop_x_expr(path_of(sg), vw, cw)}':y={cy},scale={W}:{H},setsar=1,fps=30,"
                     f"format=yuv420p,ass=filename=seg{gi}_{si}.ass:fontsdir=.:shaping=complex,"
                     f"fade=t=in:d={FADE:.3f},fade=t=out:st={max(0.0, sd - FADE):.3f}:d={FADE:.3f}[vc];"
                     f'[0:a]{norm},afade=t=in:d=0.12,afade=t=out:st={max(0.0, sd - 0.35):.3f}:d=0.35[ac]')
            clip_in = clip_input(s0, sd)
            parts_of.append(module('clip', {'src': _stat(src), 'range': [s0, s1], 'ass': ass(f'seg{gi}_{si}.ass'), 'blur': blur, 'strip': strip},
                                   clip_in, graph))
            if titled[gi] and si == 0:
                graph = (f'color=c=black:s={W}x{H}:r=30:d={TITLE_HOLD:.3f},format=yuv420p,ass=filename=title{gi}.ass:fontsdir=.:shaping=complex[vc];'
                         f'anullsrc=r=48000:cl=stereo,atrim=duration={TITLE_HOLD:.3f}[ac]')
                parts_of.append(module('title', {'ass': ass(f'title{gi}.ass')}, [], graph))
        last = union if one_clip else g['segments'][-1]['range']
        still = work / f'last{gi}.png'
        card = cards[gi]
        at = max(0.0, last[1] - 0.08)
        left = int(facetrack.left_at(path_of(segs_all[0] if one_clip else g['segments'][-1]), last[1] - last[0], vw, cw))
        # The species pictures (BUG-2013): each one an input looped for its two seconds, faded in and out through its
        # alpha, shifted to its moment and laid in the middle of the screen OVER the text, under the fade.
        pics = [x for x in (voices[gi].get('pics') or []) if shorts.pic_path(x['url']) and x['to'] > x['from']]
        pic_in, pic_g, cur = [], [], 'c0'
        for j, x in enumerate(pics):
            d = x['to'] - x['from']
            pic_in += ['-loop', '1', '-framerate', '30', '-t', f'{d:.3f}', '-i', str(shorts.pic_path(x['url']))]
            pic_g.append(f'[{2 + j}:v]scale={PIC_W}:-2,format=rgba,pad=iw+24:ih+24:12:12:color=black@0.7,'
                         f'fade=t=in:st=0:d=0.3:alpha=1,fade=t=out:st={max(0.0, d - 0.3):.3f}:d=0.3:alpha=1,setpts=PTS-STARTPTS+{x["from"]:.3f}/TB[p{j}]')
            pic_g.append(f'[{cur}][p{j}]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass:format=auto[c{j + 1}]')
            cur = f'c{j + 1}'
        graph = (f'[0:v]crop={cw}:{ch}:{left}:{cy},scale={W}:{H},setsar=1,gblur=sigma=30,eq=brightness=-0.30:saturation=0.7,fps=30,'
                 f'format=yuv420p,ass=filename=card{gi}.ass:fontsdir=.:shaping=complex[c0];' + ''.join(g_ + ';' for g_ in pic_g) +
                 f'[{cur}]format=yuv420p,fade=t=in:d={FADE:.3f},fade=t=out:st={card - FADE:.3f}:d={FADE:.3f}[vc];'
                 f'[1:a]{norm},adelay={int(LEAD * 1000)}:all=1,apad=whole_dur={card:.3f},atrim=duration={card:.3f}[ac]')
        parts_of.append(module('card', {'src': _stat(src), 'still': at, 'voice': _stat(voice_fs[gi]), 'ass': ass(f'card{gi}.ass'),
                                        'pics': [[_stat(shorts.pic_path(x['url'])), x['from'], x['to']] for x in pics]},
                               ['-loop', '1', '-framerate', '30', '-t', f'{card:.3f}', '-i', str(still), '-i', str(voice_fs[gi]), *pic_in], graph,
                               before=lambda at=at, still=still: paths_run([*ff, '-ss', f'{at:.3f}', '-i', str(src), '-frames:v', '1', str(still)],
                                                                           check=True, capture_output=True, creationflags=NO_WINDOW)))
    log.info('report short %s: %d modules made, %d reused', pid, len(made), len(reused))

    # ── the join: thumbnail, every chunk, outro; score and watermark over it ──
    progress('Joining the parts' if len(groups) > 1 else 'Finishing the report short')
    inputs, g_, parts = [], [], 0

    def add(*args):
        inputs.extend(args)
        return sum(1 for x in inputs if x == '-i') - 1

    if thumb:
        k = add('-loop', '1', '-framerate', '30', '-t', f'{THUMB_HOLD:.3f}', '-i', str(thumb))
        g_.append(f'[{k}:v]split[tb][tf];[tb]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=30[tbg];'
                  f'[tf]scale={W}:{H}:force_original_aspect_ratio=decrease[tfg];[tbg][tfg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30,format=yuv420p,'
                  f'fade=t=out:st={THUMB_HOLD - FADE:.3f}:d={FADE:.3f}[v{parts}]')
        g_.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={THUMB_HOLD:.3f}[a{parts}]')
        parts += 1
    for c in parts_of:
        k = add('-i', str(c))
        g_.append(f'[{k}:v]setsar=1,fps=30,format=yuv420p[v{parts}]')
        g_.append(f'[{k}:a]{norm}[a{parts}]')
        parts += 1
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
    if opts.get('watermark', True) and LOGO_PNG.exists():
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
    out_dir = MEDIA / 'shorts'
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f'v{v["id"]}-r{pid}-{int(time.time())}.mp4'
    cover = []
    if thumb:
        k = add('-i', str(thumb))
        cover = ['-map', f'{k}:v', '-c:v:1', 'mjpeg', '-disposition:v:1', 'attached_pic']
    paths_run([*ff, *inputs, '-/filter_complex', 'graph.txt',
                    '-map', vmap, '-map', amap, *cover, '-c:v:0', 'libx264', *(['-preset', 'medium', '-crf', '19'] if full else ['-preset', 'veryfast', '-crf', '21']),
                    '-pix_fmt:v:0', 'yuv420p', '-r:v:0', '30', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(out)],
                   check=True, capture_output=True, cwd=str(work), creationflags=NO_WINDOW)
    shutil.rmtree(work, ignore_errors=True)
    p = shorts.get_plan(db.get_video(v['id']), pid)
    renders = [{'url': f'/media/shorts/{out.name}', 'length': round(total, 2), 'saved': '', 'at': time.time(), 'full': full,
                'source': f'{vw}x{vh}', 'hash': fp, 'modules': [x.name for x in parts_of]}] + (p.get('renders') or [])
    shorts.save_plan(v['id'], pid, renders=renders, length=round(total, 2))
    # Modules no render uses any more are deleted (renders are made one at a time, so none is mid-use).
    used = {m for vv in db.list_videos() for pp in vv.get('plans') or [] for rr in pp.get('renders') or [] for m in rr.get('modules') or []}
    for f in MODULES.glob('*.mov'):
        if f.name not in used:
            f.unlink(missing_ok=True)
    try:
        export(v['id'], pid)
    except Exception as e:
        log.warning('could not copy short %s into its project folder: %s', pid, e)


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
    for f in _owned(d, pid):
        if f.stem != stem:
            f.unlink(missing_ok=True)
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
    shorts.save_plan(vid, pid, report={**shorts.get_plan(db.get_video(vid), pid)['report'], 'references': found, 'mentions': mentions})
    return found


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
    desc += _ref_lines(refs, lang, r.get('mentions'))
    _save_package(vid, pid, description=desc)
    return package_state(vid, pid)


def _ref_lines(refs, lang, mentions=None):
    """The numbered studies, then the named sources, under one heading — '' when there is nothing to say."""
    mentions = [m for m in (mentions or []) if m]
    if not refs and not mentions:
        return ''
    rows = [f'{n}. {x["cite"]}. {x["title"]}. {x["journal"]}. {x["url"]}' for n, x in enumerate(refs, 1)]
    rows += [f'• {m}' for m in mentions]
    return f'\n\n{REF_HEAD.get(lang, REF_HEAD["English"])}\n' + '\n'.join(rows)


def _context(p):
    """What the short says, for writing its title and description: each point's verdict, heading and body."""
    r = p['report']
    lang = r.get('lang') or r.get('language') or 'English'
    rows = []
    for g in (g for g in _groups(p) if not g.get("insert")):
        try:
            sc = script(r['runId'], g['itemId'], lang)
        except analysis.AnalysisError:
            continue
        rows.append(f'- [{g["tag"]}] {g["speaker"]}: {sc.get("heading") or ""} — {(sc.get("body") or "")[:600]}')
    run = db.get_run(r['runId'])
    rec = db.get_record(run['record_id'], full=False) or {}
    return lang, rec, '\n'.join(rows)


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
        for f in sorted(THUMBS.glob(f'r{rid}-*.jpg'), key=lambda f: f.stat().st_mtime):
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
    return out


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


# ── the upload wizard (BUG-2022): title → both thumbnails → description → render → upload ─────────────────────────────

def wizard_state(vid, pid):
    """Where a short stands for the upload wizard: its package, both thumbnails, whether its render is current (voices
    made with the closing PLUG) and the queue state."""
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    rr = (p.get('renders') or [None])[0]
    q = p.get('queue') or {}
    busy = q.get('state') in ('waiting', 'ready', 'pictures', 'voice', 'subtitles', 'framing', 'rendering')
    return {'package': package_state(vid, pid), 'thumbs': thumb_brief(r['runId'], r['itemId'], r.get('lang') or r.get('language')),
            'rendered': bool(rr), 'needsRender': not rr or r.get('plug') != PLUG_V, 'state': q.get('state') or ('done' if rr else ''),
            'busy': busy, 'error': q.get('error') or '', 'youtube': r.get('publish') or {}, 'instagram': r.get('instagram') or {}}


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
        shorts.save_plan(vid, pid, report={**cur, ('thumb' if aspect == '9:16' else 'thumbH'): st['url']})
    return wizard_state(vid, pid)


def rerender(vid, pid):
    """The short through its stages again in place (same plan, same package): the voices are remade with the current
    closing line and only the cards that changed are re-rendered (the modules are cached)."""
    p = shorts.get_plan(db.get_video(vid), pid)
    q = p.get('queue') or {}
    if q.get('state') in ('waiting', 'ready', 'pictures', 'voice', 'subtitles', 'framing', 'rendering'):
        return wizard_state(vid, pid)
    shorts.save_plan(vid, pid, queue={'state': 'waiting', 'error': '', 'at': time.time()})
    return wizard_state(vid, pid)


def _save_package(vid, pid, **fields):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p['report']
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
        'clickbait that the video does not deliver. Respond ONLY with JSON {"titles":["...","...","..."]}.\n\n'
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
        'Respond ONLY with JSON {"description":"...","hashtags":["#...","#..."]}.\n\n'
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
        desc += f'\nKaipps Cafe production #{r0["recordId"]}' + (f' · S{r0["sid"]}' if r0.get('sid') else '') + (f' · Ep {r0["series"]["n"]}/{r0["series"]["of"]}' if r0.get('series') else '')
    refs = p['report'].get('references')
    desc += _ref_lines(references(vid, pid) if refs is None else refs, lang, (shorts.get_plan(db.get_video(vid), pid)['report']).get('mentions'))
    desc += '\n\n' + DISCLAIMER.get(lang, DISCLAIMER['English'])
    tags = _tags(raw.get('hashtags') or [], short=float(p.get('length') or 0) <= shorts.LIMIT)
    _save_package(vid, pid, title=title, description=desc, hashtags=tags)
    return package_state(vid, pid)


def _tags(tags, short=False):
    out = list(STANDARD_TAGS) + (['#Shorts'] if short else [])
    for t in tags:
        t = '#' + re.sub(r'\s+', '', str(t)).lstrip('#')
        if len(t) > 1 and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[:15]


def save_package(vid, pid, title=None, description=None, hashtags=None, titles=None):
    """The operator's edits, then the package (and the video) into the project folder."""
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
    shorts.save_plan(vid, pid, report={**r, 'publish': {'uploadId': out['uploadId'], 'privacy': privacy, 'publishAt': publish_at,
                                                       'state': 'uploading', 'at': time.time(), 'uploaded': _sent(meta)}})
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
    lang = r.get('lang') or r.get('language')
    wide = thumb_state(r['runId'], r['itemId'], lang, '16:9')
    tall = thumb_state(r['runId'], r['itemId'], lang)
    thumb = _media(wide.get('url') or r.get('thumbH') or tall.get('url') or r.get('thumb'))
    rec = db.get_record(r['recordId'], full=False) if r.get('recordId') else None
    tag = short_tag({'url': rec['url']}, r) if rec else ''
    title = pk['title'].strip()
    if tag and tag not in title:
        title = f'{title[:100 - len(tag) - 3].rstrip()} [{tag}]'
    return {'title': title, 'description': f'{desc}\n\n{" ".join(tags)}'.strip(), 'tags': [t.lstrip('#') for t in tags],
            'thumbnailPath': str(thumb) if thumb and thumb.exists() else None}


def _sent(meta):
    """The listing as it was last sent to YouTube — the panel compares the package to this to offer an Update."""
    return {'title': meta['title'], 'description': meta['description'], 'tags': meta['tags'], 'thumb': meta['thumbnailPath'] or ''}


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
    shorts.save_plan(vid, pid, report={**r, 'publish': pub})
    return publish_status(vid, pid)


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


def publish_status(vid, pid):
    p = shorts.get_plan(db.get_video(vid), pid)
    r = p.get('report') or {}
    pub = dict(r.get('publish') or {})
    if pub.get('uploadId') and pub.get('state') in ('uploading', 'verifying'):
        try:
            got = _sm(f'/api/slidebook/youtube/upload/{pub["uploadId"]}', timeout=15)
            pub.update({k: got.get(k) for k in ('state', 'progress', 'videoId', 'error', 'status', 'publishAt') if got.get(k) is not None})
        except ReportShortError as e:
            pub.update(state='failed', error=str(e))
        shorts.save_plan(vid, pid, report={**r, 'publish': pub})
    if pub.get('videoId'):
        pub['url'] = f'https://youtu.be/{pub["videoId"]}'
        # Changed since it went up? (An upload made before this was recorded has no snapshot and counts as changed.)
        try:
            pub['stale'] = _sent(_listing(r)) != (pub.get('uploaded') or None)
        except ReportShortError:
            pub['stale'] = False
    return pub
