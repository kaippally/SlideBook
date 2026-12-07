"""Opening audio (StudioMate BUG-2206): a video whose first minutes are inaudible gets its sound from a separate
recording the sender uploads in the Telegram link menu. Kept per video (by the normalised address); every download
of that video (the canvas copy, the full-resolution copy) and the library copy already on disk get it swapped in:
the recording from 0:00 to `until`, then the video's own sound. `offset` is where the recording's 0:00 falls in the
video (negative = it began before the video)."""
import hashlib, json, logging, shutil, subprocess, time
from pathlib import Path

import db
from paths import DATA, MEDIA, tool

log = logging.getLogger('slidebook.audiofix')
DIR = DATA / 'audiofix'


def _key(url):
    import core
    return hashlib.sha256(core.video_key(url).encode('utf-8')).hexdigest()[:16]


def get(url):
    f = DIR / f'{_key(url)}.json'
    try:
        fix = json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return fix if Path(fix.get('audio', '')).exists() else None


def save(url, src, offset, until):
    """Store the recording and its timing for this video. The library's transcript is cleared, so the next analysis
    hears the new sound, and its full-resolution copy is dropped, so the next render downloads it with the fix."""
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(f'the opening audio {src.name} is gone')
    DIR.mkdir(parents=True, exist_ok=True)
    k = _key(url)
    fid = hashlib.sha1(f'{k}{src.stat().st_size}{offset}{until}{time.time()}'.encode()).hexdigest()[:8]
    audio = DIR / f'{k}-{fid}{src.suffix.lower()}'
    shutil.copyfile(src, audio)
    fix = {'id': fid, 'audio': str(audio), 'offset': float(offset), 'until': float(until), 'at': time.time()}
    (DIR / f'{k}.json').write_text(json.dumps(fix), encoding='utf-8')
    v = db.video_by_url(url)
    if v:
        db.update_video(v['id'], transcript='', full='')
    log.info('opening audio for %s: %s, offset %.2fs, until %.2fs', url, src.name, offset, until)
    return fix


def apply(path, url):
    """The file with the recording swapped in for its opening sound; the same path when this video has no fix or the
    file already carries this one. Picture copied untouched. On failure the original, logged."""
    path = Path(path)
    fix = get(url)
    if not fix or f'.fix{fix["id"]}' in path.stem:
        return path
    dst = path.with_name(f'{path.stem}.fix{fix["id"]}{path.suffix}')
    off, until = fix['offset'], fix['until']
    lead = f'adelay={int(off * 1000)}:all=1' if off > 0 else f'atrim=start={-off:.3f},asetpts=PTS-STARTPTS'
    fmt = 'aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    graph = (f'[1:a]{fmt},{lead},apad,atrim=0:{until:.3f},asetpts=PTS-STARTPTS[a1];'
             f'[0:a]{fmt},atrim=start={until:.3f},asetpts=PTS-STARTPTS[a2];'
             '[a1][a2]concat=n=2:v=0:a=1[a]')
    codec = ['-c:a', 'libopus', '-b:a', '160k'] if path.suffix.lower() == '.webm' else ['-c:a', 'aac', '-b:a', '192k']
    try:
        subprocess.run([tool('ffmpeg'), '-y', '-loglevel', 'error', '-i', str(path), '-i', fix['audio'],
                        '-filter_complex', graph, '-map', '0:v?', '-map', '[a]', '-c:v', 'copy', *codec, str(dst)],
                       check=True, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.CalledProcessError) as e:
        log.warning('opening audio failed for %s: %s', path.name, getattr(e, 'stderr', b'') or e)
        dst.unlink(missing_ok=True)
        return path
    log.info('opening audio swapped into %s', dst.name)
    return dst


def library_copy(url, path):
    """The library's copy, fixed (and brought to loudness) when this video has a fix it does not carry yet; the
    library row is pointed at the new file."""
    import analysis
    fixed = apply(path, url)
    if fixed == path:
        return path
    fixed = analysis.normalize_audio(fixed)
    v = db.video_by_url(url)
    if v and v.get('video') and Path(MEDIA / v['video'][len('/media/'):]) == Path(path):
        db.update_video(v['id'], video=f'/media/video/{fixed.name}')
    return fixed
