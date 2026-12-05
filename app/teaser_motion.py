"""The teaser from the Animator (/cards/motion.html, Nishad, 2026-12-05): every asset flies from its IN to the shared OUT
in 3D, two in the air at a time, over the blurred vertical thumbnail, with the Slides surface reflection; then the
vertical thumbnail with the closing voice, and the outro two seconds before the voice ends. Drawn on the GPU (moderngl
on the NVIDIA card; SHIM_MCCOMPAT makes Optimus give OpenGL to it), encoded with NVENC. No AI."""
import json, math, os, subprocess, sys
import numpy as np
from PIL import Image, ImageFilter, ImageEnhance

W, H, FPS = 1080, 1920, 30
MUSIC = r'C:\KC_Assets\StudioMate\data\Music\Intro Attempt 6.5.wav'
MUSIC_FROM = 111.0


def main(spec_path):
    import moderngl
    spec = json.loads(open(spec_path, encoding='utf-8').read())
    M, assets, SRC, OUT, MEDIA = spec['motion'], spec['assets'], spec['src'], spec['out'], spec['media']
    d = spec
    P0 = {'x': 0, 'y': 0, 'a': 0, 's': 60, 'rx': 0, 'ry': 0, 'z': 0}
    full = lambda p: {**P0, **(p or {})}
    order = M.get('order') or list(range(len(assets)))
    speed, life, accel = float(M.get('speed', 1)), float(M.get('life', 1.9)), float(M.get('accel', 2.2))
    gap = life / 2
    R = M.get('reflect') or {}
    PERSP = float(M.get('persp', 1400)) * H / 960
    END = full(M['all']['end'])
    LEADIN = 0.5            # the vertical thumbnail as the first frames: Instagram's cover


    def u32(x):
        return int(x) % 4294967296


    def rnd(i, k):          # the page's shuffle, bit for bit
        h = (u32(M.get('seed', 1)) ^ u32(i * 374761393) ^ u32(k * 668265263)) & 0xffffffff
        h = ((h ^ (h >> 13)) * 1274126177) & 0xffffffff
        return ((h ^ (h >> 16)) & 0xffffffff) / 4294967296 * 2 - 1


    def start_of(i):
        s = full((M.get('per') or {}).get(str(i), M['all'])['start'])
        if M.get('random'):
            s = {**s, 'x': s['x'] + rnd(i, 1) * 35, 'y': s['y'] + rnd(i, 2) * 28, 'a': s['a'] + rnd(i, 3) * 20}
        return s


    def at(i, u):
        st, e = start_of(i), u ** accel
        return {k: st[k] + (END[k] - st[k]) * e for k in P0}


    def project(p):
        """The page's CSS transform — translate, translateZ, rotateX, rotateY, rotate, scale — under perspective about the
        frame's centre: the four corners as screen px and their w."""
        ax, ay, az = (math.radians(p[k]) for k in ('rx', 'ry', 'a'))
        out = []
        for u, v in ((-W / 2, -H / 2), (W / 2, -H / 2), (-W / 2, H / 2), (W / 2, H / 2)):
            x, y, z = u * p['s'] / 100, v * p['s'] / 100, 0.0
            x, y = x * math.cos(az) - y * math.sin(az), x * math.sin(az) + y * math.cos(az)
            x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
            y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
            x, y, z = x + p['x'] / 100 * W, y + p['y'] / 100 * H, z + p['z'] * H / 960
            w = (PERSP - z) / PERSP
            out.append((W / 2 + x / w, H / 2 + y / w, w))
        return out


    def cover(img):
        w, h = img.size
        s = max(W / w, H / h)
        img = img.resize((int(w * s + .5), int(h * s + .5)), Image.LANCZOS)
        x, y = (img.width - W) // 2, (img.height - H) // 2
        return img.crop((x, y, x + W, y + H))


    def clip_frames(src, t0, dur):
        p = subprocess.Popen(['ffmpeg', '-v', 'error', '-ss', f'{t0:.2f}', '-t', f'{dur + .1:.2f}', '-i', src, '-vf',
                              f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                             stdout=subprocess.PIPE)
        out = []
        while True:
            b = p.stdout.read(W * H * 3)
            if len(b) < W * H * 3:
                break
            out.append(Image.frombuffer('RGB', (W, H), b))
        return out


    media = lambda url: os.path.join(MEDIA, url[len('/media/'):])
    flight = life / speed                      # real seconds on screen
    frames = {}
    for k_, i in enumerate(order):
        print(f'PROGRESS {20 * k_ // max(1, len(order))}', flush=True)   # loading the assets: 0–20 %
        a = assets[i]
        frames[i] = clip_frames(SRC, a['at'], flight) if a['kind'] == 'clip' else [cover(Image.open(media(a['url'])).convert('RGB'))]
    thumb = cover(Image.open(d['thumbPath']).convert('RGB'))
    bg_im = ImageEnhance.Brightness(thumb.filter(ImageFilter.GaussianBlur(40))).enhance(0.35)
    outro_f = d['outroPath']
    OD = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', outro_f], capture_output=True, text=True).stdout)
    outro = clip_frames(outro_f, 0, OD)
    voice_f = d['voicePath']
    VD = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', voice_f], capture_output=True, text=True).stdout)

    launch = {i: LEADIN + k * gap / speed for k, i in enumerate(order)}
    TM = LEADIN + ((len(order) - 1) * gap + life) / speed      # the last asset is gone
    # The sequence ends on the full vertical thumbnail (faded in by TM); the closing voice 500 ms after it is in; the
    # outro fades in 500 ms before the voice ends, ducked under it (Nishad, 2026-12-05).
    VSTART = TM + 0.5
    OSTART = VSTART + VD - 0.5
    TOTAL = max(OSTART + OD, VSTART + VD + 0.3)
    NF = int(TOTAL * FPS)

    ctx = moderngl.create_standalone_context()
    print('GPU:', ctx.info['GL_RENDERER'], flush=True)
    prog = ctx.program(vertex_shader="""#version 330
    in vec4 pos; in vec2 uv; in float sy; out vec2 v_uv; out float v_sy;
    void main(){ gl_Position = pos; v_uv = uv; v_sy = sy; }""", fragment_shader="""#version 330
    in vec2 v_uv; in float v_sy; out vec4 f; uniform sampler2D tex; uniform float alpha; uniform int mirror;
    uniform float surf; uniform float fpx; uniform float ra; uniform float bias;
    void main(){ vec3 c = texture(tex, v_uv, bias).rgb; float a = alpha;
      if (mirror == 1) a *= ra * clamp((v_sy - (surf - fpx)) / fpx, 0.0, 1.0);
      f = vec4(c, a); }""")
    vbo = ctx.buffer(reserve=4 * 7 * 4)
    vao = ctx.vertex_array(prog, [(vbo, '4f 2f 1f', 'pos', 'uv', 'sy')])
    fbo = ctx.simple_framebuffer((W, H), components=3)
    ctx.enable(moderngl.BLEND)
    ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
    texs, last = {}, {}


    def tex_of(key, im):
        t = texs.get(key)
        if t is None:
            t = texs[key] = ctx.texture((W, H), 3)
        t.write(im.tobytes())
        t.build_mipmaps()
        t.filter = moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR
        return t


    UVS = ((0, 0), (1, 0), (0, 1), (1, 1))
    SURF = float(R.get('surface', 78)) / 100 * H
    DIST = float(R.get('distance', 0)) * H / 960


    def quad(t, corners, alpha, mirror=False):
        data = []
        for (sx, sy, w), (u, v) in zip(corners, UVS):
            yy = 2 * SURF + DIST - sy if mirror else sy
            data += [(sx / W * 2 - 1) * w, (yy / H * 2 - 1) * w, 0, w, u, v, sy]
        vbo.write(np.array(data, dtype='f4').tobytes())
        t.use(0)
        prog['alpha'].value, prog['mirror'].value = alpha, 1 if mirror else 0
        vao.render(moderngl.TRIANGLE_STRIP)


    prog['surf'].value = SURF
    prog['fpx'].value = max(1.0, float(R.get('feather', 67))) / 100 * H
    prog['ra'].value = float(R.get('opacity', 50)) / 100
    FLAT = [(0, 0, 1), (W, 0, 1), (0, H, 1), (W, H, 1)]

    enc = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-',
                            '-c:v', 'h264_nvenc', '-preset', 'p5', '-cq', '21', '-pix_fmt', 'yuv420p', OUT + '.v.mp4'], stdin=subprocess.PIPE)
    fbo.use()
    for f in range(NF):
        if f % 15 == 0:
            print(f'PROGRESS {20 + 70 * f // NF}', flush=True)   # drawing: 20–90 %
        g = f / FPS
        fbo.clear(0, 0, 0, 1)
        prog['bias'].value = 0.0
        quad(texs['bg'] if 'bg' in texs else tex_of('bg', bg_im), FLAT, 1.0)
        live = []
        for k, i in enumerate(order):
            u = (g - launch[i]) / flight
            if 0 <= u < 1:
                live.append((k, i, u))
        drawn = []
        for k, i, u in live:                     # newer assets on top, as the page draws them
            fr = frames[i]
            n = min(len(fr) - 1, int((g - launch[i]) * FPS))
            tx = texs[i] if last.get(i) == n else tex_of(i, fr[n])
            last[i] = n
            drawn.append((tx, project(at(i, u)), min(1.0, (g - launch[i]) / 0.15, (1 - u) / 0.06)))   # IN fades in over 150 ms
        if R.get('on'):
            ctx.scissor = (0, int(SURF + DIST), W, max(0, int(H - SURF - DIST)))   # below the surface only (the read flips rows, so GL y is screen y)
            prog['bias'].value = float(R.get('blur', 2)) * 0.6
            for tx, c, al in drawn:
                quad(tx, c, al, mirror=True)
            ctx.scissor = None
            prog['bias'].value = 0.0
        for tx, c, al in drawn:
            quad(tx, c, al)
        if g < LEADIN + 0.07:
            quad(texs['thumb'] if 'thumb' in texs else tex_of('thumb', thumb), FLAT, 1.0)
        if g >= TM - 0.4:
            quad(texs['thumb'] if 'thumb' in texs else tex_of('thumb', thumb), FLAT, min(1.0, (g - TM + 0.4) / 0.4))
        if g >= OSTART:
            o = outro[min(len(outro) - 1, int((g - OSTART) * FPS))]
            quad(tex_of('outro', o), FLAT, min(1.0, (g - OSTART) / 0.4))
        enc.stdin.write(fbo.read(components=3))
    enc.stdin.close(); enc.wait()
    print('PROGRESS 90', flush=True)

    # Sound: each clip's own words while it flies, the music from 1:51 under the flight ducked under those words; the
    # closing voice, and the outro ducked under the voice (Nishad, 2026-12-05).
    ins, parts, n, clips = [], [], 0, []
    for i in order:
        if assets[i]['kind'] != 'clip':
            continue
        ins += ['-ss', f'{assets[i]["at"]:.2f}', '-t', f'{flight:.2f}', '-i', SRC]
        parts.append(f'[{n + 1}:a]aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.08,afade=t=out:st={flight - 0.3:.2f}:d=0.3,adelay={int(launch[i] * 1000)}:all=1[c{n}]')
        clips.append(f'[c{n}]'); n += 1
    parts.append(''.join(clips) + f'amix=inputs={len(clips)}:normalize=0,apad=whole_dur={TOTAL:.2f},asplit=2[words][wkey]')
    ins += ['-ss', str(MUSIC_FROM), '-i', MUSIC]
    parts.append(f'[{n + 1}:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.45,afade=t=out:st={TM - 0.4:.2f}:d=0.4,atrim=duration={TM:.2f},apad=whole_dur={TOTAL:.2f}[bgm]'); n += 1
    ins += ['-i', voice_f]
    parts.append(f'[{n + 1}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={int(VSTART * 1000)}:all=1,apad=whole_dur={TOTAL:.2f},asplit=3[vo][vkey][vkey2]'); n += 1
    ins += ['-i', outro_f]
    parts.append(f'[{n + 1}:a]aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.4,adelay={int(OSTART * 1000)}:all=1,apad=whole_dur={TOTAL:.2f}[out0]'); n += 1
    parts.append('[out0][vkey]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=400[outd]')
    # the music ducks under the clips' words and under the closing voice, which now overlaps the last assets
    parts.append('[wkey][vkey2]amix=inputs=2:normalize=0[key]')
    parts.append('[bgm][key]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[bgmd]')
    graph = ';'.join(parts) + f';[words][bgmd][vo][outd]amix=inputs=4:normalize=0[au]'
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', *ins, '-filter_complex', graph,
                    '-map', '[au]', '-t', f'{TOTAL:.2f}', '-c:a', 'pcm_s16le', OUT + '.a.wav'], check=True)
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', OUT + '.v.mp4', '-i', OUT + '.a.wav', '-map', '0:v', '-map', '1:a',
                    '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', '-t', f'{TOTAL:.2f}', OUT], check=True)
    print(json.dumps({'out': OUT, 'seconds': round(TOTAL, 2), 'assets': len(order)}))


if __name__ == "__main__":
    main(sys.argv[1])
