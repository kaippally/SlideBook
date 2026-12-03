"""A Claude-written report as one HTML page, laid out for a phone: 420 px wide pages, large type flowing
page to page, every point with a colour tag, its speaker and a linked timestamp, and the video frames
Claude chose for context. The Reports tab shows this page and StudioMate's bot prints it to PDF — one
renderer, so the screen and the PDF never drift apart."""
import base64
import html
import re
import time

from paths import LOGO

# The verdict categories and their colours, in the order a tag is matched. The colour of each is a setting
# (`tagColors`, set from the upload wizard's Audio step, BUG-2060); these are the built-in ones. A tag that matches
# none is OTHER.
TAG_GROUPS = [
    ('DANGEROUS', 'Dangerous', r'DANGER|HARM', '#be123c'),
    ('FALSE', 'False / dodged / contradiction', r'FALSE|DODGE|CONTRADICT|WRONG|ERROR|OMISSION', '#dc2626'),
    ('MISLEADING', 'Misleading', r'MISLEAD', '#ea580c'),
    ('PARTLY', 'Partly true', r'PARTLY|PARTIAL|UNEVEN|WEAK', '#ca8a04'),
    ('FALLACY', 'Fallacy', r'FALLAC|BIAS', '#7c3aed'),
    ('TRUE', 'True / answered', r'TRUE|ANSWERED|STRONG|FAIR|RIGHT|CONCED', '#16a34a'),
    ('UNPROVEN', 'Unproven', r'UNPROVEN|UNFALSIF', '#64748b'),
]
OTHER_COLOR = '#0369a1'


def tag_colors():
    """[{key, label, color, default}] — every category with its colour now, OTHER last."""
    import db
    own = db.get_setting('tagColors') or {}
    rows = [(k, label, c) for k, label, _, c in TAG_GROUPS] + [('OTHER', 'Anything else', OTHER_COLOR)]
    return [{'key': k, 'label': label, 'color': own.get(k) or c, 'default': c} for k, label, c in rows]


def set_tag_colors(colors):
    import db
    keys = {r['key'] for r in tag_colors()}
    db.set_setting('tagColors', {k: v for k, v in (colors or {}).items() if k in keys and re.fullmatch(r'#[0-9A-Fa-f]{6}', str(v))})
    return tag_colors()
FACES = {'Regular': 400, 'SemiBold': 600, 'Bold': 700, 'ExtraBold': 800}


def _e(s):
    return html.escape(str(s or ''), quote=True)


def _secs(v):
    n = 0
    for part in str(v or '').split(':'):
        n = n * 60 + (int(part) if part.isdigit() else 0)
    return n


def _clock(sec):
    s = int(sec)
    return f'{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}' if s >= 3600 else f'{s // 60}:{s % 60:02d}'


def _color(tag):
    import db
    own = db.get_setting('tagColors') or {}
    key = next((k for k, _, pat, _ in TAG_GROUPS if re.search(pat, tag or '', re.I)), 'OTHER')
    return own.get(key) or next((c for k, _, _, c in TAG_GROUPS if k == key), OTHER_COLOR)


CSS = '''
@page { size: 420px 747px; margin: 26px 22px 34px }
* { box-sizing: border-box }
html, body { margin: 0; background: #fff; color: #0f172a; font-family: 'Noto Sans Malayalam', 'Segoe UI', sans-serif; font-size: 16px; line-height: 1.5; overflow-wrap: anywhere }
body.screen { max-width: 460px; margin: 0 auto; padding: 24px 20px 60px }
h1 { font-size: 25px; line-height: 1.2; margin: 0 0 6px; font-weight: 800 }
.sub { color: #475569; font-size: 15px; margin: 0 0 6px }
.src { font-size: 12px; color: #64748b; margin-bottom: 12px }
.src a { color: #0369a1 }
.cover { width: 100%; border-radius: 10px; margin: 0 0 14px; display: block }
.summary { background: #f1f5f9; border-radius: 10px; padding: 12px 14px; margin: 0 0 18px }
.summary p { margin: 0 0 8px } .summary p:last-child { margin: 0 }
h2 { font-size: 20px; margin: 22px 0 10px; padding-bottom: 4px; border-bottom: 3px solid #0f172a; break-after: avoid }
.intro { color: #334155; margin: 0 0 10px }
.item { border-left: 5px solid var(--c); padding: 2px 0 2px 12px; margin: 0 0 16px; break-inside: avoid }
.meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; font-size: 13px; margin-bottom: 3px }
.tag { background: var(--c); color: #fff; font-weight: 800; letter-spacing: .04em; padding: 1px 8px; border-radius: 999px; font-size: 12px }
.who { font-weight: 700; color: #334155 }
.time { font: 700 13px Consolas, monospace; color: #0369a1; text-decoration: none; border-bottom: 1.5px solid #0369a1 }
.headline { font-weight: 700; font-size: 17px; line-height: 1.3; margin-bottom: 3px }
.text { color: #1e293b }
.frame { width: 100%; border-radius: 8px; margin: 8px 0 2px; display: block }
.conclusion { margin-top: 22px; padding: 12px 14px; border-radius: 10px; background: #0f172a; color: #f8fafc; break-inside: avoid }
.conclusion b { display: block; margin-bottom: 4px; letter-spacing: .06em; font-size: 13px; color: #94a3b8 }
.ts { color: #0369a1; font-weight: 600; text-decoration: none; border-bottom: 1px solid currentColor; white-space: nowrap }
.conclusion .ts { color: #7dd3fc }
.brand { display: flex; gap: 12px; align-items: center; padding: 0 0 12px; margin: 0 0 14px; border-bottom: 1px solid #e2e8f0; break-inside: avoid }
.brand img { width: 62px; height: 62px; flex: none }
.brand b { display: block; font-size: 15px; color: #0f172a }
.brand span { display: block; font-size: 12px; color: #475569 }
.tally { break-inside: avoid }
.tally-who { margin: 0 0 12px; break-inside: avoid }
.tally-who > b { display: block; font-size: 16px; margin-bottom: 4px }
.tally-row { display: flex; flex-wrap: wrap; gap: 6px }
.chip { display: inline-flex; align-items: center; gap: 6px; border: 1.5px solid var(--c); border-radius: 999px; padding: 2px 10px 2px 3px; font-size: 13px }
.chip i { font-style: normal; font-weight: 800; color: #fff; background: var(--c); border-radius: 999px; min-width: 22px; text-align: center; padding: 0 6px }
.mkrow { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px }
.hear { display: inline-block; padding: 3px 10px; border-radius: 6px; border: 1.5px solid #0ea5e9; background: #fff; color: #0369a1; font: inherit; font-size: 12px; cursor: pointer }
.hear:disabled { opacity: .6; cursor: wait }
.edit { display: inline-block; padding: 3px 10px; border-radius: 6px; border: 1.5px solid #64748b; background: #fff; color: #334155; font: inherit; font-size: 12px; cursor: pointer }
.item.editing .headline, .item.editing .text { outline: 2px solid #f59e0b; outline-offset: 2px; border-radius: 4px; background: #fffbeb }
.editrow { display: flex; gap: 6px; margin-top: 6px } .editrow button { padding: 3px 10px; border-radius: 6px; font: inherit; font-size: 12px; cursor: pointer; border: 1.5px solid #64748b; background: #fff }
.editrow .save { border-color: #16a34a; color: #166534; font-weight: 600 }
.heard { margin-top: 4px } .heard audio { width: 100%; height: 30px } .heard .said { font-size: 11px; color: #64748b; margin-top: 2px }
.mksel { display: inline-flex; align-items: center; gap: 4px; font: 600 12px 'Segoe UI', sans-serif; color: #475569; cursor: pointer; padding: 3px 6px; border-radius: 6px; border: 1.5px solid #cbd5e1 }
.mksel:has(input:checked) { border-color: #d97706; background: #fffbeb; color: #92400e }
.item.picked { box-shadow: inset 4px 0 0 #d97706 }
.mks:disabled { opacity: .35; cursor: not-allowed }
.used { margin-top: 6px; padding: 4px 8px; border-radius: 6px; background: #fffbeb; border: 1px solid #f59e0b; color: #92400e; font: 600 12px 'Segoe UI', 'Noto Sans Malayalam', sans-serif }
body.screen { padding-bottom: 90px }
.mks { display: inline-block; padding: 3px 10px; border-radius: 6px; border: 1.5px solid #c026d3; background: #fff; color: #a21caf; font: 700 12px 'Segoe UI', sans-serif; cursor: pointer }
.mks:hover { background: #fdf4ff } .mks.busy { border-color: #0369a1; color: #0369a1 } .mks.done { border-color: #16a34a; color: #15803d }
.mks.failed { border-color: #dc2626; color: #b91c1c } .item.sel { background: #fdf4ff }
.disclaimer { font-size: 11px; line-height: 1.45; color: #475569; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 10px; margin: 0 0 16px; break-inside: avoid }
'''


INLINE_TIME = re.compile(r'(?<![\d:])(\d{1,2}:\d{2}:\d{2})(?![\d:])')


AUTHOR = "Kaipp's AI Repo"
OWNER = 'Nishad Kaippally (Kaipps Cafe)'
DISCLAIMER = ('This report was built with several private and public AI models. It is educational material: not for sale, '
              'and not to be reused or republished, including on any YouTube channel, without explicit permission.')


def _logo():
    try:
        return 'data:image/svg+xml;base64,' + base64.b64encode(LOGO.read_bytes()).decode()
    except OSError:
        return ''


# The final tally: counted by software from the slide book's cards, never written by the model.
TALLY_COLS = [('FALLACY', 'Fallacies', 'ഫാലസികൾ'), ('FALSE', 'False', 'തെറ്റ്'), ('MISLEADING', 'Misleading', 'തെറ്റിദ്ധരിപ്പിക്കുന്നത്'),
              ('PARTLY TRUE', 'Partly true', 'ഭാഗികമായി ശരി'), ('TRUE', 'True', 'ശരി'), ('UNPROVEN', 'Unproven', 'തെളിയിക്കാത്തത്'),
              ('DODGED', 'Dodged questions', 'ഒഴിഞ്ഞുമാറിയ ചോദ്യങ്ങൾ'), ('PARTIAL', 'Partly answered', 'ഭാഗികമായ മറുപടി'),
              ('ANSWERED', 'Answered', 'മറുപടി നൽകി'), ('CONTRADICTION', 'Contradictions', 'ഇരട്ടത്താപ്പ്')]
# Malayalam labels that stand alone, without the English in brackets after them.
ML_ALONE = {'CONTRADICTION'}


def _tally_html(rows, ml):
    cols = [c for c in TALLY_COLS if any(r.get(c[0]) for r in rows)]
    if not cols:
        return ''
    head = 'അന്തിമ കണക്ക് (Final tally)' if ml else 'Final tally'
    note = ('സ്ലൈഡ് ബുക്കിലെ കാർഡുകളിൽ നിന്ന് എണ്ണിയത്; SlideBook-ൽ ഒരു കാർഡ് തിരുത്തിയാൽ ഈ കണക്കും മാറും.' if ml else
            'Counted from the slide book\'s cards. A card corrected in SlideBook changes this tally too.')
    blocks = ''.join(
        f'<div class="tally-who"><b>{_e(r["speaker"])}</b><div class="tally-row">'
        + ''.join(f'<span class="chip" style="--c:{_color(key)}"><i>{r.get(key, 0)}</i>{_e((ml_l if key in ML_ALONE else f"{ml_l} ({en})") if ml else en)}</span>'
                  for key, en, ml_l in cols if r.get(key))
        + '</div></div>' for r in rows)
    return f'<section class="tally"><h2>{head}</h2><p class="intro">{_e(note)}</p>{blocks}</section>'


SHORTS_JS = '''<script>
(() => {
  const run = %d, btns = [...document.querySelectorAll('.mks')];
  // 🎙 Hear this point (BUG-2034): the one narration made (or fetched from the cache) and played here, so the voice,
  // the pronunciation and the text can be judged without rendering the project.
  const lang = document.documentElement.dataset.lang || 'Malayalam';
  // ✎ Edit text (BUG-2037): the headline and the text become editable in place; Save writes the point back and the
  // point is re-scripted the next time it is voiced. The page keeps every HH:MM:SS link because it is rebuilt on reload.
  document.querySelectorAll('.edit').forEach(ed => ed.addEventListener('click', () => {
    const item = ed.closest('.item'), head = item.querySelector('.headline'), text = item.querySelector('.text');
    if (item.classList.contains('editing')) return;
    item.classList.add('editing');
    const before = { h: head.innerHTML, t: text.innerHTML };
    head.contentEditable = text.contentEditable = 'true'; head.focus();
    const row = document.createElement('div'); row.className = 'editrow';
    const save = document.createElement('button'); save.className = 'save'; save.textContent = 'Save';
    const cancel = document.createElement('button'); cancel.textContent = 'Cancel';
    row.append(save, cancel); ed.parentElement.after(row);
    const stop = () => { head.contentEditable = text.contentEditable = 'false'; item.classList.remove('editing'); row.remove(); };
    cancel.onclick = () => { head.innerHTML = before.h; text.innerHTML = before.t; stop(); };
    save.onclick = async () => {
      save.disabled = true; save.textContent = 'Saving…';
      try {
        const r = await fetch('/api/runs/' + run + '/items/' + encodeURIComponent(ed.dataset.item) + '/text', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ headline: head.innerText, text: text.innerText }) });
        const j = await r.json(); if (!r.ok) throw new Error(j.error || r.statusText);
        location.reload();
      } catch (e) { save.disabled = false; save.textContent = 'Save'; alert('Could not save: ' + e.message); }
    };
  }));
  document.querySelectorAll('.hear').forEach(h => h.addEventListener('click', async () => {
    const box = document.querySelector('.heard[data-item="' + h.dataset.item + '"]');
    h.disabled = true; const was = h.textContent; h.textContent = '⏳ Voicing…';
    try {
      const r = await fetch('/api/runs/' + run + '/items/' + encodeURIComponent(h.dataset.item) + '/voice', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lang }) });
      const v = await r.json();
      if (!r.ok) throw new Error(v.error || r.statusText);
      box.innerHTML = '';
      const a = document.createElement('audio'); a.controls = true; a.autoplay = true; a.src = v.url + '?v=' + Date.now(); box.appendChild(a);
      const said = document.createElement('div'); said.className = 'said'; said.textContent = (v.voiceName || '') + ' · ' + Math.round(v.dur) + ' s — ' + (v.words || []).map(w => w.w).join(' '); box.appendChild(said);
      h.textContent = '🎙 Hear it again';
    } catch (e) { box.textContent = '⚠ ' + e.message; h.textContent = was; }
    h.disabled = false;
  }));
  const label = { waiting: 'Queued…', voice: 'Voice-over…', subtitles: 'Subtitles…', framing: 'Finding the speaker…', rendering: 'Rendering…', pictures: 'Working…', ready: 'Queued…', done: '▶ Preview', failed: 'Failed — retry', draft: 'draft — open it in the wizard' };
  const name = { English: 'English', Malayalam: 'മലയാളം' };
  // A draft is not a render in progress: it waits for the wizard, which is where it opens (2026-12-03).
  const still = s => ['done', 'failed', 'draft'].includes(s);
  let timer = 0;
  const paint = list => {
    const by = Object.fromEntries(list.map(x => [x.itemId + '|' + x.lang, x]));
    let active = false;
    for (const b of btns) {
      const s = by[b.dataset.item + '|' + b.dataset.lang], n = (s && s.sid ? 'S' + s.sid + ' · ' : '') + name[b.dataset.lang];
      b.dataset.url = s && s.url || '';
      b.dataset.state = s ? s.state : '';
      b.dataset.vid = s ? s.videoId : ''; b.dataset.pid = s ? s.planId : '';
      const busy = s && !still(s.state);
      b.className = 'mks' + (!s ? '' : s.state === 'done' ? ' done' : s.state === 'failed' ? ' failed' : s.state === 'draft' ? '' : ' busy');
      b.textContent = busy && Date.now() - (+b.dataset.armed || 0) < 3000 ? `${n}: click again to abort`
        : s && label[s.state] ? `${n}: ${label[s.state]}${busy ? ' ■' : ''}` : `Draft ${n}`;
      b.title = busy ? 'Click twice to abort this render' : s && s.error || '';
      if (busy) active = true;
    }
    btns.forEach(b => { b.disabled = order.length > 0; });
    // A point already used in a short (on its own or in a combined one) says so, so it is not used again by
    // mistake. It is only a note: the point can still be ticked or made again.
    const used = {};
    for (const s of list) for (const id of (s.itemIds || [s.itemId])) (used[id] = used[id] || []).push(s);
    document.querySelectorAll('.item[data-item]').forEach(it => {
      let note = it.querySelector('.used');
      const u = used[it.dataset.item];
      if (!u) { if (note) note.remove(); return; }
      if (!note) { note = document.createElement('div'); note.className = 'used'; it.appendChild(note); }
      note.textContent = '\\u26a0 Already used in ' + u.map(s => {
        const many = (s.itemIds || []).length > 1;
        const lang = s.lang === 'Malayalam' ? '\\u0d2e\\u0d32\\u0d2f\\u0d3e\\u0d33\\u0d02' : 'English';
        return `${many ? `a combined ${lang} short (${s.itemIds.length} points)` : `the ${lang} short`}${s.state === 'done' ? '' : ' (' + (s.state || 'not rendered') + ')'}`;
      }).join(', ');
      note.title = u.map(s => s.title).join('\\n');
      it.classList.add('isused');
    });
    clearTimeout(timer);
    if (active) timer = setTimeout(load, 2500);
  };
  const load = () => fetch(`/api/runs/${run}/shorts`).then(r => r.json()).then(paint).catch(() => {});
  const pick = (el, item, lang) => {
    document.querySelectorAll('.item.sel').forEach(x => x.classList.remove('sel'));
    el.classList.add('sel');
    parent.postMessage({ type: 'slidebook-report-item', runId: run, itemId: item, lang }, '*');
  };
  // Several points into one short: ticked points go, in the order ticked, to the app's clip collection panel,
  // which renders them. While any are ticked, the single-point buttons are off so the two cannot clash.
  let order = [];
  const lock = () => {
    const on = order.length > 0;
    document.body.classList.toggle('collecting', on);
    btns.forEach(b => { b.disabled = on; });
    document.querySelectorAll('.item[data-item]').forEach(x => x.classList.toggle('picked', order.includes(x.dataset.item)));
  };
  // Every tick is saved at once, so the collection survives a reload, a crash or a power cut until its short has rendered.
  const tell = () => {
    lock();
    parent.postMessage({ type: 'slidebook-report-selection', runId: run, items: order.slice() }, '*');
    fetch(`/api/runs/${run}/selection`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items: order }) }).catch(() => {});
  };
  const setOrder = ids => {
    order = ids.slice();
    document.querySelectorAll('.mksel input').forEach(x => { x.checked = order.includes(x.dataset.item); });
    lock();
  };
  document.addEventListener('change', e => {
    const x = e.target.closest('.mksel input');
    if (!x) return;
    order = x.checked ? [...order.filter(i => i !== x.dataset.item), x.dataset.item] : order.filter(i => i !== x.dataset.item);
    tell();
  });
  window.addEventListener('message', e => { if (e.data && e.data.type === 'slidebook-report-select') setOrder(e.data.items || []); });
  // The collection saved before (this session or an earlier one) comes back when the report opens.
  fetch(`/api/runs/${run}/selection`).then(r => r.json()).then(d => {
    if (d && Array.isArray(d.items) && d.items.length) {
      setOrder(d.items);
      parent.postMessage({ type: 'slidebook-report-selection', runId: run, items: d.items.slice() }, '*');
    }
  }).catch(() => {});
  document.addEventListener('click', e => {
    if (e.target.closest('.mksel')) return;
    const it = e.target.closest('.item[data-item]');
    if (!it || e.target.closest('a')) return;
    const b = e.target.closest('.mks');
    pick(it, it.dataset.item, b ? b.dataset.lang : null);
    if (!b || b.disabled) return;
    if (b.dataset.state === 'done' && b.dataset.url) { parent.postMessage({ type: 'slidebook-preview-short', url: b.dataset.url }, '*'); return; }
    if (b.dataset.state === 'draft') { parent.postMessage({ type: 'slidebook-open-draft', videoId: +b.dataset.vid, planId: +b.dataset.pid }, '*'); return; }
    if (b.dataset.state && b.dataset.state !== 'failed') {
      // Abort is two clicks within 3 s, so a stray click on a busy button never throws a render away.
      if (Date.now() - (+b.dataset.armed || 0) < 3000) {
        b.dataset.armed = '';
        b.textContent = 'Aborting…';
        fetch(`/api/videos/${b.dataset.vid}/plans/${b.dataset.pid}/queue/abort`, { method: 'POST' }).then(() => load());
      } else {
        b.dataset.armed = String(Date.now());
        b.textContent = `${name[b.dataset.lang]}: click again to abort`;
        setTimeout(load, 3100);
      }
      return;
    }
    // The app drafts it (no voice, no thumbnail, no render — the wizard does those) and tells this page to refresh.
    parent.postMessage({ type: 'slidebook-make-short', runId: run, itemId: b.dataset.item, lang: b.dataset.lang, force: b.dataset.state === 'failed' }, '*');
  });
  window.addEventListener('message', e => { if (e.data && e.data.type === 'slidebook-report-refresh') load(); });
  load();
})();
</script>'''


def render(rep, url='', video_id=None, made_at=None, screen=False, tally=None, language='', run_id=None, source=''):
    if video_id:
        url = f'https://www.youtube.com/watch?v={video_id}'   # never the share link with its si= tracker
    def link(t):
        return f'https://www.youtube.com/watch?v={video_id}&t={_secs(t)}s' if video_id and t else ''

    # Every timestamp anywhere in the text links to that moment of the video, not just each point's own.
    def txt(s):
        out = _e(s)
        return INLINE_TIME.sub(lambda m: f'<a class="ts" href="{_e(link(m[1]))}">{m[1]}</a>', out) if video_id else out

    def when(it):
        if not it.get('t'):
            return ''
        label = f'▶ {_clock(_secs(it["t"]))}' + (f'–{_clock(_secs(it["tEnd"]))}' if it.get('tEnd') else '')
        href = link(it['t'])
        return f'<a class="time" href="{_e(href)}">{_e(label)}</a>' if href else f'<span class="time">{_e(label)}</span>'

    def item(it, key):
        meta = (f'<span class="tag">{_e(it["tag"])}</span>' if it.get('tag') else '') + \
               (f'<span class="who">{_e(it["speaker"])}</span>' if it.get('speaker') else '') + when(it)
        img = f'<img class="frame" src="{_e(it["image"])}" alt="">' if it.get('image') else ''
        btn = (f'<div class="mkrow"><label class="mksel"><input type="checkbox" data-item="{key}"> Select</label>'
               f'<button class="mks" data-item="{key}" data-lang="English">Draft English</button>'
               f'<button class="mks" data-item="{key}" data-lang="Malayalam">Draft മലയാളം</button>'
               f'<button class="hear" data-item="{key}" title="Read this point alone with the AI voice — one narration, nothing rendered">🎙 Hear this point</button>'
               f'<button class="edit" data-item="{key}" title="Reword this point here; the voice reads the new words next time">✎ Edit text</button></div>'
               f'<div class="heard" data-item="{key}"></div>') if screen and run_id and it.get('t') else ''
        return (f'<div class="item" data-item="{key}" style="--c:{_color(it.get("tag"))}"><div class="meta">{meta}</div>'
                f'<div class="headline">{txt(it.get("headline"))}</div>{img}<div class="text">{txt(it.get("text"))}</div>{btn}</div>')

    faces = '\n'.join(f"@font-face {{ font-family: 'Noto Sans Malayalam'; font-weight: {w}; src: url('/api/titles/fonts/NotoSansMalayalam-{n}.ttf') }}"
                      for n, w in FACES.items())
    sections = ''.join(f'<section><h2>{_e(s.get("heading"))}</h2>' + (f'<p class="intro">{txt(s["intro"])}</p>' if s.get('intro') else '')
                       + ''.join(item(it, f'{si}.{ii}') for ii, it in enumerate(s.get('items') or [])) + '</section>'
                       for si, s in enumerate(rep.get('sections') or []))
    stamp = time.strftime('%Y-%m-%d %H:%M', time.localtime(made_at or time.time()))
    summary = ''.join(f'<p>{txt(p)}</p>' for p in rep.get('summary') or [])
    logo = _logo()
    year = time.strftime('%Y', time.localtime(made_at or time.time()))
    # At the very top of every report, screen and PDF alike: who made it, who owns it, and what it is not for.
    brand = (f'<div class="brand">{f"<img src=\"{logo}\" alt=\"Kaipps Cafe\">" if logo else ""}'
             f'<div><b>Authored by {_e(AUTHOR)}</b><span>© {year} {_e(OWNER)}. All rights reserved.</span></div></div>'
             f'<p class="disclaimer">{_e(DISCLAIMER)}</p>')
    return f'''<!doctype html><html data-lang="{_e(language or 'Malayalam')}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{_e(rep.get("title"))}{_e(" · " + source) if source else ""}</title>
{'<base target="_blank">' if screen else ''}<style>{faces}{CSS}</style></head><body class="{'screen' if screen else ''}">
{brand}<h1>{_e(rep.get("title"))}</h1>{f'<p class="sub">{_e(rep["subtitle"])}</p>' if rep.get('subtitle') else ''}
<div class="src">{f'<b>{_e(source)}</b> · ' if source else ''}{f'<a href="{_e(url)}">{_e(url)}</a> · ' if url else ''}{_e(stamp)}</div>
{f'<img class="cover" src="{_e(rep["cover"])}" alt="">' if rep.get('cover') else ''}
{f'<div class="summary">{summary}</div>' if summary else ''}
{sections}
{_tally_html(tally, language == 'Malayalam') if tally else ''}
{f'<div class="conclusion"><b>CONCLUSION</b>{txt(rep["conclusion"])}</div>' if rep.get('conclusion') else ''}
{SHORTS_JS % int(run_id) if screen and run_id else ''}
</body></html>'''
