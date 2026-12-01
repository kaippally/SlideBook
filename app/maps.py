"""Schematic maps for the narration cards (BUG-2090): the countries a point names are found in its text, and each one
gets a short clip — the region of all of them, zooming into the one being said, filled and labelled — laid over the
card at the moment it is spoken (as the species pictures are).

Map data: Natural Earth admin-0 countries, 1:50m (public domain, naturalearthdata.com), in geo/. Drawn with Pillow on a
Web-Mercator projection — no other library."""
import hashlib
import json
import math
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from paths import FONTS, MEDIA, tool

GEO = Path(__file__).resolve().parent.parent / 'geo' / 'countries-50m.geojson'
OUT = MEDIA / 'maps'
W, H = 1080, 1920          # the clip fills the card (Nishad, 2026-12-01)
SS = 1.5                   # drawn this much larger and scaled down: smooth edges
FPS = 30
MOVE = 0.9                 # seconds the camera takes to fly to a country (less when the next name follows sooner)
NO_WINDOW = 0x08000000

OCEAN, LAND, EDGE, CONTEXT, TARGET, TARGET_EDGE = (11, 22, 38), (44, 54, 68), (82, 96, 116), (62, 80, 108), (255, 210, 31), (255, 255, 255)

# Names written in Malayalam, and short English forms the data does not carry. Lower-case keys.
EXTRA = {
    'ഇന്ത്യ': 'IND', 'പാകിസ്ഥാൻ': 'PAK', 'ചൈന': 'CHN', 'അമേരിക്ക': 'USA', 'റഷ്യ': 'RUS', 'ജപ്പാൻ': 'JPN', 'ഇസ്രായേൽ': 'ISR',
    'ഇറാൻ': 'IRN', 'സൗദി': 'SAU', 'ബ്രിട്ടൻ': 'GBR', 'ഇംഗ്ലണ്ട്': 'GBR', 'ജർമ്മനി': 'DEU', 'ജർമനി': 'DEU', 'ഫ്രാൻസ്': 'FRA',
    'ഉക്രെയ്ൻ': 'UKR', 'യുക്രൈൻ': 'UKR', 'ശ്രീലങ്ക': 'LKA', 'ബംഗ്ലാദേശ്': 'BGD', 'നേപ്പാൾ': 'NPL', 'അഫ്ഗാനിസ്ഥാൻ': 'AFG',
    'ഇറാഖ്': 'IRQ', 'ഈജിപ്ത്': 'EGY', 'ഖത്തർ': 'QAT', 'കുവൈറ്റ്': 'KWT', 'ഒമാൻ': 'OMN', 'തുർക്കി': 'TUR', 'ഇറ്റലി': 'ITA',
    'സ്പെയിൻ': 'ESP', 'കാനഡ': 'CAN', 'ഓസ്ട്രേലിയ': 'AUS', 'ബ്രസീൽ': 'BRA', 'യുഎഇ': 'ARE', 'ഇന്തോനേഷ്യ': 'IDN', 'മലേഷ്യ': 'MYS',
    'america': 'USA', 'britain': 'GBR', 'england': 'GBR', 'russia': 'RUS', 'czech': 'CZE', 'holland': 'NLD', 'burma': 'MMR',
    'persia': 'IRN', 'turkey': 'TUR', 'türkiye': 'TUR', 'ivory coast': 'CIV', 'east timor': 'TLS', 'macedonia': 'MKD',
}
ACRONYMS = {'USA': 'USA', 'UK': 'GBR', 'UAE': 'ARE', 'USSR': 'RUS'}   # matched case-sensitive, whole word


@lru_cache(maxsize=1)
def countries():
    """{iso: {'name', 'polys': [[(x, y)…]…] in Mercator, 'box': (x0, y0, x1, y1)}} and the name → iso table."""
    data = json.loads(GEO.read_text(encoding='utf-8'))
    out, names = {}, {}
    for f in data['features']:
        p = f['properties']
        iso = p.get('ADM0_A3') or p.get('ISO_A3')
        g = f.get('geometry') or {}
        rings = [poly[0] for poly in (g['coordinates'] if g.get('type') == 'MultiPolygon' else [g.get('coordinates') or []]) if poly]
        polys = [[_merc(lon, lat) for lon, lat in ring] for ring in rings]
        if not polys:
            continue
        out[iso] = {'name': p.get('NAME_LONG') or p.get('NAME') or iso, 'polys': polys, 'box': _main_box(polys)}
        for k in ('NAME', 'NAME_LONG', 'NAME_EN', 'ADMIN', 'FORMAL_EN', 'NAME_SORT'):
            v = (p.get(k) or '').strip().lower()
            if len(v) >= 4:
                names.setdefault(v, iso)
    for k, iso in EXTRA.items():
        names.setdefault(k, iso)
    return out, names


def _merc(lon, lat):
    lat = max(-84.0, min(84.0, lat))
    return lon, math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def _area(ring):
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]))) / 2


def _main_box(polys):
    """The box of the parts that matter: islands and overseas pieces under a quarter of the largest are left out, so
    France is France and Russia does not span the dateline."""
    big = max(_area(r) for r in polys)
    pts = [pt for r in polys if _area(r) >= big * 0.25 for pt in r]
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    return min(xs), min(ys), max(xs), max(ys)


def detect(text):
    """The countries named in `text`, in the order they first appear: [{'iso', 'name', 'word'}] — `word` is the text
    as written, for finding when it is spoken."""
    data, names = countries()
    hits = {}
    low = text.lower()
    for name, iso in names.items():
        if re.search(r'[a-z]', name):
            m = re.search(rf'(?<![\w]){re.escape(name)}(?![a-z])', low)
        else:   # Malayalam: a case ending is glued on (ഇന്ത്യയിൽ), so the name only has to start a word
            m = re.search(rf'(?<![ഀ-ൿ]){re.escape(name)}', low)
        if m and iso in data and (iso not in hits or m.start() < hits[iso][0]):
            hits[iso] = (m.start(), text[m.start():m.end()])
    for ac, iso in ACRONYMS.items():
        m = re.search(rf'\b{ac}\b', text)
        if m and iso in data and (iso not in hits or m.start() < hits[iso][0]):
            hits[iso] = (m.start(), ac)
    return [{'iso': iso, 'name': data[iso]['name'], 'word': w} for iso, (_, w) in sorted(hits.items(), key=lambda kv: kv[1][0])]


def _frame(box, pad, minspan):
    """A view of the frame's shape (tall) around `box`."""
    x0, y0, x1, y1 = box
    a = H / W
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = max(x1 - x0, (y1 - y0) / a, minspan) * (1 + pad)
    return cx - s / 2, cy - s * a / 2, cx + s / 2, cy + s * a / 2


def _font(size):
    f = FONTS / 'NotoSansMalayalam-Bold.ttf'
    return ImageFont.truetype(str(f), size) if f.exists() else ImageFont.load_default()


def _view_at(t, start, stops, views):
    """The camera at `t`: it sits on the region, and at each stop's time flies to that country (MOVE seconds, or less
    when the next name follows sooner), then holds. → (view box, index of the country arrived at or -1)."""
    cur, here = start, -1
    for i, (iso, at) in enumerate(stops):
        if t < at:
            break
        nxt = stops[i + 1][1] if i + 1 < len(stops) else at + 99
        move = max(0.25, min(MOVE, (nxt - at) * 0.8))
        e = min(1.0, (t - at) / move)
        e = e * e * (3 - 2 * e)
        frm = cur
        cur = tuple(a + (b - a) * e for a, b in zip(frm, views[i]))
        here = i if e >= 0.6 else here
        if e < 1.0:
            return cur, here
        cur = views[i]
    return cur, here


def tour(stops, context, dur):
    """One clip for a card (a full-frame .mov, cached): the region of the point's countries, flying to each country at the
    second it is SAID (`stops`: [(iso, seconds into the clip)…]) — filled, outlined and named — and holding on the last
    (Nishad, 2026-12-01: the zoom fires when the name is mentioned). → its path."""
    data, _ = countries()
    stops = [(iso, float(at)) for iso, at in stops if iso in data]
    ctx = [c for c in dict.fromkeys(list(context) + [i for i, _ in stops]) if c in data]
    key = json.dumps([[i, round(a, 2)] for i, a in stops] + sorted(ctx) + [round(dur, 2), W, H, 3])
    out = OUT / f'map-{hashlib.sha1(key.encode()).hexdigest()[:16]}.mov'
    if out.exists() or not stops:
        return out if stops else None
    OUT.mkdir(parents=True, exist_ok=True)
    boxes = [data[c]['box'] for c in ctx]
    start = _frame((min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)), 0.35, 12)
    views = [_frame(data[iso]['box'], 1.6, 5) for iso, _ in stops]   # each country with its neighbours around it
    work = OUT / f'work-{out.stem}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    SW, SH = round(W * SS), round(H * SS)
    font = _font(96)
    for k in range(max(1, round(dur * FPS))):
        t = k / FPS
        (vx0, vy0, vx1, vy1), here = _view_at(t, start, stops, views)
        target = stops[here][0] if here >= 0 else None
        sx, sy = SW / (vx1 - vx0), SH / (vy1 - vy0)
        im = Image.new('RGB', (SW, SH), OCEAN)
        dr = ImageDraw.Draw(im)
        for c, d in data.items():
            bx = d['box']
            seen = bx[0] < vx1 and bx[2] > vx0 and bx[1] < vy1 and bx[3] > vy0
            if not seen and not any(any(vx0 < x < vx1 and vy0 < y < vy1 for x, y in r[::max(1, len(r) // 12)]) for r in d['polys']):
                continue
            fill = TARGET if c == target else CONTEXT if c in ctx else LAND
            for r in d['polys']:
                pts = [((x - vx0) * sx, (vy1 - y) * sy) for x, y in r]
                if len(pts) > 2:
                    dr.polygon(pts, fill=fill, outline=TARGET_EDGE if c == target else EDGE)
        im = im.resize((W, H), Image.LANCZOS)
        if target:
            dr = ImageDraw.Draw(im)
            label = data[target]['name']
            w = dr.textlength(label, font=font)
            dr.rounded_rectangle(((W - w) / 2 - 28, H - 420, (W + w) / 2 + 28, H - 290), radius=20, fill=(0, 0, 0))
            dr.text(((W - w) / 2, H - 416), label, font=font, fill=(255, 255, 255))
        im.save(work / f'{k:04d}.png')
    subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-framerate', str(FPS), '-i', str(work / '%04d.png'),
                    '-c:v', 'png', '-pix_fmt', 'rgb24', str(out)], check=True, creationflags=NO_WINDOW)
    shutil.rmtree(work, ignore_errors=True)
    return out


def preview(mov):
    """A browser-playable copy of a tour (VP9 WebM — Chrome cannot play the render's PNG-in-MOV), for the
    Audio step's preview canvas (BUG-2091). Cached beside it. → its path."""
    out = Path(mov).with_suffix('.webm')
    if not out.exists():
        subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-i', str(mov), '-vf', 'scale=360:640', '-c:v', 'libvpx-vp9',
                        '-pix_fmt', 'yuv420p', '-b:v', '0', '-crf', '34', '-an', str(out)], check=True, creationflags=NO_WINDOW)
    return out
