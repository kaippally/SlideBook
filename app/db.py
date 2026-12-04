import hashlib, json, re, sqlite3, threading, time, uuid

from paths import DB_FILE

_lock = threading.RLock()
_con = sqlite3.connect(DB_FILE, check_same_thread=False)
_con.row_factory = sqlite3.Row
_con.execute('PRAGMA journal_mode=WAL')
_con.executescript('''
CREATE TABLE IF NOT EXISTS books (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, grp TEXT NOT NULL DEFAULT '',
  styles TEXT NOT NULL DEFAULT '{}', card_aspect REAL NOT NULL DEFAULT 1.7778,
  manifest TEXT NOT NULL DEFAULT '[]', source TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, origin TEXT NOT NULL,
  chat_id INTEGER, user_id INTEGER, book_id TEXT, mode TEXT NOT NULL DEFAULT 'new',
  status TEXT NOT NULL DEFAULT 'pending', step TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
  next_at REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', options TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE, origin TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '', uploader TEXT NOT NULL DEFAULT '', duration REAL NOT NULL DEFAULT 0,
  thumb TEXT NOT NULL DEFAULT '', video TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
  step TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', summaries TEXT NOT NULL DEFAULT '[]',
  shorts TEXT NOT NULL DEFAULT '[]', tg TEXT NOT NULL DEFAULT '{}', transcript TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
DROP TABLE IF EXISTS tg_users;
CREATE TABLE IF NOT EXISTS records (
  id INTEGER PRIMARY KEY AUTOINCREMENT, vkey TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL,
  url TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', duration REAL NOT NULL DEFAULT 0, video TEXT NOT NULL DEFAULT '',
  lines TEXT NOT NULL, speakers TEXT NOT NULL DEFAULT '[]', names TEXT NOT NULL DEFAULT '{}',
  lang TEXT NOT NULL DEFAULT '', via TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, vkey TEXT NOT NULL, record_id INTEGER NOT NULL, version INTEGER NOT NULL,
  kind TEXT NOT NULL, prompt TEXT NOT NULL DEFAULT '', base_run INTEGER, model TEXT NOT NULL DEFAULT '',
  result TEXT NOT NULL DEFAULT '', book_id TEXT, usage TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
  vid INTEGER, pid INTEGER, run INTEGER, item TEXT, model TEXT NOT NULL DEFAULT '',
  tin INTEGER NOT NULL DEFAULT 0, tout INTEGER NOT NULL DEFAULT 0, ok INTEGER NOT NULL DEFAULT 1,
  error TEXT NOT NULL DEFAULT '', ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS activity_short ON activity(vid, pid);
CREATE TABLE IF NOT EXISTS ignored_videos (
  hash TEXT PRIMARY KEY, vkey TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
  deleted_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS made (
  id INTEGER PRIMARY KEY AUTOINCREMENT, video_id INTEGER NOT NULL, plan_id INTEGER NOT NULL, run_id INTEGER,
  data TEXT NOT NULL DEFAULT '{}', made_at REAL NOT NULL, updated_at REAL NOT NULL, deleted_at REAL,
  UNIQUE(video_id, plan_id)
);
''')
if 'subtitles' not in {r[1] for r in _con.execute('PRAGMA table_info(videos)')}:
    _con.execute("ALTER TABLE videos ADD COLUMN subtitles TEXT NOT NULL DEFAULT '[]'")
if 'full' not in {r[1] for r in _con.execute('PRAGMA table_info(videos)')}:
    _con.execute("ALTER TABLE videos ADD COLUMN full TEXT NOT NULL DEFAULT ''")
if 'plans' not in {r[1] for r in _con.execute('PRAGMA table_info(videos)')}:
    _con.execute("ALTER TABLE videos ADD COLUMN plans TEXT NOT NULL DEFAULT '[]'")
if 'senders' not in {r[1] for r in _con.execute('PRAGMA table_info(videos)')}:
    _con.execute("ALTER TABLE videos ADD COLUMN senders TEXT NOT NULL DEFAULT '[]'")
# Cost per video (BUG-1998): which video a call was for (vkey), the audio/image share of its tokens (priced apart),
# and the dollars a Claude call reported itself.
_acols = {r[1] for r in _con.execute('PRAGMA table_info(activity)')}
for _c, _ddl in (('vkey', "TEXT NOT NULL DEFAULT ''"), ('tin_audio', 'INTEGER NOT NULL DEFAULT 0'), ('tout_audio', 'INTEGER NOT NULL DEFAULT 0'),
                 ('tout_image', 'INTEGER NOT NULL DEFAULT 0'), ('usd', 'REAL NOT NULL DEFAULT 0')):
    if _c not in _acols:
        _con.execute(f'ALTER TABLE activity ADD COLUMN {_c} {_ddl}')
_con.execute('CREATE INDEX IF NOT EXISTS activity_vkey ON activity(vkey)')
_con.commit()


def requeue_interrupted():
    """A job left 'running' by a previous run of the app never finished: queue it again. Called once at
    server start — never on import, or a script that merely imports db would requeue the live worker's job."""
    with _lock:
        _con.execute("UPDATE queue SET status='pending' WHERE status='running'")
        _con.commit()


# The starting look of a new book: StudioMate's default slide preset ("Wide Format"), so cards fly in
# with the same 3D motion, border and floor reflection as the studio's decks.
BUILTIN_STYLES = {
    'presentation': {
        'in': {'x': 347, 'y': 231, 'z': -1700, 'scale': 0.9, 'opacity': 0, 'rotateX': 11, 'rotateY': 65, 'perspective': 1000},
        'hold': {'x': -710, 'y': 28, 'z': -1325, 'scale': 1.1, 'opacity': 100, 'rotateX': -4, 'rotateY': 0, 'perspective': 0},
        'out': {'x': 2356, 'y': 291, 'z': -1876, 'scale': 1.25, 'opacity': 0, 'rotateX': 3, 'rotateY': 99, 'perspective': 0},
        'showDuration': 600, 'showEasing': [0.4, 0, 0.2, 1], 'hideDuration': 600, 'hideEasing': [0.4, 0, 0.2, 1],
        'bounceAmount': 5, 'bounceCount': 1, 'bounceDuration': 6750,
    },
    'border': {'borderWidth': 18, 'borderColor': '#ffffff', 'borderStyle': 'solid', 'borderRadius': 44},
    'surface': {'reflection': True, 'reflectionSurfaceY': 0.71, 'reflectionOpacityMain': 100, 'reflectionOpacity': 86,
                'reflectionDistance': 594, 'reflectionFeather': 4, 'reflectionBlur': 4, 'reflectionGrid': True},
}


CARD_KINDS = ('claim', 'fallacy', 'qa', 'moderation', 'contradiction', 'scorecard')


def new_id(prefix=''):
    return prefix + uuid.uuid4().hex[:12]


def rev_of(manifest):
    return hashlib.sha1(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:10]


# ── settings ──────────────────────────────────────────────────────────────────

def get_setting(key, default=None):
    with _lock:
        r = _con.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return json.loads(r['value']) if r else default


def set_setting(key, value):
    with _lock:
        _con.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                     (key, json.dumps(value)))
        _con.commit()


# ── books ─────────────────────────────────────────────────────────────────────

def _book(r, full=True):
    manifest = json.loads(r['manifest'])
    b = {
        'id': r['id'], 'title': r['title'], 'group': r['grp'], 'cardAspect': r['card_aspect'],
        # The cache key every client compares: any edit, styles included, so a look change reaches the
        # output and not only a page change.
        'pageCount': len(manifest), 'rev': rev_of([manifest, r['updated_at']]),
        'createdAt': r['created_at'], 'updatedAt': r['updated_at'],
    }
    source = json.loads(r['source'])
    if full:
        b.update(styles=json.loads(r['styles']), manifest=manifest, source=source)
    else:
        b['first'] = manifest[0] if manifest else None
        b['sourceTitle'] = source.get('title', '')
        b['recordId'] = source.get('recordId')
        b['cards'] = sum(1 for p in manifest if p['kind'] in CARD_KINDS)
    return b


def list_books():
    with _lock:
        rows = _con.execute('SELECT * FROM books ORDER BY created_at DESC').fetchall()
    return [_book(r, full=False) for r in rows]


def get_book(book_id):
    with _lock:
        r = _con.execute('SELECT * FROM books WHERE id=?', (book_id,)).fetchone()
    return _book(r) if r else None


def create_book(title, manifest=None, source=None, styles=None, group=''):
    now = time.time()
    bid = new_id('b')
    if styles is None:
        styles = get_setting('lastStyles') or get_setting('defaultStyles') or BUILTIN_STYLES
    aspect = float(get_setting('lastCardAspect') or 16 / 9)
    with _lock:
        _con.execute('INSERT INTO books(id,title,grp,styles,manifest,source,created_at,updated_at,card_aspect) VALUES(?,?,?,?,?,?,?,?,?)',
                     (bid, title, group, json.dumps(styles), json.dumps(manifest or []), json.dumps(source or {}), now, now, aspect))
        _con.commit()
    return get_book(bid)


# The look a new book starts from is the one last edited: card look, slide and video poses, surface, border.
# What belongs to one book's own pages (per-page styles, notes, heading texts, clip ranges) stays behind.
_PER_BOOK = ('pages', 'notes', 'headings', 'sfx')


def remember_look(styles):
    look = {k: v for k, v in styles.items() if k not in _PER_BOOK}
    if isinstance(look.get('video'), dict):
        look['video'] = {k: v for k, v in look['video'].items() if k != 'ranges'}
    set_setting('lastStyles', look)


def update_book(book_id, **fields):
    if isinstance(fields.get('styles'), dict):
        remember_look(fields['styles'])
    if fields.get('cardAspect'):
        set_setting('lastCardAspect', fields['cardAspect'])
    cols = {'title': 'title', 'group': 'grp', 'styles': 'styles', 'cardAspect': 'card_aspect',
            'manifest': 'manifest', 'source': 'source'}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in cols:
            continue
        sets.append(f'{cols[k]}=?')
        vals.append(json.dumps(v) if k in ('styles', 'manifest', 'source') else v)
    if not sets:
        return get_book(book_id)
    sets.append('updated_at=?')
    vals += [time.time(), book_id]
    with _lock:
        _con.execute(f'UPDATE books SET {", ".join(sets)} WHERE id=?', vals)
        _con.commit()
    return get_book(book_id)


def mutate_manifest(book_id, fn):
    """Read-modify-write of one book's manifest under the lock, so two writers cannot interleave."""
    with _lock:
        b = get_book(book_id)
        if not b:
            return None
        manifest = fn(b['manifest'])
        return update_book(book_id, manifest=manifest)


def delete_book(book_id):
    with _lock:
        _con.execute('DELETE FROM books WHERE id=?', (book_id,))
        _con.commit()


def referenced_media():
    with _lock:
        rows = _con.execute('SELECT manifest, styles FROM books').fetchall()
    refs = set()
    for r in rows:
        for p in json.loads(r['manifest']):
            if isinstance(p.get('ref'), str):
                refs.add(p['ref'])
            if isinstance(p.get('video'), str):
                refs.add(p['video'])
        snd = json.loads(r['styles']).get('sound') or {}
        if snd.get('url', '').startswith('/media/'):
            refs.add(snd['url'][len('/media/'):])
    with _lock:
        refs |= {r['thumb'] for r in _con.execute("SELECT thumb FROM videos WHERE thumb<>''").fetchall()}
        # An image a setting names is in use too — the thumbnail host's photos were deleted at every start because
        # only books and video tiles were counted (BUG-2123).
        for r in _con.execute("SELECT value FROM settings WHERE value LIKE '%images/%'").fetchall():
            refs |= set(re.findall(r'images/[\w.-]+', r['value']))
    return refs


# ── queue (links from the app and from Telegram share one table) ─────────────

def _job(r):
    d = dict(r)
    d['options'] = json.loads(d['options'])
    return d


def enqueue(url, origin, mode='new', book_id=None, chat_id=None, user_id=None, options=None):
    now = time.time()
    with _lock:
        cur = _con.execute('INSERT INTO queue(url,origin,mode,book_id,chat_id,user_id,options,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                           (url, origin, mode, book_id, chat_id, user_id, json.dumps(options or {}), now, now))
        _con.commit()
        return cur.lastrowid


def update_job(job_id, **fields):
    if 'options' in fields:
        fields['options'] = json.dumps(fields['options'])
    fields['updated_at'] = time.time()
    keys = list(fields)
    with _lock:
        _con.execute(f'UPDATE queue SET {", ".join(k + "=?" for k in keys)} WHERE id=?', [fields[k] for k in keys] + [job_id])
        _con.commit()


def claim_job():
    with _lock:
        r = _con.execute("SELECT * FROM queue WHERE status='pending' AND next_at<=? ORDER BY id LIMIT 1", (time.time(),)).fetchone()
        if not r:
            return None
        _con.execute("UPDATE queue SET status='running', updated_at=? WHERE id=?", (time.time(), r['id']))
        _con.commit()
    return _job(r)


def get_job(job_id):
    with _lock:
        r = _con.execute('SELECT * FROM queue WHERE id=?', (job_id,)).fetchone()
    return _job(r) if r else None


def done_jobs(url):
    with _lock:
        rows = _con.execute("SELECT * FROM queue WHERE url=? AND status='done' ORDER BY id DESC", (url,)).fetchall()
    return [_job(r) for r in rows]


def list_jobs(limit=30):
    with _lock:
        rows = _con.execute('SELECT * FROM queue ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
    return [_job(r) for r in rows]


def _vkey_of(vkey, vid, run):
    """The video a call was for, from whatever the caller knew: the key itself, the report run, or the library video."""
    if vkey:
        return vkey
    if run:
        r = get_run(run)
        if r:
            return r['vkey']
    if vid:
        v = get_video(vid)
        if v and v.get('url'):
            import core
            return core.video_key(v['url'])
    return ''


def log_activity(kind, label, vid=None, pid=None, run=None, item=None, model='', tin=0, tout=0, ok=True, error='', ms=0,
                 vkey='', tin_audio=0, tout_audio=0, tout_image=0, usd=0.0):
    vkey = _vkey_of(vkey, vid, run) if kind == 'ai' else (vkey or '')
    with _lock:
        _con.execute('INSERT INTO activity(at,kind,label,vid,pid,run,item,model,tin,tout,ok,error,ms,vkey,tin_audio,tout_audio,tout_image,usd) '
                     'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (time.time(), kind, label[:300], vid, pid, run, item, model, int(tin or 0), int(tout or 0), 1 if ok else 0, (error or '')[:600], int(ms),
                      vkey, int(tin_audio or 0), int(tout_audio or 0), int(tout_image or 0), float(usd or 0)))
        _con.commit()


# ── what a video cost (BUG-1998) ──────────────────────────────────────────────
# Gemini is priced here from its tokens by the table below (USD per million; audio in, audio out and image out are
# priced apart from text). Claude reports its own dollars (`claude -p` → total_cost_usd), kept on the run or the
# activity row. The 3.x Gemini rates are PLACEHOLDERS copied from the 2.5 generation: set them from Google's price
# list in Settings → AI prices.

PRICES_DEFAULT = {
    'gemini-2.5-flash': {'in': 0.30, 'in_audio': 1.00, 'out': 2.50, 'out_audio': 0.0, 'out_image': 0.0},
    'gemini-3.1-flash-image': {'in': 0.30, 'in_audio': 1.00, 'out': 2.50, 'out_audio': 0.0, 'out_image': 30.0},
    'gemini-3.8-flash-tts': {'in': 0.50, 'in_audio': 0.0, 'out': 2.50, 'out_audio': 10.0, 'out_image': 0.0},
    # ElevenLabs bills characters, not tokens: `in` is USD per million CHARACTERS (Starter plan: $5 / 40k credits).
    # Inside the subscription's quota nothing more is charged; this is what the voice would cost at that rate.
    'elevenlabs': {'in': 125.0, 'in_audio': 0.0, 'out': 0.0, 'out_audio': 0.0, 'out_image': 0.0},
}
PRICE_KEYS = ('in', 'in_audio', 'out', 'out_audio', 'out_image')


def prices():
    saved = get_setting('prices') or {}
    return {m: {k: float((saved.get(m) or {}).get(k, PRICES_DEFAULT[m][k])) for k in PRICE_KEYS} for m in PRICES_DEFAULT} | \
           {m: {k: float(v.get(k, 0)) for k in PRICE_KEYS} for m, v in saved.items() if m not in PRICES_DEFAULT and isinstance(v, dict)}


def set_prices(table):
    clean = {str(m)[:80]: {k: max(0.0, float((v or {}).get(k, 0) or 0)) for k in PRICE_KEYS} for m, v in (table or {}).items() if m}
    set_setting('prices', clean)
    return prices()


def _rate(table, model):
    m = (model or '').lower()
    for name, r in table.items():
        if name in m:
            return r
    return table.get('gemini-2.5-flash') or next(iter(table.values()))


def _gemini_usd(table, r):
    if r['usd']:
        return float(r['usd'])
    p = _rate(table, r['model'])
    text_in = max(0, r['tin'] - r['tin_audio'])
    text_out = max(0, r['tout'] - r['tout_audio'] - r['tout_image'])
    return (text_in * p['in'] + r['tin_audio'] * p['in_audio'] + text_out * p['out']
            + r['tout_audio'] * p['out_audio'] + r['tout_image'] * p['out_image']) / 1e6


def cost_since(vid, pid, since):
    """The AI spent on one draft since `since` (a render: its voices, transcripts, searches, scene work)."""
    table = prices()
    with _lock:
        rows = [dict(r) for r in _con.execute("SELECT * FROM activity WHERE kind='ai' AND ok=1 AND vid=? AND pid=? AND at>=?", (vid, pid, since)).fetchall()]
    return round(sum(_gemini_usd(table, r) for r in rows), 4)


def draft_log(vid, pid, run=None, item=None, after=0, limit=400):
    """One draft's render, step by step, oldest first (Nishad, 2026-12-04: 'no way of knowing what is going on'): every
    stage and step, and every AI call with its price and how the price was worked out."""
    table = prices()
    with _lock:
        rows = [dict(r) for r in _con.execute('SELECT * FROM activity WHERE id > ? AND ((vid = ? AND pid = ?) OR (run = ? AND item = ?)) '
                                              'ORDER BY id DESC LIMIT ?', (after, vid, pid, run, item, limit)).fetchall()]
    out = []
    for r in reversed(rows):
        x = {k: r.get(k) for k in ('id', 'at', 'kind', 'label', 'model', 'ok', 'error', 'ms')}
        x['label'] = LABEL_NAMES.get(r['label'], r['label'])
        if r['kind'] == 'ai':
            usd = _gemini_usd(table, r) if r['ok'] else 0.0
            x['usd'] = round(usd, 5)
            if r.get('usd'):
                x['how'] = 'priced by the service itself'
            else:
                p = _rate(table, r['model'])
                parts = [f"{max(0, r['tin'] - r['tin_audio']):,} text in × ${p['in']}/M", f"{max(0, r['tout'] - r['tout_audio'] - r['tout_image']):,} out × ${p['out']}/M"]
                if r['tin_audio']:
                    parts.append(f"{r['tin_audio']:,} audio in × ${p['in_audio']}/M")
                if r['tout_audio']:
                    parts.append(f"{r['tout_audio']:,} audio out × ${p['out_audio']}/M")
                if r['tout_image']:
                    parts.append(f"{r['tout_image']:,} image out × ${p['out_image']}/M")
                x['how'] = ' + '.join(parts)
        out.append(x)
    return {'rows': out, 'usd': round(sum(x.get('usd') or 0 for x in out), 4)}


def mean_cost(labels, last=60):
    """{label: (mean USD per call, calls seen)} over the newest successful calls of each purpose — the pre-flight's
    estimate (GAP-18). A purpose never seen is left out."""
    table = prices()
    out = {}
    with _lock:
        for label in labels:
            rows = [dict(x) for x in _con.execute("SELECT model, tin, tout, tin_audio, tout_audio, tout_image, usd FROM activity "
                                                  "WHERE kind='ai' AND ok=1 AND label=? ORDER BY id DESC LIMIT ?", (label, last)).fetchall()]
            if rows:
                out[label] = (sum(_gemini_usd(table, r) for r in rows) / len(rows), len(rows))
    return out


def _cost_rows(where, args):
    table = prices()
    with _lock:
        rows = [dict(x) for x in _con.execute(f"SELECT model, tin, tout, tin_audio, tout_audio, tout_image, usd, ok FROM activity WHERE kind='ai' AND {where}", args).fetchall()]
    gem = [r for r in rows if not r['model'].startswith('claude')]
    cla = [r for r in rows if r['model'].startswith('claude')]
    by_model = {}
    for r in gem:
        b = by_model.setdefault(r['model'] or '?', {'calls': 0, 'tin': 0, 'tout': 0, 'usd': 0.0})
        b['calls'] += 1
        b['tin'] += r['tin']
        b['tout'] += r['tout']
        b['usd'] += _gemini_usd(table, r)
    return {'gemini': {'calls': len(gem), 'tin': sum(r['tin'] for r in gem), 'tout': sum(r['tout'] for r in gem),
                       'usd': round(sum(_gemini_usd(table, r) for r in gem), 4), 'byModel': {m: {**b, 'usd': round(b['usd'], 4)} for m, b in by_model.items()}},
            'claudeActivity': round(sum(float(r['usd']) for r in cla), 4)}


def _run_cost(where, args):
    with _lock:
        rows = _con.execute(f'SELECT kind, usage FROM runs WHERE {where}', args).fetchall()
    total, by_kind = 0.0, {}
    for r in rows:
        try:
            c = float((json.loads(r['usage'] or '{}')).get('cost') or 0)
        except (ValueError, TypeError):
            c = 0.0
        total += c
        by_kind[r['kind']] = round(by_kind.get(r['kind'], 0.0) + c, 4)
    return round(total, 4), by_kind


def cost_for(vkey):
    """Everything spent on one video: every Gemini call attributed to it and every Claude run on its record."""
    g = _cost_rows('vkey=?', (vkey,))
    runs_usd, by_kind = _run_cost('vkey=?', (vkey,))
    claude = round(runs_usd + g['claudeActivity'], 4)
    return {'vkey': vkey, 'gemini': g['gemini'], 'claude': {'usd': claude, 'byKind': by_kind}, 'usd': round(g['gemini']['usd'] + claude, 4)}


def cost_summary(top=8):
    """Today, the last 7 and 30 days and all time, plus the costliest videos."""
    now = time.time()
    day0 = now - (now + 19800) % 86400   # midnight IST
    out = {}
    for name, since in (('today', day0), ('days7', now - 7 * 86400), ('days30', now - 30 * 86400), ('all', 0)):
        g = _cost_rows('at>=?', (since,))
        runs_usd, _ = _run_cost('created_at>=?', (since,))
        claude = round(runs_usd + g['claudeActivity'], 4)
        out[name] = {'gemini': g['gemini'], 'claude': claude, 'usd': round(g['gemini']['usd'] + claude, 4)}
    with _lock:
        keys = [r[0] for r in _con.execute("SELECT vkey FROM activity WHERE kind='ai' AND vkey<>'' UNION SELECT vkey FROM runs").fetchall()]
    videos = []
    for k in keys:
        c = cost_for(k)
        rec = latest_record(k)
        videos.append({**c, 'title': (rec or {}).get('title') or k})
    videos.sort(key=lambda x: -x['usd'])
    return {**out, 'videos': videos[:top]}


def list_activity(vid=None, pid=None, run=None, item=None, after=0, limit=300):
    where, args = ['id > ?'], [after]
    if pid is not None:
        where.append('((vid = ? AND pid = ?) OR (run = ? AND item = ?))')
        args += [vid, pid, run, item]
    with _lock:
        rows = _con.execute(f'SELECT * FROM activity WHERE {" AND ".join(where)} ORDER BY id DESC LIMIT ?', args + [limit]).fetchall()
        tot = _con.execute("SELECT COALESCE(SUM(tin),0), COALESCE(SUM(tout),0), SUM(kind='ai' AND ok=1), SUM(kind='ai' AND ok=0), "
                           f"SUM(kind='stage' AND ok=0) FROM activity WHERE {' AND '.join(where[1:]) or '1'}", args[1:]).fetchone()
        day = _con.execute('SELECT COALESCE(SUM(tin),0), COALESCE(SUM(tout),0) FROM activity WHERE at >= ?',
                           (time.time() - 86400,)).fetchone()
    return {'rows': [dict(r) for r in rows],
            'totals': {'tin': tot[0], 'tout': tot[1], 'aiOk': tot[2] or 0, 'aiFailed': tot[3] or 0, 'stageFailed': tot[4] or 0},
            'last24h': {'tin': day[0], 'tout': day[1]}}


def all_jobs():
    with _lock:
        rows = _con.execute('SELECT * FROM queue ORDER BY id DESC').fetchall()
    return [_job(r) for r in rows]


def held_jobs_due():
    with _lock:
        rows = _con.execute("SELECT * FROM queue WHERE status='held' AND next_at<=?", (time.time(),)).fetchall()
    return [_job(r) for r in rows]


# ── videos (links that arrived by Telegram, for the Videos window) ───────────

_VIDEO_JSON = ('summaries', 'shorts', 'tg', 'subtitles', 'plans', 'senders')


def _video(r, full=False):
    d = dict(r)
    for k in _VIDEO_JSON:
        d[k] = json.loads(d[k])
    tr = d.pop('transcript')
    d['transcriptState'] = 'ready' if '"lines": [{' in tr else ('failed' if '"error"' in tr else 'none')
    if full:
        d['transcript'] = json.loads(tr) if tr else None
    return d


def add_video(url, origin, tg=None):
    """Returns (video, created). A link already in the library is the same video."""
    now = time.time()
    with _lock:
        r = _con.execute('SELECT * FROM videos WHERE url=?', (url,)).fetchone()
        if r:
            return _video(r), False
        cur = _con.execute('INSERT INTO videos(url,origin,tg,created_at,updated_at) VALUES(?,?,?,?,?)',
                           (url, origin, json.dumps(tg or {}), now, now))
        _con.commit()
        return get_video(cur.lastrowid), True


def video_by_url(url, full=False):
    with _lock:
        r = _con.execute('SELECT * FROM videos WHERE url=?', (url,)).fetchone()
    return _video(r, full) if r else None


def get_video(video_id, full=False):
    with _lock:
        r = _con.execute('SELECT * FROM videos WHERE id=?', (video_id,)).fetchone()
    return _video(r, full) if r else None


def list_videos():
    with _lock:
        rows = _con.execute('SELECT * FROM videos ORDER BY created_at DESC').fetchall()
    return [_video(r) for r in rows]


def update_video(video_id, **fields):
    for k in (*_VIDEO_JSON, 'transcript'):
        if k in fields and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k], ensure_ascii=False)
    fields['updated_at'] = time.time()
    keys = list(fields)
    with _lock:
        _con.execute(f'UPDATE videos SET {", ".join(k + "=?" for k in keys)} WHERE id=?', [fields[k] for k in keys] + [video_id])
        _con.commit()


def next_pending_video():
    with _lock:
        r = _con.execute("SELECT * FROM videos WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
    return _video(r) if r else None


def next_untranscribed_video(skip=()):
    # Only a video pasted in the app is transcribed unasked; one picked up from Telegram gets no AI until someone
    # presses Analyse (Nishad, 2026-12-03, BUG-2120).
    with _lock:
        rows = _con.execute("SELECT * FROM videos WHERE status='ready' AND origin='app' AND transcript IN ('', '{}') ORDER BY id DESC").fetchall()
    return next((_video(r) for r in rows if r['id'] not in skip), None)


# ── videos deleted for good (BUG-2120) ─────────────────────────────────────────
# A video deleted from the library is remembered by the hash of its normalised address (core.video_key, so a share
# link's tracker or a different URL form is still the same video), and Telegram never brings it back.

def ignore_video(h, vkey, url, title=''):
    with _lock:
        _con.execute('INSERT OR REPLACE INTO ignored_videos(hash,vkey,url,title,deleted_at) VALUES(?,?,?,?,?)', (h, vkey, url, title or '', time.time()))
        _con.commit()


def is_ignored(h):
    with _lock:
        return _con.execute('SELECT 1 FROM ignored_videos WHERE hash=?', (h,)).fetchone() is not None


def unignore(h):
    with _lock:
        _con.execute('DELETE FROM ignored_videos WHERE hash=?', (h,))
        _con.commit()


def delete_video(video_id):
    with _lock:
        _con.execute('DELETE FROM videos WHERE id=?', (video_id,))
        _con.commit()


def delete_project_rows(video_id, vkeys, run_ids, record_ids, urls):
    """A whole video project's rows (BUG-2056): the library video, its records and Claude runs, the jobs for its links,
    and the per-run / per-record settings (scripts, thumbnails, idea cuts). Slide books stay: they are their own thing."""
    with _lock:
        _con.execute('DELETE FROM videos WHERE id=?', (video_id,))
        for k in vkeys:
            _con.execute('DELETE FROM runs WHERE vkey=?', (k,))
            _con.execute('DELETE FROM records WHERE vkey=?', (k,))
        for u in urls:
            _con.execute('DELETE FROM queue WHERE url=?', (u,))
        for rid in run_ids:
            _con.execute('DELETE FROM settings WHERE key=?', (f'rs:{rid}',))
        for rec in record_ids:
            _con.execute('DELETE FROM settings WHERE key LIKE ?', (f'idea:{rec}:%',))
        _con.commit()


# ── made: every video SlideBook rendered, kept when its project is deleted ────

def _made(r):
    return {**json.loads(r['data']), 'id': r['id'], 'videoId': r['video_id'], 'planId': r['plan_id'], 'runId': r['run_id'],
            'madeAt': r['made_at'], 'updatedAt': r['updated_at'], 'deletedAt': r['deleted_at']}


def list_made():
    with _lock:
        return [_made(r) for r in _con.execute('SELECT * FROM made ORDER BY made_at DESC').fetchall()]


def get_made(mid):
    with _lock:
        r = _con.execute('SELECT * FROM made WHERE id=?', (mid,)).fetchone()
    return _made(r) if r else None


def made_for(video_id, plan_id):
    with _lock:
        r = _con.execute('SELECT * FROM made WHERE video_id=? AND plan_id=?', (video_id, plan_id)).fetchone()
    return _made(r) if r else None


def add_made(video_id, plan_id, run_id, made_at):
    with _lock:
        _con.execute('INSERT OR IGNORE INTO made(video_id,plan_id,run_id,made_at,updated_at) VALUES(?,?,?,?,?)',
                     (video_id, plan_id, run_id, made_at, time.time()))
        _con.commit()
    return made_for(video_id, plan_id)


def save_made(mid, data, deleted_at=None):
    """`data` replaces the record's JSON; `deleted_at` is only ever set, never cleared."""
    keep = {'id', 'videoId', 'planId', 'runId', 'madeAt', 'updatedAt', 'deletedAt'}
    with _lock:
        _con.execute('UPDATE made SET data=?, updated_at=?, deleted_at=COALESCE(deleted_at, ?) WHERE id=?',
                     (json.dumps({k: v for k, v in data.items() if k not in keep}, ensure_ascii=False), time.time(), deleted_at, mid))
        _con.commit()
    return get_made(mid)


def requeue_videos():
    with _lock:
        _con.execute("UPDATE videos SET status='pending' WHERE status='downloading'")
        _con.commit()


# ── records: the one text record of a video, and the Claude runs made from it ─
# A video is transcribed once; every later analysis, question, short or edit reads the record, never
# the video. `vkey` names the video across links to it (youtube id, else the link without its query).

def _record(r, full=True):
    d = dict(r)
    for k in ('lines', 'speakers', 'names'):
        d[k] = json.loads(d[k])
    d['lineCount'] = len(d['lines'])
    if not full:
        d.pop('lines')
    return d


def latest_record(vkey):
    with _lock:
        r = _con.execute('SELECT * FROM records WHERE vkey=? ORDER BY version DESC LIMIT 1', (vkey,)).fetchone()
    return _record(r) if r else None


def latest_record_id(vkey):
    with _lock:
        r = _con.execute('SELECT id FROM records WHERE vkey=? ORDER BY version DESC LIMIT 1', (vkey,)).fetchone()
    return r['id'] if r else None


def get_record(record_id, full=True):
    with _lock:
        r = _con.execute('SELECT * FROM records WHERE id=?', (record_id,)).fetchone()
    return _record(r, full) if r else None


def save_record(vkey, kind, url, title, duration, video, lines, speakers, lang, via):
    with _lock:
        prev = _con.execute('SELECT version, names FROM records WHERE vkey=? ORDER BY version DESC LIMIT 1', (vkey,)).fetchone()
        cur = _con.execute('INSERT INTO records(vkey,version,kind,url,title,duration,video,lines,speakers,names,lang,via,created_at) '
                           'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (vkey, (prev['version'] + 1) if prev else 1, kind, url, title, duration, video,
                            json.dumps(lines, ensure_ascii=False), json.dumps(speakers, ensure_ascii=False),
                            prev['names'] if prev else '{}', lang, via, time.time()))
        _con.commit()
        return get_record(cur.lastrowid)


def set_record_names(record_id, names):
    with _lock:
        _con.execute('UPDATE records SET names=? WHERE id=?', (json.dumps(names, ensure_ascii=False), record_id))
        _con.commit()
    return get_record(record_id, full=False)


def list_records():
    """The newest record of every video, newest video first."""
    with _lock:
        rows = _con.execute('SELECT r.* FROM records r JOIN (SELECT vkey, MAX(version) v FROM records GROUP BY vkey) m '
                            'ON r.vkey=m.vkey AND r.version=m.v ORDER BY r.created_at DESC').fetchall()
    return [_record(r, full=False) for r in rows]


def _run(r):
    d = dict(r)
    d['usage'] = json.loads(d['usage'])
    return d


def add_run(vkey, record_id, kind, prompt, model, result, usage, base_run=None, book_id=None):
    with _lock:
        n = _con.execute('SELECT COUNT(*) FROM runs WHERE vkey=? AND kind=?', (vkey, kind)).fetchone()[0]
        cur = _con.execute('INSERT INTO runs(vkey,record_id,version,kind,prompt,base_run,model,result,book_id,usage,created_at) '
                           'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           (vkey, record_id, n + 1, kind, prompt, base_run, model, result, book_id,
                            json.dumps(usage or {}), time.time()))
        _con.commit()
        return get_run(cur.lastrowid)


def get_run(run_id):
    with _lock:
        r = _con.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
    return _run(r) if r else None


def set_run_book(run_id, book_id):
    with _lock:
        _con.execute('UPDATE runs SET book_id=? WHERE id=?', (book_id, run_id))
        _con.commit()


def set_run_result(run_id, result):
    """The run's result replaced (the report editor, BUG-2033)."""
    with _lock:
        _con.execute('UPDATE runs SET result=? WHERE id=?', (json.dumps(result, ensure_ascii=False), int(run_id)))
        _con.commit()


def list_runs(vkey, kind=None):
    with _lock:
        rows = _con.execute('SELECT * FROM runs WHERE vkey=? AND (? IS NULL OR kind=?) ORDER BY id DESC',
                            (vkey, kind, kind)).fetchall()
    return [_run(r) for r in rows]


def book_video_for(url):
    """A book analysed from this link already downloaded it: reuse that file."""
    with _lock:
        rows = _con.execute('SELECT source FROM books').fetchall()
    for r in rows:
        src = json.loads(r['source'])
        if src.get('url') == url and src.get('video'):
            return src
    return None


# ── estimates and the actual cost of a video (Nishad, 2026-12-03, BUG-2124) ─────────────────────────────────────────
# Every AI button shows what it is likely to cost — the mean of its recent calls on the ledger, with a fallback when it
# has never run — and every video shows what was actually spent on it, by purpose.

# The ledger's label for each action the operator can press. Several labels make one action where one press makes
# several calls (a thumbnail set is two pictures; the description looks up the studies and the named sources).
ESTIMATE_LABELS = {
    'transcribeMinute': ['transcribe part'], 'virality': ['Virality score'], 'comments': ['Comments on the original video'],
    'rank': ['picking the worst points'], 'titles': ['Titles'], 'description': ['Description', 'propose dois', 'mentions', 'mention links'],
    'thumbPicture': ['image call', 'Thumbnail picture', 'draw picture'], 'thumbPrompt': ['Thumbnail prompt'],
    'translate': ['Translate the script'], 'lengthen': ['fit once'], 'latinise': ['latin ask', 'latinise'],
    'pictures': ['species in'], 'pictureSearch': ['picture search'], 'voice': ['Voice-over (speech)'],
}
# Used until an action has run at least once (rough, from the price table and measured runs).
ESTIMATE_FALLBACK = {'transcribeMinute': 0.005, 'virality': 0.002, 'comments': 0.15, 'rank': 0.02, 'titles': 0.003,
                     'description': 0.01, 'thumbPicture': 0.04, 'thumbPrompt': 0.003, 'translate': 0.003, 'lengthen': 0.004,
                     'latinise': 0.002, 'pictures': 0.001, 'pictureSearch': 0.002, 'voice': 0.03,
                     'factcheck': 0.75, 'report': 1.0}


def _label_means(labels, model_like=None, last=80):
    table = prices()
    q = "SELECT model, tin, tout, tin_audio, tout_audio, tout_image, usd FROM activity WHERE kind='ai' AND ok=1 AND label IN (%s)" % ','.join('?' * len(labels))
    args = list(labels)
    if model_like:
        q += ' AND model LIKE ?'
        args.append(model_like)
    with _lock:
        rows = [dict(r) for r in _con.execute(q + ' ORDER BY id DESC LIMIT ?', (*args, last)).fetchall()]
    return (sum(_gemini_usd(table, r) for r in rows) / len(rows), len(rows)) if rows else (None, 0)


def ai_estimates(voice_provider='gemini'):
    """{action: {usd, seen}} — the mean cost of one press of each AI action, and how many calls the mean is from."""
    out = {}
    for k, labels in ESTIMATE_LABELS.items():
        model = ('elevenlabs/%' if voice_provider == 'elevenlabs' else 'gemini%') if k == 'voice' else None
        if k == 'description':
            # One description = its own call plus one of each lookup.
            parts = [_label_means([lb]) for lb in labels]
            usd = sum(p[0] or 0 for p in parts) or None
            seen = parts[0][1]
        else:
            usd, seen = _label_means(labels, model)
        out[k] = {'usd': round(usd if usd is not None else ESTIMATE_FALLBACK[k], 4), 'seen': seen}
    for kind, key in (('analyse', 'factcheck'), ('report', 'report')):
        with _lock:
            rows = _con.execute('SELECT usage FROM runs WHERE kind=? ORDER BY id DESC LIMIT 30', (kind,)).fetchall()
        costs = [float(json.loads(r['usage'] or '{}').get('cost') or 0) for r in rows]
        costs = [c for c in costs if c > 0]
        out[key] = {'usd': round(sum(costs) / len(costs) if costs else ESTIMATE_FALLBACK[key], 4), 'seen': len(costs)}
    return out


# The ledger's labels are function names; the operator reads these.
LABEL_NAMES = {
    'transcribe part': 'Transcription', 'Transcribe the clip': 'Clip subtitles', 'Virality score': 'Virality score',
    'image call': 'Thumbnail picture', 'Thumbnail picture': 'Thumbnail picture', 'draw picture': 'Thumbnail picture',
    'Thumbnail prompt': 'Thumbnail prompt', 'spelled right': 'Thumbnail spelling check (retired)', 'who': 'Who is in the photo',
    'fit once': 'Narration lengthened', 'fit words': 'Narration lengthened', 'Shorten the script': 'Narration shortened',
    'latin ask': 'English words fixed', 'latinise': 'English words fixed', 'Translate the script': 'Translation',
    'species in': 'Pictures found for the narration', 'picture search': 'Picture search', 'Voice-over (speech)': 'Voice-over (TTS)',
    'propose dois': 'Study lookup', 'mentions': 'Sources named', 'mention links': 'Source links (Google search)',
    'Titles': 'Titles', 'Description': 'Description', 'series titles': 'Series titles', 'skip ranges': 'Previews and ads found',
    'idea keep': 'Clip ranges chosen', 'style spec': 'Thumbnail style', 'picking the worst points': 'Points picked',
    'Comments on the original video': 'Comments read', 'Gemini': 'Other Gemini calls',
}


def cost_breakdown(vkey, pid=None):
    """What one video actually cost, by purpose: every AI call booked to it and every Claude run on it. `pid`: also
    how much of it was spent on that one draft (its render stages carry the plan id)."""
    table = prices()
    with _lock:
        rows = [dict(r) for r in _con.execute("SELECT label, model, pid, tin, tout, tin_audio, tout_audio, tout_image, usd FROM activity "
                                              "WHERE kind='ai' AND ok=1 AND vkey=?", (vkey,)).fetchall()]
        runs = _con.execute('SELECT kind, usage FROM runs WHERE vkey=?', (vkey,)).fetchall()
    by = {}
    draft = 0.0
    for r in rows:
        usd = _gemini_usd(table, r)
        engine = 'Claude' if r['model'].startswith('claude') else 'ElevenLabs' if r['model'].startswith('elevenlabs') else 'Gemini'
        name = LABEL_NAMES.get(r['label'], r['label'])
        b = by.setdefault((name, engine), {'what': name, 'engine': engine, 'calls': 0, 'usd': 0.0})
        b['calls'] += 1
        b['usd'] += usd
        if pid is not None and r['pid'] == pid:
            draft += usd
    names = {'analyse': 'Claude fact-check', 'report': 'Claude report', 'ask': 'Claude answer'}
    for r in runs:
        c = float(json.loads(r['usage'] or '{}').get('cost') or 0)
        if c <= 0:
            continue
        b = by.setdefault((names.get(r['kind'], r['kind']), 'Claude'), {'what': names.get(r['kind'], r['kind']), 'engine': 'Claude', 'calls': 0, 'usd': 0.0})
        b['calls'] += 1
        b['usd'] += c
    items = sorted(({**b, 'usd': round(b['usd'], 4)} for b in by.values()), key=lambda b: -b['usd'])
    engines = {}
    for b in items:
        engines[b['engine']] = round(engines.get(b['engine'], 0) + b['usd'], 4)
    return {'total': round(sum(b['usd'] for b in items), 4), 'engines': engines, 'items': items,
            **({'draft': round(draft, 4)} if pid is not None else {})}
