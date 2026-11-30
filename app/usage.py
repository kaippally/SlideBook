"""Nishad's usage dictionary (BUG-2036): words he does not use and the words he uses instead — "സങ്കീർണതകളും" → "complications"
for medical complications. Two teeth: every prompt that writes Malayalam (Claude's reports, Gemini's scripts, titles and
descriptions) carries the list, and `apply()` replaces an exact match in what came back, so a slip is still corrected.
Rows live in the `usage` setting: [{avoid, use, note}]."""
import re

import db

_WORD = r'(?<![\wഀ-ൿ])%s(?![\wഀ-ൿ])'


def rows():
    out = []
    for r in db.get_setting('usage') or []:
        if isinstance(r, dict) and str(r.get('avoid') or '').strip() and str(r.get('use') or '').strip():
            out.append({'avoid': ' '.join(str(r['avoid']).split()), 'use': ' '.join(str(r['use']).split()), 'note': ' '.join(str(r.get('note') or '').split())})
    return out


def prompt_block():
    """The dictionary as a prompt paragraph, '' when empty."""
    rs = rows()
    if not rs:
        return ''
    lines = '\n'.join(f'- never "{r["avoid"]}" — write "{r["use"]}"' + (f' ({r["note"]})' if r['note'] else '') for r in rs)
    return ('\n\nUSAGE — the channel\'s own words (Nishad\'s dictionary). These replacements are binding in every sentence you write, '
            'in every inflected form (add a Malayalam ending to the given word with a hyphen when the sentence needs one: '
            '"complications-ഉം", "complications-നെ"):\n' + lines)


def apply(text):
    """An exact word of the avoid column replaced by the use column, whole words only; the text otherwise untouched."""
    rs = rows()
    if not rs or not text:
        return text
    for r in sorted(rs, key=lambda r: -len(r['avoid'])):
        text = re.sub(_WORD % re.escape(r['avoid']), r['use'], text)
    return text


def apply_report(rep):
    """Claude's report with the dictionary applied to every text field (title, subtitle, summary, intro, headline, text, conclusion)."""
    if not rows() or not isinstance(rep, dict):
        return rep
    for k in ('title', 'subtitle', 'conclusion'):
        if isinstance(rep.get(k), str):
            rep[k] = apply(rep[k])
    if isinstance(rep.get('summary'), list):
        rep['summary'] = [apply(x) if isinstance(x, str) else x for x in rep['summary']]
    for s in rep.get('sections') or []:
        for k in ('heading', 'intro'):
            if isinstance(s.get(k), str):
                s[k] = apply(s[k])
        for it in s.get('items') or []:
            for k in ('headline', 'text'):
                if isinstance(it.get(k), str):
                    it[k] = apply(it[k])
    return rep
