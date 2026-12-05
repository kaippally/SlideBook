"""What the report shorts share: the library video's transcript, sound effects, the plan store, subtitle
and font helpers, the full-resolution source, the render queue that runs report_shorts.work, and the
Telegram copy of a render. (The range Short builder that lived here was removed, BUG-2058.)"""
import asyncio
import json
import logging
import re
import shutil
import subprocess
import threading
import time

import analysis
import core
import db
import videos
from paths import DATA, FONTS, MEDIA, SFX, USER_SFX, tool, venc, run as paths_run

log = logging.getLogger('slidebook.shorts')
NO_WINDOW = videos.NO_WINDOW
LIMIT = 179.0     # a Short must be under 3:00
W, H = 1080, 1920
_locks = {}


class ShortError(analysis.AnalysisError):
    pass


def _lock(vid):
    return _locks.setdefault(vid, threading.Lock())


# ── transcript ────────────────────────────────────────────────────────────────

def transcript(v, progress=None):
    """The whole video's transcript, made once and kept with the video. Hand-made YouTube captions are used
    as they are; auto-generated ones have no sentence boundaries, which the cuts depend on, so Gemini listens."""
    with _lock(v['id']):
        tr = db.get_video(v['id'], full=True).get('transcript') or {}
        if tr.get('lines'):
            return tr
        vid = analysis.youtube_id(v['url'])
        tr = {}
        if vid:
            if progress:
                progress('Fetching captions')
            try:
                tr = analysis.youtube_captions(vid)
            except Exception as e:
                log.info('captions unavailable for %s: %s', vid, e)
            if tr.get('generated'):
                tr = {}
        if not tr.get('lines'):
            tr = analysis.gemini_transcribe(videos._file(v), progress=progress)
        db.update_video(v['id'], transcript=tr)
        old = RETX / f'{v["id"]}.json'
        if old.exists() and tr.get('lines'):
            remap_plans(v['id'], json.loads(old.read_text(encoding='utf-8')), tr['lines'])
            old.unlink(missing_ok=True)
        return tr


RETX = DATA / 'retranscribe'


def keep_for_retranscribe(v):
    """Re-transcribing keeps the shorts: the old lines are set aside so each short can be found again in the new
    transcript by its words (its line numbers mean nothing there, and the old times can be ~20 s off)."""
    lines = ((db.get_video(v['id'], full=True).get('transcript') or {}).get('lines')) or []
    if lines and v.get('plans'):
        RETX.mkdir(parents=True, exist_ok=True)
        (RETX / f'{v["id"]}.json').write_text(json.dumps(lines, ensure_ascii=False), encoding='utf-8')


def _norm(s):
    return ''.join(ch for ch in s.lower() if ch.isalnum())


def line_map(old, new):
    """old line index -> new line index, by the words each line starts with, in order, near its old time."""
    from difflib import SequenceMatcher
    out, j0 = {}, 0
    nn = [_norm(l['text'])[:40] for l in new]
    for i, l in enumerate(old):
        o, t = _norm(l['text'])[:40], float(l['t'])
        best, score = None, 0.5
        for j in range(j0, len(new)):
            dt = float(new[j]['t']) - t
            if dt < -60:
                continue
            if dt > 60:
                break
            r = SequenceMatcher(None, o, nn[j]).ratio()
            if r > score:
                best, score = j, r
        if best is not None:
            out[i] = best
            j0 = best
    return out


def remap_plans(vid, old, new):
    v = db.get_video(vid)
    m = line_map(old, new)
    ends = ends_of(new, v['duration'])
    old_ends = ends_of(old, v['duration'])

    if not m:
        log.warning('re-transcribe of video %s: no line of the old transcript was found in the new one', vid)
        return

    def shift(t):   # an old time moved by the correction of the nearest line that was found
        k = min(m, key=lambda i: abs(float(old[i]['t']) - t))
        return t + float(new[m[k]]['t']) - float(old[k]['t'])

    def first(a):   # the new line where old line a starts: its match, or the first line at its corrected time
        if a in m:
            return m[a]
        t = shift(float(old[a]['t']))
        return next((j for j, l in enumerate(new) if float(l['t']) >= t - 0.3), None)

    def last(b, lo):   # the last new line that starts before old line b's speech ends, at its corrected time
        e = shift(old_ends[b])
        j = lo
        while j + 1 < len(new) and float(new[j + 1]['t']) < e - 0.3:
            j += 1
        return j

    plans, lost = [], []
    for p in v.get('plans') or []:
        keep = []
        for a, b in p.get('keep') or []:
            na = first(a)
            if na is None:
                continue
            nb = last(b, na)
            if keep and na <= keep[-1][1]:
                keep[-1][1] = max(keep[-1][1], nb)
            else:
                keep.append([na, nb])
        if not keep:
            lost.append(p.get('title', ''))
            continue
        sa = first(p['span'][0])
        span = [min(sa if sa is not None else keep[0][0], keep[0][0]), max(last(p['span'][1], keep[-1][1]), keep[-1][1])]
        plans.append({**p, 'keep': keep, 'span': span, 'subs': {},
                      'sfx': [{**s, 't': round(shift(float(s['t'])), 2)} for s in p.get('sfx') or []],
                      'length': edit(keep, new, ends)[1]})
    db.update_video(vid, plans=plans)
    log.info('re-transcribe of video %s: %d shorts carried over, %d lost %s', vid, len(plans), len(lost), lost)


async def transcribe_worker():
    """Every downloaded video is transcribed in the background, newest first, one at a time."""
    loop = asyncio.get_running_loop()
    while True:
        v = db.next_untranscribed_video()
        if not v:
            await asyncio.sleep(5)
            continue

        def progress(text, vid=v['id']):
            videos.transcribing[vid] = text
            asyncio.run_coroutine_threadsafe(videos.publish(vid), loop)

        progress('Transcribing')
        try:
            await asyncio.to_thread(transcript, v, progress)
        except Exception as e:
            log.warning('transcript failed for video %s: %s', v['id'], e)
            db.update_video(v['id'], transcript={'lines': [], 'error': str(e)[:300]})
        videos.transcribing.pop(v['id'], None)
        await videos.publish(v['id'])


def ends_of(lines, total):
    """When each line's speech ends. A short gap to the next line is speech running on, so the cut waits for
    the next line; overlapping caption durations are clipped to the next start."""
    out = []
    for i, l in enumerate(lines):
        t = float(l['t'])
        e = t + float(l.get('d') or 3)
        nxt = float(lines[i + 1]['t']) if i + 1 < len(lines) else max(total or 0, e)
        if nxt > t:
            e = nxt if nxt - e < 1.0 else min(e + 0.25, nxt)
        out.append(round(max(e, t + 0.3), 2))
    return out


def norm_keep(keep, span, n):
    a0, b0 = max(0, span[0]), min(n - 1, span[1])
    idx = sorted({i for r in keep for i in range(max(int(r[0]), a0), min(int(r[1]), b0) + 1)})
    runs = []
    for i in idx:
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return runs


def edit(keep, lines, ends):
    """Kept line runs → source segments with where each lands in the short (`o`), and the total length."""
    out, off = [], 0.0
    for a, b in keep:
        s = max(0.0, float(lines[a]['t']) - 0.08)
        if out:
            s = max(s, out[-1]['e'])
        e = ends[b]
        if e - s < 0.2:
            continue
        out.append({'a': a, 'b': b, 's': round(s, 3), 'e': round(e, 3), 'o': round(off, 3)})
        off += e - s
    return out, round(off, 2)


def _listing(lines, ends, lo=0, hi=None):
    return '\n'.join(f'[{i}] {core._fmt(l["t"])} ({ends[i] - l["t"]:.1f}s) {l["text"]}'
                     for i, l in enumerate(lines[lo:hi], lo))


# Rides on every Gemini prompt that writes Malayalam (Nishad, 2026-12-01).
MODERN_ML = ('\n\nMALAYALAM STYLE: modern, the way contemporary Malayalees actually talk and write today — never dictionary coinages, '
             'Sanskritised or textbook terms nobody says ("active ingredient" is not "സജീവ ഘടകം": say "ഔഷധഗുണമുള്ള രാസവസ്തു", or keep '
             'the English term in English letters). Between a stiff Malayalam word and the everyday English one Malayalees use in speech, '
             'use the everyday English word. An English word with a Malayalam suffix is joined with a hyphen, and after a word ending in a '
             'vowel sound the suffix starts with യ, never വ: "Tokyo-യിൽ", "Germany-യിൽ", "Moscow-യിൽ" (വ only after a final u sound: '
             '"Peru-വിൽ"). After an English word ending in n, the dative is "-ന്" and the genitive "-ന്റെ": "Nicotine-ന്", "Morphine-ന്റെ". '
             'Kerala, India and places in Kerala are Malayalam words, never English with a hyphen: "കേരളത്തിൽ", "കേരളത്തിന്റെ", '
             '"ഇന്ത്യയിൽ" — never "Kerala-യിൽ", "India-യിൽ". The Islamic prophet is "Muhammed" with no title or prefix '
             '(never പ്രവാചകൻ, നബി, Prophet, PBUH): "Muhammed-ന്റെ", "Muhammed-നെ"; a speaker’s words in quotes stay as spoken. '
             'Every year is written with its era first: "CE 810", "BCE 300" — never a bare year.')


_KEY_END = re.compile(r'\s*:')
_VALUE_END = re.compile(r'\s*(?:[}\]]|,\s*["{\[]|$)')


_BARE_KEY = re.compile(r'(^\s*|\{\s*)([A-Za-z_]\w*)(\s*:)', re.M)


def _quote_bare_keys(text):
    """`{ heading: "…" }` → `{ "heading": "…" }`: Gemini sometimes drops the quotes round a key on its own line."""
    return _BARE_KEY.sub(r'\1"\2"\3', text)


def _escape_stray_quotes(text):
    """Gemini leaves a quote inside a string unescaped when the text it rewrites quotes someone ("…" said the speaker)
    (BUG-2105). Inside a string, a quote is the closing one only when the JSON structure a key or a value ends with
    follows it; any other is escaped."""
    out, in_str, is_key, i, prev, nest = [], False, False, 0, '', []
    while i < len(text):
        c = text[i]
        if in_str and c == '\\':
            out.append(text[i:i + 2])
            i += 2
            continue
        if not in_str and c in '{[':
            nest.append(c)
        elif not in_str and c in '}]' and nest:
            nest.pop()
        if c == '"':
            if not in_str:
                in_str, is_key = True, prev in ('{', ',') and nest[-1:] == ['{']
            elif (_KEY_END if is_key else _VALUE_END).match(text, i + 1):
                in_str = False
            else:
                c = '\\"'
        elif not in_str and not c.isspace():
            prev = c
        out.append(c)
        i += 1
    return ''.join(out)


def _ask(prompt, temperature=0.4, images=()):
    from google.genai import types
    import usage
    client = analysis.gemini_client()
    # Nishad's usage dictionary rides on every prompt that writes Malayalam (BUG-2036).
    if 'Malayalam' in prompt or 'മലയാളം' in prompt:
        prompt = prompt + MODERN_ML + usage.prompt_block()
    contents = [types.Part.from_bytes(data=b, mime_type='image/jpeg') for b in images] + [prompt]
    # A reply cut off mid-answer is asked once more before giving up.
    for attempt in range(2):
        r = client.models.generate_content(model=analysis.DEFAULT_MODEL, contents=contents,
                                           config={'temperature': temperature, 'response_mime_type': 'application/json',
                                                   'max_output_tokens': 65536})
        text = analysis._strip(r.text or '')
        try:
            return json.loads(text)
        except ValueError:
            pass
        try:
            return json.loads(_escape_stray_quotes(_quote_bare_keys(text.replace("\\'", "'"))))
        except ValueError:
            reason = r.candidates[0].finish_reason if r.candidates else None
            log.info('unreadable Gemini reply (attempt %d, %s, %d chars)', attempt + 1, reason, len(r.text or ''))
    raise ShortError('Gemini returned something that was not JSON.')


# ── sound effects ─────────────────────────────────────────────────────────────

def sfx_library():
    out = {}
    for d in (SFX, USER_SFX):
        if not d.is_dir():
            continue
        try:
            man = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            man = {}
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in ('.mp3', '.wav', '.ogg', '.m4a'):
                m = man.get(f.name) or {}
                out[f.name] = {'file': f.name, 'name': m.get('name') or f.stem.replace('-', ' ').replace('_', ' ').capitalize(),
                               'use': m.get('use') or '', 'url': f'/api/soundfx/file/{f.name}', 'user': d == USER_SFX}
    return sorted(out.values(), key=lambda s: s['name'].lower())


def sfx_path(name):
    for d in (USER_SFX, SFX):
        p = (d / name).resolve()
        if d.resolve() in p.parents and p.is_file():
            return p
    return None


# ── layout ────────────────────────────────────────────────────────────────────

def default_layout(lang_code, hook):
    sub_font = 'NotoKufiArabic-Bold' if lang_code == 'ar' else 'NotoSansMalayalam-Bold'
    return {'mode': 'fill', 'zoom': 1.0, 'x': 0.5, 'y': 0.5, 'split': 0.5,
            'panels': [{'zoom': 1.0, 'x': 0.25, 'y': 0.5}, {'zoom': 1.0, 'x': 0.75, 'y': 0.5}],
            'sub': {'show': True, 'font': sub_font, 'size': 68, 'color': '#FFFFFF', 'highlight': '#FFD21F',
                    'outline': '#000000', 'box': False, 'y': 0.70, 'words': 4, 'karaoke': True, 'lang': 'Original'},
            'title': {'show': True, 'text': hook, 'font': 'NotoSansMalayalam-Black', 'size': 74, 'color': '#FFFFFF',
                      'bg': '#E63946', 'y': 0.13}}


# ── virality score ────────────────────────────────────────────────────────────


def _clean_virality(raw):
    v = raw if isinstance(raw, dict) else {}
    out = {'score': max(0, min(100, int(v.get('score') or 0)))}
    for k in ('hook', 'emotion', 'clarity', 'shareability', 'novelty'):
        try:
            out[k] = max(0, min(10, float(v.get(k) or 0)))
        except (TypeError, ValueError):
            out[k] = 0
    out['why'] = str(v.get('why') or '')[:400]
    out['tips'] = str(v.get('tips') or '')[:400]
    if isinstance(v.get('hooks'), list):
        out['hooks'] = [str(h)[:120] for h in v['hooks'][:5]]
    return out


# ── per-short work ────────────────────────────────────────────────────────────

def get_plan(v, pid):
    p = next((p for p in db.get_video(v['id'])['plans'] if p['id'] == pid), None)
    if not p:
        raise ShortError('That short is gone.')
    return p


def save_plan(vid, pid, **fields):
    # Read and write under the one lock: two writers (a render's progress, a request) must not drop each other's change.
    with db._lock:
        plans = db.get_video(vid)['plans']
        for p in plans:
            if p['id'] == pid:
                p.update(fields)
        db.update_video(vid, plans=plans)


def patch_report(vid, pid, **fields):
    """Only these keys of the short's report, written onto the report as it is NOW, under the lock. A caller that
    read the report earlier and saves `{**r, key: …}` writes its stale copy back over whatever changed meanwhile:
    the YouTube publish-update did that to a Reel that had just been sent, and the Reel was lost (2026-12-01, BUG-2059)."""
    with db._lock:
        plans = db.get_video(vid)['plans']
        for p in plans:
            if p['id'] == pid:
                p['report'] = {**(p.get('report') or {}), **fields}
        db.update_video(vid, plans=plans)


# ── render ────────────────────────────────────────────────────────────────────

def phrases(text, t0, t1, words):
    """A caption line shown a few words at a time; each phrase gets time in proportion to its letters."""
    ws = text.split()
    if not ws or t1 <= t0:
        return []
    groups = [ws[i:i + max(1, words)] for i in range(0, len(ws), max(1, words))]
    total = sum(len(w) + 1 for w in ws)
    out, t = [], t0
    for g in groups:
        d = (t1 - t0) * sum(len(w) + 1 for w in g) / total
        out.append((t, t + d, g))
        t += d
    return out


def _ass_time(t):
    cs = int(round(max(0.0, t) * 100))
    return f'{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}'


def _ass_color(hex_, alpha=0):
    h = (hex_ or '#FFFFFF').lstrip('#').ljust(6, 'F')[:6]
    return f'&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}'.upper()


def _font_file(stem):
    for ext in ('.ttf', '.otf'):
        p = FONTS / f'{stem}{ext}'
        if p.is_file():
            return p
    return None


def _font_name(stem):
    """The family name libass matches on, read from the font itself, and whether its style is bold."""
    p = _font_file(stem)
    if not p:
        return stem, False
    try:
        from PIL import ImageFont
        fam, style = ImageFont.truetype(str(p), 12).getname()
        return fam, 'bold' in (style or '').lower()
    except Exception:
        return stem, False


def _esc(text):
    return str(text).replace('\\', '').replace('{', '(').replace('}', ')').replace('\n', ' ')


def _dims(path):
    out = subprocess.run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
                          '-of', 'csv=p=0', str(path)], capture_output=True, text=True, check=True, creationflags=NO_WINDOW)
    w, h = out.stdout.strip().split(',')[:2]
    return int(w), int(h)


def _even(x):
    return max(2, int(round(x / 2)) * 2)


def full_source(v, progress):
    """The full-resolution copy of the source, downloaded once and kept with the video."""
    v = db.get_video(v['id'])
    if v.get('full'):
        p = MEDIA / v['full'][len('/media/'):]
        if p.exists():
            return p
    progress('Downloading the full-resolution source')
    p = analysis.download_full(v['url'], f'v{v["id"]}-full')
    db.update_video(v['id'], full=f'/media/video/{p.name}')
    return p


# ── pictures ──────────────────────────────────────────────────────────────────
# Gemini reads the short with the whole video as context, picks the moments that want a picture and draws each
# one. A picture sits on the short's own frame (x, y = its centre, w = its width, as fractions of 1080x1920) and
# is anchored at a source time `t`, like a sound effect, so it stays with its words when the cuts change.

IMAGE_MODEL = 'gemini-3.1-flash-image'
PICS = MEDIA / 'pics'


def pic_path(url):
    if not url.startswith('/media/pics/'):
        return None
    f = (MEDIA / url[len('/media/'):]).resolve()
    return f if PICS.resolve() in f.parents and f.is_file() else None


# ── the render queue ──────────────────────────────────────────────────────────
# A report short put in the queue (by the upload wizard's Render) is worked first come, first served by one worker
# through report_shorts.work. The state lives on the plan as queue = {state, error, at}; `at` sets the order.

def set_queue(vid, pid, state, error=''):
    p = next((p for p in db.get_video(vid)['plans'] if p['id'] == pid), None)
    if p is not None:
        save_plan(vid, pid, queue={**(p.get('queue') or {'at': time.time()}), 'state': state, 'error': error[:400]})


_working = False


def requeue_interrupted_plans():
    """At startup: a short left mid-stage by a restart (pictures, voice, subtitles, framing, rendering) goes back to
    'waiting' and picks up at the stage it was cut off in (`resume`, BUG-2149): the stages before it finished, and a
    restart changes none of their inputs. A Render press still starts from the top."""
    n = 0
    for v in db.list_videos():
        for p in v.get('plans') or []:
            q = p.get('queue') or {}
            if q.get('state') in ('pictures', 'voice', 'subtitles', 'framing', 'rendering'):
                save_plan(v['id'], p['id'], queue={**q, 'state': 'waiting', 'error': '', 'resume': q['state']})
                n += 1
    return n


async def queue_worker():
    global _working
    if _working:
        return
    _working = True
    try:
        while True:
            # Only report shorts are rendered here (the range Short builder is gone, BUG-2058).
            todo = sorted(((p['queue'].get('at') or 0), v['id'], p['id'])
                          for v in db.list_videos() for p in v.get('plans') or []
                          if p.get('report') and (p.get('queue') or {}).get('state') in ('waiting', 'ready'))
            if not todo:
                break
            _, vid, pid = todo[0]
            while videos.busy.get(vid):
                await asyncio.sleep(2)
            import report_shorts
            await report_shorts.work(vid, pid)
    finally:
        _working = False


def resume_queue():
    """After a restart, work that was cut off mid-way goes back in line."""
    for v in db.list_videos():
        for p in v.get('plans') or []:
            st = (p.get('queue') or {}).get('state')
            if p.get('report') and st in ('pictures', 'rendering', 'voice', 'subtitles', 'framing'):
                set_queue(v['id'], p['id'], 'waiting')


# ── runner ────────────────────────────────────────────────────────────────────

def fresh_work(name):
    """An empty work folder for one render. A file left open by an earlier attempt (an ffmpeg still running after
    the app was closed mid-render) blocks the clean-up; it is retried for a few seconds, then said plainly."""
    work = DATA / 'work' / name
    for _ in range(6):
        shutil.rmtree(work, ignore_errors=True)
        if not work.exists():
            break
        time.sleep(1)
    else:
        raise analysis.AnalysisError(f'Files from an earlier attempt are still in use in {work}. Wait a minute and press Retry; '
                                     'if it fails again, close SlideBook (that ends the old render) and open it again.')
    work.mkdir(parents=True)
    return work


def plain_os_error(e):
    """A Windows file error in words that say what to do."""
    where = f' ({e.filename})' if getattr(e, 'filename', None) else ''
    return {
        32: f'A file is open in another program{where}. Close it (or wait for the other render) and press Retry.',
        183: f'A file from an earlier attempt is in the way{where}. Press Retry; if it fails again, restart SlideBook.',
        5: f'Windows refused access to a file{where}. Check it is not read-only or open elsewhere, then press Retry.',
        112: f'The disk is full{where}. Free some space and press Retry.',
        39: f'The disk is full{where}. Free some space and press Retry.',
    }.get(getattr(e, 'winerror', None), f'{e.strerror or e}{where}. Press Retry.')


LABELS = {'pictures': 'Making pictures', 'find': 'Finding shorts', 'virality': 'Checking virality', 'thumbprompt': 'Writing the thumbnail prompt',
          'render': 'Rendering the short', 'translate': 'Translating subtitles'}


async def run(v, kind, fn, *args, on_step=None):
    """Runs one piece of short work in a thread; returns the error text, '' on success."""
    vid = v['id']
    loop = asyncio.get_running_loop()
    videos.busy[vid] = LABELS[kind]
    await videos.publish(vid)

    def progress(text):
        videos.busy[vid] = text
        asyncio.run_coroutine_threadsafe(videos.publish(vid), loop)
        if on_step:
            on_step(text)

    err = ''
    try:
        await asyncio.to_thread(fn, v, *args, progress)
    except subprocess.CalledProcessError as e:
        err = (e.stderr or b'').decode(errors='replace').strip()[-400:] or str(e)
    except OSError as e:
        log.warning('%s failed for video %s: %r', kind, vid, e)
        err = plain_os_error(e)
    except Exception as e:
        if not isinstance(e, analysis.AnalysisError):
            log.exception('%s failed for video %s', kind, vid)
        err = str(e)[:400]
    videos.busy.pop(vid, None)
    await videos.publish(vid)
    if err:
        await core.broadcast({'type': 'videoError', 'videoId': vid, 'error': f'{LABELS[kind]} failed: {err}'})
    return err


# ── a render's files and its Telegram copy ──────────────────────────────────────────────────────────────

def _short_file(url):
    f = (MEDIA / url[len('/media/'):]).resolve() if (url or '').startswith('/media/shorts/') else None
    return f if f and (MEDIA / 'shorts').resolve() in f.parents else None


def drop_render(v, pid, url):
    p = get_plan(v, pid)
    gone = next((r for r in p.get('renders') or [] if r['url'] == url), {})
    for u in {url, gone.get('tg')}:
        if (f := _short_file(u)):
            try:
                f.unlink(missing_ok=True)
            except PermissionError:
                # Open in a player or being sent: the record goes now, the file goes with the next media sweep (gc_media).
                log.info('render %s is in use; left for the sweep', f.name)
    save_plan(v['id'], pid, renders=[r for r in p.get('renders') or [] if r['url'] != url])


TELEGRAM_MAX = 50 * 1024 * 1024
_tg_lock = threading.Lock()


def telegram_copy(vid, pid):
    # One at a time: the copy made after a render and a tap in the Telegram app must not encode the same file twice.
    with _tg_lock:
        return _telegram_copy(vid, pid)


def telegram_file(src, length=None):
    """`src` itself when it fits Telegram's bot-upload cap, else a copy beside it (`-tg.mp4`) at 720 on the short side
    with the bitrate set for ~46MB, the cover picture dropped."""
    if src.stat().st_size <= TELEGRAM_MAX:
        return src
    out = src.with_name(f'{src.stem}-tg.mp4')
    # One copy per render at a time (BUG-2167): two callers wrote the same .part file at once and the copy came out
    # garbled. The one who waited finds it made; each writes under its own temporary name.
    with _TG_GUARD:
        lock = _TG_LOCKS.setdefault(str(out), threading.Lock())
    with lock:
        if out.exists() and out.stat().st_size:
            return out
        part = src.with_name(f'{src.stem}-tg.{threading.get_ident()}.part.mp4')
        vk = max(200, int(46 * 1024 * 1024 * 8 / max(1.0, length or 60) / 1000) - 96)
        # On the GPU at a constant bitrate (BUG-2150): NVENC's default VBR overshot the size target by half.
        paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(src), '-map', '0:v:0', '-map', '0:a?', *venc(bitrate=f'{vk}k'),
                   '-vf', "scale='if(gt(ih,iw),min(720,iw),-2)':'if(gt(ih,iw),-2,min(720,ih))'",
                   '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', str(part)],
                  check=True, capture_output=True, creationflags=NO_WINDOW)
        part.replace(out)
    return out


_TG_LOCKS, _TG_GUARD = {}, threading.Lock()


def _telegram_copy(vid, pid):
    """The newest render of a short, under Telegram's 50MB bot-upload cap, for review in the chat: the render itself
    when it already fits, else a copy at 720 on the short side with the bitrate set for ~46MB (the cover picture
    dropped). Made once and kept beside the render as render['tg']; deleted with it. Returns that url."""
    p = get_plan(db.get_video(vid), pid)
    r = (p.get('renders') or [None])[0]
    src = r and _short_file(r['url'])
    if not src or not src.exists():
        raise analysis.AnalysisError('This short has no render on disk.')
    have = _short_file(r.get('tg'))
    if have and have.is_file():
        return r['tg']
    tg = f'/media/shorts/{telegram_file(src, r.get("length")).name}'
    p = get_plan(db.get_video(vid), pid)
    save_plan(vid, pid, renders=[{**x, 'tg': tg} if x['url'] == r['url'] else x for x in p.get('renders') or []])
    return tg


