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


# Places a Malayali names in Malayalam, never in English letters with a hyphened ending (Nishad, 2026-12-05: "Kerala-യിൽ
# അല്ല കേരളത്തിൽ ആണ് ശരി"): the bare name, the stem its endings join, and endings that change on that stem.
NATIVE = {'kerala': ('കേരളം', 'കേരളത്ത', {'ുടെ': 'ിന്റെ', 'ന്റെ': 'ിന്റെ', 'ക്ക്': 'ിന്', 'ന്': 'ിന്', 'ിനു': 'ിന്'}),
          'india': ('ഇന്ത്യ', 'ഇന്ത്യയ', {})}
_NATIVE_RE = re.compile(r'(?<![A-Za-z\wഀ-ൿ./@#])(%s)(?:-([ഀ-ൿ]+))?(?![A-Za-z\wഀ-ൿ-]|\.[A-Za-z])' % '|'.join(NATIVE), re.I)
_SIGNS = ''.join(chr(c) for c in range(0x0D3E, 0x0D4D))


def native(text):
    """Kerala-യിൽ → കേരളത്തിൽ, Kerala-യുടെ → കേരളത്തിന്റെ, India-യിൽ → ഇന്ത്യയിൽ, Kerala → കേരളം — Malayalam text only."""
    def one(m):
        bare, stem, fix = NATIVE[m.group(1).lower()]
        suf = m.group(2) or ''
        if not suf:
            # Inside an English phrase ("Make in India", "God's Own Country, Kerala") the name stays English.
            before, after = m.string[:m.start()].rstrip()[-1:], m.string[m.end():].lstrip()[:1]
            return m.group() if re.match(r"[A-Za-z',]", before or ' ') or re.match(r'[A-Za-z]', after or ' ') else bare
        for lead in ('ത്ത', 'യ', 'വ'):
            if suf.startswith(lead) and len(suf) > len(lead):
                suf = suf[len(lead):]
                break
        suf = fix.get(suf, suf)
        if suf[0] not in _SIGNS:
            suf = 'ി' + suf
        return stem + suf
    return _NATIVE_RE.sub(one, text or '') if text else text


# The Islamic prophet is "Muhammed", with no title or prefix (Nishad's standing rule, 2026-12-05): the titled forms in
# Malayalam and English, and the bare titles that stand for him, each with its case ending carried over.
_ML = r'[ഀ-ൿ‌‍]'
_PROPHET = [
    (re.compile(r'\s*(?:\((?:സ|സ\.അ|സ്വ|PBUH|pbuh|SAW|saw|s\.a\.w\.?)\)|ﷺ)'), lambda m: ''),
    (re.compile(r'(?:പ്രവാചകനായ\s+|പ്രവാചകൻ\s+)?മുഹമ്മദ്\s+നബി(യുടെ|യെ|ക്ക്|യോട്|യും|യിൽ|യാണ്)?(?!' + _ML + ')'),
     lambda m: 'Muhammed' + _NABI.get(m.group(1) or '', '')),
    (re.compile(r'(?:പ്രവാചകനായ|പ്രവാചകൻ)\s+മുഹമ്മദ(്|ിന്റെ|ിനെ|ിന്|ിനോട്|ും|ിൽ)(?!' + _ML + ')'),
     lambda m: 'Muhammed' + _MUH.get(m.group(1), '')),
    (re.compile(r'(?<!' + _ML + r')പ്രവാചക(ൻ|ന(?!്മാർ)' + _ML + r'*)'), lambda m: 'Muhammed' + ('' if m.group(1) == 'ൻ' else '-' + m.group(1))),
    (re.compile(r'(?<!' + _ML + r')നബി(യുടെ|യെ|ക്ക്|യോട്|യും|യിൽ|യാണ്)?(?!' + _ML + ')'), lambda m: 'Muhammed' + _NABI.get(m.group(1) or '', '')),
    (re.compile(r'\b(?:the\s+)?(?:Prophet|prophet)\s+(?:Muhammad|Muhammed|Mohammed|Mohammad)\b'), lambda m: 'Muhammed'),
    (re.compile(r'\b(?:Muhammad|Mohammed|Mohammad)\b(?!\s+[A-Z])'), lambda m: 'Muhammed'),
    (re.compile(r'\b[Tt]he Prophet\b'), lambda m: 'Muhammed'),
]
_NABI = {'യുടെ': '-ന്റെ', 'യെ': '-നെ', 'ക്ക്': '-ന്', 'യോട്': '-നോട്', 'യും': '-ഉം', 'യിൽ': '-ൽ', 'യാണ്': ' ആണ്'}
_MUH = {'്': '', 'ിന്റെ': '-ന്റെ', 'ിനെ': '-നെ', 'ിന്': '-ന്', 'ിനോട്': '-നോട്', 'ും': '-ഉം', 'ിൽ': '-ൽ'}
# A speaker's own words in quotes stay as spoken: "…", “…”, ‘…’ and '…' (an apostrophe inside a word is not a quote).
_QUOTE = re.compile(r'"[^"]*"|“[^”]*”|‘[^’]*’|(?<![A-Za-z])\'[^\'\n]{1,300}?\'(?![A-Za-z])')


def prophet(text):
    """പ്രവാചകൻ മുഹമ്മദ് / മുഹമ്മദ് നബി / പ്രവാചകന്റെ / നബിയുടെ / Prophet Muhammad / the Prophet → Muhammed (Muhammed-ന്റെ …),
    honorifics dropped — outside quotes only."""
    if not text:
        return text
    out, at = [], 0
    for m in list(_QUOTE.finditer(text)) + [None]:
        part = text[at:m.start() if m else len(text)]
        for rx, fn in _PROPHET:
            part = rx.sub(fn, part)
        out.append(part)
        if m:
            out.append(m.group())
            at = m.end()
    return ''.join(out)


def apply(text):
    """An exact word of the avoid column replaced by the use column, whole words only, the native place names
    (`native`) and Muhammed without titles (`prophet`); the text otherwise untouched."""
    text = prophet(native(text))
    rs = rows()
    if not rs or not text:
        return text
    for r in sorted(rs, key=lambda r: -len(r['avoid'])):
        text = re.sub(_WORD % re.escape(r['avoid']), r['use'], text)
    return text


def prophet_report(rep):
    """An English (or any non-Malayalam) report with only the Muhammed rule applied to its text fields."""
    return _walk_report(rep, prophet)


def _walk_report(rep, fn):
    if not isinstance(rep, dict):
        return rep
    for k in ('title', 'subtitle', 'conclusion'):
        if isinstance(rep.get(k), str):
            rep[k] = fn(rep[k])
    if isinstance(rep.get('summary'), list):
        rep['summary'] = [fn(x) if isinstance(x, str) else x for x in rep['summary']]
    for s in rep.get('sections') or []:
        for k in ('heading', 'intro'):
            if isinstance(s.get(k), str):
                s[k] = fn(s[k])
        for it in s.get('items') or []:
            for k in ('headline', 'text'):
                if isinstance(it.get(k), str):
                    it[k] = fn(it[k])
    return rep


def apply_report(rep):
    """Claude's report with the dictionary applied to every text field (title, subtitle, summary, intro, headline, text, conclusion)."""
    if not isinstance(rep, dict):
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
