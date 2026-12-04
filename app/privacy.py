"""Privacy blur for shorts cut from private-platform videos (Facebook, Instagram; BUG-1999): every face (YuNet, frame by
frame, the box held briefly when the detector blinks) and every phone number on screen (OCR twice a second, the box
held while the number stays) is pixelated; the rest of the picture stays sharp. `blur_clip` writes one segment of the
source at its own size and frame rate with its audio, so the render's crop, tracking and subtitles apply unchanged;
`blur_image` does a still. The OCR is local: Tesseract when it is installed, else RapidOCR (ONNX, pip)."""
import logging
import re
import shutil
import subprocess
from pathlib import Path

import db
import facetrack
from paths import tool, venc, run as paths_run

log = logging.getLogger('slidebook.privacy')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

PRIVATE = ('facebook.com', 'fb.watch', 'fbcdn.net', 'instagram.com')
PHONE = re.compile(r'(?<![\d])(?:\+?\d[\d\-\s().]{6,}\d)(?![\d])')
MIN_DIGITS = 8
OCR_EVERY = 2.0        # seconds between OCR passes (RapidOCR takes ~4 s a frame on this CPU; a number stays on screen for seconds)
OCR_WIDTH = 960        # frames wider than this are scaled down for OCR
FACE_W = 320           # the face detector's analysis width (YuNet at 640 wide costs ~280 ms a frame on this CPU, at 320 a quarter of that)
DETECT_EVERY = 3       # frames between face detections; the boxes are held in between (a face moves little in 100 ms)
FACE_HOLD = 0.4        # seconds a face box lives on after the detector loses it
NUMBER_HOLD = 2        # OCR passes a number box lives on after it is no longer read
FACE_PAD = 0.25        # the blurred patch is this much bigger than the detector's box
PIXEL = 14             # pixelation: one block per this many pixels
TESS_PATHS = (r'C:\Program Files\Tesseract-OCR\tesseract.exe', r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe')


def wanted(url):
    """A video from a private platform: its people did not post for the world."""
    return any(h in (url or '').lower() for h in PRIVATE)


def blur_on(plan, video):
    """The short's own switch (`plan.blur`), else the platform default."""
    b = (plan or {}).get('blur')
    return wanted((video or {}).get('url')) if b is None else bool(b)


# ── OCR ───────────────────────────────────────────────────────────────────────

_ocr = None


def engine():
    """('tesseract', module) | ('rapid', RapidOCR()) | ('none', None), found once."""
    global _ocr
    if _ocr is not None:
        return _ocr
    try:
        import pytesseract
        exe = shutil.which('tesseract') or next((p for p in TESS_PATHS if Path(p).exists()), None)
        if exe:
            pytesseract.pytesseract.tesseract_cmd = exe
            pytesseract.get_tesseract_version()
            _ocr = ('tesseract', pytesseract)
            return _ocr
    except Exception as e:
        log.info('tesseract not usable: %s', e)
    try:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = ('rapid', RapidOCR())
    except Exception as e:
        log.warning('no OCR engine for the phone-number blur: %s', e)
        _ocr = ('none', None)
    return _ocr


def _digits(s):
    return sum(c.isdigit() for c in s)


def _phone_like(text):
    return _digits(text) >= MIN_DIGITS and any(_digits(m.group(0)) >= MIN_DIGITS for m in PHONE.finditer(text))


# What else on screen is pixelated (Nishad, 2026-12-01): social handles, links and e-mail, addresses, and the brand
# names and other words listed in Settings → Privacy. "Blur every on-screen text" covers the rest.
HANDLE = re.compile(r'(?<![\w.])@[A-Za-z0-9_.]{3,}')
URL = re.compile(r'(?i)(?:https?://|www\.)\S+|\b[a-z0-9-]+\.(?:com|in|co|net|org|io|me|app|shop|store|site|online|info|tv|xyz)\b(?:/\S*)?')
EMAIL = re.compile(r'(?i)\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b')
PIN = re.compile(r'(?<!\d)[1-9]\d{5}(?!\d)')
ADDRESS = re.compile(r'(?i)\b(?:road|rd\.?|street|st\.|lane|nagar|junction|jn\.?|p\.?o\.?|post office|dist(?:rict)?\.?|pin(?:code)?|opp\.?|near|floor|building|bldg|tower|plaza|complex|colony|layout|avenue|kerala|ernakulam|kochi|thrissur|kozhikode|calicut|trivandrum|thiruvananthapuram|kollam|kottayam|palakkad|malappuram|kannur|alappuzha|pathanamthitta|wayanad|kasaragod|idukki)\b')


def blur_words():
    return [w for w in (db.get_setting('blurWords') or []) if isinstance(w, str) and w.strip()]


def sensitive(text, words=None, everything=None):
    """Is this piece of on-screen text to be pixelated? A phone number, a handle, a link or e-mail, an address line
    (a PIN code or an address word), a listed word (brand, name), or any text at all when the setting says so."""
    t = str(text or '')
    if not t.strip():
        return False
    if everything is None:
        everything = bool(db.get_setting('blurAllText'))
    if everything:
        return True
    if _phone_like(t) or HANDLE.search(t) or URL.search(t) or EMAIL.search(t) or PIN.search(t) or ADDRESS.search(t):
        return True
    low = t.lower()
    return any(w.lower() in low for w in (blur_words() if words is None else words))


def number_boxes(frame):
    """Boxes (x, y, w, h in frame pixels) around every phone number the OCR reads in this frame."""
    import cv2
    kind, ocr = engine()
    if kind == 'none':
        return []
    h, w = frame.shape[:2]
    listed, everything = blur_words(), bool(db.get_setting('blurAllText'))
    scale = min(1.0, OCR_WIDTH / w)
    small = cv2.resize(frame, (int(w * scale), int(h * scale))) if scale < 1 else frame
    out = []
    try:
        if kind == 'tesseract':
            d = ocr.image_to_data(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), config='--psm 11', output_type=ocr.Output.DICT)
            lines = {}
            for i, txt in enumerate(d['text']):
                if not str(txt).strip():
                    continue
                key = (d['block_num'][i], d['par_num'][i], d['line_num'][i])
                lines.setdefault(key, []).append((txt, d['left'][i], d['top'][i], d['width'][i], d['height'][i]))
            for words in lines.values():
                text = ' '.join(t for t, *_ in words)
                if not sensitive(text, listed, everything):
                    continue
                digit_words = words if not _phone_like(text) else ([b for b in words if _digits(b[0])] or words)
                x0 = min(b[1] for b in digit_words)
                y0 = min(b[2] for b in digit_words)
                x1 = max(b[1] + b[3] for b in digit_words)
                y1 = max(b[2] + b[4] for b in digit_words)
                out.append((x0, y0, x1 - x0, y1 - y0))
        else:
            result, _ = ocr(small)
            for box, text, _score in result or []:
                if not sensitive(str(text), listed, everything):
                    continue
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                out.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    except Exception as e:
        log.warning('OCR failed on a frame: %s', e)
        return []
    return [(int(x / scale), int(y / scale), int(bw / scale), int(bh / scale)) for x, y, bw, bh in out]


# ── faces ─────────────────────────────────────────────────────────────────────

def _detector(w, h):
    import cv2
    if not facetrack.MODEL.exists():
        log.warning('face model missing: %s — faces are not blurred', facetrack.MODEL)
        return None
    return cv2.FaceDetectorYN.create(str(facetrack.MODEL), '', (w, h), 0.5, 0.3, 50)


def face_boxes(det, frame, aw, ah):
    """Boxes (x, y, w, h in frame pixels) of every face, detected at the analysis size (aw × ah) and scaled back."""
    import cv2
    if det is None:
        return []
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (aw, ah))
    _, found = det.detect(small)
    sx, sy = w / aw, h / ah
    return [(int(f[0] * sx), int(f[1] * sy), int(f[2] * sx), int(f[3] * sy)) for f in (found if found is not None else []) if f[3] >= ah * 0.04]


# ── the blur itself ───────────────────────────────────────────────────────────

def _pixelate(frame, boxes, pad=0.0):
    import cv2
    h, w = frame.shape[:2]
    for x, y, bw, bh in boxes:
        px, py = int(bw * pad), int(bh * pad)
        x0, y0 = max(0, x - px), max(0, y - py)
        x1, y1 = min(w, x + bw + px), min(h, y + bh + py)
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        patch = frame[y0:y1, x0:x1]
        small = cv2.resize(patch, (max(1, (x1 - x0) // PIXEL), max(1, (y1 - y0) // PIXEL)), interpolation=cv2.INTER_LINEAR)
        frame[y0:y1, x0:x1] = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
    return frame


def _probe(src):
    p = paths_run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,r_frame_rate',
                   '-of', 'csv=p=0', str(src)], capture_output=True, text=True, check=True, creationflags=NO_WINDOW)
    w, h, rate = p.stdout.strip().split('\n')[0].split(',')[:3]
    num, _, den = rate.partition('/')
    fps = float(num) / float(den or 1)
    return int(w), int(h), (fps if 1 <= fps <= 120 else 30.0)


def blur_clip(src, start, dur, out, progress=None):
    """`out`: the segment [start, start+dur] of `src`, same size, frame rate and audio, with faces and phone numbers
    pixelated. Frames stream through OpenCV between two ffmpegs; nothing is held in memory but one frame."""
    import cv2
    import numpy as np
    w, h, fps = _probe(src)
    aw = FACE_W
    ah = int(round(aw * h / w / 2)) * 2
    det = _detector(aw, ah)
    size = w * h * 3
    reader = subprocess.Popen([tool('ffmpeg'), '-v', 'error', '-ss', f'{start:.3f}', '-t', f'{dur:.3f}', '-i', str(src),
                               '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(out) + '.part.mp4')
    writer = subprocess.Popen([tool('ffmpeg'), '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{w}x{h}', '-r', f'{fps:.4f}', '-i', '-',
                               '-ss', f'{start:.3f}', '-t', f'{dur:.3f}', '-i', str(src), '-map', '0:v:0', '-map', '1:a?',
                               *venc(14), '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k',
                               '-shortest', str(part)], stdin=subprocess.PIPE, creationflags=NO_WINDOW)
    faces, faces_at, numbers, numbers_miss = [], -1.0, [], 0
    n, next_ocr, last_said = 0, 0.0, -1
    try:
        while True:
            buf = reader.stdout.read(size)
            if len(buf) < size:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3).copy()
            t = n / fps
            if n % DETECT_EVERY == 0:
                seen = face_boxes(det, frame, aw, ah)
                if seen:
                    faces, faces_at = seen, t
                elif t - faces_at > FACE_HOLD:
                    faces = []
            if t >= next_ocr:
                next_ocr = t + OCR_EVERY
                found = number_boxes(frame)
                if found:
                    numbers, numbers_miss = found, 0
                else:
                    numbers_miss += 1
                    if numbers_miss > NUMBER_HOLD:
                        numbers = []
            _pixelate(frame, faces, FACE_PAD)
            _pixelate(frame, numbers, 0.15)
            writer.stdin.write(frame.tobytes())
            n += 1
            if progress and int(t) // 5 != last_said:
                last_said = int(t) // 5
                progress(f'Blurring faces and numbers · {t:.0f} s of {dur:.0f} s')
    finally:
        reader.stdout.close()
        reader.wait()
        writer.stdin.close()
        writer.wait()
    if writer.returncode or not part.exists() or not part.stat().st_size:
        part.unlink(missing_ok=True)
        raise RuntimeError('the blurred clip could not be written')
    part.replace(out)
    return out


# ── the original's background music ─────────────────────────────────────────────────────────────────────────────────
# Demucs (the system Python's, the one BullTrack uses) splits the clip's audio into vocals and the rest; the vocals go
# back onto the picture. CPU only: about real time for a short clip. Without Demucs the clip is left as it is.

def demucs_cmd():
    for cand in (['demucs'], ['python', '-m', 'demucs'], ['py', '-m', 'demucs']):
        try:
            r = subprocess.run([*cand, '--help'], capture_output=True, timeout=60, creationflags=NO_WINDOW)
            if r.returncode == 0:
                return cand
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def strip_music(src, out, progress=None):
    """`out`: `src` with the music under the speech removed (Demucs two-stems vocals). Raises when Demucs is missing."""
    strip_music_many([(src, out)], progress)
    return Path(out)


def strip_music_many(pairs, progress=None):
    """Every (src, out) pair through ONE Demucs run (BUG-2147): the model loads once, which was most of each clip's
    minute and a half when every clip started its own run."""
    import tempfile
    if not pairs:
        return
    cmd = demucs_cmd()
    if not cmd:
        raise RuntimeError('Demucs is not installed for the system Python (pip install demucs).')
    with tempfile.TemporaryDirectory(prefix='sb-demucs-') as td:
        wavs = []
        for k, (src, _) in enumerate(pairs):
            wav = Path(td) / f'c{k:03d}.wav'
            paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(src), '-vn', '-ac', '2', '-ar', '44100', str(wav)], check=True, capture_output=True, creationflags=NO_WINDOW)
            wavs.append(wav)
        if progress:
            progress(f'Removing the background music (Demucs, {len(pairs)} clip{"s" if len(pairs) > 1 else ""} in one run)')
        r = subprocess.run([*cmd, '--two-stems=vocals', '-o', td, *map(str, wavs)], capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode:
            raise RuntimeError(f'Demucs failed: {(r.stderr or r.stdout)[-300:]}')
        for (src, out), wav in zip(pairs, wavs):
            vocals = next(Path(td).rglob(f'{wav.stem}/vocals.wav'), None)
            if not vocals:
                raise RuntimeError(f'Demucs wrote no vocals.wav for {Path(src).name}')
            out = Path(out)
            out.parent.mkdir(parents=True, exist_ok=True)
            part = Path(str(out) + '.part.mp4')
            paths_run([tool('ffmpeg'), '-y', '-v', 'error', '-i', str(src), '-i', str(vocals), '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-shortest', str(part)],
                      check=True, capture_output=True, creationflags=NO_WINDOW)
            part.replace(out)


def blur_image(path):
    """Faces and phone numbers in one still, in place."""
    import cv2
    frame = cv2.imread(str(path))
    if frame is None:
        return False
    h, w = frame.shape[:2]
    aw = FACE_W
    ah = int(round(aw * h / w / 2)) * 2
    _pixelate(frame, face_boxes(_detector(aw, ah), frame, aw, ah), FACE_PAD)
    _pixelate(frame, number_boxes(frame), 0.15)
    cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return True
