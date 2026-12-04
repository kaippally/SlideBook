$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

# SlideBook is the PM2 service `slidebook` (StudioMate services.json → app\server.py) and its UI is a browser tab.
# A "build" is: typecheck, Vite build, bump the build number, restart the service once nothing is rendering.
# No exe, no PyInstaller, no window (2026-11-30, BUG-2007).

Push-Location web
npx tsc --noEmit
if ($LASTEXITCODE) { exit $LASTEXITCODE }
npx vite build
if ($LASTEXITCODE) { exit $LASTEXITCODE }
Pop-Location

& .venv\Scripts\python.exe -m compileall -q app
if ($LASTEXITCODE) { exit $LASTEXITCODE }
# The pure-function tests (tests\): a regression in the tag, the transcript review or the studies block stops the deploy.
& .venv\Scripts\python.exe -m unittest discover -s tests -q
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$build = [int](Select-String -Path app/build_info.py -Pattern 'BUILD = (\d+)').Matches[0].Groups[1].Value + 1
$built = Get-Date -Format 'yyyy-MM-dd HH:mm'
"BUILD = $build`nBUILT = '$built'`n" | Set-Content app/build_info.py -Encoding ascii -NoNewline

# Never restart under a running render or analysis: wait for the queue to go quiet.
$busyStates = 'waiting','ready','voice','subtitles','framing','rendering','pictures'
# A slow answer is NOT "nothing running" (BUG-2146): under a render, at BelowNormal priority, SlideBook took longer than the
# old 3 s and the build restarted it mid-render (S76, 2026-12-04). Only a SlideBook that has not answered for two minutes
# straight — really down — is restarted without waiting.
$fails = 0
while ($true) {
  try {
    $vids = Invoke-RestMethod http://127.0.0.1:8780/api/videos -TimeoutSec 30
    $jobs = Invoke-RestMethod http://127.0.0.1:8780/api/jobs -TimeoutSec 30
    $fails = 0
  } catch {
    $fails++
    if ($fails -ge 4) { "SlideBook has not answered for two minutes: restarting it."; break }
    "SlideBook did not answer (try $fails of 4) — waiting, not restarting..."
    Start-Sleep -Seconds 15
    continue
  }
  $renders = @($vids | ForEach-Object { $_.plans } | Where-Object { $_.queue -and $busyStates -contains $_.queue.state }).Count
  $running = @($jobs | Where-Object { $_.status -in 'running','pending' -or $_.options.chaining }).Count   # a desktop debunk's report + draft run after its job is done (BUG-2058)
  $copying = @(Get-ChildItem "$PSScriptRoot\data\media\shorts" -Filter '*.part.mp4' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-1) }).Count
  $news = @(Get-ChildItem "$PSScriptRoot\data\news" -Filter '*.json' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) } |
    Where-Object { (Get-Content $_.FullName -Raw -Encoding utf8 | ConvertFrom-Json).status -in 'checking','making' }).Count
  if (-not $renders -and -not $running -and -not $copying -and -not $news) { break }
  "Waiting for SlideBook: $renders short(s) in the render queue, $running analysis job(s), $copying Telegram copy(ies), $news news story(ies)..."
  Start-Sleep -Seconds 15
}

$pm2 = 'C:\KC_Assets\StudioMate\node_modules\.bin\pm2.cmd'
& $pm2 restart slidebook --silent
"SlideBook build $build ($built): web built, slidebook service restarted. Open http://127.0.0.1:8780/ (SlideBook.cmd)."
