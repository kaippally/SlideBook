"""Keeps the person speaking in the middle of a vertical crop. The clip is sampled a few times a second, every face
is found (YuNet), faces are joined into tracks across samples, and the track whose mouth moves most is the speaker.
The speaker's centre is smoothed into a path of keyframes the render turns into a moving crop."""
import logging
import subprocess

from paths import MODELS, tool, run as paths_run

log = logging.getLogger('slidebook.facetrack')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FPS = 4
SW = 640                 # analysis width
MODEL = MODELS / 'face_detection_yunet_2023mar.onnx'


def _frames(src, start, dur, vw, vh):
    sh = int(round(SW * vh / vw / 2)) * 2
    p = paths_run([tool('ffmpeg'), '-v', 'error', '-ss', f'{start:.3f}', '-t', f'{dur:.3f}', '-i', str(src),
                        '-vf', f'fps={FPS},scale={SW}:{sh}', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'],
                       capture_output=True, check=True, creationflags=NO_WINDOW)
    import numpy as np
    n = len(p.stdout) // (SW * sh * 3)
    return np.frombuffer(p.stdout[:n * SW * sh * 3], dtype=np.uint8).reshape(n, sh, SW, 3), sh


def _mouth(gray, box):
    import cv2
    x, y, w, h = box
    x0, x1 = max(0, int(x + w * 0.2)), min(gray.shape[1], int(x + w * 0.8))
    y0, y1 = max(0, int(y + h * 0.62)), min(gray.shape[0], int(y + h * 1.0))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return cv2.resize(gray[y0:y1, x0:x1], (32, 16)).astype('float32')


def faces(src, t, vw, vh, jpg):
    """Every face in the frame at `t` as {x, y, w, h} fractions of the frame; the frame itself is written to `jpg`."""
    import cv2
    frames, sh = _frames(src, t, 1 / FPS, vw, vh)
    if not len(frames):
        return []
    cv2.imwrite(str(jpg), frames[0], [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not MODEL.exists():
        return []
    _, found = cv2.FaceDetectorYN.create(str(MODEL), '', (SW, sh), 0.6, 0.3, 50).detect(frames[0])
    return [{'x': round(float(f[0]) / SW, 4), 'y': round(float(f[1]) / sh, 4), 'w': round(float(f[2]) / SW, 4), 'h': round(float(f[3]) / sh, 4)}
            for f in (found if found is not None else []) if f[3] >= sh * 0.08]


def _follow(tracks, n, pins):
    """The operator's choice instead of the mouth-motion guess: from each pin's time on, the face it was put on is
    followed. When that face is lost, a face that turns up where it was takes over; until one does, the crop holds."""
    def nearest(i, x, y):
        best, bd = None, 0.2
        for t in tracks:
            for k in range(i - FPS, i + FPS + 1):
                if k in t['pts']:
                    d = abs(t['pts'][k][0] - x) + abs(t['pts'][k][1] - y) + abs(k - i) * 0.02
                    if d < bd:
                        best, bd = t, d
        return best
    state = [{'track': nearest(i, x, y), 'pos': (x, y)} for i, x, y in pins]
    out = []
    for i in range(n):
        st = state[max((k for k, p in enumerate(pins) if p[0] <= i), default=0)]
        t = st['track']
        if not (t and i in t['pts']):
            here = [c for c in tracks if i in c['pts'] and abs(c['pts'][i][0] - st['pos'][0]) < 0.12 and abs(c['pts'][i][1] - st['pos'][1]) < 0.2]
            t = st['track'] = min(here, key=lambda c: abs(c['pts'][i][0] - st['pos'][0]), default=t)
        if t and i in t['pts']:
            st['pos'] = t['pts'][i][:2]
        out.append((i / FPS, *st['pos']))
    return out


def track(src, start, dur, vw, vh, pins=None, seat=None):
    """→ [(t, cx, cy)] with cx, cy as fractions of the frame, t from the clip's start; [] when no face is seen.
    `pins`: [(t, x, y)] from the clip's start — follow the face at (x, y) from t on, whoever is talking.
    `seat`: where the wanted speaker sits (x, a fraction of the frame) in shots that show two or more people. With it,
    a shot of one face frames that face, and a shot of several frames the face nearest the seat: the listener is never
    framed because their mouth moved (the mouth-motion guess framed the host while the guest talked)."""
    import cv2
    import numpy as np
    if not MODEL.exists():
        log.warning('face model missing: %s', MODEL)
        return []
    frames, sh = _frames(src, start, dur, vw, vh)
    if not len(frames):
        return []
    det = cv2.FaceDetectorYN.create(str(MODEL), '', (SW, sh), 0.6, 0.3, 50)
    tracks = []   # {pts: {i: (cx, cy, h)}, motion: {i: m}, last: (cx, cy), lastI, mouth}
    for i, fr in enumerate(frames):
        _, faces = det.detect(fr)
        gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        for f in (faces if faces is not None else []):
            x, y, w, h = (float(v) for v in f[:4])
            if h < sh * 0.08:
                continue
            cx, cy = x + w / 2, y + h / 2
            best = min(tracks, key=lambda t: abs(t['last'][0] - cx) + abs(t['last'][1] - cy), default=None)
            if best is None or best['lastI'] == i or abs(best['last'][0] - cx) > SW * 0.12 or i - best['lastI'] > FPS * 3:
                best = {'pts': {}, 'motion': {}, 'last': (cx, cy), 'lastI': -99, 'mouth': None}
                tracks.append(best)
            m = _mouth(gray, (x, y, w, h))
            if m is not None and best['mouth'] is not None and best['lastI'] == i - 1:
                best['motion'][i] = float(np.mean(np.abs(m - best['mouth'])))
            best.update(last=(cx, cy), lastI=i, mouth=m)
            best['pts'][i] = (cx / SW, cy / sh, h / sh)
    if pins:
        return smooth(_follow(tracks, len(frames), sorted((int(round(t * FPS)), x, y) for t, x, y in pins)))
    # A face seen for a second counts: a 3 s close-up in a 45 s clip is a real shot, not noise.
    tracks = [t for t in tracks if len(t['pts']) >= max(2, FPS)]
    if not tracks:
        return []
    if seat is not None:
        # One face on screen: that face (a close-up). Two or more: the one in the speaker's seat.
        # The other seat: where the second face sits in shots of two. A lone face found right there is the listener (the
        # detector missed the speaker for a moment), so the crop holds; a close-up of the speaker is elsewhere.
        others = sorted(t['pts'][i][0] for i in range(len(frames)) for t in tracks
                        if i in t['pts'] and sum(1 for u in tracks if i in u['pts']) >= 2 and abs(t['pts'][i][0] - seat) > 0.2)
        other = others[len(others) // 2] if others else None
        out = []
        for i in range(len(frames)):
            here = [t for t in tracks if i in t['pts']]
            if len(here) == 1 and other is not None and abs(here[0]['pts'][i][0] - other) < 0.1:
                here = []
            if not here:
                if out:
                    out.append((i / FPS, out[-1][1], out[-1][2]))
                continue
            pick = here[0] if len(here) == 1 else min(here, key=lambda t: abs(t['pts'][i][0] - seat))
            out.append((i / FPS, *pick['pts'][i][:2]))
        if out:
            first = out[0]
            out = [(k / FPS, first[1], first[2]) for k in range(int(first[0] * FPS))] + out
            return smooth(out)
    win = FPS  # 1 s of motion decides who is talking

    def activity(t, i):
        ms = [t['motion'][k] for k in range(i - win, i + win + 1) if k in t['motion']]
        return sum(ms) / len(ms) if ms else -1.0

    cur, held, out = None, 0, []
    for i in range(len(frames)):
        here = [t for t in tracks if i in t['pts']]
        if not here:
            if out:
                out.append((i / FPS, out[-1][1], out[-1][2]))
            continue
        if len(here) == 1:
            pick = here[0]
        else:
            pick = max(here, key=lambda t: activity(t, i) + t['pts'][i][2] * 0.5)
        if cur is None or cur not in here:
            cur, held = pick, 0
        elif pick is not cur:
            # Switch only when the other face has clearly been talking for a while: no ping-pong on a cough.
            held = held + 1 if activity(pick, i) > activity(cur, i) * 1.3 else 0
            if held >= FPS * 1.5:
                cur, held = pick, 0
        else:
            held = 0
        cx, cy, _ = cur['pts'][i]
        out.append((i / FPS, cx, cy))
    if not out:
        return []
    first = out[0]
    out = [(t, first[1], first[2]) for t in [k / FPS for k in range(int(first[0] * FPS))]] + out
    return smooth(out)


# Raise when the way a track is made changes: report shorts recompute a cached track of another version.
TRACK_V = 4


def smooth(pts, window=0.5, dead=0.05, settle=0.75):
    """A centred running median (it drops detection jitter but keeps a jump a jump: the source's own camera cuts move
    the face in one frame, and an average turned that into a two-second slide), then a dead zone: the framing holds
    and only moves once the face has stayed off it for `settle` seconds, so a nod or a gesture never moves it."""
    n = max(1, int(window * FPS))
    med = []
    for i in range(len(pts)):
        seg = pts[max(0, i - n): i + n + 1]
        xs, ys = sorted(p[1] for p in seg), sorted(p[2] for p in seg)
        med.append((pts[i][0], xs[len(xs) // 2], ys[len(ys) // 2]))
    out, hold, away = [], None, 0
    for t, x, y in med:
        if hold is None:
            hold = x
        away = away + 1 if abs(x - hold) > dead else 0
        if away >= settle * FPS:
            hold, away = x, 0
        out.append((round(t, 3), round(hold, 4), round(y, 4)))
    return out


def shots(path, vw, cw, move=0.12, hold=0.5, min_len=1.2, give_up=3.0):
    """The crop as held shots, cut and never panned: [(t0, left)]. A shot holds its framing while the face stays within
    `move` of the crop width. Once the face has left it, the cut waits until the face has settled again (its last `hold`
    seconds all within `move` of each other; or `give_up` seconds have passed) and frames that settled spot. The cut is
    placed where the face first left, so the new shot does not start on the face sliding out. A shot lasts at least `min_len`."""
    def left(cx):
        return round(max(0.0, min(vw - cw, cx * vw - cw / 2)), 1)

    pts = [(t, left(x)) for t, x, _ in path]
    head = sorted(l for t, l in pts if t < pts[0][0] + 1.0)
    out = [(pts[0][0], head[len(head) // 2])]
    away = None
    for j, (t, l) in enumerate(pts):
        if abs(l - out[-1][1]) <= move * cw:
            away = None
            continue
        if away is None:
            away = j
        recent = [x for tt, x in pts[:j + 1] if tt >= t - hold]
        settled = max(recent) - min(recent) <= move * cw
        if t - pts[away][0] >= hold and (settled or t - pts[away][0] >= give_up):
            frame = sorted(recent)[len(recent) // 2]
            out.append((max(pts[away][0], out[-1][0] + min_len), frame))
            away = None
    return out


def crop_x_expr(path, vw, cw, cap=60):
    """The crop's left edge over time as one flat ffmpeg expression of held shots, with hard cuts between them."""
    if not path:
        return str(int((vw - cw) / 2))
    move = 0.12
    while True:
        cuts = shots(path, vw, cw, move)
        if len(cuts) <= cap:
            break
        move *= 1.5          # ffmpeg's parser gives up near 90 terms
    if len(cuts) == 1:
        return f'{cuts[0][1]:.1f}'
    terms = [f'gte(t,{t0:.3f})*lt(t,{t1:.3f})*{l:.1f}' for (t0, l), (t1, _) in zip(cuts, cuts[1:])]
    terms.append(f'gte(t,{cuts[-1][0]:.3f})*{cuts[-1][1]:.1f}')
    return f'min({vw - cw:.1f},{"+".join(terms)})'


def left_at(path, t, vw, cw):
    if not path:
        return (vw - cw) / 2
    p = min(path, key=lambda q: abs(q[0] - t))
    return max(0.0, min(vw - cw, p[1] * vw - cw / 2))


def image_faces(path):
    """How many faces a still picture shows (YuNet, same thresholds as the clips). A reference photo with none — a frame
    of a bowl, or one whose faces were pixelated for privacy — cannot give the image model a person to draw (BUG-2050)."""
    import cv2
    im = cv2.imread(str(path))
    if im is None or not MODEL.exists():
        return 0
    h, w = im.shape[:2]
    sh = max(1, round(h * SW / w))
    im = cv2.resize(im, (SW, sh))
    _, found = cv2.FaceDetectorYN.create(str(MODEL), '', (SW, sh), 0.6, 0.3, 50).detect(im)
    return sum(1 for f in (found if found is not None else []) if f[3] >= sh * 0.08)
