# SlideBook — Gap Review: intent, workflow, screens, tokens (2026-12-03)

Written for the agents who will review and fill it. It is a companion to [FIX_PLAN.md](FIX_PLAN.md), not a replacement:
FIX_PLAN lists bugs with evidence (SB-01 …); this document asks a different question — **does the software, as it stands
today, do what it is for, by a path an operator can follow, without paying twice?** Every item below is a GAP-NN with an
empty **Findings** slot. An agent takes one item, verifies it against the code, writes what it found in that slot, and
either fixes it or hands it back with a sharper question.

**Decisions are in (2026-12-03).** Nishad answered every open question; §9 has his answers. The items they settle say
**Decided** and point there. The target product in one line: **one window whose tabs follow the work — Video →
Transcript → Virality → Debunk → the wizard's steps → Made, with slide books as an optional side tab; every video at
least ten minutes; nothing beyond transcription and a virality score spent until the operator chooses Debunk.** Start
with §8.

Reviewed: the working tree at commit `c15da39` plus the 22 uncommitted files of 2026-12-03 (`takes.py`, `reception.py`,
the prompter, the thumb host), `app/*.py` (≈ 15.9k lines), `web/src` (≈ 11k lines), `HELP.md`, `README.md`,
`docs/RENDER_PIPELINE.md`, StudioMate `SLIDEBOOK_PLAN.md` §11–§16 and `TELEGRAM.md` §6.4–§7.4, the Mini App
(`telegramMiniAppPage.ts`, `miniAppReports.ts`), `telegramBot.js`, the bug tracker (144 resolved under `slidebook` since
2026-11-23; 55 on 2026-12-01 alone), `data/slidebook.log` and `data/media` as of today.

---

## 1. How to work from this document

### 1.1 What this is and is not

- It is **not** a bug list. Reliability bugs with log evidence are in FIX_PLAN §3–§6; the ones still open are listed in
  §1.3 because several gaps here cannot close until they do. Do not copy them here and do not re-investigate them.
- It **is** a review of four things the operator asked about: the **intent** (what SlideBook is for, as the code now
  says), the **workflow** (is each path linear, does each screen lead to the next), **token use** (where every AI call
  goes, what is cached, what is spent before anybody has decided anything) and **duplication** (the same job done twice,
  by code or by the operator).
- A GAP item may turn out to be intended. Then the finding is "intended, because …" and the item is closed with a line
  in `HELP.md` or `SLIDEBOOK_PLAN.md` that says so — a gap that is only undocumented is still a gap.

### 1.2 Item format, and how to fill one

Each item: **Evidence** (file and line as of 2026-12-03), **Why it matters**, **Gap**, **Direction** (a fix the reviewer
believes in; not an order), **Check** (how the next agent proves it closed), **Size** (XS < 1 h, S ≈ half a day, M ≈ a
day, L = several days), **Decision** when Nishad must choose first, and **Findings** — empty.

To fill an item:

1. Register it in the bug tracker (`POST http://localhost:4010/api/bugs`, module `slidebook`, `tags: ["gap-review",
   "GAP-NN"]`, `type` `bug` or `feature`), PATCH `investigating`. Skip silently if :4010 is down.
2. Read the files the Evidence names **in full**; line numbers drift daily in this repo.
3. Write **Findings** in two to six lines: what you confirmed, what was wrong in the item, what you changed or recommend.
4. If you fixed it: PATCH `resolved` with `cause`/`fix`/`files`, change the heading to `✅ GAP-NN …`, add
   `Done YYYY-MM-DD, BUG-NNNN, build N`. Rules of the repo apply (`CLAUDE.md` §2): tests in `tests\` for any changed text
   rule, Playwright on any UI change, "Build N is running".
5. If it needs Nishad: leave the heading, write the question in **Findings** as one line he can answer yes/no, and list
   it under §9.

### 1.3 Still-open FIX_PLAN items this review leans on

| FIX_PLAN | Still open as of today | Which GAP items wait on it |
|---|---|---|
| SB-01 downloads ×4, no GC | yes — `data/media/video` 13.1 GB, `modules` 10.5 GB (404 files), `shorts` 4.7 GB, `maps` 1.0 GB for 29 files | GAP-21 |
| SB-03 report writing not queued | yes — `server.record_report`, `_write_reports` still inline / fire-and-forget | GAP-05, GAP-13 |
| SB-04 length refused after spending | yes, and inverted by the 600 s floor (see GAP-10) | GAP-10, GAP-18 |
| SB-05 Mark shorts re-transcribes | yes (`shorts.transcript` reads only `videos.transcript`) | GAP-16 |
| SB-15 whole-video broadcast every tick | yes | — |
| SB-16 two analysis engines (decided: one) | yes — `analysis.analyse_transcript`, Ridicule/Temperature still in Settings | GAP-23 |
| SB-17 fallback bot (decided: remove) | yes — `bot.supervise()` still started at `server.py:2401`; `BotDialog` still auto-opens | GAP-23 |
| SB-18 studio-only paths | yes | — |
| SB-22 `make()` does Gemini/ffmpeg in the request | partly — `make()` still calls `thumb_state()` (`report_shorts.py:816`) | GAP-11 |
| SB-24 docs drift | yes, and wider now (§6) | GAP-24 |
| SB-26 dead code | yes | GAP-23 |
| SB-27/28 explainer and operator rough edges | yes | GAP-07 |

---

## 2. What SlideBook is for — the intent, as the code now says it

### 2.1 The one sentence, then and now

**Then** (SLIDEBOOK_PLAN §1–§10, 2026-11): a video link becomes a *book* of 3D fact-check and fallacy cards that Nishad
steps through on air in OBS, driven from his phone.

**Now** (HELP §2, §6.3, the Shorts tab, `report_shorts.py`): a video link becomes, with no further taps, a Malayalam
fact-check report and a **ten-minute** narrated vertical video of the speaker's worst statements, titled, thumbnailed,
described, uploaded Private to YouTube and posted to Instagram — plus a public report site, news explainers, a camera
teleprompter with an auto-cutting take editor, and a permanent catalogue of everything made.

The on-air book is still there and still works (FIX_PLAN §7.2 protects it). But by line count the product is the video
factory: `report_shorts.py` is 5,109 lines; the book, the canvas and OBS control together are under 2,000. The router
(`CLAUDE.md`) still describes the first sentence. **This is the root intent gap**: the app's name, its first screen, its
help's first chapter and its OBS instructions describe the thing that is now the smaller half.

**Settled 2026-12-03 (§9).** SlideBook is a **reaction-video workshop**. A source video is transcribed and scored for
virality. If it is worth it, it is debunked into a report in its own language and one or more ten-minute videos, grouped
as series. Slide books for OBS are an optional output the operator asks for. The work happens in one window.

### 2.2 The products, as of today

| Product | Made by | Enters from | Lands in |
|---|---|---|---|
| **Book** on air (cards + clip, OBS `/output`) | `core.process_job` → Claude `reasoning.analyse` | bot link menu *Analyse*; desktop Book tab | main window, `/output`, `/sb` on the phone |
| **Report pair** (EN + ML, HTML/PDF, optional public site) | `reasoning.write_report` | every analysis (automatic); Mini App *New report*; Analytics tab | Mini App Reports, `K-Ai-Repo`, chat PDFs |
| **Report short** (one or many points, ≥ 10 min, vertical) | `report_shorts.make` → `work` → `render` | ten places (§3.2) | Shorts tab, chat, YouTube Private, Instagram |
| **One-click debunk** (Claude picks the points) | `report_shorts.debunk` + `_rank` (Sonnet) | link menu; Videos window 🎯; Slides tab 🎯 (`from_book`) | a *draft* on the Shorts tab |
| **Series** (one title, Ep n) | `make_series`, `compose_series_base` | a pick of > 5 points (now never: `parts = [ids]`, line 936) | Shorts tab, chat |
| **Explainer** (text/news → storyboard → scenes) | `explainer.py` (Claude board + Gemini pictures) | Mini App *News* tile | `data/news/`, chat |
| **News short / news report** | `news.py` | news link or pasted text | Mini App, public site |
| **Camera take** (teleprompter + Autocut) | `takes.py`, `Prompter.tsx` | wizard Audio step ● Record | the point's clip part |
| **Made videos** (lasting record, re-thumbnail, Send to YouTube) | `made.py` | Videos window third tab | YouTube |
| **Reception** (audience from YouTube comments; uncommitted) | `reception.py` → Sonnet | *every* YouTube link, automatically (BUG-2112) | Videos card, chat |

### 2.3 Who it is for

One operator (Nishad) on one PC; viewers in Telegram who may send links and read reports; the public on YouTube,
Instagram and the report site. The code treats the Telegram sender and the desktop operator as the same person with two
front doors, and HELP is written for both at once (`<!-- for: … -->` filters). That is right for today; GAP-01 asks whether
the two doors should keep diverging.

---

## 3. The workflow, traced

### 3.1 The happy path from Telegram (one-click debunk)

| # | Step | Where | AI calls (5-point short, worst case) | Operator taps |
|---|---|---|---|---|
| 1 | Link arrives; bot answers *⚙️ Choose what to do* | `telegramBot.js:1436`, Mini App `linkScreen` | — | 1 |
| 2 | *One-click debunk*; chips: ML report (on), EN report, vertical thumb, landscape thumb; instruction box | `telegramMiniAppPage.ts:263, 316–332` | — | 1–3 |
| 3 | Reception check (uncommitted, auto) | `reception.check` | **1 Sonnet**, up to 900 comments | 0 |
| 4 | Download; transcribe in 60 s parts | `core._process_job`, `analysis.gemini_transcribe` | N parts (audio tokens) | 0 |
| 5 | Chat asks about thumbnails *again* | `telegramBot.js:3210–3217` | — | 0–2 |
| 6 | Claude fact-check → book | `reasoning.analyse` (Opus, effort high) | **1 Opus** | 0 |
| 7 | Malayalam report (and English if ticked) | `reasoning.write_report` (Opus) | **1–2 Opus** | 0 |
| 8 | Rank the worst points | `report_shorts._rank` (Sonnet) | **1 Sonnet** | 0 |
| 9 | **Draft** saved; chat: *✎ Open the draft* | `debunk` → `make` | 0 (`thumb_state`, no Gemini) | 0 |
| 10 | Wizard 1 Title: three suggestions | `package_titles` | 1 Gemini | 1 |
| 11 | Wizard 2 Thumbnails: studio; nothing drawn on entry | `ThumbStudio`, `generate_set` | 0 — or per *Generate*: 2 image + up to 6 reads + up to 4 redraws + 1 bare (GAP-12) | 0–n |
| 12 | Wizard 3 Audio: prefilled pictures | `pictures_auto` → `_species_in` | **5 Gemini** (one per point) + Wikipedia | 0–n |
| 13 | Wizard 4 Description | `package_description`, `references`, `_mentions`, `mention_links` | 1 + 1 + 1 + 1 Gemini | 1 |
| 14 | Wizard 5 Render: `rerender` → queue | `work` | see below | 1 |
| 14a | *pictures* stage (Telegram debunk only) | `_short_thumbs` → `auto_thumb` ×2 | 2 prompt + 2 image + up to 6 reads (both aspects, **chips ignored**, GAP-09) | 0 |
| 14b | *voice* | `_stage_voice` | `references` again (1 `_mentions` + links), per point: 0–1 translate, **up to 3 `_fit_once`** with 12 k chars of transcript, 1 latinise, 1 TTS; `_species_in` **again** per point unless `picsAuto` text matches (GAP-14); score voice 1 TTS | 0 |
| 14c | *subtitles* | `_stage_subs` | **1 Gemini audio transcription per clip** (5) although the record covers those seconds (GAP-16) | 0 |
| 14d | *framing*, *rendering* | local | 0 | 0 |
| 15 | Telegram copy, delivery, cost line | `telegram_copy`, `_deliver`, `cost_line` | 0 | 0 |
| 16 | Watch; *I watched it*; upload YouTube Private (+ Instagram) | `review`, `publish_*` | 0 | 2–3 |

Worst-case count for one five-point debunk: **≈ 3–4 Claude calls and 40–60 Gemini calls**, of which roughly half are
spent on three things the operator did not ask for by name: narration lengthening to the ten-minute floor, thumbnail
spelling verification, and re-transcribing clips the record already covers. §4 itemises them.

### 3.2 Ten ways to start a short

All reach `report_shorts.make()` (a draft) or `rerender()` (a render). The operator sees ten buttons with six names.

| # | Control | Surface | Call | Result |
|---|---|---|---|---|
| 1 | *One-click debunk* | Mini App link screen | bot → `/api/runs/{id}/shorts/debunk` | draft |
| 2 | *🎯 Debunk* → tick points → *Build* | Mini App video screen (`debunkScreen`) | `rec/debunk` → same route with `ids` | draft |
| 3 | *🎯 One-click debunk* | Videos window, under the timeline (`VideoBrowser.tsx:431`) | `/api/videos/{id}/debunk` → `_after_job` | draft |
| 4 | *🎯 One-click debunk* | Slides tab (`/api/books/{id}/debunk`, `from_book`) | draft laid out as the book | draft |
| 5 | *Make English short* / *Make മലയാളം short* | report page iframe (`report_html.py:338–339`) → `ThumbDialog` | `/api/runs/{id}/items/{iid}/short` | draft |
| 6 | *Make … short* / *Remake* | `ShortDefaultsPanel.tsx:182–183` (main window right panel) | same, `force` on Remake | draft; **Remake deletes the old renders first** (`make`, line 787) |
| 7 | *Make all* | `ShortDefaultsPanel.tsx:198` | `/api/runs/{id}/shorts` (every timed point) | one draft per point |
| 8 | *Render ML* / *Render EN* | `ClipTray.tsx:109–110` (the collection strip) | `ThumbDialog` → `/short` | **a draft, despite the label** |
| 9 | *Debunk* (blue) | Shorts tab draft tile (`ShortsShelf.tsx:223`) | `/rerender` | **a full render with no title chosen** |
| 10 | *Render & upload* | Upload wizard step 5 | `/rerender` | render |

### 3.3 Where the path forks against itself

- **Two renders for one short.** The wizard renders at step 5 (after title, thumbnails, audio, description). The Shorts
  tab's *Debunk* button (row 9) renders the same draft with none of those — then `_short_thumbs` draws both thumbnails
  from a Gemini-drafted title, and step 2 of the wizard later offers to draw them again with the real one. The tooltip
  admits it ("The upload wizard does it too"). → GAP-02.
- **Labels that say the opposite of what happens.** *Render ML* makes a draft; *Debunk* (shelf) renders; *Remake*
  deletes files; *Make all* queues N drafts and says "queued". → GAP-03.
- **Two thumbnail systems.** `ThumbDialog` (SLIDEBOOK_PLAN §12.8, "thumbnail before render": prompt → photos → draw) is
  still the dialog every desktop *Make … short* opens, while the wizard has `ThumbStudio` (`generate_set`, layered
  pictures, spell-check loop). Both write `report.thumb`; the first one's output is what a Telegram debunk gets at render
  (`auto_thumb`). → GAP-12.
- **One text, four editors.** A point's narration can be changed in the Reports tab (point → edit → *Remake*), in the
  Assets tab (▶ → Save → *Re-voice*), in the wizard's Audio step (script field), and the report page's *✏ Edit text*
  — which edits the **report item**, not the script, so the script shows as *stale* afterwards and is rewritten by Gemini
  on the next remake unless it was hand-edited. HELP §6.3 has a paragraph just to explain this. → GAP-04.
- **The on-air book shapes a YouTube video.** `from_book` (row 4) renders the book's clips and hidden-slide state as the
  debunk's cut. Ranges tuned for a live show now decide what ten thousand viewers see. → GAP-06.

### 3.4 Each screen, against its goal

| Surface | Goal | Linear? | What gets in the way |
|---|---|---|---|
| **Mini App — link screen** | pick one action for a link | **yes** — one screen, chips, one button | the thumbnail chips are asked here, then asked again in chat after the transcript (`telegramBot.js:3210`), and ignored at render (GAP-09) |
| **Mini App — video screen** (owner) | everything about one video | no — 7 actions + per-report 🎯 + per-short 5 thumbnail buttons, no "next step" | two home tiles *Video reports* and *Videos* share an icon and almost a hint (`telegramMiniAppPage.ts:631–632`) |
| **Main window** (Book · Slides · Analytics) | run the show; read reports | partly — Book→Slides→canvas→Put on air is linear | the right panel swaps to `ShortDefaultsPanel` on Analytics: **program-wide defaults** (voice, outro, score) and **this point's actions** (Make, Remake, Play voice-over) in one column; a short made here is previewed in the *other* window (`previewShort` opens `/videos`) |
| **Videos window** (Videos · Shorts · Made) × (Details · Log · Assets) | library; shorts; catalogue | partly — tabs persist across picks, which is good | six tab states; a draft shows two ways to render (GAP-02); *Made* is a third place to change a title/thumbnail after the wizard |
| **Upload wizard** (5 steps) | finish one short | **yes** — the only fully linear surface; step persists across reloads; back-links | step 3 *Audio* is also the fourth script editor (GAP-04); the Render step shows `needsRender` but not what will be redone or what it costs (GAP-18) |
| **Settings** | the standing rules | no — four places shape prose and voice: Settings → *Voice* (closing line, pronunciation), Settings → *Usage*, Settings → *House rules*, and `ShortDefaultsPanel` → *AI voice / Tone*; per-point tone sits in the wizard | a changed Setting is copied onto **every** short at its next `rerender` (`report_shorts.py:4773`) and re-voices every point (GAP-19) |
| **Prompter** (teleprompter + Autocut) | record one point to camera | yes, within itself | Edge-only, by design; reachable only from the wizard's Audio step |
| **First run** | get going | no — Settings auto-opens for the Gemini key; `BotDialog` auto-opens whenever the studio bot is down (`App.tsx:126`), although SB-17 decided to remove it | |
| **Progress / failure** | know what is happening | partly — one self-updating chat message is good | failures arrive in three shapes: job tile error, shelf `queue.error`, chat "Could not…"; desktop *Write reports* blocks 3–6 min with no progress (SB-03) |

---

## 4. Token economy

### 4.1 The call map for one report short

`activity` logs every Gemini call with purpose, tokens and vkey (`analysis._logged`); `/api/cost` prices them. Claude is
priced from `runs.usage` (analysis, report, ask) plus the one `log_activity(... usd=)` in `_rank`
(`report_shorts.py:850`). Everything in the table is per **one five-point Malayalam short from an English report**.

| Stage | Function | Model | Calls | Cached by | In `/cost`? |
|---|---|---|---|---|---|
| draft | `make` → `thumb_state` | — | 0 | — | — |
| title | `package_titles` | Gemini text | 1 | package (once) | yes |
| thumbnails (studio) | `generate_set` → `_lettered_one` ×2 | Gemini image | 2–8 draws | none (every Generate is new) | yes |
| thumbnails (spell check) | `_spelled_right` | `gemini-pro-latest`, `gemini-4-neon` ×2 | up to 3 per draw → **up to 18 vision calls** per set | none | yes (but READERS models are not in the price table unless added) |
| thumbnails (debunk, auto) | `_short_thumbs` → `draft_thumb` + `make_thumb` + `_spelled_right` | text + image + vision | 2 + 2 + up to 6 | `thumb_brief` url exists | yes |
| audio open | `pictures_auto` → `_species_in` | Gemini text | 5 | `picsAuto[iid]` = text hash | yes |
| description | `package_description`, `references` (`_propose_dois`, `_mentions`, `mention_links` with Google Search) | Gemini text | 1 + 1 + 1 + 1 | DOIs: `referenceCache`; links: `mentionLinkCache`; **`_mentions`: none** | yes |
| voice: translate | `_translate` | Gemini text | 5 (other-language short) | script kept with `src` | yes |
| voice: lengthen | `_fit_words` → `_fit_once` ×≤3 | Gemini text + 12 k chars transcript each | **5–15** | `fit == words` only | yes |
| voice: latinise | `_latin_ask` | Gemini text | 5 | `latin == 2` | yes |
| voice: references again | `references` → `_mentions`, `mention_links` | Gemini text | 1–2 | partial | yes |
| voice: species | `species_pics` → `_species_in` | Gemini text | 0–5 (again, GAP-14) | none | yes |
| voice: speech | `tts.speak` ×5 + `score_voice` | ElevenLabs / Gemini TTS | 6 | hash(text, voice, pace, model, tone) | yes (chars) |
| subtitles | `_stage_subs` → `gemini_transcribe` per clip | Gemini audio | 5 | `clipSubsList` per range | yes |
| rank (debunk) | `_rank` | Sonnet | 1 | — | yes (`usd`) |
| analysis, report | `reasoning.analyse`, `write_report` | Opus | 1 + 1–2 | `_reuse_check` (debunk only) | yes (runs) |
| reception (new) | `reception.assess` | Sonnet | 1 per YouTube link | none | **no** (no run, no activity row) |
| explainer | `_write_board` (Sonnet) + `_draw_scene` per scene (image) + `_make_thumb` | both | 1 + N + 1 | board kept | **no vkey** — never in `/cost` videos |
| news | `news._check` (Opus + WebSearch), `_draw` | both | 1–2 + 1 | — | **no vkey** |
| takes | `takes.hear`, `heard_words` | Gemini audio | 2 per take | — | yes |

### 4.2 GAP-08 — Three ledgers, one `/cost`

**Evidence.** `db.cost_for(vkey)` sums `activity` rows with that vkey plus `runs` for that vkey. Claude calls that create
no `runs` row and no `activity` row: `reception.assess` (`reception.py:83`), `explainer._write_board` (`explainer.py:231`),
`news._check` (`news.py:285`), `reasoning.learn_guidance` (`reasoning.py:350`). Gemini calls made outside a job thread
have `paths._ctx.vkey = ''` and fall out of every per-video total (`analysis.py:118`); news and explainer work never has a
vkey at all. `_spelled_right`'s models (`READERS`, `report_shorts.py:2626`) are priced only if someone added them to
Settings → AI prices.
**Why it matters.** The 💰 line and `/cost` are the only place the operator sees money; they under-report by every
news story, explainer, reception check and spelling read. **Gap.** No single place where every AI call is booked.
**Direction.** Route **every** model call through one `ai.call(kind, purpose, ctx)` that logs to `activity` (Claude too,
with `usd` from the CLI's `cost`), carries an explicit `ctx` (vkey, news id, run) instead of reading it from the stack,
and refuses to run without a purpose label. `reasoning.run` gets the same decorator `_logged` gives Gemini.
**Check.** `/api/cost/summary` after one news explainer shows its Claude and image spend under a `news:<id>` key.
**Size.** M. **Findings.** Part 1 done: `reasoning.run(..., book={label, vkey|run})` books a Claude call to `activity` with its dollars (`_booked`); used by the debunk ranking, report preferences, news fact-check, explainer storyboard and the comments check. News and explainer Gemini calls carry `vkey = news:<id>` (`news._background`). Left: one `ai.call` wrapper replacing the stack-reading `_caller`.

### 4.3 ✅ GAP-09 — The thumbnail opt-in chips are collected three times and ignored at render

**Evidence.** The link screen asks (*Vertical*, *Landscape*, each "a Gemini charge"), the transcript message asks again
(`telegramBot.js:3210–3227`), both save to `debunk:<record>` (`server.py:1080`) and the bot passes `thumbs` into
`debunk()` (`server.py:1057`), which stores it on `report.debunk.thumbs` (line 962). At render `_short_thumbs`
(`report_shorts.py:2125–2146`) reads `d = r.get('debunk')` only for `chatId` and draws **both** aspects whenever
`report.debunk` exists. **Why it matters.** The operator was told nothing is drawn unless ticked; two prompt calls, two
image calls and up to six vision reads are spent anyway, then the wizard offers to redraw with the real title.
**Gap.** An option with a UI, a store and a second prompt, and no consumer. **Direction.** Either honour `thumbs` in
`_short_thumbs` (draw only the ticked aspects) or drop the chips and the re-ask entirely, since the wizard's step 2 is
where thumbnails are now made (BUG-2046: "nothing is voiced, drawn or rendered until you run the wizard"). The reviewer
prefers the second: it deletes code and one chat message. **Decided 2026-12-03 (§9 item 4): the wizard owns thumbnails.** Delete the two link-screen
chips (`telegramMiniAppPage.ts:326`), the transcript-message re-ask and its callback (`telegramBot.js:2033–2071`,
`3210–3227`), `thumbV`/`thumbH` from `DEBUNK_OPTS` and `debunk-options`, the `thumbs` argument of `debunk()`, the
*pictures* stage in `work()` with `_short_thumbs`, the bot's `slidebook-thumb` handler, and `ThumbDialog.tsx` (every
desktop *Make … short* opens it today). The Mini App's per-short 🖼 buttons become links into the wizard's Thumbnails
step. **Check.** A Telegram debunk renders with no *Thumbnail picture* row in the Log. No route but the wizard's draws a
picture. **Size.** S. **Findings.** The wizard owns thumbnails. Gone: the link-screen chips, the chat re-ask and its `sbo:` callback (`telegramBot.js`), `thumbV/thumbH/english/malayalam` in `DEBUNK_OPTS`, the `thumbs` argument of `debunk()`, the render-time *pictures* stage and `_short_thumbs`, `ThumbDialog.tsx`. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 4.4 ✅ GAP-10 — The ten-minute floor is the single largest token sink and nobody is shown it

**Evidence.** `MIN_VIDEO = 600`, `PLAN_VIDEO = 690` (`report_shorts.py:300–305`). `narration_words` divides the time the
clips leave by the points; `voice()` (line 382) rewrites any body outside 90–150 % of that with `_fit_words`, up to three
Gemini calls each carrying `_point_context` (12,000 chars of transcript, line 329). The cached `fit` matches only the
exact word target, and the target moves whenever a clip range, an insert or the point count changes, so a trimmed clip
re-lengthens every point. Nothing in the wizard shows the planned length, the words per point or the number of rewrites
before *Render*. The YouTube-Short and Reel semantics are decided elsewhere: `YT_SHORT_MAX = 180` (line 1366),
`shorts.LIMIT = 179`, `_tags(short=length <= LIMIT)` (line 4833); `publish_instagram` has **no length check**, and Reels
are capped by Instagram (a 10-minute file is refused or posted as a video).
**Why it matters.** Lengthening is the most expensive Gemini text work per short and it runs before any human has heard
a word; and a product called "short" with a 10-minute floor cannot also be a Short or a Reel.
**Gap.** No estimate before the spend; no length policy per destination.
**Decided 2026-12-03 (§9 item 2): every video is at least 10 minutes.** Shorts do not earn
enough views or revenue. The floor stays and there is no per-video choice.
**Direction.** (1) In `wizard_state`, compute `planned = clips + Σ(narration_words/WORDS_PER_SEC) + LEAD/TAIL + outro +
score` and show it on the Audio and Render steps with "N points will be lengthened by Gemini" (feeds GAP-18). (2) Retire
the Short as a product: `YT_SHORT_MAX` and the vertical-for-a-Short branch of `upload_thumbs` (YouTube always takes the
landscape thumbnail), `_tags(short=…)` and `#Shorts`, the 3:00 wording in `ClipTray.tsx:107` and HELP. The landscape
thumbnail is now the main one. (3) Cache `fit` as a **range** (a body is acceptable for any target within 90–150 %), so a
small clip change does not rewrite every point. (4) One **teaser** of up to 3:00 is cut from each video. It goes to Instagram as a
Reel and to YouTube as a Short, both pointing to the full video (§9.2 item 1). The full video never goes to Instagram,
and `publish_instagram` refuses anything over the Reel cap.
**Check.** Change one clip by 5 s on a rendered video. The Audio step shows 0 points to rewrite, and *Render again* makes
no `_fit_once` rows in the Log. No code path tags or titles a video as a Short. **Size.** M. **Findings.** Every video ≥ 10 min: `upload_thumbs` always gives YouTube the landscape picture; `#Shorts` never on the full video. The teaser (§9.2) is built: `make_teaser` cuts ≤ 172 s from the newest render plus a 5 s card "Watch the full video on YouTube" (`teaser_card`, tested); `publish_teaser_youtube` uploads it Private with the full video's link first and #Shorts; Instagram posts the teaser only, after its own review (`review_teaser`), caption opening with the link. Routes `…/teaser`, `/teaser/review`, `/teaser/youtube`; the wizard's last step has the teaser box. The lengthening check was already a 90–150 % range. `made.py` keeps the 3:00 rule only for videos already on YouTube as Shorts. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 4.5 GAP-11 — Work done inside HTTP requests

**Evidence.** `make()` calls `thumb_state()` (`report_shorts.py:816`, SB-22 said to move it); `generate_set`,
`_spelled_right` and `_lettered_one` run inside `POST …/thumb-generate` and may take **minutes** ("let it span as long as
it takes", line 2622) while aiohttp holds the request and the UI shows *busy*; `pictures_auto` runs 5 Gemini calls + 5
Wikipedia fetches inside `POST …/audio/pictures/auto` as the Audio step opens; `package_description` runs
`references()` (Gemini + Crossref with a 1 s/request pacing) inline. **Why it matters.** A reload mid-request loses the
busy state and the operator presses again — a second full spend (the thumbnail path has no idempotency key). **Gap.** No
"job" for anything but the render queue. **Direction.** One small background task table (`tasks`: kind, key,
state, result) used by thumbnails, description and pictures, with `GET /api/tasks/{id}` and a WS broadcast; the wizard
subscribes instead of awaiting. Refuse a second task with the same key while one runs. **Check.** Press *Generate* twice
quickly → one task, one set of Gemini rows. **Size.** M. **Findings.** Not done: thumbnail generation, pictures prefill and the description still run inside their requests.

### 4.6 ✅ GAP-12 — Five thumbnail generators, two lettering strategies

**Evidence.** (a) `draft_thumb` + `make_thumb` + `_picture_layer` (prompt from the point, Gemini draws words); (b)
`generate_set` → `_lettered_one` (studio; Gemini draws words, `_spelled_right` loop, falls back to code lettering);
(c) `wizard_thumbs` → `retitle_thumb` (title on an existing picture; route exists, the wizard no longer calls it on step
entry); (d) `made._compose` → `merge_layers` (code lettering by libass); (e) `compose_series_base` + `stamp_episode`
(series, code); (f) `news._draw` + `explainer._make_thumb` (own image call, own retry). Two image-call wrappers:
`_image_call` and `news._draw`. **Why it matters.** Decision BUG-2053 ("Gemini draws the letters, I check the spelling")
and decision BUG-2043 ("words on their own layer so changing them keeps the picture") pull opposite ways, so the code
keeps both, and the spell-check loop exists only to make the first survivable: up to 18 vision calls per set.
**Gap.** No one lettering rule.
**Decided 2026-12-03 (§9 item 3): stop drawing text into the generated image.** Gemini generates the **picture only**.
The text is rendered **over** it as an editable layer, and it must look as good as StudioMate's Thumbnail Maker text.
**What to reuse in StudioMate.** The Thumbnail Maker is a Fabric.js editor
(`THUMBNAIL_MAKER.md`, section *Text Styles panel* onward). Its text vocabulary is font family from the shared font store
(rule 18), alignment, letter-spacing, line-height, curve/arc, gradient or solid fill with per-stop opacity, border with
`paintFirst:'stroke'`, extruded 3D depth, drop shadow, background plate, texture fill, rough edges. Styles are saved as
named presets (`TextStyleSnapshot`, `getSelectedTextStyle` / `applyTextStyle` in `Editor.tsx`, uiSettings key
`thambi.text_styles`). `client/src/titles/render/thumbText.ts` is the text renderer.
**Direction.** (1) One `thumbs.py` out of `report_shorts.py`. A thumbnail is `{base picture, text layer JSON, style
preset name}`; the `<stem>.base.png` + `<stem>.json` layering already exists (`_layers`, `merge_layers`). (2) The wizard's
Thumbnails step edits the text layer on a canvas with Thumbnail Maker's controls and presets. Saved presets are offered
first, so Nishad's existing looks carry over. (3) Export renders the merged JPEG from the same canvas, so what he sees is
what uploads. Server-side libass `merge_layers` remains only for the series *Ep n* stamp, or is replaced by the same
renderer. (4) Delete `_lettered_one`'s lettering prompt and its three-try fallback, `_spelled_right`, `READERS`,
`exact_title_line`, `NO_TEXT_LINE` as an override (the picture prompt simply never asks for text), `draft_thumb`'s
"render a short bold title" clause, and `news._draw` (use `_image_call`).
**For the agent to choose and record in Findings** (§9.2 item 2): how the Thumbnail Maker code reaches SlideBook's
separate Vite app. The options are a shared package both apps import, a copy of the text modules with a sync note, or an
embed of StudioMate's editor. Rule 7 of StudioMate (no duplication) argues for the shared package.
**Check.** One thumbnail set = 2 image calls, 0 vision calls. Changing the words redraws nothing and costs nothing. A
saved Thumbnail Maker style applied in the wizard matches the same style in StudioMate. Malayalam joins correctly
(complex shaping). **Size.** L. **Findings.** Picture only: `_picture_one` asks Gemini for no letters and leaves the upper third clear; the words are a layer, laid on by code at once (`merge_layers`) and edited in the wizard's `ThumbTextEditor` (fabric) with StudioMate's own renderer — `applyTextStyleToObject` imported through the Vite alias `@sm` → `StudioMate/client/src/lib` (fabric de-duplicated; one renderer, no copy — the §9.2 choice) and the saved Thumbnail Maker styles from `GET /api/thumb-styles`. The canvas saves at full size (`PUT …/thumbs/{name}/canvas`, layer kept for reopening). Deleted: `_lettered_one`, `_spelled_right`, `READERS`, `_gemini_finish`; `news._draw` uses `_image_call`; explainer thumbnails go through `lettered()`. Fonts not in SlideBook's store fall back to StudioMate's `data/fonts`. The Mini App keeps changing words by code (libass), so its look is the default style, not a Thumbnail Maker preset. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 4.7 ✅ GAP-13 — Reports are written whether or not anyone will read them

**Evidence.** Every analysis writes the report pair automatically (HELP §5.1 "After every analysis the report pair is
written and sent"; `_write_reports` in `server.py`), two Opus calls (~$1–1.5 each on a long debate, HELP §6.7). The
one-click debunk writes only the Malayalam one (good, BUG-2004). The desktop *Analyse* and the bot's *Analyse and send to
SlideBook* still write both. **Gap.** No "report later" option; no reuse check on reports the way `_reuse_check` protects
the analysis.
**Decided 2026-12-03 (§9 item 6): one report, in the language of the video.** A Malayalam video gets a Malayalam report
that keeps the speakers' English terms in English letters (`reasoning.MALAYALAM_RULES`, BUG-1987). An English video gets
an English report. There is no automatic pair.
**Direction.** The report language is `analysis.lang_for(None, rec['lang'])`, never a second call. Remove the
EN + ML loop in `_write_reports`, the *Write reports (English + മലയാളം)* label, the two report chips on the link screen,
and the `english`/`malayalam` keys of the debunk options. The Mini App shows one language row per report. The report is
written only at the Debunk tab (GAP-05, GAP-25), queued (SB-03), and reused when one already exists for the same
analysis run. A video's report in the *other* language stays possible as an explicit *Translate report* action, never by
default. HELP §3.1 ("every report comes as a pair") is rewritten.
**Check.** A Debunk on a Malayalam video produces exactly one `report` run, `usage.language == 'Malayalam'`. Pressing
Debunk again on the same analysis writes none. **Size.** S after SB-03. **Findings.** One report in the video's language (`core.report_language`, tested); `record_report` defaults to it; the debunk job reuses a report already written for the same analysis; the Mini App's New report offers *The video's language* first. Reports are written only by Debunk or on request — no automatic pair, no automatic report after an analysis. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 4.8 ✅ GAP-14 — The same question to Gemini twice per point

**Evidence.** `pictures_auto` calls `_species_in(spoken(script(...)))` when the Audio step opens and stores
`picsAuto[iid] = _src_text(text)`. `_stage_voice` then calls `card_pics(vo, asked, species=not auto or auto !=
_src_text(spoken(script(...))))` — but between the two the script was **lengthened by `_fit_words` and latinised**
inside `voice()`, so the text differs and `species_pics` asks again (`report_shorts.py:1706–1707`, `1574–1584`).
`references()` runs in `_stage_voice` and again in `package_description`; `_mentions` inside it has no cache
(`3990–4010`). **Gap.** Caches keyed on text that the pipeline itself changes. **Direction.** Key `picsAuto` on the
**kept script's** `src`+`fit` (stable after the first voice) or run `pictures_auto` after `_fit_words`; cache `_mentions`
on a hash of the voices' text in `report.mentionsFor`. **Check.** One voice stage shows at most one *Pictures for the
short* row per point in the Log. **Size.** XS–S. **Findings.** `_pics_key` keys the picture prefill on the report point (or the hand-edited text), not on the narration the voice stage rewrites. Older shorts ask once more, then never. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 4.9 ✅ GAP-15 — Reception runs before anyone asked

**Evidence.** `reception.py` (uncommitted, BUG-2112 "Auto on every YouTube link"): yt-dlp fetches up to 300 threads × 3
replies, `assess` sends them all to Sonnet (`timeout=600`). Not in `/cost` (GAP-08); not gated by any chip; the link
screen's own principle is "nothing is on by default because it is a charge" (`telegramMiniAppPage.ts:316`).
**Decided 2026-12-03 (§9 item 5).** The comment evaluation is about **the source video being considered for a
reaction**. It is never about SlideBook's own generated videos and their YouTube comments. It is a **button on the video,
shown once the video is transcribed**. It does not run automatically, which supersedes BUG-2112's "auto on every YouTube
link".
**Direction.** No call from `videos.ingest`, the bot, or `process_job`. A *Read the comments* button on the Transcript tab
(GAP-25), enabled for a YouTube source with a record. The result is saved on the record (`records` → a `reception`
setting keyed by record id), shown beside the virality score, and logged to `activity` with the video's vkey (GAP-08).
Every label says "comments on the original video". Cap the prompt at the top 100 threads by likes. Update BUG-2112's
`symptom`/`fix` to the decided scope.
**Check.** A new YouTube link makes no Sonnet call. The button appears only after transcription. Its cost shows in
`/cost` for that video. **Size.** XS. **Findings.** A button after transcription (Transcript tab, Mini App video screen, the chat's 💬 button), on the original video only; `MAX_THREADS` 100; booked to the video. BUG-2112 updated to this scope. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 4.10 GAP-16 — Four transcription paths for one video

**Evidence.** The record (`records.lines`, `gemini_transcribe` in parts); the library transcript (`videos.transcript`,
SB-05 open); the per-clip re-listen for subtitles (`_clip_lines`, `report_shorts.py:1817`: "the record's lines can drift
or skip a stretch"); the take's own hearing (`takes.hear`). The second is a known duplicate; the third is a policy nobody
measured — every clip of every short pays audio tokens for word timing the record may already carry (`d` per line, and
`tts.word_times` style alignment is available for the voice but not for the clips). **Direction.** Measure: for 20
rendered clips compare `clipSubsList` with the record's lines in that range; if drift is under one subtitle phrase,
default to the record and re-listen only on a flag or on a detected gap (no record line for > 2 s of speech by
`takes.envelope`). **Check.** The subtitles stage shows 0 transcription rows for a clip whose record lines cover it.
**Size.** S (measure) + S (switch). **Findings.** Not done (needs the measurement).

### 4.11 ✅ GAP-17 — Things rebuilt on every render that could be built once

**Evidence.** `telegram_copy` re-encodes an under-50 MB copy after **every** render, even a `fp`-match ("Nothing changed
… kept") because `work()` runs it after the stages regardless (`report_shorts.py:1904`). `export()` copies the video into
the report's project folder on every render and on every Instagram publish. Maps (`maps.py`) render MP4 tours into
`media/maps` — 1.0 GB for 29 files, ~35 MB each — keyed how? **Direction.** Skip the Telegram copy when `render.tg`
exists for the same `url`; key map renders on (countries, duration) and reuse. **Check.** *Render again* with nothing
changed produces no new file under `media/shorts` or `media/maps`. **Size.** XS–S. **Findings.** Already true: the Telegram copy is skipped when it exists for the same render (`_telegram_copy`), and map tours are cached by content (`maps.tour`). Orphans are GC work (GAP-21). Done 2026-12-03, BUG-2114/BUG-2118, build 186.

---

## 5. Checks before spending — what exists, what is owed

### 5.1 What exists today (keep all of it)

- **Draft state** (`queue.state = 'draft'`, BUG-2046): nothing is voiced or rendered until `rerender`.
- **`_reuse_check`**: a debunk of an already-checked video reuses the book (no second Opus).
- **Idempotent pipeline** (RENDER_PIPELINE §1): voice hash, `clipSubsList`, `tracks`, module fingerprints, final `fp`;
  a no-change render encodes nothing.
- **`needsRender` / `settings_diff` / `audio_state.state`**: the wizard knows a render is stale and shows which Settings
  moved.
- **`reviewed_ok`**: nothing public goes out before the newest render and its pictures were watched.
- **`PRIVACIES = ('private',)`** and StudioMate's own refusal: YouTube is Private only.
- **Abort** between stages and inside ffmpeg.
- **Chips off by default** on the link screen, with the charge named.

### 5.2 ✅ GAP-18 — There is no pre-flight

**Evidence.** The Render step shows `needsRender` as a boolean and a *Render again* button. RENDER_PIPELINE §6 is a
**prose** table of what a change redoes; the code can compute the same from its cache keys but does not surface it.
No surface shows planned length (GAP-10), the number of Gemini calls about to run, or an estimate in dollars, although
`activity` holds the per-purpose averages to estimate from. `rerender` is a no-op only when the queue is busy; it does
not refuse a short with no title (`package.title` empty) or no thumbnail, so the shelf *Debunk* button renders
title-less (GAP-02). **Direction.** One `preflight(vid, pid)` in `report_shorts.py` returning: `planned_seconds`,
`will_redo` (per point: translate / fit / latinise / voice / subs / track / card / join — computed by running the cache
checks dry), `estimate` (calls × mean tokens per purpose from `activity` × price table → `usd`), `blocking` (no title,
no thumbnail of the needed aspect, provider key missing, another short of this video in the queue). The Render step shows
it; `rerender` refuses on `blocking` unless `force`. The Mini App's render button shows the same two lines. **Check.** On
a rendered short with one edited script, the Render step reads "1 voice, 1 card, the join · ≈ 2 Gemini calls · ≈ $0.04 ·
10:42". **Size.** M. **Findings.** `report_shorts.preflight`: planned length against the floor, per point translate / lengthen / latinise / voice / pictures, clips to transcribe, a dollar estimate from the ledger's recent means (`db.mean_cost`), and what blocks. Shown on the Render step (`Preflight` in `UploadDialog.tsx`); tested on a real video (12:50, 5 voices, $0.39). Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 5.3 ✅ GAP-19 — A Settings change silently re-voices every short

**Evidence.** `rerender` copies `defaults()` onto `report.opts` unconditionally (`report_shorts.py:4773`, "a re-render
picks up everything new", 2026-12-01). The voice file hash includes voice id, pace, tone and model, so changing the
Malayalam voice for one short re-voices every point of every short rendered afterwards — 5 ElevenLabs calls each — and
the only warning is `settings_diff` inside the wizard's Audio step; the shelf *Debunk* button and the Mini App show
nothing. **Direction.** Keep the behaviour (it was asked for) but make it visible and optional: `preflight.will_redo`
lists the voices; the Render step offers *Keep this short's voice settings*; `rerender(vid, pid, adopt_settings=True)`.
**Check.** Change the voice in Settings; a short rendered with *Keep* makes 0 TTS calls. **Size.** S. **Findings.** *Keep this video's own voice settings* on the Render step → `rerender(keepSettings)`; `voice_opts` lets the video's own settings win when `report.keepSettings`. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 5.4 ✅ GAP-20 — Destructive buttons without a question

**Evidence.** *Remake* (`ShortDefaultsPanel.tsx:183`) → `make(force=True)` unlinks every render and Telegram copy of the
old plan and deletes the plan (`report_shorts.py:787–795`) after only the `ThumbDialog` (which asks about a thumbnail,
not about deleting). *delete render* on the shelf has a tooltip and no confirm. `DELETE …/project` asks with a size
survey (good — the pattern exists). **Direction.** `askConfirm` with the file count and MB before any unlink, using the
survey the project delete already has. **Check.** *Remake* on a rendered short asks "Delete 2 files (184 MB)?".
**Size.** XS. **Findings.** *Start over* asks first (Debunk tab, `draftOne`); *delete render* already asked. The project delete keeps its size survey. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 5.5 GAP-21 — Disk: the caches outgrow the sources

**Evidence** (today). `media/video` 13.1 GB / 85 files; `media/modules` 10.5 GB / 404 files; `media/shorts` 4.7 GB /
43 files; `media/maps` 1.0 GB / 29 files; `media/voice` 0.5 GB; `media/takes` 0.4 GB. RENDER_PIPELINE §5.4 says
"modules no render uses any more are deleted", per plan — a deleted plan or video leaves its modules. SB-01's GC was
never built. **Direction.** SB-01 item 4 as written, extended to `modules`, `maps`, `takes`; show the dry-run in Settings
with one *Delete* button. **Size.** L (SB-01). **Findings.** Not done (SB-01).

---

## 6. Intent gaps — where the code and the stated purpose disagree

### 6.1 GAP-01 — The router, the help and the first screen describe the smaller half

**Evidence.** `CLAUDE.md` line 1, HELP §6.1, README §1 lead with the book and OBS. The default `leftTab` is *Slides*
with no book open (SB-23). The Videos window, where every short lives, is a secondary window reached from a top-right
button. **Decided 2026-12-03 (§9 item 1):** the video editor opens first. **Direction.** This is now part of GAP-25, the
single window. Close this item when GAP-25 lands, together with the three rewritten leads (`CLAUDE.md`, HELP, README).
**Size.** S (docs, after GAP-25). **Findings.** The video editor opens first: `entry-index.tsx` renders the single window (GAP-25). Left: the three leads (`CLAUDE.md` line 3, HELP §6, README §1) — rewritten with GAP-24.

### 6.2 ✅ GAP-25 — One window with progressive tabs (the overall direction, 2026-12-03)

**Evidence.** Today there are two windows: `/` (Book · Slides · Analytics, canvas, Inspector) and `/videos` (Videos ·
Shorts · Made × Details · Log · Assets), plus the wizard as a full-screen dialog, the prompter and the navigator.
`previewShort` (`App.tsx:35`) opens the other window to show a short made in this one. §3.4 lists what each surface
does today. **Decided.** One window. The tabs follow the order of the work and each tab unlocks when the one before it
has produced its output. The video editor is the first thing on screen.
**Direction: the tab sequence.** This is the reviewer's proposal built from §9. Confirm the names with Nishad in one
questionnaire before building.

| # | Tab | Unlocks when | Spends | Replaces |
|---|---|---|---|---|
| 1 | **Video** (library and the player, timeline, I/O range) | always | download only | Videos window *Videos* tab, timeline |
| 2 | **Transcript** (lines, speakers, *Read the comments* button) | downloaded | Gemini transcription once; comments on the button (GAP-15) | Videos window transcript strip, Mini App 📝 |
| 3 | **Virality** (score, why, the moments worth reacting to) | transcribed | one score call (GAP-05) | — (new; `shorts._clean_virality` exists from the retired Find shorts) |
| 4 | **Debunk** (fact-check, the one report in the video's language, the points picked) | operator presses *Debunk* | Claude analysis + report + rank | Analytics tab, report iframe, `ShortDefaultsPanel` point actions |
| 5–9 | **Title · Thumbnails · Audio · Description · Render & upload** | a draft exists | as each step runs | the Upload wizard dialog, as tabs instead of a dialog |
| 10 | **Made** (the series tree, episodes, send to YouTube) | a render exists | none | Videos window *Made* tab |
| — | **Slides** (optional, off the main line) | operator presses *Make a slide book* on tab 2 or 4 | Claude cards only if no analysis exists yet | main window Book/Slides/canvas/Inspector (GAP-26) |

The right column stays one set of panels across tabs: *Details · Log · Assets*. Program-wide defaults (voice, outro,
score) move to Settings. They stop sharing a column with per-point actions (§3.4).
**Constraints.** The on-air path (`core.control`, `ClipLayer`, `SlideCanvas`, `/output`) is untouched (FIX_PLAN §7.2).
The Slides tab hosts the same components. The prompter stays its own Edge window (speech recognition). Nothing a panel
shows today may disappear (`CLAUDE.md` §2 rule 7): when this lands, Playwright clicks every control listed in §3.2 and
§3.4 in its new place. The Mini App mirrors the same sequence on the link screen: transcribe → virality → *Debunk*.
**Check.** A new link through the bot ends at tab 3 with exactly two kinds of `activity` rows (transcription, virality).
`/videos` and `/` both redirect to the one window. **Size.** L. **Findings.** Built. `VideoBrowser.tsx` is the one window: tabs 1 Video · 2 Transcript · 3 Virality · 4 Debunk · 5–9 the wizard's steps (the wizard draws inline, `UploadDialog inline step`) · Made · Slides (the book editor, `App`, mounted only on its tab). A tab opens once the one before it has its output; the library picks the video; a draft selector sits in the bar for videos with several drafts. New tabs in `PipelineTabs.tsx`. Clicked through in Playwright (screens in StudioMate `review/sb-ws-*.png`); a click on a virality moment lands the player at that second. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 6.3 ✅ GAP-02 — Two render buttons for one draft, one of which skips the wizard

See §3.3. **Direction.** Remove the shelf's blue *Debunk*; the draft tile's one action is *Open the wizard* (it already
exists as the Upload button). Keep `rerender` for the wizard and the Mini App. **Check.** No route but the wizard and the
Mini App can move a draft to `waiting`. **Size.** XS. **Findings.** The shelf's blue *Debunk* (render with no title) is gone; a draft tile carries *Open in the wizard* (`ShortsShelf.tsx`, `onOpen`). Only the wizard's Render step and the Mini App move a draft to the queue, and `rerender` now refuses without a title or a YouTube thumbnail unless `force` (`server.py` plan_rerender, `report_shorts.preflight().blocking`). Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 6.4 ✅ GAP-03 — Button names

See §3.2. *Render ML/EN* → *Collect as a മലയാളം / English draft*; *Make … short* → *Draft a … short*; *Make all* →
*Draft every point*; *Remake* → *Start over (deletes the render)*. One vocabulary: **draft** (no files), **render**
(files), **upload** (public side). **Size.** XS. **Findings.** One vocabulary — draft, render, upload. *Render ML/EN* → *Draft ML/EN* (`ClipTray.tsx`); *Make … short* → *Draft a … video*, *Remake* → *Start over* (asks first), *Make all* → *Draft every point* (`ShortDefaultsPanel.tsx`); the report page's buttons read *Draft English / Draft മലയാളം* and a draft opens the wizard instead of being treated as a running render (`report_html.py`, `still()`; that was a real bug: a click on a draft armed an abort and the page polled for ever). Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 6.5 GAP-04 — One narration, four editors, two objects

See §3.3. **Direction.** The **script** is the one editable object for the voice; the **report item** is edited only in
the Report editor (Assets → ✎) and marks the script stale. Remove the script field from one of the three places (the
reviewer would keep the wizard's Audio step and the Assets tab's player, drop the Reports-tab inline edit) and make the
report page's *✏ Edit text* say which object it edits. **Size.** S. **Findings.** Partly: the main window's Analytics tab (one of the four editors) is gone with GAP-25. Still three: the Debunk tab's point panel (`ShortDefaultsPanel` script box), the wizard's Audio step and the Assets tab. Open: pick one.

### 6.6 ✅ GAP-05 — "Analyse and send to SlideBook" and "One-click debunk" are the same job with different defaults

**Evidence.** Both enqueue `core.process_job` with `kind: 'single'`; debunk adds `debunk: {…}` and the bot continues
with the report and `_rank` (`telegramBot.js:846–872`, `3098–3150`). The link screen presents them as two products with
two option boxes (`buildSlideBox`, `buildDebunkBox`). **Decided 2026-12-03 (§9 item 9): Analyse → Virality → Debunk, as three steps in that
order.** *Analyse* means download and transcribe. Until the operator presses Debunk, the only spend is the transcription
and one virality score.
**Direction.**
1. **Analyse** = `process_job` with `transcribeOnly` semantics as the default for every link from the bot and the app. It
   creates the record and stops. No Claude, no book (GAP-26), no report.
2. **Virality** = one new call, `virality.score(rec)`: one Gemini text call (cheap; Claude only if the score is poor in
   testing) over the transcript. It returns the existing `shorts._clean_virality` shape (`score`, `hook`, `emotion`,
   `clarity`, `shareability`, `novelty`, `why`, `tips`, `hooks`) and adds **reaction potential**: the timed moments most
   worth debunking, and whether there is enough for a ≥ 10-minute video (GAP-10). It is saved on the record and runs
   automatically after transcription. That call is the one exception to "nothing until asked", and Nishad chose it. The
   old per-short `plan.virality` and the *Checking virality* label are leftovers of the retired Find shorts. Reuse the
   shape and delete the per-short field.
3. **Debunk** = the operator's button on the Virality tab. It runs the Claude fact-check, the one report (GAP-13) and
   `_rank`, then makes the draft. The rank may start from the virality moments, so Claude reads what Gemini flagged.
4. The link screen loses *Analyse and send to SlideBook* and *One-click debunk* as separate products. Its actions are
   *Analyse* (default; the chat answers with the virality score and a *Debunk* button) and *Transcribe to text file*. A
   sender who wants the full chain at once may keep a *Debunk now* chip, labelled with its cost. Debate/panel analysis
   (speaker labels) stays a choice on Analyse, because it changes the transcription.
5. One server-side chain for the desktop and the bot. Today `videos_debunk` + `_after_job` and the bot's `makeDebunk`
   (`telegramBot.js:846–872`, `3098–3150`) are two copies. Make it one chain in SlideBook with an optional `chatId`. The
   bot only relays.
**Check.** A link sent through the bot produces one transcription and one virality row in `activity` and nothing else.
Debunk then adds exactly one Opus analysis, one Opus report and one Sonnet rank. **Size.** M (SlideBook) + S (bot and
Mini App). **Findings.** Built as decided. `core._process_job`: a link is ANALYSED (download — the library copy reused and waited for, `_library_file` — transcript, `virality.score`), nothing else; `debunk` runs `_debunk_job` (analysis reused or made, ONE report in the video's language reused or written, `_rank` or the operator's `ids`, `report_shorts.debunk` → draft) as one queued job, so the Claude limit/held path covers it. Routes `POST /api/records/{id}/debunk`, `/book`, `/virality`, `/reception`; `GET /api/videos/{id}/pipeline`. The desktop chain (`_after_job`, `core.after_job`, `_reuse_check`) and the bot's `makeDebunk` are gone: SlideBook's job events carry `virality` and `drafts`, and the bot shows the score with 🎯 Debunk · 💬 Comments · 📖 Slide book (`sbd:`/`sbc:`/`sbb:`). Mini App link screen: *Analyse* (kind of video only) and *Debunk now* (instruction only). Virality is one Gemini call (`virality.py`), labelled *Virality score* in the ledger; tested live on records 42 and 37. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 6.7 ✅ GAP-06 — The on-air book decides a YouTube cut

See §3.3 row 4. **Decided 2026-12-03 (§9 item 8):** books are no longer made automatically, so a debunk can no longer
assume one exists. **Direction.** The draft is always made from the report's points (`make`). `from_book` stays only as
*Use this book's cut* inside the Slides tab, for a book the operator chose to make. It copies the ranges into an ordinary
draft the wizard owns, and it is never the default. The 🎯 button beside *Hide on pause* goes. The progress report
(`score_rows`) counts from the analysis run's cards, not from a book. Verify that `analysis.report_tally` and
`report_shorts.score_rows` then agree (§7). **Size.** S. **Findings.** Debunk drafts from the report's points. The Slides tab's button is now *Use this book's cut* (asks first, then opens the Made tab; `BookDebunkButton.tsx`). The tally already fell back to the analysis run when there is no book (`analysis.report_tally`), so reports keep their Final tally without books. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 6.8 GAP-26 — Slide books are a choice, not a by-product (the biggest shift, 2026-12-03)

**Evidence.** Every analysis builds a book. `core._analyse_record` → `_claude_cards` returns cards, and the job's result
becomes a book (`process_job` → the worker's book creation). The bot's progress message ends in *▶ Put on air*. The
desktop *Analyse* box has *A new book / The book on air*. `report_html`, the scorecard, the Final tally in every report,
"corrections carry everywhere" (HELP §3.1) and the progress report all read the book's cards.
**Decided (§9 item 8).** Slides are not generated automatically. Making a slide book is a choice from the video window.
**Direction.**
1. Split "analyse" from "make a book". The Claude analysis produces a **run** (cards as data) at the Debunk tab. A book
   is made from a run only by *Make a slide book*, on the Transcript or Debunk tab (GAP-25). With no analysis yet, that
   button runs the analysis first and says so with its cost.
2. Move the truth the reports rely on from the book to the run. The tally, scorecard and progress report count the run's
   cards. Card corrections (verdict, speaker, hide, delete) are stored on the run and merely *shown* in a book. A book
   made later reads the corrected run. Today's corrections live in book manifests, so a migration copies them onto their
   runs once.
3. `_reuse_check` reuses a run, not a book.
4. Remove *Put into: A new book / The book on air* from the link screen and the Analyse box; the bot's *▶ Put on air*
   appears only when a book exists. `/sb` and the OBS output are unchanged.
5. The on-air code path is untouched (FIX_PLAN §7.2). Only what *creates* a book moves.
**Check.** A link analysed and debunked end to end creates no row in `books`. The report's Final tally equals the
progress report's numbers. Correcting a card in a book made later changes both. **Size.** L.
**Decision still open:** none on the direction. The agent asks Nishad only if an existing book's corrections cannot be
mapped onto a run. **Findings.** Books are made only on request: a link analyses without a book, `POST /api/records/{id}/book` makes one from the stored analysis with no Claude call (`core.book_cards`, `reasoning.shape`), the bot offers ▶ Put on air only for a book. Deviation from the item: card corrections still live in a book when one exists (the tally reads the book first, then the analysis run) — no migration was needed, and a correction needs a book to be made in anyway.

### 6.9 GAP-07 — Six prompt sites carry the house voice

**Evidence.** `reasoning.MALAYALAM_RULES` + `usage.prompt_block()`; `shorts.MODERN_ML` (appended by `_ask` only when the
prompt mentions Malayalam); the sneer/contempt clause written inline in `_fit_once` (`report_shorts.py:349`),
`_translate` (218), `draft_thumb` (2230), `package_titles` (4785), `explainer.VIDEO_RULES`, `news.NEWS_RULES`. BUG-1987
("never a bracketed meaning") had to be fixed in five places. **Direction.** One `voice.py` with `rules(lang, task)`
composing: perspective, Malayalam style, usage dictionary, "never say what the video is not", the sneer clause, the
no-brackets rule — and every prompt builder calls it. Tests in `tests/test_pure.py` assert each rule string appears in
each task's prompt. **Size.** S. **Findings.** Not done. The usage dictionary and MALAYALAM rules still ride in several prompt builders.

### 6.10 ✅ GAP-22 — The series feature is unreachable (decided: a series is a tree)

**Evidence.** `debunk()` sets `parts = [ids]` (`report_shorts.py:936`, 2026-12-02 "no need to limit to 5 points"), so
`series_id` is never set and `make_series`, `series_titles`, `series_picture`, `compose_series_base`, `stamp_episode`,
the `/series` routes and the bot's `slidebook-series` handler never run from the main path. HELP §2 still describes
the series at length.
**Decided 2026-12-03 (§9 item 7): a reaction series is a set, managed as a navigation tree.** The series is the node.
Its title, thumbnail design, description template, outro and voice settings are set once on the series. Only the
episodes change: their points, clips and *Ep n*.
**Direction.**
1. A `series` object of its own (today it is a `report.series` dict copied onto each plan). Fields: id, record or run,
   title, thumbnail base and text layer (GAP-12), description template, settings. Episodes are plans that reference it.
2. The tree is the Made tab and the Shorts list (GAP-25): *Source video → Series → Ep 1 … Ep n*, with standalone videos as
   one-episode leaves. Selecting the series node opens the series-level wizard steps (Title, Thumbnails, Description).
   Selecting an episode opens only what an episode owns (Audio, Render & upload) and shows the inherited fields
   read-only.
3. Creating episodes: at the Debunk tab, the picked points are split into episodes by the operator, not by a hard-coded
   five. Each episode must reach the 10-minute floor (GAP-10), and the pre-flight warns when one cannot. Restore the path
   `parts = [ids]` removed. `make_series`, `stamp_episode` and the `/series` routes are reused. `compose_series_base`
   folds into the GAP-12 text layer.
4. Changing the series title or picture re-exports every episode's thumbnail and marks *Send to YouTube* amber on each.
   `made.edit` already does this for one record.
**Check.** Seven picked points split 4 + 3 make one series with two episodes. Renaming the series updates both thumbnails
with one image call total (zero, if only the words change). **Size.** M. **Findings.** A series again: `debunk(parts=…)` makes one video per episode (desktop Debunk tab: *a series of 2–4*; Mini App: *n episodes*). The Made tab nests episodes under their series (`seriesBlocks` in `ShortsShelf.tsx`). The series title and picture still use the existing series routes; there is no separate series object yet — the episodes carry `report.series`. Done 2026-12-03, BUG-2114/BUG-2118, build 186.

### 6.11 GAP-23 — Decided removals not yet done

SB-16 (Gemini debunker, Ridicule/Temperature), SB-17 (fallback bot: `bot.supervise()` at `server.py:2401`, `BotDialog`
auto-open at `App.tsx:126`), SB-26 (dead routes: `/api/due`, `videos_action short`, `publish` with privacy, `awaiting`
status), the `AssetBin` *Characters* placeholder, `app/import_studiomate.py`. Each is still code an agent has to read
and a dialog the operator can meet. **Size.** M in total. **Findings.** The fallback bot is removed (SB-17): `app/bot.py`, `/api/bot`, the websocket snapshot, `BotDialog.tsx`, the Settings section. Left: SB-16 (the Gemini range debunker and the Ridicule/Temperature controls) and SB-26's dead routes.

### 6.12 GAP-24 — Documentation drift since FIX_PLAN

| Where | Says | Reality |
|---|---|---|
| `CLAUDE.md` §1 | "a video link becomes a book … Claude-written reports, and vertical report shorts" | plus explainers, news, takes, Made videos, reception; the shorts are ≥ 10 min |
| HELP §2 *Two thumbnails, always* | "every debunk short gets a vertical and a landscape thumbnail before its voice is written" | true only for a Telegram debunk that renders; the wizard draws nothing on entry (BUG-2046) |
| HELP §2 *🎯 Debunk* | "every five points … become one short, so seven points make two shorts" | `parts = [ids]`: any number in one video (GAP-22) |
| HELP §6.3 step 4 | "turn that moment into a finished vertical Short with nothing else to press" | it makes a draft; the wizard finishes it |
| HELP §6.8 *Updates* | installed copy checks for a release | no exe since BUG-2007 |
| README §4.4 / `analysis.py` docstring | Gemini debunker analyses links | SB-24, still |
| RENDER_PIPELINE §2 | three entry points | plus the shelf *Debunk* and `from_book` |
| SLIDEBOOK_PLAN §12.8 | thumbnail before render (ThumbDialog) | superseded by the wizard, dialog still live |

**Direction.** Fix the table rows; then make HELP the thing the tests check — a case that greps HELP for each product
name the routes expose. **Size.** S. **Findings.** HELP, README and the routers updated for the new flow in this pass (HELP §2 and §6); README §4.5.1 (the fallback bot) still to prune.

### 6.13 GAP-27 — Voice tags on phrases: right-click a phrase, pick a tone (asked 2026-12-03)

**Ask.** Nishad: narration text should carry voice directions in square brackets (`[angry]`, emphasis…), placed on a
phrase by right-clicking it and picking from a dropdown. **Today.** One tone per point only (the Audio step's Tone
dropdown → `tts.TONES`, one tag sent ahead of the whole text by `_speak_eleven`). A bracket typed into the text is
acted by ElevenLabs v3/v4 but shown on the card and subtitles, throws the word timing off (`strip_tag` removes only the
leading tag), and is read aloud by Gemini TTS (BUG-1986).

**To do, in order.**

1. **The tag list.** One list in `tts.py` (`PHRASE_TAGS`): the six tones of `TONES` plus ElevenLabs' audio tags, each
   with a label and a group (emotion · delivery · sound · pause). Test every candidate on Nishad's voice (`Nishad
   Emotive`, eleven_v4) in English and Malayalam, and keep only those it acts without reading them out. Serve it at
   `GET /api/voice-tags`.
2. **How tags are stored.** Inline in the script as `[tag]` before the phrase it colours, the same text the voice gets.
   One helper `tts.split_tags(text) → (plain text, [(char offset, tag)])` used everywhere below; tests in
   `tests/test_pure.py` first (nested, adjacent, at the start, inside Malayalam with English words, unknown tags left
   as text).
3. **The voice.** `_speak_eleven` sends the tags only for models in `ELEVEN_TAGS`; for Gemini TTS and older ElevenLabs
   models they are removed before sending. The per-point Tone stays as the default in front.
4. **The timing.** `eleven_word_times` drops every tag's characters from the alignment, not just the leading one
   (generalise `strip_tag`), so each word lights up on its own time.
5. **The card and the subtitles.** `spoken()`, `card_ass`, `seg_ass`, the Audio step's "as spoken" line and the SRT
   all show the plain text (through `split_tags`), never a bracket.
6. **The cache key.** The voice file hash already includes the exact text sent, so adding or moving a tag re-voices
   that point only; check the pre-flight counts it as a redo.
7. **Safe from rewriting.** A point with tags counts as hand-edited (`edited: true`), so `_fit_words` never rewrites it;
   `_latin_ask` gets the text with the tags taken out and they are put back at the same words afterwards (or
   latinise is skipped for a tagged script). `usage.apply` must leave tags alone.
8. **The editor.** In the Audio step's script box: select words → right-click → a menu of the tags by group →
   the tag is inserted before the selection; a tag shows as a coloured chip in the text, removable by its ×. Esc
   closes the menu, Enter picks. The same menu on the Assets tab's script editor (one component, rule 7).
9. **Hear it.** **▶ Sample** voices the point with its tags (one ElevenLabs call, estimate shown); **▶ Play all** plays it.
10. **The Mini App.** Shows the plain text; tags are desktop-only (say so in HELP).
11. **Docs.** HELP §2 (Audio step), RENDER_PIPELINE §5.1 (what is sent), this item's Findings, tracker entry.

**Check.** A point with `[whispers]` on its last sentence: ElevenLabs whispers it, the card and subtitles show no
bracket, the words light up in time, a Gemini-voiced copy says no bracket, and moving the tag re-voices only that
point. **Size.** M. **Decision.** None — the tag list is settled by test (step 1). **Findings.** —

---

## 7. Duplication register

| Pair | Keep | Fold | Item |
|---|---|---|---|
| `_image_call` / `news._draw` | `_image_call` (one retry policy, refusal text) | `news._draw` | GAP-12 |
| `shorts._ask` / raw `generate_content` in `analysis`, `takes`, `mention_links`, `_spelled_right` | `_ask` (JSON repair, usage block) + one `vision()` | the raw calls | GAP-08 |
| `report_shorts.card_ass` / `explainer._scene_ass`, `graphic_ass` | one card drawer with a `kind` | explainer's | — |
| `render` join / `explainer._assemble`; two watermark functions | `render`'s | explainer's | — |
| `merge_layers` (code lettering) / `_lettered_one` + `_spelled_right` (Gemini lettering) | decide (GAP-12) | the other | GAP-12 |
| `ThumbDialog` / `ThumbStudio` | `ThumbStudio` | `ThumbDialog` | GAP-12 |
| record / `videos.transcript` / `_clip_lines` / `takes.hear` | record | SB-05, GAP-16 | GAP-16 |
| four script editors | wizard Audio + Assets | Reports-tab inline | GAP-04 |
| voice settings in `ShortDefaultsPanel` and Settings → Voice | Settings | the panel's voice section | §3.4 |
| `analysis.scorecard_rows` / `report_tally` / `report_shorts.score_rows` | verify they agree; one function | — | **verify** |
| series thumbnail (`compose_series_base`) / `made._compose` | `made._compose` | series | GAP-22 |
| `videos_debunk` + `_after_job` / bot `makeDebunk` | one server-side chain with an optional `chatId` | the bot's copy | GAP-05 |
| the thumbnail chips asked twice | once or never | the transcript-message re-ask | GAP-09 |

---

## 8. Order of work

Rewritten after the decisions of 2026-12-03. The order cuts spend first, then moves the data model, then the window,
because the window is easier to build once the steps behind its tabs exist.

1. **Stop the spend now (small, independent):** GAP-15 (reception becomes a button after transcription), GAP-09
   (wizard owns thumbnails; delete the chips, the re-ask and the *pictures* stage), GAP-14 (double species call),
   GAP-17 (Telegram copy and maps reuse), GAP-20 (confirm before unlink), GAP-02 (remove the shelf render button),
   GAP-08 part 1 (log every Claude call to `activity`).
2. **The new front of the pipeline:** GAP-05 (Analyse = transcribe; the virality score; Debunk as the operator's
   button; one server-side chain), with GAP-13 (one report in the video's language) and SB-03 (queue reports).
3. **Move the truth off the book:** GAP-26 (no automatic books; corrections and tallies live on the run), then GAP-06
   (`from_book` as an opt-in inside the Slides tab).
4. **Length and pre-flight:** GAP-10 (ten-minute floor everywhere; Short code retired; Instagram guard), then GAP-18
   (pre-flight with the estimate) and GAP-19 (keep-my-voice option).
5. **Thumbnails:** GAP-12 (picture only; editable text layer in Thumbnail Maker's style; one `thumbs.py`), GAP-11 (the
   thumbnail work leaves the HTTP request).
6. **Series:** GAP-22 (the series object and its tree).
7. **The window:** GAP-25 (one window, progressive tabs), absorbing GAP-01, GAP-03 (labels) and GAP-04 (one script
   editor). Confirm the tab names with Nishad first, in one questionnaire.
8. **Carry FIX_PLAN:** SB-01 + GAP-21, SB-05 + GAP-16, SB-16/17/26 (GAP-23), GAP-07 (one voice module) at any point.
9. **Last:** GAP-24. Rewrite `CLAUDE.md`, HELP and README once the surfaces have settled.

### 8.1 What not to do

- Do not touch `core.control`, `ClipLayer`, `SlideCanvas` or `/output` (FIX_PLAN §7.2).
- Do not remove a cache key or bump a version constant without reading RENDER_PIPELINE §8.
- Do not change a Malayalam text rule without a `tests/test_pure.py` case first.
- Do not make anything public: `PRIVACIES`, `reviewed_ok`, `confirmed` stay.
- **Superseded 2026-12-04:** there is no ten-minute floor any more. A full video runs 6–15 minutes and one without enough content is a Short; narration is never lengthened to reach a length (`MAX_VIDEO` only caps it). Do not bring the floor back.
  video on 2026-12-03. GAP-10 is about showing it before the spend, not undoing it.
- Do not reintroduce anything automatic beyond transcription and the virality score: no fact-check, report, book,
  thumbnail, comment read or ranking without the operator's button (§9.1 item 1).
- Do not draw text into a generated thumbnail picture (§9 item 3).

---

## 9. Decisions — made by Nishad on 2026-12-03

All nine were asked and answered. Agents implement these; do not re-ask. The overall direction he added outranks every
item: **one window, with progressive tabs** (GAP-25).

| # | Question | Answer (his words, tidied) | Settles |
|---|---|---|---|
| 1 | Which window opens first? | **The video editor** (today's Videos window). | GAP-01 → folded into GAP-25 |
| 2 | Is every video 10 minutes, or does a ≤ 3:00 Short still exist? | **Every video is at least 10 minutes.** Shorts do not get enough views or revenue. **Changed 2026-12-04: 6–15 minutes, never padded; not enough content = a Short.** | GAP-10 |
| 3 | Thumbnail lettering? | **Drop the text-drawn-into-the-image process.** Gemini makes the picture only; the text is rendered **over** it as an editable layer, styled with StudioMate's Thumbnail Maker tools so it looks decent. | GAP-12 |
| 4 | Who owns thumbnail creation? | **The wizard.** | GAP-09 |
| 5 | Reception from comments? | It evaluates **the source video being considered for a reaction, never the generated shorts.** A **button on the video, after transcription** — not automatic. | GAP-15 |
| 6 | Which reports? | **One report, in the language of the video**, a mix of Malayalam and English as the speakers mix them. No automatic EN + ML pair. | GAP-13 |
| 7 | Series? | **Yes.** Each reaction series is a **set**, shown as a **navigation tree** (series → episodes); only the episodes change. | GAP-22 |
| 8 | Slides from a debunk? | **Slides are no longer generated automatically.** Making a slide book is **a choice from the video window.** He calls this the biggest shift. | GAP-06, GAP-26 |
| 9 | One action or two? | A sequence: **Analyse → evaluate virality potential from the content → Debunk.** Until Debunk, only transcription and the virality score are spent. | GAP-05 |

### 9.1 What the answers change, together

1. **The default spend on a new link drops to transcription plus one virality score.** No Claude fact-check, no report,
   no book, no ranking, no thumbnail, no comment read until the operator presses the next tab's button. Every later
   product is a deliberate step.
2. **The video, not the book, is the unit.** A video moves through tabs; the book is one optional output (GAP-26), a
   series is a tree of videos (GAP-22), and the Made catalogue is the last tab.
3. **One product length.** Every rendered video is ≥ 10 minutes. The Short/Reel code paths go: `YT_SHORT_MAX`,
   `shorts.LIMIT` as a product rule, `_tags(short=…)`, the "is it a Short" thumbnail choice in `upload_thumbs`.
4. **One thumbnail path, owned by the wizard.** Picture by Gemini with no letters; text as an editable layer in Thumbnail
   Maker's style vocabulary; merged at export. The link-screen chips, the chat re-ask, the render-time *pictures* stage,
   `ThumbDialog`, `_lettered_one`'s lettering, `_spelled_right` and `READERS` go.
5. **One report language.** The report follows the video: a Malayalam video gets a Malayalam report with English terms in
   English letters (the existing `MALAYALAM_RULES`), an English video an English report.

### 9.2 Still open after the answers

1. **Instagram and a 10-minute video — decided 2026-12-03: a teaser Reel.** Instagram gets a short teaser cut from the
   video that points viewers to the full YouTube video. It never gets the full video. Direction: a `teaser` render built
   from parts that already exist (the strongest clip plus the start of its narration, under the Reel cap, the vertical
   thumbnail as cover, a closing card or caption with the YouTube link). It is made in the wizard's last step after the
   YouTube upload, so the link is known. `publish_instagram` posts only the teaser and refuses anything over the cap.
   This joins GAP-10.
   **The same teaser also goes to YouTube as a Short (decided 2026-12-03, follow-up).** One teaser file of up to 3:00
   serves both platforms, with no second render and no extra AI call. On YouTube it is uploaded Private, like every
   SlideBook upload, linked to the full video (the Shorts "related video" link plus the link in its description). So
   each debunk produces three outputs: **the full video (≥ 10 min, YouTube) · the teaser Reel (≤ 3 min, Instagram) ·
   the teaser Short (≤ 3 min, YouTube)**. This is a teaser for the long video, not a return of the stand-alone Short
   that §9 item 2 retired.
2. **How the Thumbnail Maker tools reach SlideBook** (GAP-12). That is an engineering choice, not his. The agent picks
   and records it in GAP-12's Findings.

---

## 10. Verification after a batch

```powershell
cd C:\KC_Assets\SlideBook
.venv\Scripts\python.exe -m compileall -q app
.venv\Scripts\python.exe -m unittest discover -s tests -q
cd web; npx tsc --noEmit; cd ..
# one short, one spend: every Gemini row for the short, grouped by purpose
Invoke-RestMethod "http://127.0.0.1:8780/api/activity?vid=<id>&pid=<pid>" | Where-Object kind -eq ai | Group-Object label | Select-Object Count,Name | Sort-Object Count -Descending
# disk
Get-ChildItem data\media -Directory | ForEach-Object { '{0,-10} {1,8:N0} MB {2,5} files' -f $_.Name, ((Get-ChildItem $_.FullName -File | Measure-Object Length -Sum).Sum / 1MB), (Get-ChildItem $_.FullName -File).Count }
```

End-to-end, after GAP-18: open the wizard on a rendered short, edit one script, go to Render → the pre-flight reads one
voice, one card, the join, with a call count and a dollar estimate; *Render again* produces exactly those `activity`
rows and no `_fit_once`, no *Pictures for the short*, no *Transcribe the clip* rows.
