# Report short render pipeline

How a report short (a debunk short made from report points) goes from "render it" to an MP4. Read this before you change
anything in `app/report_shorts.py` between `# ── the queue stages` and `STAGES`, the upload wizard, or a cache key.
Code: `app/report_shorts.py` (`work`, `STAGES`, the `_stage_*` functions, `render`), `app/shorts.py` (`queue_worker`, `run`),
`app/tts.py` (`speak`). Last revised 2026-12-01 (BUG-2043).

## 1. The rule

The pipeline is **linear and idempotent**. One short runs one fixed list of stages, in order, one short at a time. Every
stage compares its inputs with a cache key and redoes only what changed. So **a re-render is always safe and cheap**:
nothing changed → nothing is redone, and no new video is encoded. A changed report point, closing line, pronunciation,
voice or score → only the parts that use it are redone.

Nothing in the pipeline asks a question, and nothing in it redraws a thumbnail.

## 2. Entry points — the only ways a render starts

| Where | Call | What it does first |
|---|---|---|
| Upload wizard, step 3 **Audio** → *Take … from the report and remake* | `POST …/audio/refresh` then `POST …/rerender` | drops the ticked kept scripts (§5.1) |
| Upload wizard, step 3 → *Remake with the scripts as they are* · step 5 → *Render again* | `POST /api/videos/{id}/plans/{pid}/rerender` | — |
| Making a short (the Videos window, the bot's one-click debunk) | plan created with `queue.state = 'waiting'` | — |

All of them reach `rerender(vid, pid)` or a fresh plan. `rerender` does exactly two things in **one** `save_plan`:

1. The short takes **today's Settings**: `report.opts = {**report.opts, **defaults()}` — narration voice (English and
   Malayalam), pace, tone, background score and its level, ducking, outro, subtitle size/position/highlight, watermark,
   face tracking, music stripping. Keys a plan carries beyond the defaults are kept.
2. `queue = {'state': 'waiting'}`.

A short already in the queue (`waiting` … `rendering`) is left alone.

## 3. The queue

`shorts.queue_worker()` loops: it takes the **oldest** plan whose `queue.state` is `waiting`/`ready` (by `queue.at`),
waits until its video is not busy with something else, and runs `report_shorts.work(vid, pid)`. One short at a time,
app-wide. On a restart, a short left mid-stage is put back to `waiting` and starts again from the top — safe because of §1.

Queue states, in order: `waiting` → `pictures` (debunk shorts only) → `voice` → `subtitles` → `framing` → `rendering` →
`done`, or `failed` with `"<Stage label>: <reason>"`. An abort (`paths.aborted`) ends as `failed: Aborted by you`; it is
checked between stages and at every progress line inside one, and the running ffmpeg is killed.

## 4. `work()` — the sequence

1. **Video not downloaded** → wait (or fail if the download failed).
2. **pictures** — debunk shorts only: `_short_thumbs` draws the vertical and landscape thumbnails **only if the short has
   none** (`thumb_brief(...).url` empty for that aspect). A thumbnail that fails is logged and the short goes on.
3. **`STAGES`**, in order (§5). A stage that returns an error fails the short: logged, `queue.failed`, the chat told.
4. **done** → `videos.publish`.
5. **Telegram copy** — `shorts.telegram_copy`: the under-50 MB copy (`render.tg`), made now so a tap in the bot sends at once.
6. **Delivery** — `_deliver`: the debunk's chat gets the short (or the reason it failed).
7. The collected point selection for a multi-point short is cleared.

## 5. The stages (`STAGES`)

### 5.1 voice — `_stage_voice`

Inputs → output: each point's script → `report.voices[]` (url, dur, words, heading, body, pics).

1. **Studies** — `references()` finds the papers the points cite (cached in `referenceCache`; a miss retried after a week).
2. **Script per point** — `script(run, iid, lang, make=True)`:
   - Kept scripts live in setting `rs:<runId>` under `_key(run, iid, lang)`, each with `src` = `_src_hash(report point)`
     (SHA-1 of headline + text).
   - A kept script is **used** if it was edited by hand, or has no `src` (made before 2026-12-01), or its `src` matches
     the report point now. Otherwise it is **dropped and made again** from the corrected point. That is how a report
     correction reaches the voice.
   - The report's own language starts from the point's text. The other language is translated by Gemini (one call).
   - A body over 85 words is condensed (one call), and a Malayalam script gets English words put back into English
     letters (`_latinise`, once, `latin: 2`). Each result is kept with its `src`.
3. **What is said** — `spoken(script)` + the studies line on the last point (`CLOSING`) + the closing line on the last
   point (`plug_line(lang)`: Settings → Closing line, else `PLUG`).
4. **Pronunciation** — `tts.malayalam_spoken` / `english_spoken`: your Settings → Pronunciation table first, then the
   built-in ones (`PRONOUNCE_ML`, `PRONOUNCE`), then lakh/crore numbers. The card keeps the written form.
5. **Voice** — `narrate` → `tts.speak`, with `voice_opts(report, iid)`: today's Settings, then the point's own tone
   (`report.tones[iid]`, set in the Audio step) if one was chosen. `voice_opts` is the only source of voice settings for
   both the render and the Audio step's Sample, so a sampled voice is the file the render reuses. The audio file is named by a hash of **the exact text sent (tone tag included),
   the voice id, the pace and the model**. Same hash → the file on disk is reused, no ElevenLabs call.
6. **Pictures on the card** — `card_pics(voice, report.addPics[iid])`: the pictures the operator picked in the Audio
   step (prompt → Gemini says what to search and at which word → Wikipedia lead picture + Wikimedia Commons, fetched
   into `media/pics`; `picture_search` / `picture_pick`), each placed when its `mention` word is spoken
   (`place_pic`, `PIC_HOLD` s). Then the species the narration names (`species_pics`, cached in `wikiPics`) where
   they do not clash. Never two at once. The card module's key includes every picture and its times.
7. Saved with `plug: PLUG_V` and `plugText` (the closing line used), re-reading the plan first so a title or thumbnail
   saved meanwhile is not lost.

### 5.2 subtitles — `_stage_subs`

Each clip's own transcript (Gemini listens to just those seconds; on failure the record's lines are used).
Cache: `plan.clipSubsList`, one entry per clip `range`. A clip whose range is unchanged is not transcribed again.

### 5.3 framing — `_stage_framing`

The face the 9:16 crop follows, per clip (`facetrack.track`), from your face pins or the speaker's seat.
Cache: `plan.tracks` per `range`, reused only if `v == facetrack.TRACK_V`, the seat and the pins are unchanged, and a path
exists when tracking is on.

### 5.4 rendering — `render`

1. **Inputs**: the groups (points and inserted videos), the voices, the clip transcripts and tracks, the outro and score (`asset('outros'|'music', opts…)`),
   the logo, `opts`.
2. **Final fingerprint** `fp` = hash of: the source file, the clip ranges, the crop, blur, one-clip mode, the tracks, the
   voice files, the inserts, **every subtitle/card .ass file's full text**, the outro, the score, the logo
   and `opts` (`'v': 7`). The thumbnail is never in the video — not as an opening still, not as an embedded cover —
   so it can be changed after the render without rendering again (2026-12-02).
   **A render with the same `fp` already on disk → it is moved to the front of `plan.renders` and the stage ends with
   no encode and no error** ("Nothing changed since the render of … — kept").
3. **Clips** — cut, blurred (privacy), the original's music removed (`stripMusic`, Demucs). Each is a cached file in
   `media/modules` named by a fingerprint of its source and range.
4. **Modules** — each point's clip part and card part is a `.mov` in `media/modules` named by
   `_fingerprint({key, graph, 'v': MODULE_V})`. An unchanged card is not rendered again.
5. **The join** — every part → outro. The score goes under everything but the outro (unless
   `musicUnderOutro`), ducked under the voice, at `musicGain` dB. The watermark goes over it all.
6. **Saved** — new entry at the front of `plan.renders` (`url`, `length`, `hash: fp`, `modules`). Modules no render uses
   any more are deleted. `export()` copies the video and its package into the report's project folder (gitignored there).

## 6. What triggers what — the change table

| You change | What is redone on the next render | Detected by |
|---|---|---|
| A report point's headline or text (Report editor) | that point's script (translation, condensing, latinising), its voice, its card | `src` hash in the kept script |
| A script by hand (Assets → Voice-overs) | that voice and card | the text sent → voice file hash |
| Closing line (Settings) | the last point's voice and card | the text sent |
| Pronunciation table (Settings) | the voices whose words it touches | the text sent |
| Voice, pace, tone, model (Settings) | every voice | voice file hash (voice id, pace, tone tag, model) |
| A point's own tone (Audio step) | that point's voice and card | voice file hash (tone tag) |
| A picture picked or removed (Audio step) | that point's card | card module key (`pics`) |
| Background score, level, ducking, outro, watermark | the join only | `fp` (`music`, `outro`, `opts`) |
| Subtitle size, position, highlight | the parts with subtitles | the .ass text in `fp` and in the module graphs |
| Vertical thumbnail chosen (wizard step 2) | nothing — the thumbnail is not in the video | — |
| Face pins | that clip's track and part | track cache (`pins`) |
| Nothing | nothing — the existing render is kept | `fp` match |

A script **edited by hand** is never replaced by a report correction automatically. The Audio step shows it as stale, and
replacing it needs *Also replace scripts I edited by hand*.

## 7. The upload wizard around the pipeline

1. **Title**.
2. **Thumbnails** — the studio (`web/src/components/ThumbStudio.tsx`): existing thumbnails, reference photos, a canvas.
   A thumbnail has two layers: the picture without words (`<stem>.base.png`) and the words plus style (`<stem>.json`),
   merged by code (`merge_layers`, ffmpeg/libass with complex shaping — Pillow here cannot join Malayalam letters) into
   `<stem>.jpg`. *Finish with Gemini* is optional and comes after the exact letters. Entering this step never draws
   anything when thumbnails exist.
3. **Audio** — `audio_state`: each point, the report now next to what the voice reads, its state (`current`, `report`,
   `stale` — rewritten automatically on the next remake —, `unknown` — made before `src` existed, ticked by default),
   and the Settings that changed since the short was made (`settings_diff`). Per point: the text the voice reads is
   editable (`PUT …/audio/script`, saved as edited by hand), the tone is a drop-down (`PUT …/audio/tone`; empty = the
   Settings tone), the **closing line** is editable at the top (it is the program-wide setting `plug`, saved through
   `PUT /api/settings` — every short's last point takes it on its next remake), and **Sample** (`POST …/audio/sample`, `sample_voice`) voices it exactly as the render will. The remake
   buttons start §2.
4. **Description**.
5. **Render & upload** — `needsRender` is true with no render, a pre-closing-line voice (`plug != PLUG_V`), or a closing
   line changed since the voices were made (`plugText`). *Render again* is always offered. Uploads are private.

## 8. Maintaining it

1. **A new stage** goes into `STAGES` (in order) and into §5 here, with its cache key. Never call a stage from anywhere
   else.
2. **A new input to the video** must reach a cache key, or it will be silently ignored on re-render:
   - Voice text → it is already in the voice hash if it is in the text sent.
   - Anything the join uses → add it to `fp` in `render`.
   - Anything a module graph uses → it must appear in that module's `graph`/`key`.
3. **Changing how something is drawn** (a filter graph, the tracker, the card layout) → bump `MODULE_V`,
   `facetrack.TRACK_V` or `fp`'s `'v'`, so old cached files are not reused.
4. **A new setting** goes into `DEFAULTS`. `rerender` copies it onto every short, it reaches `fp` through `opts`, and it
   shows in the Audio step if you add it to `SETTING_LABELS`.
5. **Saving the plan from a long stage**: re-read the plan just before `save_plan` and merge (see the end of
   `_stage_voice`). A stage runs for minutes and the operator keeps working.
6. **Do not** redraw thumbnails, re-translate, or call Gemini in a stage unless its cache said the input changed.
