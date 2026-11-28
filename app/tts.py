"""The AI voice of the report shorts: Gemini TTS reads a script once per voice/pace/text and the file is kept, so
replaying or re-rendering the same words costs nothing. Word times are not returned by the model, so they are
laid onto the speech that silencedetect finds, by each word's share of the letters."""
import hashlib
import io
import re
import subprocess
import wave

import analysis
from paths import MEDIA, tool, run as paths_run

MODEL = 'gemini-3.8-flash-tts'
VOICES = ['Charon', 'Kore', 'Orus', 'Fenrir', 'Puck', 'Zephyr', 'Aoede', 'Leda', 'Iapetus', 'Algenib', 'Schedar', 'Gacrux',
          'Alnilam', 'Sadaltager', 'Rasalgethi', 'Enceladus', 'Umbriel', 'Despina', 'Achird', 'Sulafat']
# Pace is applied to the finished audio (atempo keeps the pitch). Nothing but the script is ever sent to the model:
# any instruction in the text, even a style tag, is sometimes read out loud.
PACES = {'slow': 0.9, 'normal': 1.0, 'brisk': 1.12}
# The one exception, chosen by ear (2026-11-28, BUG-1972): a bracketed style line in front of a Malayalam script makes
# the English words in it come out closer to American English. It was not read aloud in testing (same length as without);
# a longer, sentence-like instruction WAS slowed and padded, so keep it this short. Part of the voice cache key.
MALAYALAM_STYLE = 'Malayalam narration. English words in an American accent.'
VOICE_DIR = MEDIA / 'voice'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class TTSError(analysis.AnalysisError):
    pass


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
    'isro': 'ഐ എസ് ആർ ഒ',   # the voice read the I as L
    'ഐഎസ്ആർഒ': 'ഐ എസ് ആർ ഒ',
    'സ്റ്റെപ്പികൾ': 'Steps', 'സ്റ്റെപ്പി': 'Step', 'സ്റ്റെപ്പ്': 'Step',   # the translation's own spelling of Steppe
}
_PRON_RE = re.compile('|'.join(rf'(?<![\wഀ-ൿ]){re.escape(k)}(?![\wഀ-ൿ])'
                               for k in sorted(PRONOUNCE, key=len, reverse=True)), re.I)


def pronounce(text):
    return _PRON_RE.sub(lambda m: PRONOUNCE[m.group().lower()], text)


def malayalam_spoken(text):
    """What a Malayalam voice-over says, word by word: → (spoken text, the shown words, how many spoken words each shown
    word became). The card shows the script's own words (digits, English in English) and lights each one while its
    spoken form is read; regroup() turns the voice's word times into times for the shown words."""
    shown = re.sub(r'(\d)\s+[–—-]\s+(?=\d)', r'\1–', text).split()   # "3300 - 1900" is one range
    said = [pronounce(malayalam_numbers(w)) for w in shown]
    for i in range(len(said) - 1):   # "3300–1900 വരെ" already says വരെ
        if said[i].endswith(' വരെ') and shown[i + 1].startswith('വരെ'):
            said[i] = said[i][:-len(' വരെ')]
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


def _key(text, voice, pace):
    return hashlib.sha1(f'v2|{MODEL}|{voice}|{pace}|{text}'.encode('utf-8')).hexdigest()[:20]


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


def speak(text, voice='Charon', pace='normal', style=''):
    """→ {url, dur, words}: the voice-over of `text`, made once and kept under media/voice. `style` goes in front as
    one bracketed line (see MALAYALAM_STYLE); it is not part of the words timed for captions."""
    text = ' '.join(text.split())
    if not text:
        raise TTSError('There is nothing to read.')
    voice = voice if voice in VOICES else VOICES[0]
    pace = pace if pace in PACES else 'normal'
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    said = f'[{style}]\n{text}' if style else text
    f = VOICE_DIR / f'{_key(said, voice, pace)}.wav'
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
                    if PACES[pace] != 1.0:
                        paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(raw), '-af', f'atempo={PACES[pace]}', str(f)],
                                       check=True, capture_output=True, creationflags=NO_WINDOW)
                        raw.unlink(missing_ok=True)
                    else:
                        raw.replace(f)
                    break
            except Exception as e:
                err = str(e)
        else:
            raise TTSError(f'Gemini TTS failed: {err[:200]}')
    dur = _duration(f)
    return {'url': f'/media/voice/{f.name}', 'dur': round(dur, 3), 'words': word_times(text, f, dur), 'voice': voice, 'pace': pace}
