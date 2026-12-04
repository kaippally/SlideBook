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
4. Last edited: 2026-12-03 (builds 184–187).

## 2. Verify first — built on 2026-12-03, not yet exercised for real

- [ ] A real **Debunk** job end to end: analysis reused or made, one report in the video's language, the draft (BUG-2118).
- [ ] A real **teaser**: cut, watched, posted as an Instagram Reel and uploaded as a YouTube Short (Private) (BUG-2118, GAP-10).
- [ ] **Save a thumbnail** from the wizard's text editor and check it on YouTube (GAP-12).
- [ ] The **Mini App** on a phone: Analyse, Debunk now, the Next tools, episodes (BUG-2119).
- [ ] A **group link** lands in the library with no AI call; a deleted one is skipped (BUG-2120).
- [ ] Re-upload the **host photo** once: the old file was deleted by the image clean-up before the fix (BUG-2123).
- [ ] **Transcription without thinking** (BUG-2135, build 236): after the next transcription, `transcribe part` rows in `activity` should show far fewer output tokens per minute than the ~2,800 of Dec 1.

## 3. Housekeeping that blocks clean work

- [ ] **Commit the tree.** Build 183's uncommitted work (takes, prompter, Made videos) and the 2026-12-03 rebuild share files
  (`report_shorts.py`, `server.py`, `UploadDialog.tsx`, …), and another session left a change in StudioMate's
  `telegramMiniAppPage.ts`. Nishad decides how they go in; never `git add -A` without his word.
- [ ] **ElevenLabs quota** ran out mid-render on 2026-12-03 (a series episode failed with 401). Check the plan before rendering.

## 4. Next — in this order

1. [ ] **GAP-27** Voice tags on phrases (right-click a phrase → tone). The full to-do is in GAP_REVIEW §6.13.
2. [ ] **SB-03** Report writing outside a job (`record_report` still inline for New report; Debunk's report is queued).
3. [ ] **GAP-11** Thumbnail generation, the pictures prefill and the description still run inside HTTP requests.
4. [ ] **GAP-04** One editor for a point's script (still three: the Debunk tab panel, the wizard's Audio step, the Assets tab).
5. [ ] **SB-01 + GAP-21** Disk: duplicate downloads and no clean-up (`media/video` 13 GB, `modules` 10.5 GB).
6. [ ] **SB-05 + GAP-16** One transcript per video: `shorts.transcript` ignores the record; clip subtitles re-listen.
7. [ ] **GAP-07** One module for the house voice (the prompt rules are copied into six builders).
8. [ ] **GAP-23** The rest: SB-16 (retire the Gemini range debunker and the Ridicule/Temperature controls), SB-26 (dead routes).
9. [ ] **GAP-24** Docs: README §4.4, the leads in HELP §6, the explainer docstrings.

## 5. Reliability backlog (FIX_PLAN P1–P3)

- [ ] SB-02 non-video links retried as videos · SB-04 (mostly moot: every video is ≥ 10 min; the pre-flight warns)
- [ ] SB-06 · SB-07 log noise · SB-08 · SB-09 · SB-10 · SB-11 queue worker death · SB-12 · SB-13 · SB-14
- [ ] SB-15 whole-video broadcasts · SB-18 studio-only paths · SB-19 · SB-20 · SB-21 · SB-22 · SB-23
- [ ] SB-25 more tests · SB-27 explainer gaps · SB-28 rough edges
- [ ] `shorts._listing` calls `core._fmt`, which does not exist (only the retired Find shorts uses it).

## 6. Done recently (keep the last two weeks, then prune)

- [x] 2026-12-03 — One window with progressive tabs; Analyse → Virality → Debunk; books on request; ≥ 10-min videos and the
  teaser; picture-only thumbnails with the Thumbnail Maker text layer; series; pre-flight; fallback bot removed
  (BUG-2114, BUG-2118, BUG-2119; GAP_REVIEW Findings).
- [x] 2026-12-03 — Telegram pickups go to the library only, deleted videos remembered by URL hash (BUG-2120).
- [x] 2026-12-03 — Host photos kept as a reusable set; the image clean-up no longer deletes images a setting names (BUG-2123).
- [x] 2026-12-03 — Cost estimates on every AI button; the actual AI cost of each video by purpose (BUG-2124).
- [x] 2026-12-04 — Gemini transcription runs with thinking off; thinking tokens were most of its bill (BUG-2135).
- [x] 2026-12-03 — The chosen title fills the thumbnail words; Play all on the Audio step.
