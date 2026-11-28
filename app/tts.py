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
VOICE_DIR = MEDIA / 'voice'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class TTSError(analysis.AnalysisError):
    pass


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


def speak(text, voice='Charon', pace='normal'):
    """→ {url, dur, words}: the voice-over of `text`, made once and kept under media/voice."""
    text = ' '.join(text.split())
    if not text:
        raise TTSError('There is nothing to read.')
    voice = voice if voice in VOICES else VOICES[0]
    pace = pace if pace in PACES else 'normal'
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    f = VOICE_DIR / f'{_key(text, voice, pace)}.wav'
    if not f.exists():
        from google.genai import types
        client = analysis.gemini_client()
        err = 'no audio came back'
        for _ in range(2):
            try:
                r = client.models.generate_content(
                    model=MODEL, contents=text,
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
