"""The AI voice of the report shorts: a script is read once per provider/voice/pace/text and the file is kept, so
replaying or re-rendering the same words costs nothing. Two providers (Settings → Voice): Gemini TTS, whose word
times are laid onto the speech that silencedetect finds by each word's share of the letters, and ElevenLabs
(Nishad's subscription, 2026-11-30), whose with-timestamps endpoint returns every character's time, so each word is
placed exactly where it is said."""
import base64
import hashlib
import io
import json
import os
import re
import subprocess
import threading
import time
import wave

import analysis
import db
from paths import MEDIA, tool, run as paths_run

MODEL = 'gemini-3.8-flash-tts'
PROVIDERS = ('gemini', 'elevenlabs')
ELEVEN_URL = 'https://api.elevenlabs.io/v1'
# v4 (94 languages) and v3 (74) speak Malayalam; the v2 family does not (checked against /v1/models, 2026-11-30).
ELEVEN_MODELS = ('eleven_v4', 'eleven_v4_turbo', 'eleven_v3', 'eleven_multilingual_v2', 'eleven_flash_v2_5', 'eleven_turbo_v2_5')
ELEVEN_MALAYALAM = ('eleven_v4', 'eleven_v4_turbo', 'eleven_v3')
# How the narrator delivers the script. ElevenLabs v3/v4 take an audio tag at the head of the text and ACT it instead of
# reading it (Gemini read such cues aloud, BUG-1986, so Gemini never gets one). The tag is stripped from the alignment
# before the words are timed. 'sarcastic' is Nishad's default (2026-11-30: "I am really not this decent or polite").
TONES = {'plain': '', 'sarcastic': '[sarcastic]', 'mocking': '[mocking]', 'deadpan': '[deadpan]', 'angry': '[angry]', 'angry sarcastic': '[angry] [sarcastic]',
         'sultry': '[warmly] [seductive]'}   # the teaser's closing line: style 4 of six tried (Nishad, 2026-12-04)
ELEVEN_TAGS = ('eleven_v4', 'eleven_v4_turbo', 'eleven_v3', 'eleven_v3_conversational')
VOICES = ['Charon', 'Kore', 'Orus', 'Fenrir', 'Puck', 'Zephyr', 'Aoede', 'Leda', 'Iapetus', 'Algenib', 'Schedar', 'Gacrux',
          'Alnilam', 'Sadaltager', 'Rasalgethi', 'Enceladus', 'Umbriel', 'Despina', 'Achird', 'Sulafat']
# Pace is applied to the finished audio (atempo keeps the pitch). Nothing but the script is ever sent to the model:
# any instruction in the text, even a style tag, is sometimes read out loud.
PACES = {'slow': 0.9, 'normal': 1.0, 'brisk': 1.12}
# No exceptions: a bracketed accent cue tried for English words (BUG-1972) was read out loud in real voice-overs
# ("Malayalam narration, American accent…", BUG-1986). English words are kept in English letters and fixed through
# PRONOUNCE instead.
VOICE_DIR = MEDIA / 'voice'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class TTSError(analysis.AnalysisError):
    pass


# ── which voice service, and its voices ───────────────────────────────────────

def eleven_key():
    return db.get_setting('elevenKey') or os.environ.get('ELEVENLABS_API_KEY', '')


def eleven_model():
    m = db.get_setting('elevenModel') or ELEVEN_MODELS[0]
    return m if m in ELEVEN_MODELS else ELEVEN_MODELS[0]


def provider():
    """'elevenlabs' once a key is saved, unless Settings says Gemini; 'gemini' without a key, whatever Settings says."""
    p = db.get_setting('ttsProvider')
    if p not in PROVIDERS:
        p = 'elevenlabs' if eleven_key() else 'gemini'
    return p if p == 'gemini' or eleven_key() else 'gemini'


_eleven_cache = {'at': 0.0, 'key': '', 'voices': []}
# ElevenLabs' standard premade voices, for a key made without the voices_read permission (Nishad's first key,
# 2026-11-30): speech works with such a key, only the account's own list cannot be read.
ELEVEN_PREMADE = [
    ('JBFqnCBsd6RMkjVDRZzb', 'George', 'male, middle-aged, British, warm narrator'), ('21m00Tcm4TlvTq8ikf9w', 'Rachel', 'female, young, American, calm'),
    ('9BWtsMINqrJLrRacOk9x', 'Aria', 'female, middle-aged, American, expressive'), ('EXAVITQu4vr4xnSDxMaL', 'Sarah', 'female, young, American, soft'),
    ('FGY2WhTYpPnrIDTdsKH5', 'Laura', 'female, young, American, upbeat'), ('IKne3meq5aSn8XLyUdCD', 'Charlie', 'male, young, Australian, natural'),
    ('N2lVS1w4EtoT3dr4eOWO', 'Callum', 'male, middle-aged, Transatlantic, intense'), ('SAz9YHcvj6GT2YYXdXww', 'River', 'neutral, middle-aged, American, confident'),
    ('TX3LPaxmHKxFdv7VOQHJ', 'Liam', 'male, young, American, articulate'), ('XB0fDUlXrJqFMgE1bJbw', 'Charlotte', 'female, young, Swedish, seductive'),
    ('Xb7hH8MSUJpSbSDYk0k2', 'Alice', 'female, middle-aged, British, confident'), ('XrExE9yKIg1WjnnlVkGX', 'Matilda', 'female, middle-aged, American, friendly'),
    ('bIHbv24MWmeRgasZH58o', 'Will', 'male, young, American, friendly'), ('cgSgspJ2msm6clMCkdW9', 'Jessica', 'female, young, American, expressive'),
    ('cjVigY5qzO86Huf0OWal', 'Eric', 'male, middle-aged, American, friendly'), ('iP95p4xoKVk53GoZ742B', 'Chris', 'male, middle-aged, American, casual'),
    ('nPczCjzI2devNBz1zQrb', 'Brian', 'male, middle-aged, American, deep narrator'), ('onwK4e9ZLuTAKqWW03F9', 'Daniel', 'male, middle-aged, British, authoritative'),
    ('pFZP5JQG7iQjIQuC4Bku', 'Lily', 'female, middle-aged, British, warm'), ('pqHfZKP75CvOlQylNhV4', 'Bill', 'male, old, American, trustworthy'),
]


def eleven_voices(force=False):
    """[{id, name, labels}] from the account (premade and cloned), kept for 10 minutes."""
    key = eleven_key()
    if not key:
        return []
    if not force and _eleven_cache['key'] == key and time.time() - _eleven_cache['at'] < 600 and _eleven_cache['voices']:
        return _eleven_cache['voices']
    import requests
    try:
        r = requests.get(f'{ELEVEN_URL}/voices', headers={'xi-api-key': key}, timeout=20)
        r.raise_for_status()
        out = []
        for v in r.json().get('voices') or []:
            lab = v.get('labels') or {}
            desc = ', '.join(x for x in (lab.get('gender'), lab.get('age'), lab.get('accent'), lab.get('description') or lab.get('use_case')) if x)
            out.append({'id': v['voice_id'], 'name': v.get('name') or v['voice_id'], 'labels': desc})
        out.sort(key=lambda v: v['name'].lower())
        _eleven_cache.update(at=time.time(), key=key, voices=out)
        return out
    except Exception as e:
        if _eleven_cache['voices'] and _eleven_cache['key'] == key:
            return _eleven_cache['voices']
        if getattr(getattr(e, 'response', None), 'status_code', 0) == 401:
            out = [{'id': i, 'name': n, 'labels': lab, 'premade': True} for i, n, lab in ELEVEN_PREMADE]
            _eleven_cache.update(at=time.time(), key=key, voices=out)
            return out
        raise TTSError(f'ElevenLabs voices: {str(e)[:200]}')


def resolve_voice(v):
    """A voice id or a voice NAME (case-insensitive, trailing spaces ignored — an account voice can be renamed or
    named with a stray space) → the id the provider takes, or None when the current provider has no such voice."""
    key = str(v or '').strip().lower()
    if not key:
        return None
    if provider() == 'elevenlabs':
        try:
            vs = eleven_voices()
        except TTSError:
            return None
        hit = next((x for x in vs if x['id'] == v), None) or next((x for x in vs if x['name'].strip().lower() == key), None)
        return hit['id'] if hit else None
    return next((x for x in VOICES if x.lower() == key), None)


def voices():
    """The voices the panel offers for the current provider: [{id, name, labels}]. Gemini's id is its name."""
    if provider() == 'elevenlabs':
        try:
            return eleven_voices()
        except TTSError:
            return []
    return [{'id': v, 'name': v, 'labels': ''} for v in VOICES]


def strip_tag(alignment, tag):
    """The alignment without the audio tag (and the space after it) that was sent ahead of the script, so the timed
    words are the script's own. Left alone when the characters do not start with the tag."""
    chars = alignment.get('characters') or []
    if not tag or ''.join(chars[:len(tag)]) != tag:
        return alignment
    n = len(tag)
    while n < len(chars) and chars[n].isspace():
        n += 1
    return {**alignment, 'characters': chars[n:], 'character_start_times_seconds': (alignment.get('character_start_times_seconds') or [])[n:],
            'character_end_times_seconds': (alignment.get('character_end_times_seconds') or [])[n:]}


def eleven_word_times(text, alignment):
    """ElevenLabs' character times → one timed word per word of `text`. The words are read off the alignment's own
    characters and matched to `text.split()` in order; if the counts disagree, the words are divided proportionally
    within the spoken span."""
    chars = alignment.get('characters') or []
    starts = alignment.get('character_start_times_seconds') or []
    ends = alignment.get('character_end_times_seconds') or []
    spoken, cur = [], None
    for c, s0, e0 in zip(chars, starts, ends):
        if c.isspace():
            if cur:
                spoken.append(cur)
                cur = None
            continue
        if cur is None:
            cur = {'w': c, 's': float(s0), 'e': float(e0)}
        else:
            cur['w'] += c
            cur['e'] = float(e0)
    if cur:
        spoken.append(cur)
    words = text.split()
    if not spoken or not words:
        return []
    if len(spoken) == len(words):
        return [{'w': w, 's': round(x['s'], 3), 'e': round(max(x['e'], x['s'] + 0.05), 3)} for w, x in zip(words, spoken)]
    t0, t1 = spoken[0]['s'], spoken[-1]['e']
    weights = [len(w) + 1 for w in words]
    scale = (t1 - t0) / max(1, sum(weights))
    out, x = [], t0
    for w, n in zip(words, weights):
        out.append({'w': w, 's': round(x, 3), 'e': round(max(x + n * scale, x + 0.05), 3)})
        x += n * scale
    return out


# ── numbers read the Malayalam way ────────────────────────────────────────────
# The TTS reads digits as it likes (1,35,000 as "one hundred thirty-five thousand"). A Malayalam script has every
# number written out in words before it is read, in the Indian system: ലക്ഷം, കോടി, and years as രണ്ടായിരത്തി പത്തൊമ്പത്.

_ML_UNITS = ['പൂജ്യം', 'ഒന്ന്', 'രണ്ട്', 'മൂന്ന്', 'നാല്', 'അഞ്ച്', 'ആറ്', 'ഏഴ്', 'എട്ട്', 'ഒമ്പത്', 'പത്ത്', 'പതിനൊന്ന്',
             'പന്ത്രണ്ട്', 'പതിമൂന്ന്', 'പതിനാല്', 'പതിനഞ്ച്', 'പതിനാറ്', 'പതിനേഴ്', 'പതിനെട്ട്', 'പത്തൊമ്പത്']
_ML_TENS = {2: 'ഇരുപത്', 3: 'മുപ്പത്', 4: 'നാല്പത്', 5: 'അമ്പത്', 6: 'അറുപത്', 7: 'എഴുപത്', 8: 'എൺപത്', 9: 'തൊണ്ണൂറ്'}
_ML_TENS_JOIN = {2: 'ഇരുപത്തി', 3: 'മുപ്പത്തി', 4: 'നാല്പത്തി', 5: 'അമ്പത്തി', 6: 'അറുപത്തി', 7: 'എഴുപത്തി', 8: 'എൺപത്തി', 9: 'തൊണ്ണൂറ്റി'}
_ML_HUNDREDS = {1: 'നൂറ്', 2: 'ഇരുനൂറ്', 3: 'മുന്നൂറ്', 4: 'നാനൂറ്', 5: 'അഞ്ഞൂറ്', 6: 'അറുനൂറ്', 7: 'എഴുനൂറ്', 8: 'എണ്ണൂറ്', 9: 'തൊള്ളായിരം'}
# The thousands of 3, 5 and 8 have their own forms; the rest are the number + ആയിരം.
_ML_THOUSAND_OF = {1: 'ആയിരം', 3: 'മൂവായിരം', 5: 'അയ്യായിരം', 8: 'എണ്ണായിരം'}
# An independent vowel after a word ending in ി takes the glide: ഇരുപത്തി + അഞ്ച് → ഇരുപത്തിയഞ്ച്.
_GLIDE = {'അ': 'യ', 'ആ': 'യാ', 'ഇ': 'യി', 'ഈ': 'യീ', 'ഉ': 'യു', 'ഊ': 'യൂ', 'എ': 'യെ', 'ഏ': 'യേ', 'ഐ': 'യൈ', 'ഒ': 'യൊ', 'ഓ': 'യോ'}


def _glue(a, b):
    return a + (_GLIDE[b[0]] + b[1:] if a.endswith('ി') and b[0] in _GLIDE else b)


def _joining(word):
    """The form a number takes when more follows: ആയിരം → ആയിരത്തി, നൂറ് → നൂറ്റി, ലക്ഷം → ലക്ഷത്തി."""
    if word.endswith('ം'):
        return word[:-1] + 'ത്തി'
    if word.endswith('റ്'):
        return word[:-1] + '്റി'
    return word


def _ml_below_100(n):
    if n < 20:
        return _ML_UNITS[n]
    t, u = divmod(n, 10)
    return _ML_TENS[t] if not u else _glue(_ML_TENS_JOIN[t], _ML_UNITS[u])


def _ml_thousands(n):
    """n thousand, for n from 1 to 99: രണ്ടായിരം (2000), പതിനായിരം (10000), and the special forms of 3, 5 and 8."""
    if n in _ML_THOUSAND_OF:
        return _ML_THOUSAND_OF[n]
    t, u = divmod(n, 10)
    if n >= 20 and u in _ML_THOUSAND_OF and u != 1:
        return _glue(_ML_TENS_JOIN[t], _ML_THOUSAND_OF[u])
    w = _ml_below_100(n)
    if w.endswith('ത്'):          # ഒമ്പത്, പത്ത്, ഇരുപത് → ഒമ്പതിനായിരം, പതിനായിരം, ഇരുപതിനായിരം
        stem = w[:-1]
        return (stem[:-2] if stem.endswith('്ത') else stem) + 'ിനായിരം'
    return w[:-1] + 'ായിരം' if w.endswith('്') else w + 'ായിരം'


def _ml_below_1000(n):
    h, rest = divmod(n, 100)
    if not h:
        return _ml_below_100(rest)
    word = _ML_HUNDREDS[h]
    return word if not rest else f'{_joining(word)} {_ml_below_100(rest)}'


def ml_number(n):
    """An integer in Malayalam words, in the Indian system (lakh, crore)."""
    if n == 0:
        return _ML_UNITS[0]
    crore, n = divmod(n, 10 ** 7)
    lakh, n = divmod(n, 10 ** 5)
    thousand, n = divmod(n, 1000)
    parts = []
    if crore:
        parts.append(('ഒരു' if crore == 1 else ml_number(crore)) + ' കോടി')
    if lakh:
        parts.append(('ഒരു' if lakh == 1 else _ml_below_100(lakh)) + ' ലക്ഷം')
    if thousand:
        parts.append(_ml_thousands(thousand))
    if n:
        parts.append(_ml_below_1000(n))
    return ' '.join(_joining(p) if i < len(parts) - 1 and not p.endswith('കോടി') else p for i, p in enumerate(parts))


def _with_suffix(word, suffix):
    """A case ending written onto a number (2019-ൽ, 1950-ലെ): രണ്ടായിരത്തി പത്തൊമ്പതിൽ, …അമ്പതിലെ."""
    if not suffix:
        return word
    if suffix[0] in _GLIDE:
        return f'{word} {suffix}'
    if 'ാ' <= suffix[0] <= 'ൌ' and word.endswith('്'):   # an ordinal: 16-ാം → പതിനാറാം
        return word[:-1] + suffix
    if word.endswith('ം'):
        return word[:-1] + 'ത്തി' + suffix.removeprefix('ി')
    if word.endswith('്'):
        return word[:-1] + ('' if suffix.startswith('ി') else 'ി') + suffix
    return word + suffix


_NUM = r'\d{1,3}(?:,\d{2,3})+|\d+'
_NUMBER_RE = re.compile(rf'(?<![\w.])({_NUM})(?:\.(\d+))?(\s*[kK]\b)?(\s*%)?(?:\s*[–—-]\s*({_NUM})(?:\.(\d+))?(\s*%)?)?(?:-?([ഀ-ൿ]+))?')


def _ml_amount(whole, frac, k=False):
    if k:   # 4.2k is 4200: read as the whole number
        return ml_number(round(float(f'{whole.replace(",", "")}.{frac or 0}') * 1000))
    w = ml_number(int(whole.replace(',', '')))
    return f'{w} ദശാംശം {" ".join(_ML_UNITS[int(d)] for d in frac)}' if frac else w


# Words the voice gets wrong, written the way they should sound, for a Malayalam voice-over. Keys are matched as whole
# words (English case-insensitively); a Malayalam ending joined with a hyphen stays (Steppe-ൽ → സ്റ്റെപ്പ്-ൽ).
# Add a word here when Nishad hears it wrong.
PRONOUNCE = {
    'steppes': 'Steps', 'steppe': 'Step',   # Nishad picked "Step" by ear; സ്റ്റെപ്പ് still came out സ്റ്റെപ്പി
    'isro': 'ഐ എസ് ആർ ഒ',   # the voice read the I as L    'ഐഎസ്ആർഒ': 'ഐ എസ് ആർ ഒ',
    'സ്റ്റെപ്പികൾ': 'Steps', 'സ്റ്റെപ്പി': 'Step', 'സ്റ്റെപ്പ്': 'Step',   # the translation's own spelling of Steppe
    '@kaippscafe': 'Kaipps Cafe', '@kaippscafe!!': 'Kaipps Cafe!', '@kaippscafe!': 'Kaipps Cafe!',   # the channel plug: the handle is shown, the name is said
}
# PRIME DIRECTIVE (Nishad, 2026-12-01): in a Malayalam voice-over the channel's name is said കൈപ്പ്സ് കഫെ — never read as
# English letters, never respelled any other way. Every form the name takes in a script maps to it.
PRONOUNCE_ML = {
    '@kaippscafe': 'കൈപ്പ്സ് കഫെ', '@kaippscafe!!': 'കൈപ്പ്സ് കഫെ!', '@kaippscafe!': 'കൈപ്പ്സ് കഫെ!',
    'kaippscafe': 'കൈപ്പ്സ് കഫെ', 'kaipps cafe': 'കൈപ്പ്സ് കഫെ', 'kaipps café': 'കൈപ്പ്സ് കഫെ', "kaipps cafe's": 'കൈപ്പ്സ് കഫെയുടെ',
    'kaipps': 'കൈപ്പ്സ്', 'kaippally': 'കൈപ്പള്ളി',
    'unesco': 'യുനെസ്കോ', 'യുണേസ്കോ': 'യുനെസ്കോ', 'യുണെസ്കോ': 'യുനെസ്കോ',   # Nishad, 2026-12-04
}
_PRON_ML_RE = re.compile('|'.join(rf'(?<![\wഀ-ൿ]){re.escape(k)}(?![\wഀ-ൿ])'
                                  for k in sorted(PRONOUNCE_ML, key=len, reverse=True)), re.I)
_PRON_RE = re.compile('|'.join(rf'(?<![\wഀ-ൿ]){re.escape(k)}(?![\wഀ-ൿ])'
                               for k in sorted(PRONOUNCE, key=len, reverse=True)), re.I)


# A chemical formula in a Malayalam script is spelled out letter by letter in the same accent as the rest of the
# narration — H2O → എച്ച് ടൂ ഓ, CO2 → സി ഓ ടൂ, NaCl → എൻ ഏ സി എൽ — never read as an English word or left to the
# voice to guess (Nishad, 2026-11-30: "chemical names should be pronounced in the same accent").
_LETTER_ML = {'A': 'ഏ', 'B': 'ബി', 'C': 'സി', 'D': 'ഡി', 'E': 'ഇ', 'F': 'എഫ്', 'G': 'ജി', 'H': 'എച്ച്', 'I': 'ഐ', 'J': 'ജെ',
              'K': 'കെ', 'L': 'എൽ', 'M': 'എം', 'N': 'എൻ', 'O': 'ഓ', 'P': 'പി', 'Q': 'ക്യൂ', 'R': 'ആർ', 'S': 'എസ്', 'T': 'ടി',
              'U': 'യു', 'V': 'വി', 'W': 'ഡബ്ല്യു', 'X': 'എക്സ്', 'Y': 'വൈ', 'Z': 'സെഡ്'}
_DIGIT_ML = {'0': 'സീറോ', '1': 'വൺ', '2': 'ടൂ', '3': 'ത്രീ', '4': 'ഫോർ', '5': 'ഫൈവ്', '6': 'സിക്സ്', '7': 'സെവൻ', '8': 'എയ്റ്റ്', '9': 'നൈൻ',
             '10': 'ടെൻ', '11': 'ഇലവൻ', '12': 'ട്വെൽവ്', '13': 'തേർട്ടീൻ', '14': 'ഫോർട്ടീൻ', '15': 'ഫിഫ്റ്റീൻ', '16': 'സിക്സ്റ്റീൻ',
             '17': 'സെവൻറ്റീൻ', '18': 'എയ്റ്റീൻ', '19': 'നൈൻറ്റീൻ', '20': 'ട്വെന്റി'}
# One or more element symbols (capital, optional small letter), each with an optional count, with at least one digit
# or at least two symbols: H2O, CO2, O2, NaCl, C6H12O6, H2SO4. A plain word like "Hi" or "No" is not one.
_FORMULA_RE = re.compile(r'(?<![\wഀ-ൿ])((?:[A-Z][a-z]?\d{0,2}){1,8})(?![\wഀ-ൿ])')


def _formula_spoken(f):
    parts = re.findall(r'[A-Z][a-z]?|\d+', f)
    out = []
    for x in parts:
        if x.isdigit():
            out.append(_DIGIT_ML.get(x) or ' '.join(_DIGIT_ML[d] for d in x))
        else:
            out.extend(_LETTER_ML[c.upper()] for c in x)
    return ' '.join(out)


def chemical_spoken(text):
    def one(m):
        f = m.group(1)
        if not (any(c.isdigit() for c in f) or len(re.findall(r'[A-Z]', f)) >= 2):
            return f
        return _formula_spoken(f)
    return _FORMULA_RE.sub(one, text)


# Nishad's own pronunciation table (Settings → Voice, BUG-2035): {language: {written: said}} — whole words, case-
# insensitive, longest first, applied BEFORE the built-in tables so his rule wins. 'Both' rows apply to either language.
def user_pronounce(lang):
    t = db.get_setting('pronounce') or {}
    rows = {**(t.get('Both') or {}), **(t.get(lang) or {})}
    return {str(k).strip().lower(): str(v) for k, v in rows.items() if str(k).strip()}


def _user_sub(text, lang):
    rows = user_pronounce(lang)
    if not rows:
        return text
    # A slash or digit next to an entry is part of something else: "9/11" is the attacks, "9/11/2001" and "29/11" are dates.
    rx = re.compile('(' + '|'.join(rf'(?<![\w/ഀ-ൿ]){re.escape(k)}(?![\w/ഀ-ൿ])' for k in sorted(rows, key=len, reverse=True)) + r')(?:-([ഀ-ൿ]+))?', re.I)
    return rx.sub(lambda m: _ml_join(rows[m.group(1).lower()], m.group(2) or ''), text)


_ML_SIGN = {'അ': '', 'ആ': 'ാ', 'ഇ': 'ി', 'ഈ': 'ീ', 'ഉ': 'ു', 'ഊ': 'ൂ', 'എ': 'െ', 'ഏ': 'േ', 'ഒ': 'ൊ', 'ഓ': 'ോ'}


def _ml_join(word, suf):
    """A Malayalam case ending joined onto a replacement word: ഇലവൻ + ന്റെ = ഇലവന്റെ, + ൽ = ഇലവനിൽ, + ഉം = ഇലവനും."""
    if not suf:
        return word
    if word.endswith('ൻ'):
        if suf[0] == 'ന':
            return word[:-1] + suf
        if suf[0] == 'ൽ':
            return word[:-1] + 'നിൽ' + suf[1:]
        if suf[0] in _ML_SIGN:
            return word[:-1] + 'ന' + _ML_SIGN[suf[0]] + suf[1:]
    if word.endswith('്'):
        return _with_suffix(word, suf)
    return word + suf


_ML_SCRIPT = re.compile('[ഀ-ൿ]')


def pronounce(text, lang='Malayalam'):
    """The fixed pronunciations: Nishad's own table first, then the Malayalam table (the channel's name as കൈപ്പ്സ് കഫെ),
    then the shared one."""
    text = _user_sub(text, lang)
    if lang == 'Malayalam':
        text = _PRON_ML_RE.sub(lambda m: PRONOUNCE_ML[m.group().lower()], text)
        return chemical_spoken(_PRON_RE.sub(lambda m: PRONOUNCE[m.group().lower()], text))
    # An English voice-over takes only the shared rules whose spoken form is not Malayalam script (ISRO stays ISRO).
    return _PRON_RE.sub(lambda m: PRONOUNCE[m.group().lower()] if not _ML_SCRIPT.search(PRONOUNCE[m.group().lower()]) else m.group(), text)


# An English word with a Malayalam suffix joined by a hyphen: "Tokyo-യിൽ", "Nicotine-ന്" (Nishad, 2026-12-02, BUG-2107).
_EN_SUFFIX = re.compile(r'^([^A-Za-z]*)([A-Za-z][A-Za-z\']*)-([ഀ-ൿ]\S*)$')


def ml_suffix_written(word):
    """Tokyo-വിൽ → Tokyo-യിൽ: after an English word that ends in a vowel sound the suffix joins with യ (ടോക്കിയോയിൽ,
    ജർമ്മനിയിൽ, മോസ്കോയിൽ); വ only after a final u sound (Peru-വിൽ, Hindu-വിന്). A silent final e is a consonant ending, untouched."""
    m = _EN_SUFFIX.match(word)
    if not m or not m.group(3).startswith('വ'):
        return word
    en = m.group(2).lower()
    if en.endswith(('u', 'oo', 'ew')) or not en.endswith(('a', 'i', 'o', 'y', 'ee', 'ow')):
        return word
    return f'{m.group(1)}{m.group(2)}-യ{m.group(3)[1:]}'


def ml_suffix_spoken(word):
    """Nicotine-ന് is shown as written but said നിക്കോട്ടിനിന്: an English word ending in n takes the suffix as -ഇന്
    (-ഇന്റെ), so the voice says the n once and then "inu" — never "nicotine-nu"."""
    m = _EN_SUFFIX.match(word)
    if m and re.search(r'ne?$', m.group(2), re.I) and m.group(3).startswith('ന്'):
        return f'{m.group(1)}{m.group(2)}-ഇ{m.group(3)}'
    return word


def malayalam_spoken(text):
    """What a Malayalam voice-over says, word by word: → (spoken text, the shown words, how many spoken words each shown
    word became). The card shows the script's own words (digits, English in English) and lights each one while its
    spoken form is read; regroup() turns the voice's word times into times for the shown words."""
    import usage
    text = usage.prophet(usage.native(text))   # Kerala-യിൽ → കേരളത്തിൽ, Muhammed without titles, in a script written before the rules (2026-12-05)
    shown = [ml_suffix_written(w) for w in re.sub(r'(\d)\s+[–—-]\s+(?=\d)', r'\1–', text).split()]   # "3300 - 1900" is one range
    # Nishad's table goes first, before numbers become words: "9/11" must reach it as typed (BUG-2160).
    said = [pronounce(malayalam_numbers(ml_suffix_spoken(_user_sub(w, 'Malayalam')))) for w in shown]
    # The channel's two-word name as one: "Kaipps" + "Cafe" shown, കൈപ്പ്സ് കഫെ said (PRIME DIRECTIVE, 2026-12-01).
    for i in range(len(said) - 1):
        a, b = shown[i].strip('"“”\'()').lower(), shown[i + 1].strip('"“”\'()').lower()
        if a == 'kaipps' and b.startswith(('cafe', 'café')):
            tail = re.sub(r'^caf[eé]', '', shown[i + 1].strip('"“”\'()'), flags=re.I)
            said[i], said[i + 1] = 'കൈപ്പ്സ്', 'കഫെ' + ('യുടെ' if tail.lower().startswith("'s") else '') + re.sub(r"^'s", '', tail)
    for i in range(len(said) - 1):   # "3300–1900 വരെ" already says വരെ
        if said[i].endswith(' വരെ') and shown[i + 1].startswith('വരെ'):
            said[i] = said[i][:-len(' വരെ')]
    return ' '.join(said), shown, [max(1, len(x.split())) for x in said]


def english_spoken(text):
    """What an English voice-over says, word by word, with the fixed pronunciations (the channel handle is said as the
    channel's name) — same shape as malayalam_spoken(): (spoken text, the shown words, spoken words per shown word)."""
    shown = text.split()
    said = [pronounce(w, 'English') for w in shown]
    return ' '.join(said), shown, [max(1, len(x.split())) for x in said]


def regroup(words, shown, counts):
    out, i = [], 0
    for w, n in zip(shown, counts):
        part = words[i:i + n] or words[-1:]
        out.append({**part[0], 'w': w, 'e': part[-1]['e']})
        i += n
    return out


def malayalam_numbers(text):
    """Every number in a Malayalam script as Malayalam words: 1,35,000 → ഒരു ലക്ഷത്തി മുപ്പത്തിയയ്യായിരം, 65% → അറുപത്തിയഞ്ച്
    ശതമാനം, 4.2 → നാല് ദശാംശം രണ്ട്, 4.2k → നാല് ദശാംശം രണ്ട് ആയിരം, 3300–1900 → … മുതൽ … വരെ, 2019-ൽ → …പത്തൊമ്പതിൽ."""
    def one(m):
        a, af, k, pct, b, bf, bpct, suffix = m.groups()
        first = _ml_amount(a, af, bool(k)) + (' ശതമാനം' if pct else '')
        if not b:
            return _with_suffix(first, suffix or '')
        second = _ml_amount(b, bf) + (' ശതമാനം' if bpct or pct else '')
        said = m.string[m.end():].lstrip().startswith('വരെ')   # "3300–1900 വരെ" already says it
        return f'{first} മുതൽ {_with_suffix(second, suffix or "")}' + ('' if suffix or said else ' വരെ')
    return _NUMBER_RE.sub(one, re.sub(r'~\s*(?=\d)', 'ഏകദേശം ', text))


def _key(text, voice, pace, model=MODEL):
    return hashlib.sha1(f'v2|{model}|{voice}|{pace}|{text}'.encode('utf-8')).hexdigest()[:20]


def _to_wav(data, mime):
    if data[:4] == b'RIFF':
        return data
    rate = int(m[1]) if (m := re.search(r'rate=(\d+)', mime or '')) else 24000
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return buf.getvalue()


def _duration(path):
    out = paths_run([tool('ffprobe'), '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True, check=True, creationflags=NO_WINDOW)
    return float(out.stdout.strip() or 0)


def _speech(path, dur):
    """The stretches of the file that are speech: everything between the pauses silencedetect hears."""
    out = paths_run([tool('ffmpeg'), '-hide_banner', '-i', str(path), '-af', 'silencedetect=noise=-38dB:d=0.16', '-f', 'null', '-'],
                         capture_output=True, text=True, creationflags=NO_WINDOW).stderr
    starts = [float(x) for x in re.findall(r'silence_start: ([\d.]+)', out)]
    ends = [float(x) for x in re.findall(r'silence_end: ([\d.]+)', out)]
    regions, cur = [], 0.0
    for i, s in enumerate(starts):
        if s - cur > 0.05:
            regions.append((cur, s))
        cur = ends[i] if i < len(ends) else dur
    if dur - cur > 0.05:
        regions.append((cur, dur))
    return regions or [(0.0, dur)]


def word_times(text, path, dur):
    words = text.split()
    regions = _speech(path, dur)
    total = sum(b - a for a, b in regions)
    weights = [len(w) + 1 for w in words]
    scale = total / max(1, sum(weights))

    def at(x):
        """Speech-only time x → the file's clock."""
        for a, b in regions:
            if x <= b - a:
                return a + x
            x -= b - a
        return regions[-1][1]

    out, x = [], 0.0
    for w, n in zip(words, weights):
        s, e = at(x), at(x + n * scale)
        out.append({'w': w, 's': round(s, 3), 'e': round(max(e, s + 0.05), 3)})
        x += n * scale
    return out


def _paced(raw, f, pace):
    """The finished file at `pace` (atempo keeps the pitch); `raw` is removed."""
    if PACES[pace] != 1.0:
        paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(raw), '-af', f'atempo={PACES[pace]}', str(f)],
                  check=True, capture_output=True, creationflags=NO_WINDOW)
        raw.unlink(missing_ok=True)
    else:
        raw.replace(f)


_DRY = threading.local()


class Uncached(Exception):
    """A dry run met a voice that is not made yet (BUG-2164: "already voiced?" must never call a provider)."""


def dry():
    return getattr(_DRY, 'on', False)


def _dry_hit(f):
    if not f.exists():
        raise Uncached(f.name)
    return {'url': f'/media/voice/{f.name}', 'dur': 0, 'words': []}


# Previews speak with Gemini only; ElevenLabs is for the final render (Nishad's rule, 2026-12-05: "ElevenLabs is a lot
# more expensive"). A preview (the Screenplay sample, a point preview, the Mini App review voices) turns this on for its
# thread; the render never does. Its voices: Gemini's own, a male body and a female title, like the ElevenLabs pair.
_GEMINI_ONLY = threading.local()


def gemini_only():
    return getattr(_GEMINI_ONLY, 'on', False)


class preview_voices:
    """`with tts.preview_voices():` — everything voiced inside is Gemini."""
    def __enter__(self):
        self.was = gemini_only()
        _GEMINI_ONLY.on = True

    def __exit__(self, *a):
        _GEMINI_ONLY.on = self.was


def preview_voice(title=False):
    v = db.get_setting('previewTitleVoice' if title else 'previewVoice') or ('Kore' if title else 'Charon')
    return v if v in VOICES else ('Kore' if title else 'Charon')


def speak(text, voice='Charon', pace='normal', style='', tone='', via=None, take=0):
    """→ {url, dur, words}: the voice-over of `text`, made once and kept under media/voice. `style` goes in front as
    one bracketed line; it is not part of the words timed for captions. Nothing passes one now (BUG-1986). `tone` is
    a TONES key: an audio tag for ElevenLabs v3/v4 only; Gemini and the v2 models ignore it. `via='gemini'` reads it
    with Gemini whatever the provider (a point's title, 2026-12-03)."""
    text = ' '.join(text.split())
    if not text:
        raise TTSError('There is nothing to read.')
    if via != 'gemini' and provider() == 'elevenlabs' and not gemini_only():
        return _speak_eleven(text, voice, pace, tone)
    voice = voice if voice in VOICES else (preview_voice() if gemini_only() else VOICES[0])
    pace = pace if pace in PACES else 'normal'
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    said = f'[{style}]\n{text}' if style else text
    # `take`: another reading of the same words (a title voiced wrong, BUG-2143), under its own name so nothing cached
    # from the old take (the joined file, the card) is reused.
    f = VOICE_DIR / f'{_key(said + (f"#take{take}" if take else ""), voice, pace)}.wav'
    if dry():
        return _dry_hit(f)
    if not f.exists():
        from google.genai import types
        client = analysis.gemini_client()
        err = 'no audio came back'
        for _ in range(2):
            try:
                r = client.models.generate_content(
                    model=MODEL, contents=said,
                    config=types.GenerateContentConfig(response_modalities=['AUDIO'], speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))))
                part = r.candidates[0].content.parts[0].inline_data if r.candidates and r.candidates[0].content else None
                if part and part.data:
                    raw = f.with_suffix('.raw.wav')
                    raw.write_bytes(_to_wav(part.data, part.mime_type))
                    _paced(raw, f, pace)
                    break
            except Exception as e:
                err = str(e)
        else:
            raise TTSError(f'Gemini TTS failed: {err[:200]}')
    dur = _duration(f)
    return {'url': f'/media/voice/{f.name}', 'dur': round(dur, 3), 'words': word_times(text, f, dur), 'voice': voice, 'pace': pace}


def join(parts, gap=0.35):
    """Several voice-overs as ONE mp3, `gap` seconds apart, their timed words moved onto the joined clock (a point's
    title in one voice, its body in another). → {url, dur, words}."""
    files = [MEDIA / p['url'][len('/media/'):] for p in parts]
    f = VOICE_DIR / f'j{hashlib.sha1(("|".join(x.name for x in files) + f"|{gap}").encode()).hexdigest()[:20]}.mp3'
    if not f.exists():
        n = len(files)
        chain = ''.join(f'[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono{",apad=pad_dur=" + str(gap) if i < n - 1 else ""}[a{i}];' for i in range(n))
        args = [tool('ffmpeg'), '-y', '-v', 'error']
        for x in files:
            args += ['-i', str(x)]
        args += ['-filter_complex', chain + ''.join(f'[a{i}]' for i in range(n)) + f'concat=n={n}:v=0:a=1[o]', '-map', '[o]',
                 '-c:a', 'libmp3lame', '-b:a', '128k', str(f)]
        paths_run(args, check=True, capture_output=True, creationflags=NO_WINDOW)
    words, at = [], 0.0
    for p, x in zip(parts, files):
        words += [{**w, 's': round(w['s'] + at, 3), 'e': round(w['e'] + at, 3)} for w in p.get('words') or []]
        at += _duration(x) + gap
    return {'url': f'/media/voice/{f.name}', 'dur': round(_duration(f), 3), 'words': words}


def _log_eleven(model, ctx, t0, chars=0, error=''):
    import paths
    db.log_activity('ai', 'Voice-over (speech)', model=f'elevenlabs/{model}', tin=chars, ok=not error, error=error,
                    ms=(time.time() - t0) * 1000, vkey=getattr(paths._ctx, 'vkey', '') or '', **ctx)


def _speak_eleven(text, voice, pace, tone='', take=0):
    """ElevenLabs reads `text` with the account's voice `voice` (an id, or a name from the list); the character times
    it returns are kept beside the audio (.json) so a replay needs no call. Billed per character: one activity row
    with tin = characters, priced by the `elevenlabs` line of Settings → AI prices."""
    if gemini_only():   # a preview: never ElevenLabs (a point's title asks for it directly)
        return speak(text, preview_voice(title=True), pace, via='gemini', take=take)
    import requests
    key = eleven_key()
    if not key:
        raise TTSError('No ElevenLabs API key — add it in Settings → Voice.')
    vs = eleven_voices()
    if not vs:
        raise TTSError('The ElevenLabs account has no voices.')
    v = next((x for x in vs if x['id'] == voice), None) or next((x for x in vs if x['name'].strip().lower() == str(voice or '').strip().lower()), None)
    if not v:
        # NEVER a random voice (BUG-2032: a plan made under Gemini's 'Charon' fell through to the first account voice
        # alphabetically — a female voice — on three narrations). The configured default is the only fallback.
        d = db.get_setting('shortDefaults') or {}
        for cand in (d.get('voiceMl'), d.get('voice')):
            cid = resolve_voice(cand) if cand else None
            if cid:
                v = next(x for x in vs if x['id'] == cid)
                break
    if not v:
        raise TTSError(f'The voice "{voice}" is not in the ElevenLabs account and no default voice resolves — pick one in Reports → AI voice.')
    pace = pace if pace in PACES else 'normal'
    model = eleven_model()
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    tag = TONES.get(tone or '', '') if model in ELEVEN_TAGS else ''
    sent = f'{tag} {text}' if tag else text
    f = VOICE_DIR / f'{_key(sent + (f"#take{take}" if take else ""), v["id"], pace, model)}.mp3'
    align = f.with_suffix('.json')
    if dry():
        return _dry_hit(f)
    if not f.exists():
        label, ctx = analysis._caller()
        t0 = time.time()
        try:
            r = requests.post(f'{ELEVEN_URL}/text-to-speech/{v["id"]}/with-timestamps', params={'output_format': 'mp3_44100_128'},
                              headers={'xi-api-key': key, 'Content-Type': 'application/json'},
                              json={'text': sent, 'model_id': model}, timeout=180)
            if r.status_code >= 400:
                try:
                    detail = r.json().get('detail')
                    msg = detail.get('message') if isinstance(detail, dict) else str(detail)
                except Exception:
                    msg = r.text
                raise TTSError(f'ElevenLabs {r.status_code}: {str(msg)[:200]}')
            body = r.json()
            audio = base64.b64decode(body.get('audio_base64') or '')
            if not audio:
                raise TTSError('ElevenLabs returned no audio.')
        except TTSError as e:
            _log_eleven(model, ctx, t0, error=str(e))
            raise
        except Exception as e:
            _log_eleven(model, ctx, t0, error=str(e))
            raise TTSError(f'ElevenLabs failed: {str(e)[:200]}')
        _log_eleven(model, ctx, t0, chars=len(sent))
        raw = f.with_suffix('.raw.mp3')
        raw.write_bytes(audio)
        _paced(raw, f, pace)
        al = strip_tag(body.get('alignment') or body.get('normalized_alignment') or {}, tag)
        if PACES[pace] != 1.0:   # the file runs faster or slower than the words were spoken
            k = 1 / PACES[pace]
            al = {**al, 'character_start_times_seconds': [t * k for t in al.get('character_start_times_seconds') or []],
                  'character_end_times_seconds': [t * k for t in al.get('character_end_times_seconds') or []]}
        align.write_text(json.dumps(al), encoding='utf-8')
    dur = _duration(f)
    words = []
    if align.exists():
        try:
            words = eleven_word_times(text, json.loads(align.read_text(encoding='utf-8')))
        except (ValueError, OSError):
            words = []
    return {'url': f'/media/voice/{f.name}', 'dur': round(dur, 3), 'words': words or word_times(text, f, dur), 'voice': v['id'], 'pace': pace,
            'voiceName': v['name'], 'provider': 'elevenlabs'}
