"""SlideBook learns from the operator's work (Nishad, 2026-12-04). The models are not retrained; what they are told is:

- the EDIT LOG: what the AI wrote and what he changed it to — scripts, tones, scene kinds, titles, descriptions, pictures,
  thumbnail prompts — coalesced per field while he keeps editing it;
- LEARNED RULES: after a video, one Claude call reads its edits and PROPOSES rules; only the ones he accepts are used, in
  every narration, translation, title and description prompt;
- GOOD EXAMPLES: points (or a whole video) he marks Good; their final text is shown as a worked example to the model
  writing the next video in the same language;
- PICTURE MEMORY: what he picked at which phrase, given as hints to the picture search.
Everything lives in settings (`lessons:*`)."""
import json
import re
import time

import db

LOG_MAX, PICS_MAX, GOLD_MAX = 800, 200, 60


def _get(key, default):
    v = db.get_setting(key)
    return default if v is None else v


# ── the edit log ─────────────────────────────────────────────────────────────

def log_edit(kind, before, after, vid=None, pid=None, iid=None, lang='', context=''):
    """One change the operator made. A second change to the same field before it is learned from keeps the first
    `before`, so a run of autosaves is one lesson."""
    before, after = str(before or '').strip()[:4000], str(after or '').strip()[:4000]
    if ' '.join(before.split()) == ' '.join(after.split()):
        return
    log = _get('lessons:log', [])
    key = (kind, vid, pid, iid)
    last = next((e for e in reversed(log) if (e['kind'], e.get('vid'), e.get('pid'), e.get('iid')) == key and not e.get('done')), None)
    if last:
        last.update(after=after, at=time.time())
    else:
        log.append({'kind': kind, 'vid': vid, 'pid': pid, 'iid': iid, 'lang': lang, 'before': before, 'after': after,
                    'context': str(context or '')[:600], 'at': time.time(), 'done': False})
    db.set_setting('lessons:log', log[-LOG_MAX:])


def pending(vid=None, pid=None):
    return [e for e in _get('lessons:log', []) if not e.get('done') and (vid is None or (e.get('vid') == vid and e.get('pid') == pid))]


# ── learned rules ────────────────────────────────────────────────────────────

def guidance():
    return _get('lessons:guidance', [])


def guidance_text():
    """The accepted rules, for a prompt; '' when there are none."""
    g = guidance()
    return ('\n\nTHE OPERATOR\'S LEARNED PREFERENCES — learned from his own edits, follow every one:\n'
            + '\n'.join(f'- {x["rule"]}' for x in g)) if g else ''


def proposals():
    return _get('lessons:proposals', [])


DISTIL = '''You help a video narration tool learn from its operator. Below are changes he made to what the AI wrote for one
video: each shows the kind of field, what the AI wrote (BEFORE) and what he changed it to (AFTER). Work out the GENERAL
preferences behind them — how narrations, titles, descriptions, tones, scene visuals and pictures should be made — that
would have saved him the edit. Leave out anything that only fits this one video (its names, topics, facts). Do not repeat a
rule already in the CURRENT RULES; where a new one contradicts a current one, propose the new wording and say it replaces it.
At most 6 rules, each one short imperative sentence, in English (quote Malayalam words where they matter), with "why": the
edit that shows it. Respond ONLY with JSON {"rules":[{"rule":"...","why":"..."}]} — an empty list when nothing general is shown.'''


def distil(vid, pid):
    """One Claude call over this video's unlearned edits → proposals waiting for the operator. The edits are marked learned."""
    import reasoning
    todo = pending(vid, pid)
    if not todo:
        raise ValueError('No edits on this video to learn from yet.')
    lines = []
    for n, e in enumerate(todo[-60:], 1):
        lines.append(f'EDIT {n} — {e["kind"]}{" · " + e["lang"] if e.get("lang") else ""}{" · " + e["context"] if e.get("context") else ""}\n'
                     f'BEFORE: {e["before"][:1500]}\nAFTER: {e["after"][:1500]}')
    cur = '\n'.join(f'- {x["rule"]}' for x in guidance()) or '(none)'
    r = reasoning.run(DISTIL, f'CURRENT RULES:\n{cur}\n\n' + '\n\n'.join(lines), reasoning.ASK_MODEL, effort='low', timeout=300,
                      book={'label': 'Learn from edits', 'vid': vid})
    m = re.search(r'\{.*\}', r.get('text') or '', re.S)
    try:
        got = json.loads(m.group(0)).get('rules') or [] if m else []
    except ValueError:
        got = []
    props = proposals()
    for x in got:
        if isinstance(x, dict) and str(x.get('rule') or '').strip():
            props.append({'id': f'{int(time.time() * 1000)}-{len(props)}', 'rule': ' '.join(str(x['rule']).split())[:300],
                          'why': ' '.join(str(x.get('why') or '').split())[:300], 'vid': vid, 'pid': pid, 'at': time.time()})
    db.set_setting('lessons:proposals', props)
    log = _get('lessons:log', [])
    for e in log:
        if not e.get('done') and e.get('vid') == vid and e.get('pid') == pid:
            e['done'] = True
    db.set_setting('lessons:log', log)
    return state(vid, pid)


def decide(pid_, accept, rule=None):
    """Accept (optionally reworded) or reject a proposal."""
    props = proposals()
    p = next((x for x in props if x['id'] == pid_), None)
    if not p:
        raise ValueError('That proposal is gone.')
    db.set_setting('lessons:proposals', [x for x in props if x['id'] != pid_])
    if accept:
        text = ' '.join(str(rule or p['rule']).split())[:300]
        db.set_setting('lessons:guidance', guidance() + [{'rule': text, 'why': p.get('why') or '', 'at': time.time()}])


def drop_rule(n):
    g = guidance()
    if 0 <= n < len(g):
        db.set_setting('lessons:guidance', g[:n] + g[n + 1:])


# ── good examples ────────────────────────────────────────────────────────────

def gold():
    return _get('lessons:gold', [])


def mark_good(vid, pid, iid, good, lang='', heading='', body='', tag='', title=''):
    """A point (or, with iid '', the video's title) marked Good keeps a copy of its final text as an example."""
    key = f'{vid}:{pid}:{iid}'
    g = [x for x in gold() if x['key'] != key]
    if good:
        g.append({'key': key, 'vid': vid, 'pid': pid, 'iid': iid, 'lang': lang, 'heading': heading, 'body': body[:3000],
                  'tag': tag, 'title': title, 'at': time.time()})
    db.set_setting('lessons:gold', g[-GOLD_MAX:])


def good_ids(vid, pid):
    return [x['iid'] for x in gold() if x['vid'] == vid and x['pid'] == pid]


def examples(lang, n=2, skip=None):
    """The newest Good points in this language as worked examples for a prompt; '' when there are none."""
    pts = [x for x in reversed(gold()) if x['iid'] and x.get('lang') == lang and x['key'] != skip][:n]
    if not pts:
        return ''
    return ('\n\nNARRATIONS THE OPERATOR MARKED GOOD — match their voice, tone and shape (not their topic or facts):\n'
            + '\n\n'.join(f'[{x.get("tag") or ""}] {x["heading"]}\n{x["body"][:1400]}' for x in pts))


def title_examples(lang, n=4):
    t = [x['title'] for x in reversed(gold()) if not x['iid'] and x.get('title') and x.get('lang') == lang][:n]
    return ('\n\nTITLES THE OPERATOR MARKED GOOD — match their style:\n' + '\n'.join(f'- {x}' for x in t)) if t else ''


# ── picture memory ───────────────────────────────────────────────────────────

def remember_pick(phrase, title, query=''):
    pics = _get('lessons:pics', [])
    pics.append({'phrase': ' '.join(str(phrase or '').split())[:160], 'title': str(title or '')[:120], 'query': str(query or '')[:120], 'at': time.time()})
    db.set_setting('lessons:pics', pics[-PICS_MAX:])


def pick_hints(n=12):
    pics = _get('lessons:pics', [])[-n:]
    return ('\n\nPICTURES THE OPERATOR PICKED BEFORE (what kind of picture he wants for a kind of phrase):\n'
            + '\n'.join(f'- at "{x["phrase"]}" he picked "{x["title"]}"' for x in pics)) if pics else ''


def state(vid=None, pid=None):
    return {'guidance': guidance(), 'proposals': proposals(), 'pending': len(pending(vid, pid)) if vid is not None else len(pending()),
            'good': good_ids(vid, pid) if vid is not None else [], 'videoGood': any(not x['iid'] for x in gold() if x['vid'] == vid and x['pid'] == pid),
            'goldCount': len(gold()), 'pictures': len(_get('lessons:pics', []))}
