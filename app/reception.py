"""How the audience of the ORIGINAL video — the one being considered for a reaction — took its idea, from that video's
YouTube comments. Never about SlideBook's own videos. Run from a button once the video is transcribed (Nishad, 2026-12-03)."""
import json
import re

import reasoning
from analysis import YTDLP_JS

MAX_THREADS = 100
MIN_COMMENTS = 30
YOUTUBE = re.compile(r'(youtube\.com|youtu\.be)/', re.I)

RULES = '''You read the comments under a YouTube video and judge how its audience received the idea the video argues.
You have not seen the video. Infer its central claim from the title, the description and what commenters respond to.
Classify each comment against that claim: agree, disagree, mixed, or off-topic (greetings, praise or abuse of the
speaker with no view on the idea, spam, side arguments between commenters). Praise of the speaker is not agreement with
the idea, and abuse of the speaker is not disagreement with it. A factual correction ("it was the 7th fleet, not the
6th") is its own item, not disagreement. Read Malayalam, Manglish and sarcasm in context; a comment you cannot place is
off-topic, not guessed. Weight by likes: a liked comment speaks for more people. Quote comments verbatim in their own
language. Write every other field in English. The audience under a channel chooses itself, so this measures how this
audience took the idea, never whether the idea is right — say so if the comments are mostly fans.'''

SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['idea', 'verdict', 'confidence', 'counts', 'weightedAgreePct', 'summary', 'forPoints',
                 'againstPoints', 'corrections', 'moments', 'caveats'],
    'properties': {
        'idea': {'type': 'string', 'description': 'The central claim of the video, one sentence.'},
        'verdict': {'type': 'string', 'enum': ['accepted', 'rejected', 'divided', 'unclear']},
        'confidence': {'type': 'string', 'enum': ['low', 'medium', 'high']},
        'counts': {'type': 'object', 'additionalProperties': False, 'required': ['agree', 'disagree', 'mixed', 'offTopic'],
                   'properties': {k: {'type': 'integer'} for k in ('agree', 'disagree', 'mixed', 'offTopic')}},
        'weightedAgreePct': {'type': 'integer', 'description': 'Like-weighted share of on-topic comments that agree, 0-100.'},
        'summary': {'type': 'string', 'description': 'Two or three sentences.'},
        'forPoints': {'type': 'array', 'items': {'$ref': '#/$defs/point'}},
        'againstPoints': {'type': 'array', 'items': {'$ref': '#/$defs/point'}},
        'corrections': {'type': 'array', 'items': {'type': 'string'},
                        'description': 'Factual errors in the video that commenters point out.'},
        'moments': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['t', 'note'],
                                               'properties': {'t': {'type': 'string'}, 'note': {'type': 'string'}}},
                    'description': 'Timestamps commenters cite, as h:mm:ss or m:ss, with what they say about them.'},
        'caveats': {'type': 'array', 'items': {'type': 'string'}},
    },
    '$defs': {'point': {'type': 'object', 'additionalProperties': False, 'required': ['point', 'quote', 'likes'],
                        'properties': {'point': {'type': 'string'}, 'quote': {'type': 'string'}, 'likes': {'type': 'integer'}}}},
}


def is_youtube(url):
    return bool(YOUTUBE.search(url or ''))


def fetch(url):
    import yt_dlp
    opts = {'quiet': True, 'no_warnings': True, 'skip_download': True, 'noplaylist': True, 'getcomments': True,
            'extractor_args': {'youtube': {'comment_sort': ['top'], 'max_comments': [str(MAX_THREADS * 2), str(MAX_THREADS), '3', '2']}},
            **YTDLP_JS}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    return {'title': info.get('title') or '', 'uploader': info.get('uploader') or '',
            'description': (info.get('description') or '')[:2000], 'views': info.get('view_count') or 0,
            'likes': info.get('like_count') or 0, 'total': info.get('comment_count') or 0,
            'comments': [{'id': c.get('id'), 'parent': c.get('parent') or 'root', 'text': (c.get('text') or '').strip(),
                          'likes': c.get('like_count') or 0, 'author': c.get('author') or '',
                          'uploader': bool(c.get('author_is_uploader'))} for c in info.get('comments') or []]}


def _listing(comments):
    out = []
    for c in comments:
        lead = '    ↳ ' if c['parent'] != 'root' else ''
        who = ' (channel)' if c['uploader'] else ''
        out.append(f"{lead}[{c['likes']} likes] {c['author']}{who}: {c['text'][:1500]}")
    return '\n'.join(out)


def assess(meta, vkey=''):
    n = len(meta['comments'])
    prompt = (f"Title: {meta['title']}\nChannel: {meta['uploader']}\nViews: {meta['views']}  Likes: {meta['likes']}  "
              f"Comments on YouTube: {meta['total']} (read here: {n}, top-sorted)\n\nDescription:\n{meta['description']}\n\n"
              f"Comments (replies indented):\n{_listing(meta['comments'])}")
    if n < MIN_COMMENTS:
        prompt += f'\n\nOnly {n} comments: confidence is low at most; say the sample is too small to measure reception.'
    out = reasoning.run(RULES, prompt, reasoning.ASK_MODEL, schema=SCHEMA, timeout=600,
                        book={'label': 'Comments on the original video', 'vkey': vkey})
    return {**out['data'], 'read': n, 'total': meta['total'], 'views': meta['views'], 'cost': out['cost'], 'model': out['model']}


def check(url, vkey=''):
    meta = fetch(url)
    if not meta['comments']:
        return {'verdict': 'unclear', 'confidence': 'low', 'read': 0, 'total': meta['total'],
                'summary': 'No comments to read (none yet, or comments are turned off).'}
    return assess(meta, vkey)


if __name__ == '__main__':
    import sys
    print(json.dumps(check(sys.argv[1]), ensure_ascii=False, indent=1))
