$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

Push-Location web
npx tsc --noEmit
if ($LASTEXITCODE) { exit $LASTEXITCODE }
npx vite build
if ($LASTEXITCODE) { exit $LASTEXITCODE }
Pop-Location

$version = (Select-String -Path app\desktop.py -Pattern "VERSION = '([^']+)'").Matches[0].Groups[1].Value
$build = [int](Select-String -Path app/build_info.py -Pattern 'BUILD = (\d+)').Matches[0].Groups[1].Value + 1
$built = Get-Date -Format 'yyyy-MM-dd HH:mm'
"BUILD = $build`nBUILT = '$built'`n" | Set-Content app/build_info.py -Encoding ascii -NoNewline
$out = Join-Path $env:TEMP 'slidebook_pbuild'
& .venv\Scripts\python.exe -m PyInstaller app/desktop.py --onefile --noconsole --noconfirm --name SlideBook `
  --paths "$PSScriptRoot/app" --hidden-import server --hidden-import core --hidden-import db --hidden-import analysis --hidden-import relay --hidden-import bot --hidden-import videos --hidden-import shorts --hidden-import updater --hidden-import build_info --hidden-import paths --hidden-import reasoning --hidden-import report_html --hidden-import help_doc --hidden-import report_shorts --hidden-import tts --hidden-import facetrack --hidden-import news --hidden-import explainer --hidden-import cv2 `
  --collect-all yt_dlp --collect-all yt_dlp_ejs --collect-submodules google.genai --collect-submodules aiohttp --collect-submodules telegram `
  --collect-submodules youtube_transcript_api --collect-all pymupdf --hidden-import fitz `
  --add-data "$PSScriptRoot/web/dist;dist" `
  --distpath "$out\dist" --workpath "$out\work" --specpath "$out"
if ($LASTEXITCODE) { exit $LASTEXITCODE }

# Never close SlideBook under a running render or analysis: wait for the queue to go quiet. Then close it with
# its whole process tree, so no ffmpeg is left holding a render's work files.
$busyStates = 'waiting','ready','voice','subtitles','framing','rendering','pictures'
while ($true) {
  try {
    $vids = Invoke-RestMethod http://127.0.0.1:8780/api/videos -TimeoutSec 3
    $jobs = Invoke-RestMethod http://127.0.0.1:8780/api/jobs -TimeoutSec 3
  } catch { break }
  $renders = @($vids | ForEach-Object { $_.plans } | Where-Object { $_.queue -and $busyStates -contains $_.queue.state }).Count
  $running = @($jobs | Where-Object { $_.status -in 'running','pending' }).Count
  # A short is 'done' before its Telegram copy is made: wait while a copy is being written (a .part touched in the last minute).
  $copying = @(Get-ChildItem "$PSScriptRoot\data\media\shorts" -Filter '*.part.mp4' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-1) }).Count
  # A news story being checked or made (its script, voice, render), touched in the last 10 minutes.
  $news = @(Get-ChildItem "$PSScriptRoot\data\news" -Filter '*.json' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) } |
    Where-Object { (Get-Content $_.FullName -Raw -Encoding utf8 | ConvertFrom-Json).status -in 'checking','making' }).Count
  if (-not $renders -and -not $running -and -not $copying -and -not $news) { break }
  "Waiting for SlideBook: $renders short(s) in the render queue, $running analysis job(s), $copying Telegram copy(ies), $news news story(ies)..."
  Start-Sleep -Seconds 15
}
Get-Process 'SlideBook' -ErrorAction SilentlyContinue | ForEach-Object { taskkill /F /T /PID $_.Id 2>$null | Out-Null }
Start-Sleep -Milliseconds 500
Copy-Item "$out\dist\SlideBook.exe" . -Force

# SlideBookVideos.exe: a few-KB launcher that opens only the Videos window (SlideBook.exe --videos).
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /target:winexe /optimize+ /reference:System.Windows.Forms.dll /out:SlideBookVideos.exe launcher\SlideBookVideos.cs
if ($LASTEXITCODE) { exit $LASTEXITCODE }
"Built SlideBook $version build $build ($built) -> $PSScriptRoot\SlideBook.exe (+ SlideBookVideos.exe)"
