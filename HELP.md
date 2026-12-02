# SlideBook and the Studio Mate bot — Help

This is the one help file for both places you use SlideBook: the **Studio Mate app inside Telegram** and the **SlideBook desktop app**. The desktop shows all of it (the ? Help button). The Telegram app shows only the sections your permissions cover.

<!-- for: everyone -->
## 1. Getting started in Telegram

1. Open **@KaippsCafe_bot** and send **/start**.
2. Tap **📱 Share Phone Number** — that is how the studio recognises you. Typing the number does not work; use the button.
3. Wait for the studio to switch on what you may do. Until then the bot answers, but does nothing with what you send.
4. Send **/app** (or tap the button the bot sends) to open the **Studio Mate app**. Its home screen has one tile for each thing you are allowed to do. Telegram's **Back** arrow always returns there.

The app opens only while the studio's connection is up. If a button says the app is unavailable, try again later.

<!-- for: everyone -->
### 1.1 Permissions

The studio switches each of these on or off for you, one by one.

| Permission | What it lets you do |
|---|---|
| Send links | Send any link to the bot |
| Photos | Send pictures into a SlideBook book |
| Clips | Capture a video into the studio's Clip Library |
| Find shorts | Have a video hunted for Shorts |
| Carousels | Turn a photo post into a slide deck |
| Transcribe | Get a whole video back as text |
| SlideBook | Analyse links in SlideBook, mark shorts, and step the book on air |
| Reports | Read the debate reports and get them as PDFs |

<!-- for: send slidebook transcribe -->
## 2. Sending a link

Send a YouTube, Instagram, Facebook or news link. The bot answers with **⚙️ Choose what to do**, which opens the app on one screen with your choices:

- **Analyse and send to SlideBook** — the video becomes a slide book of fact-check and fallacy cards. Tell it what kind of video it is (one speaker, debate or interview, panel with a moderator), what to examine (claims, fallacies, whether questions were answered, the moderation, a fallacy count per speaker, contradictions), and optionally the background, who is speaking and what you expect. Choose **A new book** or **The book on air**. Progress arrives as one message that updates itself about every 20 seconds: which step it is on (for example *Step 3 of 5 — Transcribing: who said what, part 52 of 104*), a progress bar with the percentage, and while Claude analyses, roughly how many minutes are left. When the book is ready the message gets **▶ Put on air**, and the English and Malayalam reports follow as PDFs a few minutes later.
- **Fringe evidence** — when a video leans on a lab, animal, pilot, survey or predatory-journal study, the report and the narration say what tier it is and that a human health claim stands only on randomised controlled trials and a systematic review of them. The description lists every study the video cited and ours, and carries a short "Why this evidence is not enough" paragraph when that applies.
- **Two thumbnails, always** — every debunk short gets a vertical and a landscape thumbnail before its voice is written, both sent to the chat and both kept. The landscape one goes to YouTube with the upload; the vertical one is the short's own cover and the Instagram Reel's cover.
- **Upload = the wizard** — on the desktop and in the app, Upload to YouTube opens four steps: **1 Title** (three suggestions, each an editable row — pick one and change its words, or type your own; nothing goes up without one), **2 Thumbnails** (both drawn with that title; change the words on either and it is redrawn), **3 Description** (written for the title, with the studies quoted, the sources the video cited, the disclaimer and the hashtags; edit anything), **4 Render & upload** (a short whose narration predates the closing line is rendered again, then one button sends it: YouTube Private with the landscape thumbnail, and on the desktop Instagram too, with the vertical one as cover). When Instagram answers that the Facebook sign-in has no Instagram permissions, a **Sign in to Facebook** button appears right there: it opens Facebook in your browser, you allow everything and pick the Page and its Instagram, and the post goes on by itself once the sign-in works.
- **The closing line** — every narration ends: "If you like the content, please like, share and subscribe. AI is not cheap! Support the channel @kaippscafe!!" (in Malayalam on a Malayalam short); the handle is shown on the card and said as the channel's name.
- **Your own thumbnails** — under each thumbnail in the app, **⬆ Upload mine** takes your picture for that aspect (cut to 9:16 or 16:9 without distortion, 8 MB at most); the series question has two fields, vertical and landscape, and a series uses them as they are with only "Ep n" stamped per episode. The desktop wizard's thumbnail step has the same "Or upload yours" per aspect. No Gemini on this path.
- **Thumbnails in the app** — the Videos screen shows both thumbnails under each short (vertical: the cover and the Instagram Reel's; landscape: YouTube's) with the words on them. **Generate** draws a missing one, **🔄 Draw again** a new picture from the same prompt, **✏️ Words** redraws it with the words you type, exactly as typed, **⬇ Save** puts the full-size file on your phone (older Telegram apps get it in the chat instead), **📎 To chat** sends it as a file.
- **✏️ Change the text** — under every thumbnail the bot sends. Tap it, reply with the words the thumbnail should carry (at most 8, exactly as they must appear), and the same thumbnail is drawn again with that text and sent back, with the button again. One Gemini image call each time; the short's cover follows the latest picture.
- **Hear the narration first** — the moment a debunk short's narrations are written, each one arrives in your chat as audio (🎙 Narration 1 of 3 …), while the video is still rendering. If a line is wrong, fix its script in the app's Reports panel and press Remake: only that card is redone.
- **One-click debunk** — nothing to answer. The video is fact-checked as one speaker (claims and fallacies), Claude writes the Malayalam report (its PDF arrives), then SlideBook picks the most ridiculous statements — five for a long-form video (over three minutes), three for a reel or a Short; the finished video is as long as that takes — with a time in the video, and saves them as a **draft** short. The chat message names the points picked and has an **✎ Open the draft** button. Nothing is voiced, drawn or rendered until you run the wizard: title → thumbnails → description → render. Its last step makes the faceless vertical short (each clip of the speaker followed by the Malayalam voice-over debunking it, with subtitles) and sends it here, 10–20 minutes later. A failure anywhere says so in the same chat. The same holds for every report short: a picked point, a 🎯 Debunk pick or a shelf button makes a draft, and the Shorts tab shows it as *Draft — not rendered* with a **Debunk** button.
- **🗺 Show map** — on a point whose text names countries (in English, or common names in Malayalam), the Audio step offers *Show map*. When on, the card shows a schematic map in the middle of the screen: the region of all the countries the point names, flying to each country the moment its name is spoken, filled in yellow and labelled, holding on the last. Map data: Natural Earth (public domain). It takes effect at the next remake; switching it asks for a render again.
- **The progress report** — before the closing line (like, share, subscribe), the short can say the original video's score: its false claims, misleading claims, unproven claims, fallacies, dodged questions and contradictions, counted from the video's fact-check book and added up over the speakers, read out sarcastically. On screen a report card shows each number popping in with a ding as it is said, then the total. The upload wizard's last step (and the Telegram app's) has the checkbox *Progress report before the closing line*. It is on for a new short and off for one rendered before it existed. It is greyed out when the video has no fact-check book. Changing it asks for a render again.
- **An uploaded short** — under its thumbnail (the Shorts tab, and the app's video screen for the owner) sit the YouTube and Instagram logos, each opening the post, and a red **Delete**. Delete removes the whole video project from SlideBook: the source video, its transcript, every report, every short, all thumbnail versions, voice-overs, pictures, renders and Telegram copies. It says how many files and MB first and asks. The posts on YouTube and Instagram stay up, and slide books, the outros, the music and the logo are never touched.
- **One-click debunk — the options.** Under the choice, four chips: *മലയാളം report* (on), *English report*, *Vertical thumbnail* (the Short's cover), *Landscape thumbnail* (for YouTube). Each report and each thumbnail is a Gemini charge, so only the Malayalam report is on unless you tick more. The **Instruction** box under them is optional: a line about the video or what to focus on, used by the analysis and by the report. Once the transcript is in, the chat asks about the thumbnails again with two toggles; tap to change your mind. The same two thumbnails can be drawn later for any rendered short from the app's Videos screen (🖼 buttons), and each arrives in the chat as a picture.
- **A short from a short video** plays the clip once, then every narration back to back, instead of the same seconds before each card.
- **The studies in the description.** Every study the narration cites by author and year is checked against Crossref and listed under the description with its DOI link; sources named without a citation (a WHO guideline, a CDC advisory) are listed by name beneath them. **Re-check studies** on the desktop Upload panel redoes that block without touching the text above it.
- **🎯 Debunk (in the app's Videos screen, next to each report)** — the same video, but you choose the statements. It lists the report's points that have a time in the video; tick as many as you like and press **Build**: every five points, in the order they happen, become one short, so seven points make two shorts (five and two), each with its own narrations, closing line and delivery. Several shorts from one pick are a **series**: right after the pick, the app (and the chat, with three suggested titles as buttons) asks for the series' one title; every episode is then titled "<title> — Ep n"; ONE picture per aspect carries the title and each episode gets it with "Ep n" stamped on by code, the same image across the set. Send your own picture as a reply to the series question in the chat and it is used as that picture: the title is drawn across the top and both aspects are cut from your one image, no Gemini at all; without one, Gemini draws the picture once per aspect (two calls for the whole series). Until the title is given no thumbnail is made. The voice-over is in that report's language (English report, English voice; മലയാളം report, മലയാളം voice), the points play in the order they happen, and the video arrives in this chat when rendered.
- **Several links in one message** — one menu for all of them. Whatever you pick (One-click debunk, Analyse, Transcribe) applies to every link, and they run one after another in the order you pasted them, each with its own progress message and its own video.
- **The 💰 line under a debunk video, and /cost** — what the AI spent on that video so far: Gemini's tokens at the rates in SlideBook Settings → AI prices, ElevenLabs' characters when it read the voice (its line in the price table is per million characters; inside the subscription nothing more is billed), plus the dollars Claude reports. **/cost** gives today, 7 days, 30 days, all time and the costliest videos.
- **Faces and phone numbers are blurred** in every short cut from a Facebook or Instagram video: each face and each number on screen gets a pixelated patch, the rest stays sharp. The 🫥 chip on the point list turns it on or off for that video; YouTube videos have it off unless you turn it on.
- **Transcribe to text file** — the whole video as a text file in your chat. A video is transcribed only once; asking again returns the saved transcript.

You only see the choices your permissions allow.

<!-- for: photo -->
### 2.1 Photos

Send a photo and the bot asks which slide book to put it in — an existing one or a new book named after the caption.

<!-- for: reports -->
## 3. Reports

Open **📚 Reports** (the keyboard button, or the Reports tile in the app).

1. The list shows every debate that has a report, with its YouTube thumbnail. Search by title.
2. Tap a debate to see its reports. Each report is one entry with its cover picture and title, and a line for each language — **EN** and **മലയാളം** — with **HTML**, **PDF** and, once it is public, **↗ Share**.
3. **HTML** opens it as a web page. **Every time in a report is a link** — tap it and YouTube opens at that moment.
4. **PDF** (or the button at the bottom while reading) sends it to your chat as a PDF made for a phone.

The public website lists them the same way: one entry per report, with English and Malayalam each as a web page and a PDF.

<!-- for: reports -->
### 3.1 What a report is

- Claude writes each report from the video's saved transcript and the latest analysis, following the studio's request.
- Every report comes as a **pair: English and Malayalam**. The Malayalam follows the speakers: formal Malayalam stays formal, and English words they mixed in stay in English with the Malayalam beside them.
- Reports are written from an atheist, rationalist perspective. They never invent a quote, a fact or a time.
- Up to six stills from the video show the moments the report points to.
- Every report ends with a **Final tally** per speaker — fallacies, false and misleading claims, dodged questions, contradictions — counted by the software from the slide book's cards, not written by the AI.
- **Corrections carry everywhere.** Change a card in SlideBook (its verdict, its speaker, hide it or delete it) and the book's Scorecard, every report's Final tally, the reports in the app and any PDF printed afterwards all follow at once; public pages republish themselves about a minute later. PDFs already sent in Telegram stay as they were — ask for the PDF again.
- Each report opens with the Kaipps Cafe logo, *Authored by Kaipp's AI Repo*, the copyright line and the disclaimer (built with several private and public AI models; educational material, not for sale, reuse or republication — including on YouTube — without explicit permission). The request it was written from is never printed in it.
- A report can be published, as a web page and a PDF, at **https://kaippally.github.io/K-Ai-Repo/** (the public repository github.com/kaippally/K-Ai-Repo). Once it is public, **↗ Share** sends its link with a one-line description to any Telegram chat.

<!-- for: slidebook -->
## 4. SlideBook on air from your phone

Open the **SlideBook on air** tile (or send **/sb**). It shows the book on air, the page number, this card's title and the next one. **◀ Prev** and **Next ▶** step it; **↻** reads it again. In the chat, **/sb next** and **/sb prev** step it without opening the app.

<!-- for: owner -->
## 5. The owner's tools in the app

<!-- for: owner -->
### 5.1 Videos (/videos)

Every video SlideBook has transcribed, with its reports. A debate's screen also has:

- **📄 New report** — write how it should be made, in your own words, or leave it empty to use your saved preferences. Both PDFs (English and Malayalam) arrive in the chat a few minutes later.
- **❓ Ask** — a question about the debate, e.g. *"At 00:20:15 he asked about fine-tuning — how did the other side answer?"* The answer appears in the app with every time linked. Earlier questions are listed under it.
- **🔁 Re-analyse** — **Refine latest** improves the newest analysis with what you write; **Fresh** starts over. The new book and both reports come to the chat.
- **🗣 Speaker names** — give each speaker label a real name; every later analysis, report and answer uses them. After a new debate is transcribed the bot also asks you once in the chat.
- **📝 Transcript** — the transcript every report is made from, with every time linked.
- **Public / Private** on each report — a new report stays private; switch it to Public to put it on the K-Ai-Repo site, back to Private to take it down.
- **Saved requests** above the New report box — every request you have written before; pick one to load it into the box and edit it.
- **🧠 My report preferences** (top of the list) — the lasting preferences every report follows. Each report request you write updates them; edit or reset them here.

After every analysis the report pair is written and sent automatically.

<!-- for: owner -->
### 5.2 Users (/users)

Everyone who has messaged the bot. **Waiting for access** have no permission yet; **With access** shows how many they hold. Tap a person for one switch per permission, their name, and **Remove** (they then have to share their phone number again). A new person also arrives as a chat message with quick switches.

<!-- for: owner -->
### 5.3 Status and link logs

- **Status (/status)** — CPU and memory, the busiest processes and the Studio Mate services, refreshed every 5 seconds.
- **Link logs (/logs)** — what each sent link actually did, step by step. Tap one to read it; **Delete all** clears them.

<!-- for: owner -->
### 5.4 When the app cannot open

If the studio connection is down, every command answers in the chat the old way instead (lists and buttons), so nothing is out of reach.

<!-- for: desktop -->
## 6. The SlideBook desktop app

<!-- for: desktop -->
### 6.1 The main window

- **Left — Book | Slides | Reports.**
  - **Book** — paste a link and **Analyse** it into a new book or the open book, with a critique stance. Below are the jobs and the library: search, sort with a direction toggle, a size slider whose far-left stop is a list, and groups. The book on air is green. Hover a book for **🔁 Re-analyse** and **❓ Ask** (when it has a saved transcript), rename and delete.
  - **Slides** — the open book's slides, grouped by moment in the video. Click a group's **▶ time** to play its clip, then step its slides. Tools: **＋ Images / PDF** (or drop files), **＋ Claim**, **＋ Fallacy**, **Paste**; each slide can be hidden, copied or deleted.
  - **Analytics** (the reports) — see section 6.3.
- **Centre — the canvas.** **✎ Edit** to arrange the slide and the video (drag moves, Ctrl+drag tumbles, Shift+wheel sets depth); **▶ Play** shows it as the audience will. **Put on air** sends the book to OBS; **Take off air** clears it. Top right: **Speaker** (where this window's sound plays), **Videos**, **Navigator** (cards and transcript in their own window), **Output** (what OBS shows).
- **Bottom — the clip panel.** Play, pause and skip the clip; the whole video as one timeline with every segment's clip on it; handles to give a segment its own range.
- **Right — the Inspector.** Card (verdict, severity, text, sources, a time that opens YouTube at that moment), Card look, Motion, Surface, Notes, Book (title, card shape, counter on air, use this look for new books). Click the video on the canvas to inspect it instead: size, blur, and whether its clip plays before the card or with it.

<!-- for: desktop -->
### 6.2 Videos window

Every link sent by Telegram lands here, and you can paste one in.

- **Library** — **Videos** (thumbnails, who sent it, download progress, how many shorts), **Shorts** (every rendered short; save to a folder, edit, delete) and **Made videos** (below). ✕ deletes a video and everything made from it after a warning. The HTML and PDF reports and the Made videos record are not deleted.
- **Made videos** — every short SlideBook has rendered, grouped by the report it came from, with the number of videos made from each report. A record stays when its project is deleted: only the files go. Pick one to see its report (HTML, PDF), its YouTube and Instagram links, and to change:
  - the **title**;
  - the **words on the thumbnail** (a single video), or the **series title** and **episode** (a series). A series keeps one picture: the series title is on every episode, with an *Ep n* badge, and changing the series title changes every episode;
  - the **picture** under the words (*Replace picture*; for a series it replaces the picture of every episode).
  *Save* makes the thumbnails again by code (no AI). Nothing goes to YouTube until you press **Send to YouTube**, which sends the title and the thumbnail YouTube shows. It turns amber when either has changed since it was sent. Instagram cannot change a posted Reel's cover or caption. The thumbnail is never put inside the video, so none of this needs a new render.
- **Timeline** — drag to scrub, **I** / **O** set a range, Space plays, Shift+wheel zooms. Under it, the transcript lines inside the range (*Copy*, *.srt*).
- **🎯 One-click debunk** — the whole video: fact-checked, the Malayalam report written, the worst points picked, and a **draft** short put on the Shorts tab. The line beside the button follows it. A video fact-checked before is not checked again: its earlier check is reused. Nothing is voiced or rendered until you run the wizard on the draft.
- **🎯 One-click debunk in Slides** — beside *Hide on pause*. It makes the debunk short exactly as the open book plays: each time segment's clip (your own range on the clip timeline, else the automatic one), then that segment's cards narrated, in book order; hidden slides are left out. No AI is called to make it, and the progress report counts this book. It opens the Shorts tab on the draft; nothing is voiced or rendered until the wizard. The book's project number (P32 and so on) sits before its title.
- **● Record video** (Upload wizard → Audio, on each point beside *Sample*) — opens the **teleprompter** window for that point. It reopens where you last left it, at the same size.
  - **Text:** *Size* (or Ctrl+wheel), *Width*, *Line* (where the reading line sits) and *Mirror*. Wheel or ↑/↓ moves through the text; click a word to jump to it.
  - **🎙 Follow voice** listens to the microphone picked in the list (and the language beside it) and moves the text as you speak. If you go back to restart a sentence, it follows you. Use Edge: other browsers only listen to the default microphone.
  - **● Record** checks OBS is open, counts **3-2-1 with a beep**, then starts OBS recording. The file is named *SlideBook V… S… P… heading*. The window gets a red border while recording.
  - **■ Stop** ends the recording and attaches the take to the point. Closing the window stops it too. A new take replaces the old one.
  - The take is then transcribed. Its words take the script's spelling where they match, and a copy is made with the subtitles burned in in the shorts' caption style, plus an SRT. *▶ Take* on the point opens it: the original, the subtitled copy, the SRT, *Redo subtitles*, *Delete*. The original OBS file stays where OBS saved it.

<!-- for: desktop -->
### 6.3 Analytics tab (reports)

1. Pick a transcript, write how the report should be made (or leave it empty for your saved preferences) and press **Write reports (English + മലയാളം)**. It takes 3–6 minutes.
2. Click a report to read it on the canvas. Every time is a link to YouTube at that moment.
3. **Telegram** on a report sends it to you as a phone PDF.
4. **Make English short** and **Make മലയാളം short** under a point each turn that moment into a finished vertical Short with nothing else to press. A point from a report in the other language is translated first. A **CONTRADICTION** point plays both statements, each with its time shown, separated by a blackout carrying the contradiction's title, before the analysis. Every short has these parts:
   - the clip runs from 2 s before to 2 s after the point, with the speaker kept in the middle of the frame and subtitles below;
   - then the analysis is read by an AI voice over a dark, blurred still of the speaker, each word lighting up as it is spoken while the text scrolls;
   - then the outro plays. The background score runs underneath and drops under speech.

   The button shows its progress. When the short is finished it reads **▶ Preview short** and opens the short in the Videos window.
5. The panel on the right sets what every short is made with:
   - **Outro.** Violet unless you change it. **Add outro…** adds another.
   - **Background score.** Evening Rain Drops Gentle 6.1 unless you change it. **Add music…** picks from StudioMate's music, or you can drop in a file. ✕ takes a track off the list; the file stays.
   - **AI voice**, **pace**, and the **look**. Books: **Ctrl+click** picks several books in the list (amber); **Delete N** in the strip, or × on any picked book, deletes them all after one question; Esc clears the pick.
   - A plant, animal or other organism the narration names (peanut, chilli, cassava, chlorella…) is shown on the card for two seconds as it is said: its English Wikipedia lead picture, fetched once, laid in the middle of the screen. Nothing to set; a name Wikipedia does not know is simply skipped. The voices listed are the chosen provider's — Gemini's twenty names, or every voice in the ElevenLabs account (Settings → **Voice**: paste the ElevenLabs key, pick the provider and the model; only v4 and v3 speak Malayalam). A voice-over already made keeps its file; a new one is read by the provider chosen. The **മലയാളം** row picks a separate voice for Malayalam voice-overs (your own Malayalam clone); **Same voice** uses the one above. **Tone** is how ElevenLabs delivers the script — mocking unless you change it; sarcastic, deadpan, angry and plain are the others. It is an acting cue the v3/v4 models follow, never read aloud, and Gemini ignores it. The words themselves carry the same edge: the house rules tell Claude to sneer — open contempt for the claim, the cure, the pitch and the peddler's conduct, a put-down in nearly every point — with only the person's body, family, caste, religion of birth and private life off limits. In a Malayalam voice-over, numbers are said the Indian way (ലക്ഷം, കോടി) and chemical formulas are spelled out in the same accent — H2O is എച്ച് ടൂ ഓ, CO2 is സി ഓ ടൂ — while the card still shows the formula as written.
   - Click a point to edit its heading and body, hear it with **▶ Play voice-over**, and **Remake** it.
   - **Make all** queues every point carrying one tag.
   - The **render queue** at the bottom shows each short's progress.
   - **Modern Malayalam** is a standing rule on every prompt that writes Malayalam: the way contemporary Malayalees talk, never dictionary coinages ("active ingredient" is ഔഷധഗുണമുള്ള രാസവസ്തു, not സജീവ ഘടകം); between a stiff Malayalam word and the everyday English one, the English one.
   - **Privacy** (Settings → Privacy): on a blurred clip the pixelation covers faces, phone numbers, social handles, links and e-mail, address lines and PIN codes, plus any brand names or words you list; a switch pixelates every on-screen text. **Remove the original's background music** (Reports panel → Look) runs Demucs on each clip and keeps the voice; on by default, about real time per clip; without Demucs the clip is used as it is and the log says so.
   - **Settings → Usage — my words**: words you do not use and the words you use instead ("never സങ്കീർണതകൾ, write complications (medical)"). The list rides on every prompt that writes Malayalam — Claude's reports, Gemini's scripts, titles and descriptions — in every inflected form, and an exact match in what comes back is replaced anyway. There is no training: the dictionary is in the prompt and enforced after.
   - **✎ Edit text** on a point of the report page (the app's own view) makes its headline and text editable in place; Save writes the point back and it is re-scripted the next time it is voiced.
   - **Settings → Voice** holds your own voice rules: the **closing line** per language (every narration ends with it; Reset brings the built-in one back) and a **pronunciation table** — written form → spoken form, whole words, per language or Both — applied to every narration before the built-in rules, so "ISRO → ഐ എസ് ആർ ഒ" or a name the voice gets wrong is fixed once for good. The card keeps the written form.
   - **Narration text that is not in the report**: a point's script (heading + body) is what the voice reads and the card shows; the report's PDF/HTML never changes with it. Edit it in the Assets tab (▶ on the voice-over → Save → Re-voice) or in the Reports tab (click the point → edit → Remake). What you add there is heard, not printed.
   - **🎙 Hear this point** on the report page (the app's own view) voices that one point with the current voice and plays it there, with the words as spoken — nothing is rendered, the file is reused by the short later.
   - Pictures in the Assets tab open in one popup inside the window; **Open in a tab** hands the file to the browser through the server. Files (renders, clips) open the same way.
   - **✎ Edit** beside a report in the Assets tab opens the report editor: title, subtitle, the summary lines, the conclusion, and every section's heading, intro and points (verdict tag, speaker, time, headline, text) as plain fields. Save writes it back: the report page shows it at once, a point whose words changed is re-scripted the next time it is voiced, shorts already rendered keep their files, and the public page shows the change after the next publish.
   - The **Assets** tab (right panel, Shorts mode) lists everything made for the current video: the **production number** (the source's sequential id, printed in every description as "Kaipps Cafe production #N · S…"), the reports, every thumbnail ever drawn, the voice-overs and stitched narrations with players — ▶ on a voice-over opens the text it reads, editable: **Save** keeps it as the point's script, **Re-voice** reads it again, and the short is rendered afterwards (the wizard's last step); the "as spoken" line shows the form the voice gets (numbers in words, the channel as കൈപ്പ്സ് കഫെ) — the pictures (frames, species, logo), the clips that go into the final render (source, renders, Telegram copies, outro, music) and the rest (subtitles, package text, modules). A click opens the file.

<!-- for: desktop -->
### 6.4 Settings (⚙)

- **Gemini** — the API key used for transcription and the video tools.
- **Telegram** — SlideBook's own bot, which takes over only while the Studio Mate bot is down. It needs its own token (never the Studio Mate bot's) and your Telegram user id.
- **Critique** — the stances you can analyse with.
- **House rules — Claude** — the perspective and rules every analysis, report and answer follows.
- **Report preferences — learned** — the list every report follows, updated from each request.

<!-- for: desktop -->
### 6.5 Keys

| Key | Action |
|---|---|
| → · PageDown · Space · Num 6 | next page |
| ← · PageUp · Shift+Space · Num 4 | previous page |
| Delete | delete the selected pages (asks first) |
| Ctrl+C · Ctrl+V | copy pages · paste pages or an image |
| Esc · Enter | close · accept any dialog |

A presentation clicker works as it is.

<!-- for: desktop -->
### 6.6 OBS

- Add a **Browser Source**, 1920×1080, at `http://127.0.0.1:8780/output` for the slides and video, and one at `http://127.0.0.1:8780/sfx` for the slide-change sound, so each has its own fader.
- The `obs\slidebook-keys.lua` script (OBS → Tools → Scripts → ＋) adds *SlideBook: Next slide* and *Previous slide* hotkeys that always step the book on air.

<!-- for: desktop -->
### 6.7 How a video is handled

1. **Transcribed once.** Gemini writes down who said what, with times. That transcript is saved and reused by everything after it — analyses, reports, questions, shorts and Transcribe.
2. **Analysed by Claude** (Opus) into fact-check, fallacy, exchange, contradiction and moderation cards.
3. **Reports** are written by Claude in English and Malayalam; **Ask** answers come from Claude (Sonnet) reading the whole transcript.
4. Claude runs on the studio's Claude subscription. A report pair for a long debate costs roughly $2–3 of its credit.

<!-- for: desktop -->
### 6.8 Updates

An installed copy checks for a new release each time it starts, downloads it in the background and offers **Restart and update** with the list of changes.
