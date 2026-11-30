# SlideBook — CLAUDE.md (router)

SlideBook is Nishad's (he/him) standalone Windows app at `C:\KC_Assets\SlideBook`: a video link becomes a book of 3D fact-check and fallacy cards (OBS browser source `http://127.0.0.1:8780/output`), Claude-written reports, and vertical report shorts. Python 3.13 + aiohttp + pywebview backend in `app/`, React + Vite + Tailwind in `web/src`, SQLite in `data/`. It is driven from StudioMate's Telegram bot; StudioMate's PM2, file-lock and ObsApi rules do not apply here.

## 1. Read first

1. **The fix plan** — [docs/FIX_PLAN.md](docs/FIX_PLAN.md): the 2026-11-29 review, every known bug and gap as a numbered item (SB-01 …) with evidence, cause, fix and a check. Take one item, finish it, tick it there.
2. **The design record** — StudioMate `data/docs/MODULES/SLIDEBOOK_PLAN.md` §11–§15: what was built, why, and what is deliberately not.
3. **The manuals** — [README.md](README.md) (build, run, data), [HELP.md](HELP.md) (what the operator sees; also served to the Telegram Mini App).
4. **The bot side** — StudioMate `data/docs/MODULES/TELEGRAM.md` §6.4–§7.4.3 for every event and route between the two apps.

## 2. Hard rules

1. **Register in the bug tracker first** (`http://localhost:4010/api/bugs`, module `slidebook`), PATCH `investigating`, then `resolved` with `cause`/`fix`/`files` when deployed. Skip silently if :4010 is down.
2. **SlideBook is a PM2 service and a browser tab. There is no exe.** Since 2026-11-30 (BUG-2007) StudioMate's PM2 runs `python app\server.py` as `slidebook` from this folder — up at boot and with the screen locked — and the UI is `http://127.0.0.1:8780/` in the default browser (`SlideBook.cmd`, `SlideBook Videos.cmd`). No pywebview, no PyInstaller, no updater. A server-side change reaches Nishad with `npx pm2 restart slidebook` (from `C:\KC_Assets\StudioMate`; never `pm2 stop`), after the queue is quiet. A UI change needs `pwsh -File build.ps1`: typecheck, Vite build, build-number bump, then it restarts the service itself once nothing is rendering. Never restart while he says he is live. End each iteration with "Build N is running".
3. **Stage only your own files.** Check `git status` first; another session may have uncommitted work.
4. **Media:** every image through `core.write_image` into `data/media/images`; never a `data:` URL in the DB; videos are served `no-store`.
5. **UI:** Tailwind for static styles; dialogs through `components/Dialog.tsx` (`Dialog`, `askConfirm`, `notify`); Esc closes, Enter accepts; no `alert()`/`confirm()`.
6. **AI:** nothing but the script goes to the voice provider (Gemini TTS or ElevenLabs — `tts.provider()`, never a second code path elsewhere); Malayalam text keeps English terms in English letters and never adds a bracketed meaning; report shorts upload to YouTube as Private only.
7. **Nothing a panel shows may disappear when the UI is reorganised.** A dialog may EDIT what a panel shows; it never hides it. When a form moves into a dialog, the panel keeps every piece of information read-only (2026-11-30, BUG-2010: the Upload rewrite hid the titles, the description, the thumbnail prompt and the studies). Before marking a UI change done, open the page in Playwright and click every link and button the change touched — a popup window is not a WebView2 window (links need `lib/open.ts`). The pure-function tests in `tests\` run on every build; a change to a tag, a filter or a text block gets a case there first.
8. **Dev:** `.venv\Scripts\python.exe app\server.py` (API on :8780), `cd web; npm run dev` (:5280). Typecheck `npx tsc --noEmit`; compile `python -m compileall -q app`.
