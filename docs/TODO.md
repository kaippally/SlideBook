# SlideBook — the canonical TODO

**Every agent reads this before touching SlideBook code** (StudioMate `data/docs/SYSTEM_DIRECTIONS/DIRECTIVE_PRINCIPLES.md`
§ "The canonical TODO"). It is the one list of what is open, in the order to do it. The detail behind each line lives in
[FIX_PLAN.md](FIX_PLAN.md) (SB-NN: bugs with evidence) and [GAP_REVIEW.md](GAP_REVIEW.md) (GAP-NN: intent, workflow,
tokens; Nishad's decisions in its §9). Never re-decide a decision recorded there.

## 1. How to use this list

1. Before you start: read this list, then the linked item. If what you were asked to do is on it, work from the item. If
   it collides with an item, say so before you change code.
2. When you finish an item: tick it here (`- [x]`, date, BUG id, build), tick it in its source document, and write the
   source's Findings.
3. When you find new work you are not doing now: add a line here under the right heading, with a source (a tracker id, or
   a new item in FIX_PLAN or GAP_REVIEW). Never leave open work only in a chat.
4. Last edited: 2026-12-03 (builds 184–188).

## 2. Verify first — built on 2026-12-03, not yet exercised for real

- [ ] A real **Debunk** job end to end: analysis reused or made, one report in the video's language, the draft (BUG-2118).
- [ ] A real **teaser**: cut, watched, posted as an Instagram Reel and uploaded as a YouTube Short (Private) (BUG-2118, GAP-10).
- [ ] **Save a thumbnail** from the wizard's text editor and check it on YouTube (GAP-12).
- [ ] The **Mini App** on a phone: Analyse, Debunk now, the Next tools, episodes (BUG-2119).
- [ ] A **group link** lands in the library with no AI call; a deleted one is skipped (BUG-2120).
- [ ] Re-upload the **host photo** once: the old file was deleted by the image clean-up before the fix (BUG-2123).
- [ ] **▶ Preview** on a point, clicked in the browser: the 540x960 render opens in its dialog (BUG-2121). Proven only from
  the shell (video 92, point 4.0, 73 s); the button itself has not been clicked.
- [ ] **Point 0 welcome**: write it, record a take, approve and tick it, then a full render — the take plays before the first
  clip (BUG-2121, RENDER_PIPELINE §5.4 item 5). Nothing of this has run.
- [ ] A full report short (6–15 min, no floor since 2026-12-04) rendered with the full-screen pictures (BUG-2104): only the word targets
  and single frames were checked.
- [ ] A **preview made after BUG-2126**: the heading now plays in Charon before the body, so a point's preview (and its cached
  voice) from before 2026-12-03 evening is stale — press Preview again.
- [ ] **Visual marks in the Audio step script** (BUG-2130, build 223): check that the violet, green and orange marks sit on
  their words, including where Malayalam wraps and when you scroll the box.
- [ ] **Debunk → review in the Mini App** (BUG-2131, build 233). Run a real Debunk and check:
  - the "Voicing every point and finding its visuals" step runs;
  - the bot's 🔎 Review the points button opens the review;
  - each point's voice and its chart or paper clip play on the phone;
  - ✓ OK sticks;
  - ✎ Redo with a note changes the text or the visual and comes back to review;
  - the wizard asks once about points not reviewed.

  None of this has run for real.
- [ ] **Transcription without thinking** (BUG-2135, build 236): after the next transcription, `transcribe part` rows in `activity` should show far fewer output tokens per minute than the ~2,800 of Dec 1.

## 3. Housekeeping that blocks clean work

- [x] **Commit the tree.** 2026-12-03, `67c9308`, one bundle on Nishad's word (`git add -A #staging-approved`); not pushed.
  Since then the tree is dirty again: BUG-2126 (first-person host, title voice) and BUG-2127 (library virality, filters,
  table view) are resolved but uncommitted, and StudioMate's `telegramMiniAppPage.ts` change is still uncommitted there.
- [ ] **ElevenLabs 401** mid-render on 2026-12-03 (a series episode failed). Not the quota — Nishad confirmed credit remains;
  the cause (key, voice id, or a transient refusal) is not yet found.

## 4. Next — in this order

**Lessons from P51/S76, the Maitreyan video (2026-12-04: $9.84, 35 min). Nishad's choices, first in line:**

- [ ] **Ask before any paid voice.** Every ElevenLabs call (Make voice, render, Debunk) shows which points it will voice and the price, then waits for OK.
- [ ] **The dictionary shows its cost.** Adding a pronunciation lists the points it will re-voice and the price before it is saved.
- [ ] **Log voice + file per call.** Each voice row in `activity` records the voice id and the file it made, so "which voice read this" is a lookup.
- [ ] **Cost meter.** The running AI $ for this video, visible in the screenplay.
- [ ] **Over 15 min becomes a series.** A script longer than 15 minutes splits into Part 1, Part 2… automatically.
- [ ] **Titles on ElevenLabs by default.** One fixed ElevenLabs female voice reads every title (picker built in build 249; Nishad picks the voice). Gemini titles drift in accent.

- [ ] **Launch automation** — build in the order of [LAUNCH_SEQUENCE.md §3.4](LAUNCH_SEQUENCE.md) (owner links analyse themselves → launch kit after render → Telegram launch card → scheduled publish). Nothing public without Nishad's own tap.

1. [ ] **GAP-27** Voice tags on phrases (right-click a phrase → tone). The full to-do is in GAP_REVIEW §6.13.
2. [ ] **SB-03** Report writing outside a job (`record_report` still inline for New report; Debunk's report is queued).
3. [ ] **GAP-11** Thumbnail generation, the pictures prefill and the description still run inside HTTP requests.
4. [ ] **GAP-04** One editor for a point's script (still three: the Debunk tab panel, the wizard's Audio step, the Assets tab).
5. [ ] **SB-01 + GAP-21** Disk: duplicate downloads and no clean-up (`media/video` 13 GB, `modules` 10.5 GB).
6. [ ] **SB-05 + GAP-16** One transcript per video: `shorts.transcript` ignores the record; clip subtitles re-listen.
7. [ ] **GAP-07** One module for the house voice (the prompt rules are copied into six builders).
8. [ ] **GAP-23** The rest: SB-16 (retire the Gemini range debunker and the Ridicule/Temperature controls), SB-26 (dead routes).
9. [ ] **GAP-24** Docs: README §4.4, the leads in HELP §6, the explainer docstrings.
10. [ ] **BUG-2128** Scene cards (chart, paper, incident) as HTML captured by headless Chromium, so cards can be drawn in
   Malayalam. Prototype that works: `review/html_card`. The plan is in the tracker entry.
11. [ ] **BUG-2129** Voice fallback inside `tts.speak`: ElevenLabs → Gemini → Piper (arjun and meera, chosen in Settings).
   Fix Piper's കഫെ ("ph") before shipping it. Samples are in `review/piper_ml`.
13. [ ] **BUG-2133** A point that states a dated fact shows the real news report: find the article, screenshot it with
   Playwright and highlight the sentence. Example: "2004-ലെ Afghan ഭരണഘടന … 27% സീറ്റ്" in V108 S76. Needs the same
   Playwright install as BUG-2128. The plan is in the tracker entry.
12. [x] **BUG-2131** 2026-12-04, build 233. Debunk now voices every point and finds its visuals, then the bot sends
   "Review the points". Each point gets **OK / Redo** in the Mini App, and a render only warns about points not yet OK'd,
   never blocks. Still to try for real: see §2.

## 5. Reliability backlog (FIX_PLAN P1–P3)

- [ ] SB-02 non-video links retried as videos · SB-04 (mostly moot: every video is ≥ 10 min; the pre-flight warns)
- [ ] SB-06 · SB-07 log noise · SB-08 · SB-09 · SB-10 · SB-11 queue worker death · SB-12 · SB-13 · SB-14
- [ ] SB-15 whole-video broadcasts · SB-18 studio-only paths · SB-19 · SB-20 · SB-21 · SB-22 · SB-23
- [ ] SB-25 more tests · SB-27 explainer gaps · SB-28 rough edges
- [ ] `shorts._listing` calls `core._fmt`, which does not exist (only the retired Find shorts uses it).

## 6. Done recently (keep the last two weeks, then prune)

- 2026-12-04 — Learning from the operator (`app/lessons.py`): edit log, proposed rules accepted per rule, Good points/videos as examples, picture memory. Unverified end to end: no distil has run on real edits yet.
- 2026-12-04 — Length: no ten-minute floor. A full video runs 6–15 minutes, a Short when there is not enough; narration is only capped (`MAX_VIDEO`), never lengthened. Tone: critical and sarcastic, never abusive, no angry voice tones. Wizard order Audio → Render → Title → Thumbnails → Description → Upload; title and description written from the render, with chapters.

- [x] 2026-12-03 — One window with progressive tabs; Analyse → Virality → Debunk; books on request; ≥ 10-min videos and the
  teaser; picture-only thumbnails with the Thumbnail Maker text layer; series; pre-flight; fallback bot removed
  (BUG-2114, BUG-2118, BUG-2119; GAP_REVIEW Findings).
- [x] 2026-12-03 — Telegram pickups go to the library only, deleted videos remembered by URL hash (BUG-2120).
- [x] 2026-12-03 — Host photos kept as a reusable set; the image clean-up no longer deletes images a setting names (BUG-2123).
- [x] 2026-12-03 — Cost estimates on every AI button; the actual AI cost of each video by purpose (BUG-2124).
- [x] 2026-12-04 — Gemini transcription runs with thinking off; thinking tokens were most of its bill (BUG-2135).
- [x] 2026-12-03 — The chosen title fills the thumbnail words; Play all on the Audio step.
- [x] 2026-12-03 — Every report short ≥ 10 min (narration written to fill), maps on by default, full-screen Wikipedia
  pictures of anything showable (BUG-2104; RENDER_PIPELINE §5.1).
- [x] 2026-12-03 — Per-point low-res Preview (540x960, voice, no music) and Point 0 welcome take before the first clip
  (BUG-2121, build 188; RENDER_PIPELINE §5.4 item 5 and §9).
- [x] 2026-12-03 — Reports and narration in the host's first person (`reasoning.HOST_VOICE`); point heading read by Gemini
  Charon (`titleVoice`, no cue: Gemini read every tone cue aloud in 3 of 6 takes), body by his ElevenLabs voice, tone
  bands lifted; UNESCO said യുണേസ്കോ; a fitted script is no longer refitted and re-voiced every pass; P47 (run 108) rewritten
  and re-voiced, not yet rendered (BUG-2126).
