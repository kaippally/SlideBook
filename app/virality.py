"""How much a source video is worth reacting to, from its transcript alone (Nishad, 2026-12-03: Analyse → Virality →
Debunk). One Gemini call, made right after transcription; nothing else is spent until the operator presses Debunk.
Saved on the record as setting `virality:<recordId>`. The shape extends shorts._clean_virality."""
import time

import db
import shorts

MAX_CHARS = 180_000
TEN_MIN = 600

PROMPT = '''You judge whether a video is worth a ten-minute debunk/reaction video on "Kaipps Cafe", a rationalist, science-first
YouTube channel in Kerala that takes apart pseudoscience, religious apologetics, quackery and misinformation with open
contempt for the claims. Read the transcript (times are [HH:MM:SS]) and score the potential of a reaction video made from
it — not the quality of the original.

Score each 0-10: "hook" (is there a moment that grabs a viewer in the first seconds), "emotion" (outrage, absurdity,
laughter it can provoke), "clarity" (are the claims clear enough to refute on camera), "shareability" (would people send
the reaction to others), "novelty" (is this not already debunked to death). "score" is the overall 0-100.

"moments": the statements most worth debunking, strongest first, at most 8 — each with "t" (the [HH:MM:SS] where it is
said, from the transcript), "quote" (the words as said, in their own language, at most 30 words) and "why" (one line:
what is wrong with it and why an audience would care). Skip intros, promos, ads and "coming up" montages.
"enough": true when there is material for a reaction of at least ten minutes (several distinct refutable claims).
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
    head = f'Title: {rec.get("title") or ""}\nLink: {rec.get("url") or ""}\nLength: {round((rec.get("duration") or 0) / 60)} min\n\n'
    raw = shorts._ask(PROMPT + '\n\n' + head + 'TRANSCRIPT:\n' + text, 0.2)
    out = shorts._clean_virality(raw)
    moments = []
    for m in (raw.get('moments') if isinstance(raw, dict) else None) or []:
        if isinstance(m, dict) and m.get('quote'):
            moments.append({'t': str(m.get('t') or '')[:12], 'quote': str(m['quote'])[:300], 'why': str(m.get('why') or '')[:300]})
    out.update(moments=moments[:8], enough=bool(raw.get('enough')) and (rec.get('duration') or 0) >= 120,
               short=(rec.get('duration') or 0) < TEN_MIN, at=time.time(), recordId=rec['id'])
    db.set_setting(f'virality:{rec["id"]}', out)
    return out
