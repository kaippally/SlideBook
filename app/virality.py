"""How much a source video is worth reacting to (Nishad, 2026-12-03: Analyse → Virality → Debunk). One Gemini call on the
transcript, made right after transcription; nothing else is spent until the operator presses Debunk. The audience the
video already found weighs in too (Nishad, 2026-12-03): its views, comments, likes and age, read from the page without
downloading, make a `reach` 0-100, and `score` = CONTENT_W of the transcript's score + REACH_W of the reach. Saved on the
record as setting `virality:<recordId>`. The shape extends shorts._clean_virality."""
import math
import time
from datetime import date

import db
import shorts

MAX_CHARS = 180_000
SIX_MIN = 360   # a full video runs 6–15 minutes (2026-12-04); less is a Short
CONTENT_W, REACH_W = 0.65, 0.35


def audience(url):
    """{views, comments, likes, days, subscribers} from the video's page (no download), or None when it cannot be read."""
    import yt_dlp
    from analysis import YTDLP_JS
    try:
        with yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'skip_download': True, 'noplaylist': True, **YTDLP_JS}) as y:
            info = y.extract_info(url, download=False)
    except Exception:
        return None
    up = str(info.get('upload_date') or '')
    days = (date.today() - date(int(up[:4]), int(up[4:6]), int(up[6:8]))).days if len(up) == 8 and up.isdigit() else None
    a = {'views': info.get('view_count'), 'comments': info.get('comment_count'), 'likes': info.get('like_count'),
         'days': max(1, days) if days is not None else None, 'subscribers': info.get('channel_follower_count')}
    return a if a['views'] is not None else None


def reach(a):
    """0-100 from the audience: how many watched (a thousand views is nothing, a million full marks), how many cared enough
    to comment (ten → ten thousand), and how fast it spread (a hundred → a hundred thousand views a day). Logarithmic
    between the two, so each tenfold step counts the same."""
    def part(n, floor, full):
        return max(0.0, min(1.0, math.log10(max(n or 0, floor) / floor) / math.log10(full / floor)))
    views, comments = a.get('views') or 0, a.get('comments') or 0
    pace = views / a['days'] if a.get('days') else views / 30
    return round(100 * (0.45 * part(views, 1_000, 1_000_000) + 0.30 * part(comments, 10, 10_000) + 0.25 * part(pace, 100, 100_000)))


def _audience_line(a):
    if not a:
        return ''
    bits = [f'{a["views"]:,} views']
    for k, label in (('comments', 'comments'), ('likes', 'likes'), ('subscribers', 'channel subscribers')):
        if a.get(k) is not None:
            bits.append(f'{a[k]:,} {label}')
    if a.get('days'):
        bits.append(f'published {a["days"]} days ago')
    return 'Audience so far: ' + ', '.join(bits) + '. A video many people already watch and argue about is worth more.\n'

PROMPT = '''You judge whether a video is worth a debunk/reaction video (six to fifteen minutes) on "Kaipps Cafe", a rationalist, science-first
YouTube channel in Kerala that takes apart pseudoscience, religious apologetics, quackery and misinformation with open
sharp, sarcastic criticism of the claims (never abuse). Read the transcript (times are [HH:MM:SS]) and score the potential of a reaction video made from
it — not the quality of the original.

Score each 0-10: "hook" (is there a moment that grabs a viewer in the first seconds), "emotion" (outrage, absurdity,
laughter it can provoke), "clarity" (are the claims clear enough to refute on camera), "shareability" (would people send
the reaction to others), "novelty" (is this not already debunked to death). "score" is the overall 0-100.

"moments": the statements most worth debunking, strongest first, at most 8 — each with "t" (the [HH:MM:SS] where it is
said, from the transcript), "quote" (the words as said, in their own language, at most 30 words) and "why" (one line:
what is wrong with it and why an audience would care). Skip intros, promos, ads and "coming up" montages.
"enough": true when there is material for a reaction of at least six minutes (several distinct refutable claims).
"why": two or three sentences, the case for or against making the video. "tips": one or two lines on the angle to take.
"hooks": up to three short opening lines for the reaction, in English.
Write every field in English except "quote".
Respond ONLY with JSON {"score":0,"hook":0,"emotion":0,"clarity":0,"shareability":0,"novelty":0,"why":"","tips":"",
"hooks":[],"enough":true,"moments":[{"t":"00:00:00","quote":"","why":""}]}'''


def get(rec_id):
    return db.get_setting(f'virality:{int(rec_id)}')


def score(rec):
    """Score a record (full, with lines), save it and return it."""
    import reasoning
    text = reasoning.record_text(rec)[:MAX_CHARS]
    a = audience(rec.get('url') or '') if rec.get('url') else None
    head = (f'Title: {rec.get("title") or ""}\nLink: {rec.get("url") or ""}\nLength: {round((rec.get("duration") or 0) / 60)} min\n'
            + _audience_line(a) + '\n')
    raw = shorts._ask(PROMPT + '\n\n' + head + 'TRANSCRIPT:\n' + text, 0.2)
    out = shorts._clean_virality(raw)
    out['content'] = out['score']
    if a:
        out.update(audience=a, reach=reach(a), score=round(CONTENT_W * out['content'] + REACH_W * reach(a)))
    moments = []
    for m in (raw.get('moments') if isinstance(raw, dict) else None) or []:
        if isinstance(m, dict) and m.get('quote'):
            moments.append({'t': str(m.get('t') or '')[:12], 'quote': str(m['quote'])[:300], 'why': str(m.get('why') or '')[:300]})
    out.update(moments=moments[:8], enough=bool(raw.get('enough')) and (rec.get('duration') or 0) >= 120,
               short=(rec.get('duration') or 0) < SIX_MIN, at=time.time(), recordId=rec['id'])
    db.set_setting(f'virality:{rec["id"]}', out)
    return out
