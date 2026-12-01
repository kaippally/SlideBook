# SlideBook — Review and Fix Plan (2026-11-29)

Written for the agents who will do the fixes. Read §1 first, then take ONE item from §3–§8, in priority order, and
finish it end to end (code, verify, tracker, this file). Every item names its evidence, cause, files and a check.

The review covered all of `app/*.py` (10.8k lines), all of `web/src` (10.2k lines), the StudioMate side of the
integration (`telegramBot.js`, `server/src/miniAppReports.ts`, `server/src/routes/slidebookYoutube.ts`,
`slidebookReports.js`), the runtime log (`data/slidebook.log`, 90k lines), the database and the media folders as they
stood on 2026-11-29 (build 85/86).

---

## 1. How to work from this document

### 1.1 Where things are

| Thing | Where |
|---|---|
| SlideBook repo | `C:\KC_Assets\SlideBook` (Python backend `app/`, React `web/src`, data in `data/`) |
| Design record and history | StudioMate `data/docs/MODULES/SLIDEBOOK_PLAN.md` (§11–§15 describe what was built) |
| Operator manual / build manual | `HELP.md` / `README.md` in this repo |
| StudioMate bot side | `C:\KC_Assets\StudioMate\telegramBot.js`, `server/src/miniAppReports.ts`, `server/src/routes/slidebookYoutube.ts`, `slidebookReports.js`, doc `data/docs/MODULES/TELEGRAM.md` §6.4–§7.4.3 |
| Bug tracker | `http://localhost:4010/api/bugs`, module `slidebook` (full spec: StudioMate `data/docs/SPECIFICATIONS/BUGTRACKER_SPEC.md`) |
| Runtime log | `data/slidebook.log` |
| Database | `data/slidebook.db` (SQLite, WAL). Read it with `.venv\Scripts\python.exe` + sqlite3, mode=ro |

### 1.2 Rules for working here

1. **Register first.** `POST /api/bugs` with `module: "slidebook"`, `title` = the item's heading, `tags: ["fix-plan", "SB-NN"]`, then PATCH `investigating`. When deployed, PATCH `resolved` with `cause`, `fix`, `files`. One tracker entry per item.
2. **Dev loop.** Backend: `.venv\Scripts\python.exe app\server.py` (port 8780) or the desktop shell `app\desktop.py`. Frontend: `cd web; npm run dev` (port 5280, proxies to 8780). Typecheck: `cd web; npx tsc --noEmit` (passes today). Python has no linter installed; at least run `.venv\Scripts\python.exe -m compileall -q app`.
3. **The packaged app.** Nishad runs `SlideBook.exe`. A code change reaches him only after `pwsh -File build.ps1`, which waits for the render queue and analysis jobs to go quiet, then kills and replaces the exe. **Never run build.ps1 while he says he is live or a job is running.** End every iteration with "Build N is running" (the title bar shows N; `app/build_info.py` carries it).
4. **Do not clobber in-flight work.** On 2026-11-29 the tree has uncommitted edits (build 86): `app/server.py` (`/api/reveal` path fix), `web/src/components/ShortsActivity.tsx` (compact mode), `web/src/components/VideoBrowser.tsx` (Shorts tab Details/Log tabs). Run `git status` first; stage only the files you changed.
5. **StudioMate rules do not apply here** (no PM2, no file-lock hook, no ObsApi), except: no `data:` URLs in the DB, every image through `core.write_image`, Tailwind for static styles, `Dialog`/`askConfirm`/`notify` for every dialog and notice, Esc closes / Enter accepts.
6. **StudioMate-side changes** (marked **SM** below) are edits in `C:\KC_Assets\StudioMate`. Its rules apply there: `tsx watch` reloads `server/src` by itself; `telegramBot.js` and `slidebookReports.js` need `npx pm2 restart` of their PM2 app (check `ecosystem.config.cjs` for the names). Register those under module `telegram`.
7. **Do not re-investigate what is already known.** The resolved tracker history is BUG-1935 … BUG-1992; the KB in StudioMate `data/docs/KB/index.md` holds the root causes already written up.
8. **When an item is done, tick it here**: change its heading line to `✅ SB-NN …` and add one line `Done YYYY-MM-DD, BUG-NNNN, build N`.

### 1.3 Item format and priorities

Each item: **Symptom / evidence** (what was seen, where), **Cause** (file and line as of 2026-11-29), **Fix** (steps), **Verify**, **Size** (XS < 1 h, S ≈ half a day, M ≈ a day, L = several days), **Decision** when Nishad has to choose first.

| Priority | Meaning |
|---|---|
| **P0** | Burns disk, money (Gemini/Claude tokens) or data right now |
| **P1** | Reliability bugs with evidence in the log or DB |
| **P2** | Logic bugs, races and performance found by reading the code |
| **P3** | UX gaps, documentation drift, dead code |

---

## 2. Architecture snapshot (so you do not have to re-derive it)

### 2.1 Processes and surfaces

- One Python process: aiohttp server on `127.0.0.1:8780` (`app/server.py`), run on a daemon thread by `app/desktop.py` (pywebview, WebView2). Windows: `/` (editor), `/videos` (Videos window), `/video` (navigator), `/output` and `/sfx` (OBS browser sources), `/help`.
- Background loops started in `server.make_app().on_start`: `core.worker` (analysis queue, one job at a time, polls 1.5 s), `videos.worker` (library downloads, 2 s), `shorts.transcribe_worker` (5 s), `shorts.mark_worker` (3 s, **full `db.list_videos()` each tick**), `shorts.queue_worker` (render queue, runs until empty), `bot.supervise` (fallback Telegram bot, 20 s).
- Every write is one SQLite connection behind an RLock (`db._lock`). Big JSON blobs live in columns: `videos.plans`, `videos.transcript`, `records.lines`, `runs.result`.

### 2.2 The three AI engines

| Engine | Used for | Settings that reach it |
|---|---|---|
| Claude via `claude -p` (`app/reasoning.py`, Opus for analysis/reports, Sonnet for Ask/storyboard/learned preferences) | link and record analysis (`core._claude_cards`), reports, Ask, news fact-check (with WebSearch), explainer storyboard | house rules, report preferences, stance (only when not neutral/rationalist), `maxResults` |
| Gemini text (`analysis.DEFAULT_MODEL`) | transcription in 1-minute parts, the **range** fact-check (`analysis.analyse_transcript`, the old debunker), summaries, subtitles translation, Find shorts, virality, thumbnail prompts, titles/descriptions, DOI proposals, `who()` | Critique: ridicule, temperature, custom instruction, language (range fact-check only) |
| Gemini image / TTS (`shorts.IMAGE_MODEL`, `tts.MODEL`) | thumbnails, scene pictures, voice-overs | voice, pace |

Every Gemini call is logged to the `activity` table through `analysis._logged`; Claude calls are not.

### 2.3 The data model in one paragraph

A **video** is identified three ways and that is the root of several items below: `videos.url` (UNIQUE on the raw link, `?si=` tracker included), `records.vkey` (`core.video_key`: the YouTube id, else the link without its query) and `books.source.url`. A link becomes a `queue` row → `core.process_job` downloads (`job{N}.webm`), transcribes once into a **record**, Claude analyses into a **run** and a **book** (manifest of card pages). The Videos library (`videos` table) downloads the same link again (`v{N}.webm`) for the Short builder, and report shorts download a third, full-resolution copy (`v{N}-full.mkv`). Reports are `runs` of kind `report`; report shorts are **plans** on the library video with `plan.report`. News stories are JSON files under `data/news/`.

### 2.4 StudioMate couplings (all over localhost)

SlideBook → bot: `relay.post` to `http://127.0.0.1:5001/event` (`slidebook-job|record|report|shorts|news|short-file|limit-reset|book-corrected`). Bot/Mini App → SlideBook: `/api/analyse`, `/api/videos/mark-shorts`, `/api/records/*`, `/api/runs/*`, `/api/news/*`, `/api/control`. SlideBook → StudioMate server: `https://localhost:4000/api/slidebook/youtube/*` (uploads, private only). Report PDFs are printed by the bot with Playwright from `/api/runs/N/report.html`. Published reports and news go to the K-Ai-Repo checkout at `C:\KC_Assets\K-Ai-Repo` (SlideBook also copies every rendered report short into `reports/<…>/shorts/` there).

---

## 3. P0 — disk, tokens and data

### 3.1 SB-01 Every video is downloaded up to four times and nothing is ever deleted (20.9 GB today)

**Evidence.** `data/media/video` holds 56 files, 20 885 MB. The same YouTube video exists as `job20.loud.webm`, `v34.loud.webm`, `v5.loud.webm`, `job7.loud.webm` and `v34-full.loud.mkv` (BlSiOYOCfmM); `job15`, `job26`, `v30`, `v40` and `v40-full` (c3NIxEYWQtQ, 1 070 MB each plus 2 302 MB); `job16`, `job17`, `v31` (TtBZ5JVNRWA); `job19`, `v33`; `job21`, `v35`; `job5`, `job6`, `job25`, `v38` (f083sZQRpDU). Roughly 10 GB is duplicate.

**Causes.**
1. `videos.url` is UNIQUE on the raw link (`db.add_video`, `app/db.py:335`), so `youtu.be/X?si=A` and `youtu.be/X?si=B` and `youtube.com/watch?v=X&list=…` are three library videos (v5/v34, v30/v40, v12/v13/v38). `core.video_key` already normalises this for records but the library never uses it.
2. `server.analyse` (`app/server.py:511`) calls `videos.ingest()` for every bot link **and** enqueues the job; `videos.worker` and `core.process_job` then download the same URL **concurrently** (`v{N}` and `job{N}`). `videos._download` (`app/videos.py:81`) only reuses a file through `db.book_video_for(url)`, which exists only after the job has finished.
3. `core.process_job` (`app/core.py:662–668`) reuses a library file only when that video already has a transcript (`videos.transcribed`); a downloaded-but-untranscribed library copy is ignored and a fresh `job{N}` download starts.
4. `videos._download` ignores `records.video`; a record made by *Transcribe to text file* has a file no library row knows about.
5. Garbage collection exists only for `media/images` (`core.gc_media`). Nothing deletes `media/video`, `posters` (904 files, 100 MB, keyed by file stem so they outlive their video), `voice` (93 files), `frames`, `thumbs`, `pics`, `subs`, or `data/work/*.transcript.json`. `videos.purge` keeps any file a record or book points at, so the biggest files are never deleted.

**Fix.**
1. Add a `vkey` column to `videos` (migration in `app/db.py` beside the existing `ALTER TABLE` lines; backfill with `core.video_key(url)`), make `add_video`/`video_by_url` look up by `vkey` first, and merge duplicate rows once (keep the row with the most plans; repoint `plans`, `shorts`, `subtitles`, `summaries`; keep the other URLs in `senders`-style `aliases`).
2. One resolver `core.media_for(vkey)` that returns an existing playable file from, in order, `videos.video`, `records.video`, `books.source.video` (existing on disk), and one download path that names files by `vkey` (`<vkey-safe>.loud.webm`, `<vkey-safe>-full.loud.mkv`). `process_job`, `videos._download`, `server.add_video_slide`, `server.video_fetch` and `shorts.full_source` all go through it. Serialise downloads per vkey with a lock so the job and the library worker never fetch the same video at once.
3. Delay `videos.ingest` in `server.analyse` until `process_job` has probed the link (see SB-02), or make `_download` wait while a job for the same vkey is downloading.
4. A real GC: `core.gc_all(dry_run)` lists every referenced path (books manifests `ref`/`video`, `books.source.video`, `records.video`, `videos.video/full/thumb`, plan `renders[].url/tg`, plan `images[].url`, `report.thumb`, `voice[].url`, subtitles `srt/vtt`, news pictures/thumbs/renders, module files in `renders[].modules`), then deletes unreferenced files under `media/video|posters|voice|frames|thumbs|pics|subs|shorts|modules|news` older than 24 h, and `data/work/*` older than a day except `*.transcript.json` of jobs still `pending|running|held`. Run it at startup (dry-run logged) and from `POST /api/gc` (a button in Settings with the dry-run list shown first). Posters: delete every `posters/<stem>@*.jpg` whose `<stem>` has no file in `media/video`.
5. One-off cleanup of the existing duplicates with the GC's dry-run output reviewed by Nishad before deleting (ask him; several GB go).

**Verify.** Send one new YouTube link through the bot with *Analyse*; expect one file in `media/video` for it (plus one `-full` only after a report short). `du -sm data/media/*` before and after the one-off cleanup. Size **L**. **Decided 2026-11-29:** delete the full-resolution copy after the render (§7.1 item 1).

### 3.2 SB-02 Non-video links are analysed as videos, retried three times and left as failed library rows

**Evidence.** Jobs 22 (`kaippally.github.io/K-Ai-Repo/`, the bot's own report site), 29 (economictimes article), 30 (an x.com post with no video) failed with `Unsupported URL` / `No video formats found` after 3 attempts each (`data/slidebook.log`, `yt_dlp.utils.UnsupportedError` ×3 per job). Videos 36, 41, 42 sit in the library as `failed` tiles.

**Cause.** `core.worker` (`app/core.py:800`) treats every non-`AnalysisError` as transient and retries with backoff; `server.analyse` adds the link to the library before anything is known about it. On the StudioMate side `queueForSlideBook` sends "every other link" to SlideBook with no answers (TELEGRAM.md §7.4.2 first bullet), including links that are not videos.

**Fix.** In `core.worker` map `yt_dlp.utils.DownloadError`/`UnsupportedError`/`ExtractorError` whose text contains `Unsupported URL`, `No video formats`, `Private video`, `removed` to permanent (`attempts >= MAX_ATTEMPTS` path) with the message in words ("This link is not a video SlideBook can fetch"). Move `videos.ingest` to after `analysis.probe()` succeeds inside `process_job` (or delete the library row when the probe fails). Add `DELETE /api/videos/{id}` cleanup for the three failed rows (they already have ✕ in the UI). **SM:** in `telegramBot.js`, before `queueForSlideBook`, apply the same "is this a news/article link" test that `offerNewsMenu` uses and route it to the news path or answer "not a video" instead. Size **S** (SlideBook) + **S** (bot).

**Verify.** Send a news article link and the K-Ai-Repo link; expect an immediate "not a video" (or the news menu) and no new library tile.

### 3.3 SB-03 Report writing is not queued: it blocks a request, dies on the Claude weekly limit and is not held or retryable

**Evidence.** Log: `Task exception was never retrieved … _write_reports() … ClaudeError: You've hit your weekly limit` (×3) and `cannot schedule new futures` inside `_write_reports`. SLIDEBOOK_PLAN §13.3 already records the gap. The bot's `makeReport` (`telegramBot.js:855`) awaits SlideBook for up to 20 minutes.

**Cause.** `server.record_report` (`app/server.py:668`) runs `_write_reports` inline (desktop) or as a fire-and-forget task (`deliver`). It is outside the `queue` table, so the `held` mechanism (`core.LIMIT`, `limit_reset_at`, `_ask_held`) never sees it, there is no Retry, and the desktop `ReportsPanel.write()` keeps a 3–12 minute HTTP request open and loses its `busy` state on reload.

**Fix.** Make a report request a `queue` row (`options: {report: true, recordId, request, languages, runId, deliver}`); `core.process_job` dispatches it to a `_report_job` that calls `reasoning.write_report` per language and posts the existing `slidebook-report` event per saved report (the bot already handles that event); the job's step reads "Writing the English report…", its failure goes through the same LIMIT → `held` → `slidebook-limit-reset` path. `record_report` answers at once with the job (the desktop panel follows it through `useJobs`, same as analysis jobs). **SM:** `makeReport` stops awaiting the result and relies on the events (it already sends `deliver`), and the Mini App `newreport` route returns the job id. Size **M**.

**Verify.** Request a report while the Claude limit is hit (or simulate with an exception containing "hit your weekly limit"): the job shows ⏸ held with the reset time, the bot asks ▶ Run / ✕ Drop after it, and the desktop list shows the request.

### 3.4 SB-04 A report short can spend voice, transcription and face-tracking tokens, then be refused for length

**Cause.** `report_shorts.render` (`app/report_shorts.py:1392`) raises "This short would run N s" only after `_stage_voice` (Gemini TTS, translation, `references()`), `_stage_subs` (Gemini transcription per clip) and `_stage_framing` have run.

**Fix.** Estimate at `make()` time: clips (`sum(range)`) + `THUMB_HOLD` + outro length (`_seconds(asset)`) + card time from the script's word count / `explainer.WPS[lang]` + `LEAD + TAIL` (+ `TITLE_HOLD` for contradictions) and refuse there with the same message; keep the render-time check as the last word. Also show the estimate in `ShortDefaultsPanel` next to the Make button. Size **S**.

### 3.5 SB-05 Mark shorts re-transcribes a video that already has a record

**Cause.** `shorts.transcript` (`app/shorts.py:39`) reads only `videos.transcript`; a debate or plain **record** of the same video (`db.latest_record(core.video_key(url))`) is never consulted, so *Mark shorts* after *Analyse* pays for a second whole-video Gemini transcription. The reverse direction is bridged only for report shorts (`report_shorts.video_for`).

**Fix.** In `shorts.transcript`, before `youtube_captions`/`gemini_transcribe`, take the newest record's `lines` (drop `speaker`, keep `t`, `d`, `text`, `langCode = rec['lang']`, `via = 'record'`) and store it as the transcript. In `core.process_job`, when the library has a transcript but no record exists for a `single` analysis, the existing `known` path already reuses it; also save that transcript as a record (`db.save_record`) so the two stores converge. Size **S**.

---

## 4. P1 — reliability bugs with evidence

### 4.1 SB-06 Opening a second window through `/api/open-window` creates a pywebview window from the server thread

**Evidence.** Log 2026-11-26 05:12–05:19: `Error handling request` ×5 from `server.open_window` → `desktop.Api.open_window` → `webview.create_window` → `IndexError: list index out of range` ×4 and `ValueError: signal only works in main thread of the main interpreter` (`webview/platforms/winforms.py:814`).

**Cause.** `SlideBookVideos.exe` (second launch) POSTs `/api/open-window` (`app/desktop.py:35`, `app/server.py:1716`); the route runs on the aiohttp thread and calls `webview.create_window` there. pywebview's WinForms backend installs a SIGINT handler during `create_window`, which only works on the main thread. Windows opened from the page through `window.pywebview.api.open_window` work because pywebview runs its JS API on its own thread.

**Fix.** Hand the request to the main thread: in `desktop.main`, after `webview.start`, poll a `queue.Queue` with `webview.windows[0].evaluate_js`? No; the clean way is to keep a `queue.Queue` of requests and run `webview.start(func=pump)` where `pump` loops `q.get()` and calls `webview.create_window(...)` from that start-function thread (pywebview documents `start(func)` as the place to create further windows), and have the route only `q.put(...)`. Verify by launching `SlideBookVideos.exe` while SlideBook is open: the Videos window opens, no traceback. If `start(func)` also fails, fall back to `webview.windows[0].evaluate_js("window.pywebview.api.open_window(...)")`. Size **S**.

### 4.2 SB-07 The log is 81 % noise: 470 `ConnectionResetError` tracebacks at ERROR level

**Evidence.** `grep -c ConnectionResetError data/slidebook.log` → 470 of 578 tracebacks, every one `Exception in callback _ProactorBasePipeTransport._call_connection_lost()`, i.e. a browser (OBS source, a `<video>` seek) dropping a connection.

**Fix.** In `server.run_forever` install `loop.set_exception_handler(handler)` that drops `ConnectionResetError`/`BrokenPipeError`/`ConnectionAbortedError` whose context message is `_call_connection_lost` and passes everything else to `loop.default_exception_handler`. Alternatively `asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())` before creating the loop (the app uses no asyncio subprocesses, only threads + `subprocess.run`). While there: replace the deprecated `webview.FOLDER_DIALOG` (`app/desktop.py:31`) with `webview.FileDialog.FOLDER` (8 warnings). Size **XS**.

**Verify.** Open `/output` in OBS, step pages, close OBS: no tracebacks for it in the log.

### 4.3 SB-08 `cannot schedule new futures after shutdown` (×33) — verify it is gone

**Evidence.** All 33 occurrences are dated 2026-11-26 05:xx, the same day `desktop.main` gained `os._exit(0)` after `webview.start()` returns ("exit cleanly" commit). None since.

**Fix.** Nothing to code unless it recurs. Add it to the verification sweep: `grep -c "cannot schedule new futures" data/slidebook.log` after a week of use must not grow. If it does, the remaining path is `updater.apply` (also `os._exit`) or a job thread outliving the loop; log the stack with `faulthandler` first. Size **XS**.

### 4.4 SB-09 Deleting or remaking a render while a window streams it crashes with `PermissionError WinError 32`

**Evidence.** Log: `PermissionError: [WinError 32] … data\media\shorts\v34-r1795647191847-1795647230.mp4` ×2 under `Error handling request`.

**Cause.** `report_shorts.make` (`app/report_shorts.py:614–618`) unlinks the old renders with `Path.unlink(missing_ok=True)`; `shorts.drop_render` (`app/shorts.py:1105`) and `report_shorts.make_thumb` (`:1106`) do the same. Windows refuses while the Videos window's `<video>` still holds the file. `videos._unlink` (`app/videos.py:157`) already retries on a timer but these paths do not use it.

**Fix.** Route every render/thumb deletion through `videos._unlink([paths])`; in `make`, unlink after the plan row is replaced so the UI stops streaming first. Size **XS**.

### 4.5 SB-10 Work folders survive failed renders

**Evidence.** `data/work/rshort-40-1795833229581` and `data/work/xtest` exist; the FileExistsError 183 (BUG-1968) came from exactly this. `fresh_work` now clears the folder on the next attempt, but failed renders still leave their folder.

**Fix.** `shorts.render`, `report_shorts.render`, `explainer._assemble`, `explainer.graphic_preview` already remove the folder on success; wrap each in `try/finally: shutil.rmtree(work, ignore_errors=True)` (keep the folder only when an env flag `SLIDEBOOK_KEEP_WORK=1` is set, for debugging). Startup sweep of `data/work/*` folders older than a day (part of SB-01 step 4). Size **XS**.

### 4.6 SB-11 The render queue worker dies on one bad plan and nothing restarts it

**Cause.** `shorts.queue_worker` (`app/shorts.py:970`) runs `get_plan(db.get_video(vid), pid)` at line 985 outside `shorts.run`; a plan removed meanwhile raises `ShortError`, a video deleted meanwhile makes `db.get_video` return `None` (`TypeError`). The exception leaves the `while True`, `_working` resets to False, and the task is only started again by the next `queue_add`/`_queue_report_short`. Items stay `waiting` with no error shown.

**Fix.** Wrap the loop body in `try/except Exception as e: log.exception(...); set_queue(vid, pid, 'failed', str(e)) (if the plan still exists); continue`. Add a safety kick in `on_start`: every 30 s, if any plan is `waiting|ready` and `not _working`, `ensure_future(queue_worker())`. Size **XS**.

**Verify.** Queue two report shorts, delete the first plan while it is `waiting`: the second still renders.

### 4.7 SB-12 A failed transcript is never retried

**Evidence.** Log: `transcript failed for video 30: [WinError 10054] An existing connection was forcibly closed` — a transient upload reset; the video then shows *Transcript failed* until someone presses *re-transcribe* inside the Short builder.

**Cause.** `shorts.transcribe_worker` stores `{lines: [], error}`; `db.next_untranscribed_video` (`app/db.py:383`) only selects `transcript IN ('', '{}')`, so a failed one is permanent. The retry button is only in the builder, not on the tile.

**Fix.** Store `{lines: [], error, attempts, nextAt}`; let the worker pick failed transcripts whose `nextAt` has passed, up to 3 attempts with 2/10/30-minute backoff; show *retry* on the Videos tile when `transcriptState === 'failed'`. Size **S**.

### 4.8 SB-13 The range fact-check (Gemini) fails permanently on one malformed reply

**Evidence.** Job 15: `Gemini returned invalid JSON: Unterminated string …` → status failed (the old debate path; the range path has the same code).

**Cause.** `analysis.analyse_transcript` (`app/analysis.py:497–506`) asks without `response_mime_type: application/json` and parses once; `analyse_debate` right below it retries 3× with JSON mode. `AnalysisError` is permanent in `core.worker`.

**Fix.** Give `analyse_transcript` the same `response_mime_type` and 3-try loop, falling back to `_loose_json` for a cut-off list. Or retire it altogether (see SB-16). Size **XS**.

### 4.9 SB-14 News ids are reused and legacy statuses linger

**Evidence.** `data/news/` holds `2.json` and `3.json` but the log has `news 4: _render failed` — story 4 was deleted; the next story will be `4` again and old Telegram buttons `nf:4:rep` will act on it. Story 2 has `status: "script"`, a state of the §14.4 flow that no longer exists, which `listing()` reports as still running.

**Cause.** `news.create` (`app/news.py:69`) uses `max(existing ids) + 1`. Nothing migrates statuses when a flow is removed.

**Fix.** Keep a counter in `settings` (`newsSeq`) and never reuse; on load, map statuses not in `{new, boarding, board, package, done, reported, failed, checking}` to `''`. Size **XS**.

---

## 5. P2 — logic, races and performance found by reading

### 5.1 SB-15 Every progress tick broadcasts the whole video, plans included (up to 175 KB), and the DB is scanned every 3 s

**Evidence.** `videos.plans` is 175 055 bytes for video 34, 107 685 for 38, 101 981 for 40 (face tracks, per-clip transcripts, voice word timings). `videos.publish(vid)` is called on every progress step of every job (`shorts.run.progress`, `videos.worker.step`, `report_shorts.work`) and sends `payload(v)` to every WebSocket client. `shorts.mark_worker` runs `db.list_videos()` (all rows, all JSON parsed) every 3 seconds forever; `queue_worker`, `status()`, `find_plan`, `find_sid`, `ensure_sids`, the modules sweep and `export_all` all scan every video.

**Fix.**
1. `videos.payload(v)`: strip `plans[].tracks`, `track`, `clipSubsList`, `clipSubs`, `report.voices`, `report.voice.words` (the frontend never reads them; `grep -rn "clipSubsList\|tracks" web/src` finds only unrelated words). Keep `report.voice.url/dur`.
2. `mark_worker`: query `SELECT id FROM videos WHERE tg LIKE '%"shorts": "pending"%'` (or keep a set that `mark-shorts` adds to) instead of `list_videos()`.
3. Add `db.plan_owner(pid) -> (vid, plan)` using a small in-memory index rebuilt on `update_video`, and use it in `find_plan`, `find_sid`, `queue_worker`, `status`.
Size **M**. **Verify:** WebSocket frames in DevTools during a report-short render stay under 20 KB; CPU of the idle app stays near zero in Task Manager.

### 5.2 SB-16 Two analysis engines; the Critique settings only steer the smaller one

**Evidence.** Settings → Critique shows Ridicule, Temperature, Max claims, Verdicts-in language and an extra instruction. Only `core._process_range_job` (range fact-check from the Videos window) reads ridicule/temperature/customInstruction (`app/core.py:1226–1231`, Gemini `analysis.analyse_transcript`). Links, records, re-analysis and everything the bot sends go through Claude (`core._analyse_record` → `reasoning.analyse`), which uses the house rules, `maxResults or 25` and the stance text only when the stance is not neutral/rationalist. Range books therefore lack speakers, exchanges, contradictions and the scorecard, and `analysis.py`'s docstring ("keep in step with factCheckCore.ts") describes the retired path. README §4.4 step 3 still says the Gemini debunker analyses links.

**Fix (recommended).** One engine: route the range fact-check through Claude on the record's lines inside the range (make or reuse the record with the SB-05 bridge, pass `lines[start:end]` to `reasoning.analyse` with `examine` from the critique), then delete `analysis.analyse_transcript`, `analysis.analyse_debate`, `analysis.build_cards`, `ridicule_tone_line`, `EXAMINE_TEXT` (the copy in `reasoning.py` stays) and the Ridicule/Temperature controls from `SettingsDialog`. Keep `build_debate_cards`, `scorecard_rows`, `_snap_*`. Size **M**. **Decided 2026-11-29:** the Gemini debunker goes (§7.1 item 2).

### 5.3 SB-17 The fallback Telegram bot still exists, pops a dialog on every launch while the studio bot is down, and duplicates the bot's code

**Evidence.** `app/bot.py` (366 lines), `BotDialog.tsx`, `/api/bot` routes, `--collect-submodules telegram` in `build.ps1`; SLIDEBOOK_PLAN §11.1 says it was removed, README §4.5.1 says it exists. `App.tsx:126` opens the dialog whenever `botNeedsSetup(botStatus)` is true (StudioMate's bot down or not logged in). BUG-1946 (409 lock) was caused by this bot sharing the token. The checklist/✅ Confirm code is duplicated in `bot.py` and `telegramBot.js`.

**Fix.** **Decision for Nishad:** (A) remove it: delete `app/bot.py`, the `/api/bot` routes, `bot.snapshot()` in `ws_handler`, `BotDialog.tsx`, the Telegram section of `SettingsDialog`, `tg.via === 'own'` branches in `shorts._tell`/`_video_message`, `telegram` from `build.ps1` and `requirements`, the `botToken`/`botUserId` settings; or (B) keep it but never auto-open the dialog (a line in Settings only). **Decided 2026-11-29: (A).** The studio bot is the only front door by design (§11.1). Size **M**.

### 5.4 SB-18 The app is not installable anywhere but this PC, although the installer says it is

**Evidence.** Hard-coded: `paths.STUDIOMATE = C:\KC_Assets\StudioMate`, `paths.REPORTS_REPO = C:\KC_Assets\K-Ai-Repo`, `report_shorts.STUDIOMATE_API = https://localhost:4000`, `reasoning.cli_path()` (Claude Code under the VS Code extensions folder), `relay.BOT_EVENT_URL` default. `Setup-SlideBook.ps1` and the updater present SlideBook as a free app for content creators; on another machine analysis fails with `ClaudeError('Claude Code is not installed…')` deep inside a job, uploads fail ("StudioMate is not answering"), the default outro/music are "(missing)", and `export` into the repo folder fails quietly.

**Fix.** Gather every machine dependency into one `paths.config()` read from `settings` (editable in Settings → "This PC") with env overrides; probe them at startup and show one status block in Settings ("Claude: found at …", "StudioMate: reachable", "Reports repo: …") instead of failing inside a job. Make Claude optional behind one setting as decided on 2026-11-25 (an API-key path through the Anthropic SDK in `reasoning.run`, same `schema` → `output_config`), so a copy without Claude Code still analyses. **Decided 2026-11-29: studio-only.** Skip the API-key path; keep `Setup-SlideBook.*` as the reinstall script; delete `release.ps1 -Publish` and `updater.py`; say so in README (§7.1 item 4). Size **S**.

### 5.5 SB-19 `remember_look` carries one book's crops and pose overrides into every new book

**Cause.** `db.remember_look` (`app/db.py:165`) excludes only `pages, notes, headings, sfx`; `crops` and `overrides` are keyed by aspect and belong to the pictures of one book.

**Fix.** Add `'crops', 'overrides', 'counter'` to `_PER_BOOK`. Size **XS**.

### 5.6 SB-20 A book change by another writer within 5 s of a local edit is dropped on this client

**Cause.** `useBook` (`web/src/lib/api.ts`) keeps the local copy when `cur.updatedAt > b.updatedAt`; local optimistic edits stamp `updatedAt = now + 5`. A page appended by the bot or the worker inside that window is discarded until the next broadcast.

**Fix.** Compare `rev` from the broadcast with the `rev` the client last wrote (the PATCH response carries the book: store `b.rev`), or shorten the window to 0.5 s. Size **S**.

### 5.7 SB-21 `/api/records` is O(records × jobs)

**Cause.** `server._record_summary` → `core.video_jobs(vkey)` → `db.all_jobs()` for every record. The Mini App's Videos list and the Reports tab call it.

**Fix.** Add `vkey` to the `queue` table (fill on enqueue via `core.video_key`), index it, and `SELECT … WHERE vkey=?`. Size **XS**.

### 5.8 SB-22 `make()` does Gemini and ffmpeg work inside the HTTP request

**Cause.** `report_shorts.make` (`app/report_shorts.py:635`) calls `thumb_state()` → `who()` (a Gemini vision call per picked photo) and `_item_frame()` (ffmpeg) to fill `report.thumb`. *Make all* (`report_shorts_many`) does it per point, serially, while the request waits.

**Fix.** Store only the saved thumb url (`_thumb_entry(...).get('url')`) in `make`; let `_stage_voice` or the render refresh it. Size **XS**.

### 5.9 SB-23 Small correctness items

- `server.pages_files` (`app/server.py:140`): a video that `core.video_page` cannot read is skipped but its `dest` file stays under `media/video`. Unlink on failure.
- `videos._translate` (`app/videos.py:254`): one chunk of the wrong length fails the whole subtitle job; retry the chunk once, then fall back to per-line translation for that chunk.
- `analysis._caller` (`app/analysis.py:77`): `inspect.stack()` on every Gemini call reads source files; use `sys._getframe()` and walk `f_back`.
- `App.tsx:378`: the keydown/paste `useEffect` has no dependency list and re-registers on every render; give it `[]` with refs (it already uses `bookRef`).
- `App.tsx:50`: `leftTab` defaults to `slides` with no book open, so the Slides tab is highlighted while the Book panel shows; default to `books` when `!book`.
- `report_shorts.references` is re-run inside `package_description` when `references is None`; fine, but `_stage_voice` already ran it — store `[]` not `None` when nothing was found so it is not looked up twice.
- `core.repin` persists `view`/`live` with the `clip` key; `control()` strips it. Harmless (startup pops it) but make `_persist()` one helper.
Size **S** in total.

---

## 6. P3 — UX gaps, documentation drift, dead code

### 6.1 SB-24 Documentation that no longer matches the code

| Where | Says | Reality / fix |
|---|---|---|
| `README.md` §4.4 step 3 | "Run the debunker. `app/analysis.py` is a port of … factCheckCore.ts" | Links and records are analysed by Claude (`reasoning.analyse`); only the range fact-check uses the Gemini debunker. Rewrite §4.4 and §4.4.1; drop "Change one and copy the change to the other" |
| `README.md` §4.5.1 vs `SLIDEBOOK_PLAN.md` §11.1 | fallback bot exists / was removed | Settle with SB-17 and make both say the same |
| `HELP.md` line 63 ("English words they mixed in stay in English with the Malayalam beside them") and StudioMate `TELEGRAM.md` line 424 ("with a Malayalam translation in brackets") | brackets | BUG-1987 forbids the bracketed meaning (`reasoning.MALAYALAM_RULES`). Fix both lines |
| `README.md` §2.1 "Make short: a new short from the range, opened in the Short builder" | | The button now adds the range to the render queue (`addToQueue`); the old `_short` quick crop is still reachable as a route and listed as "Quick crops" |
| `HELP.md` §6.1 / §6.3 call the tab **Analytics**; `README.md` §2 calls it **Reports**; code label is "Analytics" (`App.tsx:406`) | | Pick one word everywhere (the bot and Mini App say Reports) |
| `SLIDEBOOK_PLAN.md` §12.18, §14.6, §15.7 "Not yet" lists | | Still accurate; link them from here instead of repeating |
| `app/analysis.py` module docstring | "Keep the two textually in step" with `factCheckCore.ts` | Stale after Claude took over; rewrite with SB-16 |

Size **S**. Numbered headings are mandatory in StudioMate docs (`TELEGRAM.md`, `SLIDEBOOK_PLAN.md`); keep them when editing.

### 6.2 SB-25 No tests at all

**Evidence.** No `tests/` folder; `web` has only `tsc`. Every regression so far was found by Nishad in a real show or chat.

**Fix.** Add `tests/` (pytest in the venv) for the pure functions that break silently and are cheap to pin: `tts.ml_number`, `tts.malayalam_numbers` (the examples in SLIDEBOOK_PLAN §12.12), `tts.pronounce`, `tts.regroup`; `shorts.ends_of`, `shorts.edit`, `shorts.norm_keep`, `shorts.line_map`; `facetrack.smooth`, `facetrack.shots`, `facetrack.crop_x_expr` (term count under the ffmpeg cap); `report_shorts._clean`, `TIME_RE`, `citations`, `given_title`, `_tags`, `sequence_of`/`ids_of`; `analysis._secs`, `_part_ok`, `_merge_fragments`, `_loose_json`, `youtube_id`, `youtube_start`; `core.limit_reset_at` (the two message shapes in the log), `core._seg_groups`, `core.video_key`; `help_doc._filter`. Mirror a few in the web (`segments.ts`, `shorts.ts`) with a tiny node test runner. Run them in `build.ps1` before PyInstaller. Size **M** in total, **XS** per function; ideal work for a low-cost agent.

### 6.3 SB-26 Dead and legacy code to remove

- `POST /api/due` (`app/server.py:358`): no caller in `web/src`.
- `videos_action` `short` (`app/server.py:1321`, `videos._short`) and the "Quick crops" list in `VideoBrowser.tsx`: replaced by the render queue.
- `POST /api/videos/{id}/plans/{pid}/publish` with `privacy`/`publishAt`/`confirmed` (`app/server.py:1079`, `report_shorts.publish` parameters, `publish_prefs`): only `publish-private` is used; `PRIVACIES = ('private',)`. Fold into one route.
- `Job.status 'awaiting'` (`web/src/lib/types.ts:126`, `BooksPanel.tsx:35`): no such status is produced.
- `DROP TABLE IF EXISTS tg_users` on every start (`app/db.py:32`): a one-off migration; drop the line once every copy has started once.
- `app/import_studiomate.py`: a one-off importer with hard-coded paths; move under `tools/` or delete.
- `AssetBin` "Characters" tab: a placeholder ("Coming after the images") shown to the operator; hide it until it exists.
- `styles.video.hideOnPause`, `/api/cue` (navigator) are live; leave them.
Size **S**.

### 6.4 SB-27 Explainer (news → video) gaps

- No abort/retry route: `explainer._render` runs under `paths.scoped(('news', id))` but nothing calls `paths.abort(('news', id))`; add `POST /api/news/{id}/video/abort` and a button on the Mini App "Working" screen (**SM**: `miniAppReports.ts` `x/abort`, `telegramMiniAppPage.ts`).
- A render failure keeps `stage: 'package'` and `status: 'failed'`; the Mini App shows the error but the ✅ button text does not say "Try again".
- SLIDEBOOK_PLAN §15.7 lists the rest (3D cards, YouTube upload from the done screen, own photo per scene).
Size **S** for the first two.

### 6.5 SB-28 Operator-facing rough edges seen in the code

- `SettingsDialog` has its own `fixed inset-0` modal and Esc handler instead of `Dialog`; it ignores the dialog stack (Esc inside a nested `Dialog` also closes Settings). Rebuild on `Dialog` with `width="w-[760px]"`.
- `BooksPanel` persists its library prefs in `localStorage` directly (`slidebook:library`) while everything else goes through `uiSettings`; use `getUiSetting`/`setUiSetting`.
- `ReportsPanel.write()` shows "Claude is writing both… (3–6 min)" with no progress and loses it on reload (fixed by SB-03).
- Videos tile for a `failed` download offers *retry* but not the error text until the tile is selected; show the first 60 characters as the tile's title attribute.
- `ShortsShelf` loads `/api/reports` once on mount; a report written later shows as "Report N" until the window reloads; refresh on the `job` broadcast.
Size **S**.

### ✅ SB-29 — One-click debunk from the Telegram link menu (feature, Done 2026-11-29, BUG-1994)

**Ask.** Send a link to the bot and get back, with no further taps, one faceless vertical video: the most ridiculous statements from the original, each clip followed by a Malayalam voice-over debunking it.
**Built.** Mini App action `debunk` → bot queues the single-speaker fact-check with `debunk: true` → on the book's `done` event the bot asks for the Malayalam report alone → `POST /api/runs/<run>/shorts/debunk {chatId}` → `report_shorts.debunk` (Sonnet ranks the timed points, `_rank`; verdict tags as fallback) queues ONE multi-point report short → `work()` posts `slidebook-short-file` with the Telegram copy (or the failure) → the bot's existing handler sends the video. TELEGRAM.md §7.4.4 has the chain.
**Still owed by other items.** SB-03 (the report step is an unqueued 20-minute HTTP call: a Claude limit kills the chain, the chat only hears "Could not make the debunk short"); SB-04 (a multi-point short has no 3:00 guard, three 45 s clips plus cards run 3–4 min, so it is a vertical video, not a YouTube Short); SB-01 (the chain downloads the video twice and the full-res copy once). **Verified end to end 2026-11-29 21:21**: a Facebook link → book → Malayalam report 42 → 3 points → rendered short delivered to the chat; Nishad confirmed it arrived. Size **S**.

### ✅ SB-30 — The server runs as a window-less PM2 service (Done 2026-11-29, BUG-1995)

**Symptom.** SlideBook only listened on :8780 while `SlideBook.exe` was open on the desktop. After a reboot, or with the PC locked and the app closed, every bot link failed with `fetch failed` (queue row 444 retried five times on 2026-11-29) and nothing downstream (reports, debunk shorts) could start.
**Cause.** The aiohttp server lived inside the pywebview process; there was no entry point without a window and nothing started it at boot.
**Built.** `app/desktop.py --service` runs `server.run_forever()` with no window (waiting, not crashing, while a desktop copy holds the port). StudioMate `services.json` registers it as PM2 `slidebook` (`cwd ../SlideBook`, the repo's `.venv` python, `interpreter: none`, `PYTHONUTF8=1`, health `GET /api/state`), so `start.ps1` brings it up with the stack. `SlideBook.exe` started while the service runs gets 404 "no desktop shell" from `/api/open-window` and takes the existing thin-client path: a window on the running server, no second server. `build.ps1` now restarts the service after the queue is quiet, so a build still deploys server code; a server-only change is `pm2 restart slidebook`.
**Consequences for other items.** SB-06 (window creation off the main thread) can no longer be reached through the service — the service has no shell — but still applies to a desktop copy that owns the port. SB-18's `paths.config()` must keep the repo-relative `DATA` for the source run. The updater (`updater.start`) is not called in service mode; SB-18 removes it anyway.
**Verify.** `npx pm2 describe slidebook` online; with the PC locked, send a link with *Analyse and send to SlideBook* and watch the status message move. Size **S**.

### ✅ SB-31 — Pick-your-points debunk in the Mini App (feature, Done 2026-11-29, BUG-1996)

**Ask.** The other half of SB-29: open a report in the Mini App, see its points, tick several, build one debunk video from exactly those. Decided: the voice is the report's own language; at most five points.
**Built.** `rec/points` and `rec/debunk` ops in `miniAppReports.ts` (the latter gated on `can_slidebook`/owner, ids capped at 5); a **🎯 Debunk** button per report language line and `debunkScreen` (tick list, MainButton *Build the debunk video (n)*) in `telegramMiniAppPage.ts`; `report_shorts.debunk(ids=…)` skips the ranking when ids are given. TELEGRAM.md §7.4.5.
**Known rough edge.** The screen's instruction paragraph uses class `q`, which is only styled inside `.sb`/`.lenbox`; it renders as a plain paragraph. Add a top-level `.q` rule when next touching the page (a server edit restarts StudioMate's server for several minutes, so it was not done alone). **Unverified in a real chat.** Size **S**.

### ✅ SB-32 — Several links in one message: one menu, queued in order (feature, Done 2026-11-29, BUG-1997)

**Ask.** Paste several links, pick once, have them debunked one after another. Decided: one Mini App menu for the whole message.
**Built.** Bot `sendLinkBatchMenu` (a queue row per link, the first parked with `batch`), server `PendingLink.batch`, `/t/link` returns it, `/t/link/choose` refuses captures for a batch and sends `batch: [ids]`, the bot arms every row with the same action (own ack and status message each). SlideBook already serialises: one job at a time, one render at a time. TELEGRAM.md §7.4.6. **Unverified in a real chat.** Size **S**.

### ✅ SB-33 — AI cost per video, the 💰 line and /cost (feature, Done 2026-11-29, BUG-1998)

**Ask.** The Gemini token cost per project. Decided: per video link, USD, a line under each finished debunk short plus `/cost`.
**Built.** `activity` gains `vkey`, `tin_audio`, `tout_audio`, `tout_image`, `usd`; `analysis._logged` fills the modality shares and `paths._ctx.vkey` (set per analysis job in `core.process_job`; resolved from vid/run otherwise); the debunk ranking logs its Claude dollars; `db.prices`/`set_prices` (Settings → AI prices, `/api/prices`), `db.cost_for`, `db.cost_summary`; `GET /api/cost`, `/api/cost/summary`; `report_shorts.cost_line` in the delivered caption; bot `/cost` (owner). README §4.5.1a, TELEGRAM.md §7.4.7.
**Caveats.** Calls made before 2026-11-29 have no `vkey` (counted in the day totals, not per video). The 3.x Gemini rates are placeholders. Modality details depend on the SDK returning `*_tokens_details`; when absent, audio is priced as text (an under-estimate for TTS). Size **M**.

### ✅ SB-34 — Privacy blur: faces and phone numbers in clips from Facebook and Instagram (feature, Done 2026-11-30, BUG-1999)

**Ask.** S16 ML (video 50, a Facebook skin-care seller) showed the seller's face and phone number. Decided: on by default for Facebook/Instagram sources with a per-short switch; every face; local OCR; S16 re-rendered.
**Built.** `app/privacy.py`: `blur_clip(src, start, dur, out)` streams the segment through OpenCV between two ffmpegs — YuNet at 320 wide every 3rd frame with a 0.4 s hold for faces, OCR every 2 s with a 2-pass hold for phone numbers (8+ digits, `PHONE`), pixelated patches, same size/rate/audio as the source, so the render's crop, tracking and subtitles apply unchanged. `render()` uses a cached blurred copy per segment (`MODULES/blur-*.mp4`) when `privacy.blur_on(plan, video)`; `_item_frame` blurs the thumbnail frame of a private-platform video; `plan.blur` (bool) overrides the platform default (`shorts.update_plan`, the `debunk` route, the Mini App chip 🫥 on the tick list, `rec/points.blurDefault`).
**OCR engine.** Tesseract was chosen but its installer needs an elevated session (`winget … --scope user`: "No applicable installer"), so `privacy.engine()` uses Tesseract when it is on disk and **RapidOCR (ONNX, pip, installed) otherwise** — which is what runs today. Install Tesseract elevated to switch; nothing else changes.
**Speed.** About 5× real time on this CPU (8 s of 720×1280 took 43 s: RapidOCR ~3 s a pass, YuNet ~60 ms a detection). Acceptable for a background render; a long clip is slow.
**Known gaps.** A face the detector misses for more than 0.4 s shows (YuNet threshold 0.5; the poster face in the background was caught, the seller at 12 s was genuinely out of frame). The AI thumbnail already made for S16 was drawn from the unblurred frame and was not regenerated. The card background is `gblur=30` of the last frame and needs no blur. Size **M**.

### ✅ SB-35 — Update on YouTube after the title or description changes (feature, Done 2026-11-30, BUG-2000)

**Ask.** Section 4 of the publish panel only said "On YouTube ✓" once a short was up; an edited title or description had no way to reach the video.
**Built.** StudioMate `POST /api/slidebook/youtube/update {videoId, title, description, tags, thumbnailPath}` (`videos.update` of the snippet with the category read back first, optional `thumbnails.set`, privacy untouched). SlideBook `report_shorts.publish` now records what was sent (`publish.uploaded`), `publish_update` sends the package's current listing and refreshes that snapshot, `publish_status` adds `stale` (listing ≠ snapshot; an upload from before the snapshot counts as stale), route `POST /api/videos/{id}/plans/{pid}/publish-update`. `PublishPanel` re-reads the status after every package save (`saving` false) and shows **Update on YouTube** while `stale`. **Unverified against YouTube** (needs a real edited short). Size **S**.

### ✅ SB-36 — A failed Update opens the YouTube sign-in by itself (Done 2026-11-30, BUG-2001)

`YoutubeSignIn` gained `auto` (opens `/api/youtube/signin` once on mount) and `onSignedIn` (called when the retry poll succeeds); `PublishPanel` remembers which action failed (`failed: 'start' | 'update'`) and, for an Update that failed on the expired Google sign-in, renders the sign-in with `auto` and re-runs `update` once signed in. An Upload failure keeps the tap-to-sign-in behaviour. `build.ps1` now retries the exe copy for 10 s and, if the old exe stays locked, renames it aside (Windows held it open ~minutes after the last window closed on 2026-11-30). Size **XS**.

### ✅ SB-37 — Instagram Reels, public at once: the one exception (feature, Done 2026-11-30, BUG-2002)

**Decided.** Instagram's API has no private/draft state; Nishad allowed Instagram ONLY as an exception to the never-public rule, behind an explicit button and a confirm. YouTube and Facebook stay private/draft.
**Built.** StudioMate `upload/instagram.ts` (the Professional account behind the connected Page, `instagram_business_account`; REELS container with `upload_type=resumable`, the binary to the rupload URI, a poll of `status_code` until FINISHED, `media_publish`, the permalink), `routes/slidebookInstagram.ts` (`/api/slidebook/instagram/status|upload|upload/:id`; refuses without `confirmed: true`; same file roots as YouTube), scopes `instagram_basic` + `instagram_content_publish` added to `facebookAuth.SCOPES`. SlideBook `report_shorts.publish_instagram` / `instagram_status` (`report.instagram`), routes `POST|GET /api/videos/{id}/plans/{pid}/instagram`, the panel's **Instagram Reels** row with `askConfirm`, the Mini App's **📸 Post to Instagram (PUBLIC)** button with Telegram's confirm, `status()` lists `instagram`.
**Still needed from Nishad before it can work.** (1) The Instagram account made Professional and linked to the Kaipps Cafe Page; (2) the two Instagram permissions added to the Meta app's Facebook Login configuration (`FB_CONFIG_ID`); (3) one Facebook re-sign-in in StudioMate's Upload tab. Until then `/status` answers with the exact missing piece. **Unverified against Instagram.** Size **M**.

### ✅ SB-65 — Wider privacy blur, music removal, modern Malayalam (Done 2026-12-01, BUG-2038, BUG-2039)

**Ask.** "Along with phone numbers blur any brand name, addresses, social media handles from the original clip; remove the background music if you can." · "The Malayalam should be modern, as contemporary Malayalees use it — not സജീവ ഘടകം but ഔഷധഗുണമുള്ള രാസവസ്തു."
**Built.** `privacy.sensitive()`: phone, `@handle`, URL/domain, e-mail, PIN code, address words, the `blurWords` setting (Settings → Privacy, one per line) and `blurAllText`; OCR boxes go through it. `privacy.strip_music()`: Demucs (`demucs` exe or `python -m demucs`, two stems) on the cut clip, vocals muxed back; `report_shorts.render` → `clean(s0, sd)` cached module `voc-…` after the blur, short default `stripMusic` (on; Reports panel → Look), a missing Demucs logs and falls back to the clip. `reasoning.MALAYALAM_RULES` + `shorts.MODERN_ML` carry the modern-Malayalam rule; the example pair is the first usage row. Test `OnScreenText`. Size **M**.

### ✅ SB-64 — The usage dictionary and in-place editing on the report page (Done 2026-12-01, BUG-2036, BUG-2037)

**Ask.** "I need to add words to a usage dictionary, so you avoid those words and use the words I use — not സങ്കീർണതകളും but complications. How do I train Gemini?" · "Add the edit text button here as well."
**Built.** `app/usage.py`: Settings `usage` = `[{avoid, use, note}]`; `prompt_block()` rides on every `shorts._ask` prompt that mentions Malayalam and on `reasoning.language_rules('Malayalam')` (Claude's reports); `apply()` replaces exact whole words in scripts as they are saved (`_save`) and `apply_report()` in a Malayalam report before it is stored. Settings → Usage — my words. Report page: **✎ Edit text** per point (contenteditable headline + text, Save → `PUT /api/runs/{id}/items/{iid}/text` → `save_item_text`, derived scripts dropped). Test `UsageDictionary`. Size **S**.

### ✅ SB-63 — Own pronunciation table and closing line in Settings (Done 2026-12-01, BUG-2035)

**Ask.** "Where do I enter additional text for voice over that will not appear in the PDF/HTML report but for the narration? For example special instructions to ElevenLabs for pronunciation etc. and outro Like, Share and Subscribe."
**Built.** Settings `pronounce` = `{Malayalam|English|Both: {written: said}}`, applied first by `tts.pronounce()` (`user_pronounce`, whole word, case-insensitive, longest first); Settings `plug` = the closing line per language, read by `report_shorts.plug_line()` in `voice()`. `GET/PUT /api/settings` carry `plug`, `plugDefault`, `pronounce`; Settings → Voice shows the two closing-line fields with Reset and the pronunciation rows (language, written → said, ＋ / ✕). Test `OwnPronunciation`. Size **S**.

### ✅ SB-62 — Pictures in a popup; "Hear this point" on the report page (Done 2026-12-01, BUG-2034)

**Ask.** "Clicking on the images from Assets should open in a different tab or on a common popup window." · "From the report itself I should be able to render a single analytical and test the audio quality, instead of rendering the entire project."
**Built.** `AssetsPanel`: every picture opens a `Lightbox` (`Dialog`) with **Open in a tab** through `openExternal` (the server opens it; a popup's own `target=_blank` is swallowed by Edge, BUG-2010); file rows and report titles open the same way. `report_html`: in screen mode every point gets **🎙 Hear this point** → `POST /api/runs/{id}/items/{iid}/voice {lang}` (the page carries `data-lang`), the one narration played in place with the voice name, length and the words as spoken; the file is the same one the short uses later. Size **S**.

### ✅ SB-61 — The report editor (Done 2026-12-01, BUG-2033)

**Ask.** "Provide an edit interface to edit the report."
**Built.** `report_shorts.report_editable(run)` / `save_report(run, edit)` + `GET`/`PUT /api/runs/{id}/report-edit` (`db.set_run_result`): the shown fields are replaced, everything else in the run's JSON (frames, images, cover) kept; a point whose headline or text changed loses its derived scripts unless hand-edited, so the next voice reads the new words. `ReportEditor.tsx` (a `Dialog`), opened by ✎ Edit beside each report in the Assets tab. Also BUG-2032 (an unknown voice never falls back to a random account voice) and a tolerant `drop_render` (a file open elsewhere no longer blocks a delete). Size **M**.

### ✅ SB-60 — The Assets tab and the production number (Done 2026-12-01, BUG-2031)

**Ask.** "Add a right-panel Assets tab: all generated assets for the current video — the sequential production id (in every description), reports, all thumbnail iterations, voice-overs, images, video clips (outro etc) and anything used for the final render."
**Built.** `report_shorts.video_assets(vid)` → `GET /api/videos/{id}/assets`: production = the record id; reports from `db.list_runs(vkey, 'report')`; every `media/thumbs/r<run>-*.jpg` plus the plans' thumb/thumbH/series pictures; the voices and `narration-*.mp3`; frames, species pictures, the logo; source video, renders, Telegram copies, outro, music; subtitles, package text, modules. `make_thumb` no longer deletes the previous picture. `package_description` appends "Kaipps Cafe production #N · S<n> · Ep a/b". Web: `AssetsPanel` as the third right-panel tab in Shorts mode; each voice-over row opens its script (heading + body, from `script()`), editable — Save (`PUT …/script`), Re-voice (`POST …/voice`) — with the "as spoken" form (`tts.malayalam_spoken` / `english_spoken`) shown read-only (Nishad: "the text prepared for voice-over rendering should be editable in the Assets tab"). Also `narration_audio()` / `POST …/narration-audio` (BUG-2030). Size **M**.

### ✅ SB-59 — Upload fields for both thumbnails (Done 2026-11-30, BUG-2027)

**Ask.** "Just give the upload fields for both thumbnails vertical and horizontal."
**Built.** `POST /api/videos/{id}/plans/{pid}/thumb-upload {aspect, image}` → `thumb_upload()`: the base64 picture cover-cut to the aspect and kept as the short's thumbnail; for a series episode it is the series' picture for that aspect (`series.own[aspect]`) and every episode gets it with "Ep n" stamped. Mini App: **⬆ Upload mine** in `thumbPanel`, two file fields in the series box (op `thumbupload`, 8 MB); desktop wizard step 2: "Or upload yours" per aspect. Size **S**.

### ✅ SB-58 — The series picture from Nishad's own image (Done 2026-11-30, BUG-2026)

**Ask.** "I'll make the thumbnail and upload, you add the title and episode titles."
**Built.** A photo sent to the bot as a reply to the series question is downloaded (`PHOTO_DIR/series-<id>.jpg`) and posted to `POST /api/runs/{id}/series/{sid}/picture {path}`; `series_picture()` keeps it as the series base (`report.series.picture`) and, once the title is known, `series_title()` uses `compose_series_base()` — the image cover-cut to 9:16 and 16:9, the title drawn across the top in NotoSansMalayalam-Bold over a soft dark band with a shadow — then `stamp_episode()` per episode. No Gemini call. Size **S**.

### ✅ SB-57 — A series: one title, one thumbnail design, Ep 1…N (Done 2026-11-30, BUG-2024)

**Ask.** "The last batch is 16 points in 4 videos. There will be one thumbnail with a single title with Ep1, Ep2, Ep3, Ep4 in the thumbnail and title. So pose the challenge to make the thumbnail and title."
**Built.** `debunk()` tags every chunk's plan with `report.series {id, n, of, title}` when a pick makes more than one short, and posts `slidebook-series` (with three Gemini-suggested titles) to the chat; the Mini App's queued screen asks at once (`seriesTitleBox`, ops `series` / `seriestitles` / `seriestitle`); the bot's question carries the suggestions as buttons (`sbse:`) and takes a typed reply (`handleSeriesReply`). `series_title()` sets every episode's package title to `<title> — Ep n`, draws ONE picture per aspect with the title on episode 1 (`wizard_thumbs`, two Gemini calls for the whole series) and gives every episode that picture with "Ep n" stamped on by `stamp_episode()` (PIL: a dark rounded badge, bottom-right, NotoSansMalayalam-Bold) — Nishad: "a single image, vertical and horizontal, with only the episode number overlaid; separate thumbnails are expensive and useless"; `_short_thumbs` leaves a series episode alone until the title exists. `POST /api/runs/{id}/series {planIds}` joins existing shorts into a series (used for the first 16-point batch, S28–S31). Also `shorts.requeue_interrupted_plans()` at startup: a short left mid-stage by a restart goes back to waiting instead of hanging. Size **M**.

### ✅ SB-56 — Any number of points, in shorts of five (Done 2026-11-30, BUG-2023)

**Ask.** "I am allowed only 5 analytics. I should be allowed to add any number. The shorts should be made into multiple shorts of 5 analytics each. Follow all other rules."
**Built.** `report_shorts.debunk()` takes any number of `ids`, sorts them by time and cuts them with `chunks_of(ids, MAX_CLIPS)`; each run becomes its own plan through `make(force=True)` with the same `debunk` (chat, thumbnails) and `blur`, and the result carries `shorts: [...]`, `videos`, `total` beside the first short's fields. The Mini App's pick screen no longer stops at five (count line "N picked → M shorts of up to 5", button "Build M debunk videos"), the op passes up to 60, and the queued screen lists each short's points. Test `Chunks`. Size **S**.

### ✅ SB-55 — The upload wizard and the closing line (Done 2026-11-30, BUG-2022)

**Ask.** "As a rule always pose what the title has to be. When Upload to YouTube is clicked on the Mini App or on desktop start the wizard: select title, render thumbnails vertical and horizontal, add the description, citations, disclaimers, tags, render the video. Add a closing line in the narration: 'if you like the content please like share and subscribe, AI is not cheap!, support the channel @kaippscafe !!'"
**Built.** Narration: `PLUG` (English / Malayalam) appended to the last point after the studies line by `voice(plug=True)` from `_stage_voice`; `report.plug = PLUG_V` marks voices made with it; `tts.PRONOUNCE` says "@kaippscafe" as "Kaipps Cafe" and `tts.english_spoken()` gives the English path the same shown/said split as Malayalam (`narrate`). Description: `DISCLAIMER` (fair use, no medical/legal/financial advice) under the studies in `package_description`. Wizard API: `GET /api/videos/{id}/plans/{pid}/wizard` (package, both thumbnails, `needsRender`, queue state), `POST …/wizard-thumbs {title}` (both aspects redrawn with the title, `thumb`/`thumbH` recorded, chat copies), `POST …/rerender` (the same plan through its stages again; cached modules keep it to the changed cards). Desktop: `UploadDialog` is the four-step wizard. Mini App: the Upload button opens `uploadWizard()` (ops `wizard`, `titles`, `savepkg`, `wizthumbs`, `describe`, `rerender`, then `ytshort`), owner only. Test `ChannelPlug`. Size **L**.

### ✅ SB-54 — Thumbnails in the Mini App: shown, generated, re-worded, saved (Done 2026-11-30, BUG-2021)

**Ask.** "Are the portrait and landscape thumbnails available in the Telegram Mini App? If not put them in. If a thumbnail is not generated then generate it. Follow the process of title and image refinement and keep them available for download."
**Built.** `report_shorts.thumb_brief()` puts both thumbnails (`url`, `title`) on every row of `GET /api/runs/{id}/shorts`; the Mini App proxies them (`sbm/thumbs/…`, `FRAME` widened) and `thumbPanel()` shows each with its words and four actions: Generate / Draw again (`rec/thumb` → `thumb-auto`, which now records `thumbH` too), ✏️ Words (`rec/thumbtext` → new `POST /api/videos/{id}/plans/{pid}/thumb-text`, exact title pinned), ⬇ Save (Telegram `downloadFile` of the proxied picture; fallback to chat) and 📎 To chat (`rec/thumbsend` → `POST …/thumb-send` → the `slidebook-thumb` event with `asDocument`, which the bot sends with `sendDocument`, full size, with the ✏️ button). Verified: the served page's script parses, the status carries both pictures, a thumbnail went to the chat as a file. Not tapped through in Telegram itself. Size **M**.

### ✅ SB-53 — Both thumbnails for every debunk short; landscape to YouTube, vertical to Instagram (Done 2026-11-30, BUG-2020)

**Ask.** "Also generate a 16:9 version of the thumbnail and keep it available. It should be pushed by default to YouTube, the vertical thumbnail to Instagram."
**Built.** `_short_thumbs` makes both `ASPECTS` for every debunk short (`report.thumb` = vertical, `report.thumbH` = landscape; the `pictures` stage runs for every debunk short, not only when the chat asked). `_listing` (YouTube upload and update) sends the landscape thumbnail, falling back to the vertical one. `publish_instagram` passes `coverPath` = the vertical thumbnail; StudioMate's `/api/slidebook/instagram/upload` registers it (`upload/instagram.registerCover`, one hour) and the slide-remote server serves it at `<tunnel>/cover/<id>`, which goes to Instagram as the container's `cover_url`; without a tunnel the Reel keeps Instagram's own frame and the job notes it. Size **S**.

### ✅ SB-52 — Evidence tiers: fringe studies are named, graded and listed (Done 2026-11-30, BUG-2019)

**Ask.** "When fringe studies with zero clinical trials are quoted, mention the need for tier-one scientific evidence. Do not forget to include the studies in the description. Add a note in the description on why fringe studies are insufficient."
**Built.** `DEFAULT_HOUSE_RULES` Standard of evidence gains EVIDENCE TIERS: a non-tier-one study (cell culture, animal, small/pilot, observational, abstract, preprint, predatory journal, unregistered/company trial, unnamed "research") is named as the video gives it, graded, told what it cannot show, and set against RCTs + systematic review. `package_description` adds a "Why this evidence is not enough" paragraph when such evidence was cited (left out otherwise); `_mentions` lists the studies the video itself cited as the narration names them, so the description's studies block carries the video's sources as well as ours. Size **S**.

### ✅ SB-51 — Change the text on a thumbnail from the chat (Done 2026-11-30, BUG-2018)

**Ask.** "When you send a thumbnail, give an option to change the text in the thumbnail."
**Built.** The `slidebook-thumb` event (`report_shorts.send_thumb`) now names the thumbnail — `runId`, `itemId`, `lang`, `aspect`, the current `title`; the bot puts a **✏️ Change the text** button under the photo (`sbt:<run>:<items>:<ml|en>:<v|h>`, `sendPhotos(..., replyMarkup)`), the tap asks with a ForceReply carrying `(thumb r<run> <items> <lang> <aspect>)`, and `handleThumbReply` (anyone with the SlideBook grant) posts the words to `POST /api/runs/{id}/items/{iid}/thumb-text` → `retitle_thumb()`: the text is kept as `title` on the thumbnail entry, `make_thumb` pins it with `exact_title_line` (it beats a title inside the prompt), the picture is drawn once more and sent back with the button. Size **S**.

### ✅ SB-50 — Five points for a long-form video (Done 2026-11-30, BUG-2017)

**Ask.** "If the video is long form make 5 of the best ridiculous statements from the video. Don't worry about the length of the final video."
**Built.** `report_shorts.debunk(count=None)`: with no count given, a record longer than `LONG_FORM` (180 s) takes 5 points, else 3; `MAX_CLIPS` stays 5. A record's debunk options now carry `count` (`PUT /api/records/{id}/debunk-options {count}`), read by `POST /api/runs/{id}/shorts/debunk` when the body names none, so an operator can ask for five on a Short too. No cap on the finished length exists; the per-point clip trimming in `_moments` keeps each point's own clips tight and is unchanged. Size **S**.

### ✅ SB-49 — Hear the narration before the video (Done 2026-11-30, BUG-2016)

**Ask.** "Wouldn't it be a good idea to first hear the narration right before merging the video?" — the non-blocking form was chosen: send early, keep rendering.
**Built.** `report_shorts._send_voices(vid, pid)` runs in `work()` right after the voice stage: for a short with a chat (`report.debunk.chatId`) every narration file goes out as a `slidebook-voice-file` event (the bot's `sendAudio`), titled `n/N heading`, captioned with the tag, the voice and the length. The render continues; a wrong line is remade for one card (modules are cached). Size **S**.

### ✅ SB-48 — Sarcasm: the words and the delivery (Done 2026-11-30, BUG-2015)

**Ask.** "And sarcasm in the tone. I am really not this decent or polite." Then: "Add shit load of sneering. I am anything but polite."
**Built.** Words: `DEFAULT_HOUSE_RULES` Style replaces "no sneering" with SNEER — open contempt and mockery of the claim, the cure, the pitch, the logic, the dodge and the peddler's conduct and competence, a put-down in nearly every point and a cutting last line on every card, each jab earned by what the video shows (only the person's body, family, caste, religion of birth and private life are off limits); default tone `mocking`; `_translate` keeps the edge, `_condense` keeps it. Delivery: `tts.TONES` (plain / sarcastic / mocking / deadpan / angry) → an ElevenLabs audio tag sent ahead of the script for the v3/v4 models only (`ELEVEN_TAGS`; Gemini read such cues aloud, BUG-1986); `strip_tag()` cuts it from the alignment before `eleven_word_times()`, the cache key includes it, the characters are billed. `tone` in the short defaults (panel row **Tone**, default `sarcastic`), passed by `narrate()`. Existing voice-overs keep their files. Test `ToneTag`. Size **S**.

### ✅ SB-47 — Species pictures on the card (Done 2026-11-30, BUG-2013)

**Ask.** "When a plant or species is mentioned in the analysis, fetch the image from Wikipedia and overlay it for 2 seconds."
**Built.** After the voice stage, `report_shorts.species_pics(vo)` asks Gemini (`_species_in`) for every organism the narration names — the first word of the mention exactly as written, plus the English Wikipedia title — times it by `mention_time()` against the voice's word times (stem match, so a Malayalam ending still lands), and fetches the article's lead picture once with `wiki_picture()` (MediaWiki `pageimages` at 800 px → `media/pics/wiki-<sha>.jpg`; the REST summary resolves redirects and disambiguations through search; a miss is cached a week in the `wikiPics` setting). The card module takes each picture as a looped input for its `PIC_HOLD` = 2 s, fades it in and out through its alpha, shifts it to its moment and overlays it in the middle of the screen (`y=(H-h)/2`; it was bottom-centred for one build, Nishad asked for the middle), before the card's own fade; the module key carries the pictures so a change re-renders the card. Test `SpeciesMention`. Size **M**.

### ✅ SB-46 — Books: Ctrl+click selection and one delete for all; "the video does not say" (Done 2026-11-30, BUG-2012)

**Built.** `BooksPanel`: Ctrl/⌘+click toggles a book into an amber selection, a strip shows the count with **Delete N** and **Clear (esc)**, × on a selected book deletes the whole selection after one `Dialog` listing the titles; a plain click opens and clears. House rule (`reasoning.DEFAULT_HOUSE_RULES`) and the narration condense prompt: the subject is a video — "record" and "transcript" never appear, nothing is reported as not found or unclear; "the video does not say" or leave it out. Run 69 item 0.2 corrected by hand (the quote was കടലേം കപ്പലണ്ടിയും). Size **S**.

### ✅ SB-53 — One button makes the vertical and the landscape thumbnail together (Done 2026-12-01, BUG-2051)

**Ask.** "Remove all these useless, meaningless and confusing buttons. Make a single button to generate both Vertical and Horizontal thumbnail based on the image and text in the textbox and prompt." Also: a click on a made thumbnail showed its bare picture; "Vertical" gave a landscape; a drawn picture showed a stranger; long videos go to YouTube with the landscape thumbnail.
**Built.** The studio is: thumbnails made (left), photos of the people (right, only those with a face — `facetrack.image_faces`, cached as `faces:<url>`; a Facebook/Instagram source, whose faces are pixelated on purpose, says so), the picked picture, a words box, an optional prompt, **Generate vertical + landscape** and **Use this set**. `generate_set()` (`POST …/thumb-generate`) runs two Gemini image calls side by side, one per shape (each from its own picture in the set, else re-framed; no call when there is no prompt and the shape matches), lays the words on by code (libass, Malayalam shaped — the image model never draws letters) and links the two as `pair`. Gone: Finish (exact / with Gemini), Change with Gemini, Draw, the Vertical/Landscape switch and the style box. YouTube always takes the landscape thumbnail (`upload_thumbs`).

### ✅ SB-52 — The wizard shows the exact pictures that go up; YouTube deletions are noticed (Done 2026-12-01, BUG-2049)

**Ask.** "You should show me the Thumbnail and the final video in the Wizard preview. There is no guessing what will appear." Also: shorts with the wrong channel pronunciation were deleted on YouTube.
**Built.** `upload_thumbs(r)` is the one place that decides the pictures (YouTube: the landscape thumbnail, else the vertical; Instagram cover: the vertical), used by the YouTube listing, the Instagram post and `wizard_state` (`sends`). Step 5 shows the Instagram cover and the YouTube thumbnail beside the final video, with a red box where a channel would get a frame of Instagram's or YouTube's choosing. A review records the pictures as well as the render, so a thumbnail changed afterwards needs a new review. StudioMate `GET /api/slidebook/youtube/exists?ids=` answers which uploads still exist; `publish_status` forgets one deleted on YouTube (checked at most every ten minutes per video; when it cannot tell, it assumes the video is there). First run: 3 of 11 recorded uploads were gone and were cleared.

### ✅ SB-51 — The server refuses an Instagram post nobody reviewed (Done 2026-12-01, BUG-2048)

**Incident.** While fixing the Instagram upload, an agent resent video 62's Reel from the shell; it published (instagram.com/reel/DgZGr3lzL-T) with an old vertical thumbnail, never reviewed. The review gate was only in the dialog.
**Built.** `report_shorts.review()` (`POST /api/videos/{id}/plans/{pid}/review {video, renderedAt}`) records that the newest render was passed in the wizard; `publish_instagram` refuses unless `reviewed_ok()` — the newest render's url and time match the review. A new render needs a new review; the wizard's **✓ I watched it** calls the route and `wizard_state` returns `reviewed`. Video 62's Instagram record was cleared so the Reel can be posted again from the wizard once the public one is deleted.

### ✅ SB-50 — The final render is watched before the upload button appears (Done 2026-12-01, BUG-2047)

**Ask.** "The final render should appear here. Only after I review it, should the upload button appear."
**Built.** `wizard_state()` returns `video` (the newest render's URL) and `renderedAt`. Step 5 of the upload dialog plays it in a 9:16 player and offers **✓ I watched it — looks right**; until that is pressed for this render (`url@renderedAt`), the dialog has no upload button, and a new render needs a new review. Also (StudioMate, BUG-2044): the Reel's binary is now sent as one body with its length — the streamed upload never arrived, so Instagram sat "processing" a container whose uploading phase had not started.

### ✅ SB-49 — The source tag leaves the title for the description's last line (Done 2026-12-01, BUG-2045)

**Ask.** "These details should be included at the bottom of the description, remove it from the titles in future renders" — the uploaded title read *‹title› [FB 19mu9CDiag · #28 · S26]*.
**Built.** `report_shorts._listing()` keeps the title clean (a saved title that still carries `[tag]` loses it) and puts the tag on the description's last line, after the hashtags; it returns it as `sourceTag`, and the Instagram caption (`_caption`) ends with the same line. A short already on YouTube shows as stale, so its **Update** rewrites the title and description there. The card's on-screen tag (`card_ass`) and the Telegram captions are unchanged.

### ✅ SB-48 — An Instagram request limit is waited out, not a failure (Done 2026-12-01, BUG-2044)

**Ask.** "Instagram processing: (#4) Application request limit reached … if it's an Instagram limit, you have to automatically try uploading it later."
**Cause.** StudioMate polled the Reel container every 5 s (120 calls in the 10-minute window, per Reel) on a new Meta app with a small hourly allowance, and any Graph error failed the upload — two Reels had already died as "still processing after 10 minutes" from the same exhaustion.
**Built (StudioMate `upload/instagram.ts`).** Every Graph step goes through `graph()`: a rate-limit answer (codes 4, 17, 32, 613, 80001, 80002) is waited out — the minutes Meta's `x-business-use-case-usage` header names, at least 15, at most 60 — and the same step is sent again, for up to 20 h (the container lives 24 h), so nothing is uploaded twice. The status check runs every 20 s, and time spent waiting does not count against the 10-minute processing deadline. The wait is the job's `note` ("Trying again by itself at HH:MM"), which SlideBook copies (`instagram_status`) and the upload dialog shows in amber. A StudioMate restart during the wait still fails the job (jobs are in memory), as before. Verified 2026-12-01: the rate-limited Reel of video 62 was resent and went into the wait with the note.

### ✅ SB-47 — Sign in to Facebook from the upload dialog (Done 2026-12-01, BUG-2042)

**Ask.** "I want you to move the sign in button here, when sign in fails." The Instagram failure only printed StudioMate's advice, and StudioMate's own Facebook sign-in is buried in ClipManager → Export → Connect Facebook.
**Built.** The YouTube sign-in box (`YoutubeSignIn.tsx`) takes a `provider`: `facebook` opens `POST /api/facebook/signin`, which `os.startfile`s StudioMate's `/api/upload/facebook/start?standalone=1` in the default browser (the one signed in to Facebook). Standalone, StudioMate's callback has no opener to hand the Page list to, so it picks the Page itself — the only one by itself, several from a list (`/api/upload/facebook/pick`) — and the tab says "Connected to …". Meanwhile the box polls `GET /api/instagram/account` (→ StudioMate `/api/slidebook/instagram/status`) every 4 s for five minutes and, once connected, runs the Instagram post again. `needsFacebookSignIn()` picks the errors that mean "sign in" (StudioMate's wording: *sign in to Facebook*, *Instagram permissions*, *no Facebook page*); any other Instagram error stays a plain line. The box is in the upload dialog's channel list and in the Publish panel's Instagram row (`igError()` is the one line both show). Browser-unverified. Size **S**.

### ✅ SB-46 — Find shorts retired from the Videos screen; debunk clips are the complete idea (Done 2026-12-01, BUG-2041)

**Ask.** "Does Find shorts activate the same one-click debunk process or is this a redundant workflow?" — it was a second pipeline (transcript highlight reel, no fact-check, no narration) and dead weight beside Debunk, but its idea-span cut (setup → statement → where it lands, filler out) was better than the debunk's fixed window around a timestamp.
**Built.** The Short builder's *Find shorts* button and its hint are gone; the panel edits debunk plans and the range-built ones. The only way to a short from the Videos screen is the report's **Debunk** (or **+ Add current range** by hand). `report_shorts.idea_keep()` asks Gemini for the complete idea around a point — the lines within `IDEA_REACH` (120 s) either side, never across a preview or ad stretch, kept at most `budget` seconds (the point's clip time minus the pads), the point's own lines always in; the answer is kept per record, point and budget (`idea:<rec>:<t>:<budget>`, `[]` for a rejected one). `idea_ranges()` turns the kept runs into clip ranges padded before the first and after the last only; `segments()` plays them as the point's own moments (each later piece labelled with its own time), falling back to `_span`'s fixed window when Gemini fails or overruns. `shorts.find` and the bot's *Mark shorts in SlideBook* path are unchanged. Test: `IdeaRanges` in `tests/test_pure.py`. Browser-unverified. Size **S**.

### ✅ SB-45 — ElevenLabs as the voice of the shorts (Done 2026-11-30, BUG-2011)

**Ask.** "I have a subscription for ElevenLabs, can you plug it in?"
**Built.** `tts.provider()` picks `gemini` or `elevenlabs` (Settings → Voice: key `elevenKey`, `ttsProvider`, `elevenModel`; `ELEVENLABS_API_KEY` as the env fallback; a saved key alone selects ElevenLabs). `tts.eleven_voices()` lists the account's voices (10-minute cache), `GET /api/short-defaults` returns `voices: [{id, name, labels}]` for the current provider and the Reports panel's picker shows them (a saved Gemini name that is not in the account is said so, and the first voice is used). `_speak_eleven()` calls `/v1/text-to-speech/{voice}/with-timestamps` (`eleven_v4` by default — v4 and v3 have Malayalam, the v2 family does not), keeps the mp3 and its character times beside it, and `eleven_word_times()` turns them into the per-word times the card lights, falling back to silencedetect only if the alignment is missing; pace is still atempo, with the times rescaled. Every call is one `activity` row (`model=elevenlabs/<model>`, `tin` = characters) priced by the new `elevenlabs` line in AI prices (USD per million characters, $125 = the Starter plan's rate); `cost_line` names it apart from Gemini's tokens. A key made without the `voices_read` permission gets `ELEVEN_PREMADE` (the 20 standard voices) and a note in the panel; speech works with such a key. Verified on build 96: run 60 point 0.1 read in Malayalam by `eleven_v4`/George, 385 characters in 9.4 s, 50 words timed from the alignment. `voiceMl` in the short defaults (the panel's **മലയാളം** row) is the voice for Malayalam voice-overs, stored as an id or a NAME and resolved at speak time by `tts.resolve_voice()` — set to "Kaippally Malayalam" so it takes effect the moment that clone exists in the account; until then `voice` is used. Chemical formulas in a Malayalam script are spelled in Malayalam letter and digit names (`tts.chemical_spoken`: H2O → എച്ച് ടൂ ഓ, C6H12O6 → സി സിക്സ് എച്ച് ട്വെൽവ് ഓ സിക്സ്; a plain capitalised word is left alone), test `ChemicalFormulas`. Test: `ElevenWordTimes` in `tests/test_pure.py`. Size **M**.

### ✅ SB-44 — Regression after SB-40/SB-41: dead links, hidden package, missing studies; one-clip shorts (Done 2026-11-30, BUG-2010)

**What broke and why.** (1) **Links** — SB-41 moved the UI from WebView2, where pywebview handed `target=_blank` to the default browser, into a browser popup; Edge's popup blocker eats a popup's own `target=_blank` clicks. Fix: `lib/open.ts` — every outside link is opened by the server (`POST /api/open` → `os.startfile`), one capture-phase listener installed by `NoticeHost` on every page. (2) **The panel** — SB-40 collapsed the wizard into the Upload dialog and left a summary, so the titles, the thumbnail prompt and the description were no longer visible without opening it. Fix: `PackageWizard` shows them all read-only (thumbnail + prompt, the three titles with the chosen one marked, the description, the hashtags) above the Upload button; the dialog edits, never hides. (3) **The studies** — not from today: `references()` (build 74) cached a failed DOI lookup as `None` for ever, so S18's "Ngamjarus et al., 2010" (a Cochrane review) was never listed once one attempt missed, and sources named without an author-year ("WHO 2015 guideline", "CDC") were never covered at all. Fix: a miss is retried after a week; Crossref's bibliographic search is the fallback to Gemini's DOI, every candidate still verified; `_mentions()` lists the named sources under the same heading; `refresh_references()` / `POST /api/videos/{id}/plans/{pid}/references` and a **Re-check studies** button rewrite the block in a saved description without touching the text above it. (4) **One clip** — a source under 45 s, or points whose clips overlap by more than 30 %, plays its clip ONCE (the span of every point's moments), then every narration back to back (`one_clip` in `render()`, `SHORT_SOURCE`).
**So it does not happen again.** `tests/test_pure.py` (source tag, transcript review, citations, the studies block, the short tag) runs in `build.ps1` before anything is deployed; CLAUDE.md rule 7: nothing a panel shows may disappear when the UI is reorganised, and a UI change is clicked through in Playwright before it is called done. Size **M**.

### ✅ SB-43 — The video's id on everything made from it (Done 2026-11-30, BUG-2009)

**Ask.** "The short, the report, the title in the uploaded video all should contain the id of the video being debunked, so we all know what we are talking about."
**Built.** `core.source_tag(url, rec_id)` → `YT dQw4w9WgXcQ`, `FB 1124345660578699`, `IG C1a2b3`, else `host/last-part`, plus `· #<record>`; `report_shorts.short_tag(v, r)` adds `· S<n>`. It is printed: bold at the head of the report's source line (`report_html.render(source=…)`), on the short's analysis card (a small grey `Src` line at the bottom, `card_ass(source=…)`), in the delivered short's caption and the thumbnail captions, in the YouTube title (`_listing`: `title [FB … · #22 · S19]`, trimmed to 100 chars) and the Instagram caption, and first in the bot's PDF caption (`run.sourceTag` from `GET /api/runs/<id>`, also on `/api/reports`). A short rendered before this has no card line until remade. Size **S**.

### ✅ SB-42 — Reports: the wider opponent list, and the language is offered first (Done 2026-11-30, BUG-2008)

**Rules restated by Nishad 2026-11-30.** The reports exist to defeat theists, pseudoscience peddlers, ayurveda promoters, fake cures, magical remedies, modern superstitions, pseudo-history and anything against a safe secular civil democratic society — never to summarise politely (now the opening of `DEFAULT_HOUSE_RULES`, with the Perspective and concession bullets widened to match). A report never says what the video is NOT (SB-39). Before a report is written the chat and the app OFFER the language — English, മലയാളം or both — never a silent pair: bot `offerReportLanguage` (three buttons, `sbr:<recordId>:en|ml|both`, the typed request waits in `pendingReportRequests`) replaces the automatic pair after an analysis and after the 📄 New report reply; the Mini App's New report form has a Language choice (`rec/newreport` passes `language`). One-click debunk keeps its own chips (SB-39).
**Name the unstated premise (added the same day).** The first rebuild of the water-tasting reel said only "no benefit stated" and missed that the tip IS the water-memory / structured-water claim. A house-rules bullet now says: a tip that only works if a known pseudoscience is true is examined as that claim by name, with the evidence against it, even when the video never says it. To apply it without killing two Claude runs in flight, the new text was also saved as the `houseRules` override (equal to the file default) — **clear it (Settings → House rules → Reset, or `PUT /api/house-rules {text:''}`) after the next service restart**, or later edits to `DEFAULT_HOUSE_RULES` stay masked.
**Verify.** Records 22, 21 and 19 rebuilt in Malayalam under the new rules and delivered to the chat; 22 rebuilt again with the premise named. Size **S**.

### ✅ SB-41 — The desktop shell is gone: a PM2 service and a browser tab (Done 2026-11-30, BUG-2007)

**Why.** The exe was the dependency that actually hurt: 7-minute PyInstaller builds, the locked exe after a window closed, orphan WebView2 trees, the window-off-main-thread crash (SB-06), the updater and installer story (SB-18). The UI already ran in a browser.
**Built.** `app/desktop.py`, `app/updater.py`, `launcher/`, `release.ps1`, `Setup-SlideBook.*`, both exes removed; `app/server.py` is the entry (waits for a held port instead of crash-looping; `VERSION` lives there), PM2 `slidebook` runs it (`services.json`); `build.ps1` is typecheck + Vite + bump + `pm2 restart slidebook` when idle; `SlideBook.cmd` / `SlideBook Videos.cmd` open the browser; `/api/update` returns the build stamp and the page writes it into the tab title; `/api/folder-dialog` (tkinter in a helper process) replaces pywebview's folder picker; `windows.ts` is a plain `window.open`. SB-06 and the exe half of SB-18 are closed by this. Size **M**.

### ✅ SB-40 — One Upload button, one full-screen dialog, one click to both channels (Done 2026-11-30, BUG-2006)

**Decided.** YouTube stays Private only (the switch is a fixed label); channels are YouTube + Instagram; desktop only.
**Built.** `UploadDialog.tsx` (the old wizard's thumbnail editor, titles, description, hashtags and autosave, plus a channel list — YouTube *Private*, Instagram *public the moment it is processed* — and one accept button that saves the package then runs `usePublish.start`/`update` and `useInstagram.postNow` side by side, each with its own status line, the YouTube sign-in opening by itself on an expired token). `PackageWizard.tsx` is now the summary: title, one **Upload…** button, where the short stands on each channel (with *Update on YouTube* when stale), copy and folder buttons. `useInstagram.postNow` skips the confirm the dialog already carries in its channel line. Size **M**. **Browser-unverified.**

### ✅ SB-39 — Debunk options (reports, thumbnails) and "never say what the video is not" (Done 2026-11-30, BUG-2004)

**Ask.** A report summary read "a one-line food reel: no debate, no religious argument". One-click debunk should offer: English report, Malayalam report, vertical thumbnail, landscape thumbnail — the thumbnails asked again after the transcript, and available in the Mini App for a selected video. Every option is a Gemini charge.
**Built.** `reasoning.write_report` rule: never describe what the video is NOT; a product/cure video is examined as its claim. Thumbnails gain an aspect (`ASPECTS`, `_thumb_key(..|h)`, `thumb_state/save_thumb/draft_thumb/make_thumb(aspect)`), `auto_thumb` (draft if needed + draw + `slidebook-thumb` to the chat), `_short_thumbs` run first in `work()` for `report.debunk.thumbs` (the vertical one becomes `report.thumb`), `POST /api/videos/{id}/plans/{pid}/thumb-auto`, `GET/PUT /api/records/{id}/debunk-options`; the `slidebook-record` event now fires for a debunk job with no speaker labels and carries `debunk`. Mini App: an options box under *One-click debunk* (chips, Malayalam on by default), 🖼 Vertical / Landscape buttons per rendered short on the video screen (`rec/thumb`). Bot: `debunkJobOptions`, the transcript message with ☐ Vertical / ☐ Landscape toggles (`sbo:`), `makeDebunk` reading the record's options and writing each report picked. **Instruction box (added the same day):** an optional free-text field under the chips (`debunk.note`, ≤ 2000 chars) goes to the analysis as `expectation` and to each report as its `request` (so it is also learned into the report preferences, like a typed New report request). TELEGRAM.md §7.4.4, HELP.md. **Unverified with a real link.** Size **M**.

### ✅ SB-38 — Transcript review: Gemini's commentary is not speech (bug, Done 2026-11-30, BUG-2003)

**Symptom.** "The transcript does not contain…", "[Music]", "I cannot transcribe this audio" came back as transcript lines for a silent or refused part and were analysed, cited and read aloud.
**Fix.** `analysis.META_LINE` + `is_meta_line(text)`; the part assembly in `transcribe` drops such lines (and empty ones) and logs one WARNING per part with the first example. English-only patterns on purpose (Gemini comments in English whatever the audio). Tested on 23 samples including near-misses ("I cannot believe they sell this", "This cream does not contain steroids", "I am sorry for your loss, he said" all kept). Size **XS**.

---

## 7. Suggested order of work

1. **Week 1 (stop the bleeding):** SB-07 (log noise, so the next items are visible), SB-11, SB-09, SB-10, SB-13, SB-14, SB-06 — all XS/S, no decisions needed.
2. **Week 1–2:** SB-01 in two steps: the GC with dry-run first (safe, visible win), then the vkey dedupe. SB-02 beside it (same files).
3. **Week 2:** SB-05, SB-04, SB-15, SB-12.
4. **Decided (§7.1), ready to start:** SB-03 (queue reports), SB-16 (one engine), SB-17 (remove bot), SB-18 (studio-only paths).
5. **Any time, any agent:** SB-25 tests, SB-24 docs, SB-26 dead code, SB-19/21/22/23 small items.

### 7.1 Decisions — made by Nishad on 2026-11-29

All four were asked and answered. Agents implement these; do not re-ask.

1. **SB-01 — delete the full-resolution copy after the render.** Playback keeps the 720p copy. The `-full` download happens only when a report short for that video is about to render, and `gc_all` deletes it once no queued or rendering plan still needs that video. `fullRes` stays as the render-quality switch; it no longer means "keep the file".
2. **SB-16 — retire the Gemini debunker.** One engine: the range fact-check runs through Claude on the record's lines. Delete `analysis.analyse_transcript` and the Ridicule/Temperature controls as the item says; the Critique **custom instruction** moves onto the Claude prompt (`examine`).
3. **SB-17 — remove the fallback bot (option A).** Delete `app/bot.py` and everything the item lists. When the StudioMate bot is down, the Videos window shows a status line only.
4. **SB-18 — studio-only app.** The "free app for creators" story is dropped. Paths gather into one `paths.config()` with the current machine's values as defaults; `Setup-SlideBook.*` stays as Nishad's own reinstall script; delete `release.ps1 -Publish` and `updater.py`; README stops promising a standalone product. The optional API-key path for Claude is **not** needed.

### 7.2 What not to do

- Do not change the clip/segment stepping logic (`core.control`, `ClipLayer`, `SlideCanvas`) without a live test on the OBS output: it was tuned over several days (SLIDEBOOK_PLAN §11.5) and is the on-air path.
- Do not touch `tts.malayalam_numbers`/`PRONOUNCE`/`_latinise` prompts without the tests from SB-25 in place; three bugs (BUG-1971/1972/1986) live there.
- Do not put a `system_instruction` on the TTS model (rejected, BUG-1986) or a bracketed cue in the spoken text (read aloud).
- Do not make report shorts anything but Private on YouTube (`PRIVACIES`, and StudioMate refuses too).
- Do not remove `shorts.fresh_work`, `paths.run`/`scoped`/`abort` or the `no-store` header on `/media/video/*`: each closes a known incident.

---

## 8. Verification checklist (run after any batch)

```powershell
# SlideBook repo
cd C:\KC_Assets\SlideBook
.venv\Scripts\python.exe -m compileall -q app
cd web; npx tsc --noEmit; cd ..
# log health: real errors only
Select-String -Path data\slidebook.log -Pattern ' ERROR ' | Where-Object { $_.Line -notmatch 'ConnectionResetError|_call_connection_lost' } | Select-Object -Last 20
# disk
Get-ChildItem data\media -Directory | ForEach-Object { '{0,-10} {1,8:N0} MB' -f $_.Name, ((Get-ChildItem $_.FullName -File | Measure-Object Length -Sum).Sum / 1MB) }
# queue and jobs
Invoke-RestMethod http://127.0.0.1:8780/api/jobs | Where-Object status -in failed,held | Select-Object id,status,step,error
Invoke-RestMethod http://127.0.0.1:8780/api/videos | ForEach-Object { $_.plans } | Where-Object { $_.queue } | Select-Object id,title,@{n='state';e={$_.queue.state}},@{n='error';e={$_.queue.error}}
```

End-to-end smoke (needs the StudioMate bot up): send one YouTube link with *Analyse and send to SlideBook* (single speaker); expect one download, one record, one book, the ▶ Put on air button, both report PDFs; then *Make English short* on one point; expect S-numbered short in the Shorts tab, a Telegram copy, and *Upload to YouTube (private)* reporting a private video. Finally `/sb next` steps the book on air and `/output` in OBS follows.
