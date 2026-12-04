# Video launch sequence — as it runs today, and what to automate

Written 2026-12-04 from the first full launch on the new pipeline: **P50 · S74** (Shajeer Pulickal on the evolution of the eye).
Full video https://youtu.be/hGcBWjUOULw · YouTube Short https://youtu.be/Gnp-iBzE2go · Instagram Reel https://www.instagram.com/reel/DggSd7uSqC_/ ·
AI cost of the whole video **$3.51** (Claude $2.14 · ElevenLabs $1.18 · Gemini $0.19).

## 1. The sequence today

| # | Stage | Where | Who | What happens | AI cost (P50) |
|---|---|---|---|---|---|
| 1 | **Intake** | Telegram DM to the bot (KaippsCafe Media monitor), or pasted in SlideBook | Nishad | The link is added to the library and downloaded. **No AI.** Group links are ignored (2026-12-04). | — |
| 2 | **Analyse** | Video → Transcript → Virality tabs | Nishad presses Analyse | Transcribed once (Gemini); virality score from the transcript **and** the audience (views, comments, pace). | ≈ $0.01 |
| 3 | **Debunk** | Debunk tab | Nishad presses Debunk | Claude fact-check (or the existing one reused) → one report in the video's language → the strongest points picked → a **draft**. | ≈ $2.12 |
| 4 | **Screenplay** | Wizard 5 | Nishad | Each point's narration (critical, sarcastic, plural toward the viewers), tone, scene visual (paper cut / chart / picture), pictures (search, suggest, paste, each with its word), pixelation, welcome take, progress report. Text saves itself. | voices at render |
| 5 | **Render** | Wizard 6 | Nishad presses Render | Parts made or reused (only what changed), then joined with music, ducking and logo. Render log + per-render cost shown. | P50: $0.37, $0.24, $0.001 |
| 6 | **Title** | Wizard 7 | Nishad picks | Three titles written **from the render** (narration, clip quotes, score). | < $0.01 |
| 7 | **Thumbnails** | Wizard 8 / Mini App picker | Nishad picks a set | Gemini draws the picture **with the title lettered** in his text-style prompt; host, main character, frames, prompt. | $0.035 a set |
| 8 | **Description** | Wizard 9 | Nishad checks | From the render: chapters, studies, sources, disclaimer, hashtags, source tag. Cleaned for YouTube on the way out. | < $0.01 |
| 9 | **Upload full video** | Wizard 10 | Nishad presses | YouTube, **Private**, landscape thumbnail. | — |
| 10 | **Teaser** | Wizard 10 | Nishad presses Cut | Hook (most nonsensical clip) → quick zooming cuts with MTV wipes → most scathing remark → vertical thumbnail with the closing line (Abrar Sabbah, warm) → outro. Under 3:00. | ≈ $0.001 |
| 11 | **Review the teaser** | Telegram / wizard | Nishad watches, presses "I watched it" | Nothing goes to Instagram unseen. | — |
| 12 | **YouTube Short** | Wizard 10 | Nishad presses | Private; description opens with the full video's link. | — |
| 13 | **Instagram Reel** | Wizard 10 | **Only Nishad** | Public at once; caption opens with the full video's link; vertical cover. | — |
| 14 | **Go public** | YouTube Studio | Nishad | Full video and Short switched to Public by hand. | — |
| 15 | **Learn** | Wizard 10 | Nishad | "Learn from my edits" proposes rules; ★ Mark Good on points or the video. | ≈ $0.02 |

Human decisions in that list: **which video** (3), **the screenplay** (4), **watching the render** (5), **title, thumbnail, description** (6–8), **watching the teaser** (11), **the Reel** (13), **going public** (14). Everything else is mechanical and can be chained.

## 2. What went wrong on P50 (fixed the same day)

1. Text corrections lost on a tab change → autosave (1.5 s).
2. A corrected point lost its paper cut; correcting one point re-planned all scenes → a corrected point keeps its visual; unchanged points keep theirs.
3. Pictures timed on a word in the heading → only body words count.
4. Wrong thumbnail set went up ("Use this set" did not say which) → the button names the set's time and asks before an older one; the Mini App got a set picker that also replaces the YouTube thumbnail.
5. "Invalid video description" → HTML from a journal database in a reference; titles and descriptions are cleaned and kept under 5,000 bytes.
6. Logs said "Finding…", "Writing…" for things only reused → every line says what really happened.
7. Narration padded to ten minutes, with contempt and a welcome in every point → no floor (6–15 min, else a Short), sarcastic not abusive, one point never greets.

## 3. What to automate

### 3.1 Chain the mechanical steps (no new approvals needed)

1. **Owner links analyse themselves.** A link Nishad sends in his DM is transcribed and scored at once (≈ $0.01), and the bot replies with the virality score and **[Debunk] [Skip]** buttons. Today he must open the app and press Analyse.
2. **Debunk prepares the whole screenplay.** After the draft: scripts, the scene plan, *Find all visuals*, and *Suggest from the text* pictures for every point run by themselves, so the Screenplay step opens full. (A few Gemini calls, < $0.05.)
3. **After every render, the launch kit is made.** Three titles, the description, one thumbnail set in the saved text style, and the teaser are made automatically when a render finishes (≈ $0.05), so steps 6–10 open ready instead of each waiting for a button.
4. **The teaser re-cuts itself** whenever the render or the chosen thumbnail changes, and is sent to Telegram for review.

### 3.2 One Telegram launch card per video (approvals by tap)

When the render and its kit are ready, the bot sends one card:

- the render (Telegram copy) and the teaser;
- the three titles as buttons;
- the thumbnail sets as an album with buttons;
- **[Approve & upload]** — uploads the full video (Private), the YouTube Short (Private) and, because the tap *is* the review, the Instagram Reel;
- **[Schedule public…]** — 6 pm / 8 pm / tomorrow, or a time typed;
- **[Change…]** opens the Mini App at the step to fix.

The rule stays: nothing public without Nishad's own tap. The tap moves from the desktop wizard to the card.

### 3.3 Going public and after

1. **Scheduled publish:** YouTube's `publishAt` makes the full video and the Short public at the chosen time; the Reel is posted at that time by the server (Instagram has no schedule in the API path we use).
2. **Pinned comment** on the full video linking the Short, and on the Short linking the full video.
3. **Facebook Page** cross-post of the Reel (same token).
4. **Telegram channel announcement** with the links.
5. **Results back in:** views, retention and comments at 24 h and 7 days are stored per video and fed to the virality score's calibration and to "Learn from my edits".

### 3.4 Order to build

1. 3.1.1 owner links analyse themselves + Debunk/Skip buttons
2. 3.1.3 launch kit after render
3. 3.2 launch card with Approve & upload
4. 3.3.1 scheduled publish
5. 3.1.2 full screenplay prepared after Debunk
6. 3.3.2–3.3.5

## 4. What stays manual on purpose

- Choosing which video to debunk (Claude spends ≈ $2 per debunk).
- Watching the render and the teaser before anything leaves the PC.
- Anything public — one tap, his, every time.
- Thumbnail spelling: Gemini letters the Malayalam title and can misspell it.
