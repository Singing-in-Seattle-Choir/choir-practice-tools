"""Make sung practice tracks for choir parts, end to end.

  score.mscz --mscore--> score.mid --analyze--> tempo + bar-1 offset in backing
  voices:  --engine openutau: ou_spec --> openutau-render (DiffSinger, LUNAI voices) --> one wav per part
           --engine mbrola:   sing.py --> .pho --> mbrola                    --> one wav per part
  per part: optional piano doubling (fluidsynth, --piano), then mix with the backing and the other parts

File names say what is heard, <name>_<part>[+piano][+all][+minus][_<NN>%].mp3:
  <name>_bass.mp3            the part alone
  +piano                     doubled on piano (only with --piano: made in addition)
  +all                       the other parts quieter (when more than one part is rendered)
  +minus                     over the backing (when there is one: a cappella has none)
  _85%                       speed, for speeds other than 1.0
Per part into OUT_DIR/<Part>/; all parts together, <name>_SATB[+minus].mp3,
into OUT_DIR itself. <name> defaults to the initials of the score file name:
I_Was_Made_For_Loving_You.mscz -> iwmfly.

Usually run on a song directory: make_practice.py Songs/<song>, with the
settings (score, backing, tempo, speeds, voices...) in Songs/<song>/practice.conf.
Run setup_openutau.sh (or setup_mbrola.sh for --engine mbrola) once first.
See HOWTO.md.
"""
import argparse, configparser, json, os, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import midifile, ou_spec, ru
from timemap import TimeMap

FEMALE = ('soprano', 'alto', 'mezzo', 'contralto')
# default OpenUtau voices (LUNAI Project), by the start of the part name
OU_VOICES = (('soprano', 'SAiFA/configs:01: standard'), ('сопрано', 'SAiFA/configs:01: standard'),
             ('alto', 'SAiFA/configs:05: soft'), ('альт', 'SAiFA/configs:05: soft'),
             ('mezzo', 'SAiFA/configs:05: soft'), ('contralto', 'SAiFA/configs:05: soft'),
             ('tenor', 'Keiro_Revenant/configs:01: standard'), ('тенор', 'Keiro_Revenant/configs:01: standard'))
OU_VOICE_LOW = 'Allen_Crow/configs:01: standard'  # bass, baritone and anything else
CACHE = os.path.expanduser('~/.cache/choir-practice')
TIGER_CREDIT = 'TIGER DiffSinger by tigermeat (CC BY-NC-ND 4.0, non-commercial)'


def credit(singers):
    """Credit line for the mp3 comment: TIGER, or "<Name> from LUNAI Project"
    as their terms ask (name from the singer's character.yaml)."""
    out = []
    for s in sorted(singers):
        if s.startswith('TIGER'):
            out.append(TIGER_CREDIT)
            continue
        name = s.split('/')[0].replace('_', ' ')
        try:
            with open(os.path.join(CACHE, 'openutau', 'data', 'OpenUtau', 'Singers', s, 'character.yaml'),
                      encoding='utf-8') as f:
                m = re.search(r'^name:\s*(.+?)(\s+v\d+)?\s*$', f.read(), re.M)
                name = m.group(1) if m else name
        except OSError:
            pass
        out.append(f'{name} from LUNAI Project (non-commercial)')
    return 'Vocals: ' + '; '.join(out) + ', rendered with OpenUtau'


def run(*cmd, **kw):
    print('+', ' '.join(map(str, cmd)), file=sys.stderr)
    kw.setdefault('stdin', subprocess.DEVNULL)  # ffmpeg on a tty turns echo off; parallel ones leave it off
    return subprocess.run(list(map(str, cmd)), check=True, **kw)


def py(script, *args, **kw):
    return run(sys.executable, '-I', os.path.join(HERE, script), *args, **kw)


def short_name(title):
    """I_Was_Made_For_Loving_You -> iwmfly; a one-word title is kept whole."""
    words = [w for w in re.split(r'[\W_]+', title) if w]
    return (''.join(w[0] for w in words) if len(words) > 1 else title).lower()


def keyvals(items, conv=str):
    out = {}
    for it in items or []:
        k, _, v = it.partition('=')
        out[k.lower()] = conv(v)
    return out


CONF = 'practice.conf'
DEFAULTS = dict(backing_transpose=0.0, language='en', engine='openutau', piano='', voice_db=7.0, piano_db=-4.0, others_db=-10.0, speeds=[1.0])


def load_conf(path):
    """Read SONG_DIR/practice.conf: an INI file with a [practice] section.
    Paths in it are relative to the song directory."""
    cp = configparser.ConfigParser(inline_comment_prefixes=('#',))
    cp.optionxform = str
    if not cp.read(path, encoding='utf-8') or 'practice' not in cp:
        sys.exit(f'{path}: no [practice] section')
    c = dict(cp['practice'])
    base = os.path.dirname(os.path.abspath(path))
    for k in ('score', 'backing', 'out_dir', 'tempo_map'):
        if k in c:
            c[k] = os.path.join(base, os.path.expanduser(c[k]))
    for k in ('bpm', 'offset', 'voice_db', 'piano_db', 'others_db', 'backing_transpose'):
        if k in c:
            c[k] = float(c[k])
    if 'piano' in c:
        c['piano'] = piano_conf(c['piano'])
    if 'speeds' in c:
        c['speeds'] = [float(x) for x in c['speeds'].replace(',', ' ').split()]
    for k in ('voices', 'transpose', 'pronounce', 'respell'):
        if k in c:
            c[k] = [v.strip() for v in re.split(r'[,\n]', c[k]) if v.strip()]
    return c


def piano_conf(v):
    """piano = yes | no | Bass, Tenor  ->  'all', '' or the part list as given"""
    v = v.strip()
    return {'yes': 'all', 'true': 'all', 'on': 'all', 'all': 'all',
            'no': '', 'false': '', 'off': '', '': ''}.get(v.lower(), v)


def save_timing(path, bpm, off, tmap=None):
    """Append the detected tempo/offset (and tempo map) to practice.conf, so
    the next run skips analysis."""
    with open(path, 'a', encoding='utf-8') as f:
        f.write(f'\n# detected by analyze.py; check by ear, edit if wrong\nbpm = {bpm}\noffset = {off}\n')
        if tmap:
            f.write(f'tempo_map = {os.path.basename(tmap)}\n')
    print(f'saved bpm = {bpm}, offset = {off}{", tempo_map" if tmap else ""} to {path}', file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('song', nargs='+', metavar='SONG_DIR | SCORE BACKING',
                    help=f'a song directory with {CONF} (see HOWTO.md), or a score (.mscz/.mid) and a backing track')
    ap.add_argument('--engine', choices=('openutau', 'mbrola'))
    ap.add_argument('--parts', help='comma-separated part names (default: every part with lyrics)')
    ap.add_argument('--out-dir', help=f'default: out_dir from {CONF}, else next to the score')
    ap.add_argument('--name', help='output file prefix (default: initials of the score file name)')
    ap.add_argument('--bpm', type=float, help='tempo of the ORIGINAL backing; skips detection')
    ap.add_argument('--offset', type=float, help='bar 1 in the ORIGINAL backing, seconds; skips detection')
    ap.add_argument('--speed', type=float, action='append', dest='speeds',
                    help='playback speed, e.g. 0.85 = 15%% slower; repeat for several (default: 1.0). '
                         'The backing is time-stretched (pitch kept), voices and piano are rendered '
                         'at the slower tempo')
    ap.add_argument('--voice-db', type=float, help='voice vs backing, dB (default 7)')
    ap.add_argument('--piano', nargs='?', const='all', metavar='PARTS',
                    help='also make +piano files, the part doubled on piano (fluidsynth): '
                         'for every part, or for the comma-separated PARTS')
    ap.add_argument('--no-piano', dest='piano', action='store_const', const='',
                    help='no +piano files, whatever practice.conf says')
    ap.add_argument('--piano-db', type=float, help='piano vs backing, dB (default -4)')
    ap.add_argument('--others-db', type=float, help="each other part vs this part's voice, dB (default -10)")
    ap.add_argument('--no-others', action='store_true', help='skip the +all files (the other parts quieter)')
    ap.add_argument('--no-satb', action='store_true', help='skip the all-parts-together files')
    ap.add_argument('--satb-only', action='store_true', help='make only the all-parts-together files')
    ap.add_argument('--voice', action='append', dest='voices', metavar='PART=VOICE',
                    help='openutau: SINGER:COLOR (default SAiFA standard for soprano, SAiFA soft for alto, '
                         'Keiro Revenant for tenor, Allen Crow otherwise); mbrola: us1/us2 (default us1 for soprano/alto)')
    ap.add_argument('--transpose', action='append', metavar='PART=SEMITONES', help='mbrola engine only')
    ap.add_argument('--pronounce', action='append', metavar='WORD=PHONEMES',
                    help='openutau: how to sing a word, e.g. "pamm=p aa m" (DiffSinger English phonemes)')
    ap.add_argument('--backing-transpose', type=float, metavar='SEMITONES',
                    help='pitch-shift the backing (e.g. 3 = a minor third up), when it is in another key than the score')
    ap.add_argument('--language', choices=('en', 'ru'), help='lyrics language (default en)')
    ap.add_argument('--respell', action='append', metavar='WORD=TEXT',
                    help='ru: sing TEXT instead of WORD, e.g. "якак=я как" (score typos, stress)')
    ap.add_argument('--soundfont', default='/usr/share/soundfonts/FluidR3_GM.sf2')
    ap.add_argument('--mscore', default=os.environ.get('MSCORE', '/usr/bin/mscore'))
    ap.add_argument('--jobs', type=int, default=4)
    ap.add_argument('--keep', action='store_true', help='keep the work directory (ustx, stems, logs)')
    a = ap.parse_args()

    # settings: command line > practice.conf > defaults
    conf, conf_path = {}, None
    if len(a.song) == 1:
        conf_path = a.song[0]
        if os.path.isdir(conf_path):
            conf_path = os.path.join(conf_path, CONF)
        conf = load_conf(conf_path)
        if 'score' not in conf:
            sys.exit(f'{conf_path}: score is required')
    elif len(a.song) == 2:
        conf = dict(score=a.song[0], backing=a.song[1])
    else:
        ap.error('give a song directory, or a score and a backing track')
    for k in ('score', 'backing'):
        if k in conf and not os.path.isfile(conf[k]):
            sys.exit(f'{k} not found: {conf[k]}' + (f' (set in {conf_path})' if conf_path else ''))
    for k, v in DEFAULTS.items():
        conf.setdefault(k, v)
    for k, v in conf.items():
        if getattr(a, k, None) is None:
            setattr(a, k, v)
    for k in ('backing', 'bpm', 'offset', 'tempo_map', 'out_dir', 'name', 'parts', 'voices', 'transpose', 'pronounce', 'respell'):
        if not hasattr(a, k):
            setattr(a, k, None)

    for tool in ('ffmpeg',) + (('fluidsynth',) if a.piano else ()) + (('espeak-ng',) if a.engine == 'mbrola' else ()):
        if not shutil.which(tool):
            sys.exit(f'{tool} not found')
    ou = os.path.join(CACHE, 'openutau')
    ou_render = os.path.join(ou, 'render', 'openutau-render')
    ou_env = dict(os.environ, XDG_DATA_HOME=os.path.join(ou, 'data'), XDG_CACHE_HOME=os.path.join(ou, 'cache'))
    if os.path.isdir(os.path.join(ou, 'dotnet')):  # private .NET from setup_openutau.sh, else the system one
        ou_env['DOTNET_ROOT'] = os.path.join(ou, 'dotnet')
    mbrola = os.path.join(CACHE, 'bin', 'mbrola')
    mb_env = dict(os.environ, PATH=os.path.join(CACHE, 'bin') + os.pathsep + os.environ['PATH'],
                  XDG_DATA_DIRS=os.path.join(CACHE, 'share'))
    if a.engine == 'openutau' and not os.access(ou_render, os.X_OK):
        sys.exit(f'{ou_render} missing; run setup_openutau.sh')
    if a.language == 'ru' and a.engine != 'openutau':
        sys.exit('Russian lyrics need the openutau engine')
    if not a.backing:                   # a cappella: nothing to detect the tempo from, bar 1 starts at 0
        if a.bpm is None:
            sys.exit('without a backing, bpm is required')
        a.offset = a.offset or 0.0
        a.backing_transpose = 0.0

    out_dir = a.out_dir or os.path.dirname(os.path.abspath(a.score))
    os.makedirs(out_dir, exist_ok=True)
    title = os.path.splitext(os.path.basename(a.score))[0]
    name = a.name or short_name(title)
    title = re.sub(r'[_\s]+', ' ', title)
    work = tempfile.mkdtemp(prefix='practice-')
    try:
        # score -> MIDI (MuseScore puts lyrics in as meta events)
        if a.score.endswith('.mid'):
            shutil.copy(a.score, os.path.join(work, 'score.mid'))
        else:
            r = subprocess.run([a.mscore, '-o', os.path.join(work, 'score.mid'), a.score],
                               env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if r.returncode or not os.path.exists(os.path.join(work, 'score.mid')):
                sys.exit(f'MuseScore could not export {a.score} (exit {r.returncode}):\n'
                         + '\n'.join(r.stderr.strip().splitlines()[-10:]))
        # backing in another key than the score: pitch-shift it (tempo kept).
        # Timing is still analysed on the original (the shift smears the kick
        # the beats are tracked on); analyze.py moves the score to compare harmony.
        original = a.backing
        if a.backing_transpose:
            shifted = os.path.join(work, 'backing-transposed.wav')
            run('ffmpeg', '-v', 'error', '-y', '-i', a.backing, '-af',
                f'rubberband=pitch={2 ** (a.backing_transpose / 12):.9f}:pitchq=quality',
                '-ar', '44100', '-ac', '2', shifted)
            a.backing = shifted
        # tempo and bar-1 offset of the original backing
        if a.backing and (a.bpm is None or a.offset is None):
            tm_path = os.path.join(os.path.dirname(conf_path), 'tempo_map.txt') if conf_path \
                else os.path.join(work, 'tempo_map.txt')
            res = py('analyze.py', original, os.path.join(work, 'score.mid'), '--tempo-map', tm_path,
                     '--transpose', round(a.backing_transpose),
                     capture_output=True, text=True).stdout
            sys.stderr.write(res)
            a.bpm = a.bpm if a.bpm is not None else float(re.search(r'^BPM (\S+)', res, re.M).group(1))
            a.offset = a.offset if a.offset is not None else float(re.search(r'^OFFSET (\S+)', res, re.M).group(1))
            if re.search(r'^TEMPO_MAP ', res, re.M):
                a.tempo_map = tm_path
            if conf_path:
                save_timing(conf_path, a.bpm, a.offset, a.tempo_map)
        for speed in a.speeds:
            a.speed = speed
            build(a, parts_arg=a.parts, out_dir=out_dir, name=name, song=title, work=work,
                  ou_render=ou_render, ou_env=ou_env, mbrola=mbrola, mb_env=mb_env)
    finally:
        if a.keep:
            print(f'work dir: {work}', file=sys.stderr)
        else:
            shutil.rmtree(work)


def build(a, parts_arg, out_dir, name, song, work, ou_render, ou_env, mbrola, mb_env):
    w = lambda f: os.path.join(work, f)

    _, tracks = midifile.read(w('score.mid'))
    names = midifile.track_names(tracks)
    if parts_arg:
        parts = [p.strip() for p in parts_arg.split(',')]
    else:
        parts = midifile.sung_parts(w('score.mid'))          # divisi -> <name>_1, <name>_2
    voices, trans = keyvals(a.voices), keyvals(a.transpose, int)
    female = lambda p: p.lower().startswith(FEMALE)
    if a.engine == 'openutau':
        default = lambda p: next((v for k, v in OU_VOICES if p.lower().startswith(k)), OU_VOICE_LOW)
        voice_of = {p: voices.get(p.lower(), default(p)) for p in parts}
    else:
        voice_of = {p: voices.get(p.lower(), 'us1' if female(p) else 'us2') for p in parts}
        for p, v in voice_of.items():
            if not (os.access(mbrola, os.X_OK) and os.path.exists(os.path.join(CACHE, 'share', 'mbrola', v, v))):
                sys.exit(f'mbrola or voice {v} (for {p}) missing; '
                         f'run VOICES="{" ".join(sorted(set(voice_of.values())))}" setup_mbrola.sh')
    print(f'engine {a.engine}; parts:', ', '.join(f'{p} ({voice_of[p]})' for p in parts), file=sys.stderr)
    if a.piano == 'all':
        piano = set(parts)
    else:
        want = {q.strip().lower() for q in (a.piano or '').split(',') if q.strip()}
        piano = {p for p in parts if p.lower() in want}
        if want - {p.lower() for p in piano}:
            sys.exit(f'--piano: no such part: {", ".join(sorted(want - {p.lower() for p in piano}))}')

    # bpm/offset/tempo map always describe the original backing; TimeMap scales for --speed
    tm = TimeMap(a.bpm, a.offset, a.tempo_map, a.speed)
    timing_args = ['--bpm', a.bpm, '--offset', a.offset, '--speed', a.speed] + \
        (['--tempo-map', a.tempo_map] if a.tempo_map else [])
    suffix = '' if a.speed == 1.0 else f'_{round(a.speed * 100)}%'
    stretch = [] if a.speed == 1.0 else ['-af', f'rubberband=tempo={a.speed}']

    with ThreadPoolExecutor(a.jobs) as ex:
        bk = ex.submit(run, 'ffmpeg', '-v', 'error', '-y', '-i', a.backing, *stretch,
                       '-ar', '44100', '-ac', '2', w('backing.wav')) if a.backing else None

        # 3a. OpenUtau: all parts in one project, rendered from bar 1 at tick 0
        if a.engine == 'openutau':
            pron = dict(ou_spec.parse_pronounce(x) for x in a.pronounce or [])
            ru_pron, pron = (pron, {}) if a.language == 'ru' else ({}, pron)   # ru: Russian G2P phonemes
            spec = dict(name='song', bpm=round(60 / (tm.sec(1) - tm.sec(0)), 4), tracks=[])
            for p in parts:
                singer, _, color = voice_of[p].partition(':')
                spec['tracks'].append(dict(name=p, singer=singer, color=color or None,
                                           phonemizer=ou_spec.ENGLISH, notes=ou_spec.part_notes(w('score.mid'), p, pronounce=pron)))
            if a.language == 'ru':
                ru.apply(spec['tracks'], os.path.join(ou_env['XDG_DATA_HOME'], 'OpenUtau', 'Singers'), ou_render,
                         ou_env, {k.strip().lower(): v.strip() for k, v in (x.split('=', 1) for x in a.respell or [])},
                         ru_pron)
            if not tm.is_constant:              # a tempo change on every quarter, following the backing
                end = max(n[0] + n[1] for t in spec['tracks'] for n in t['notes']) / 480
                spec['tempos'] = tm.tempos(end)
            with open(w('spec.json'), 'w') as f:
                json.dump(spec, f, ensure_ascii=False)
            with open(w('openutau.log'), 'w') as log:
                run(ou_render, 'render', w('spec.json'), work, env=ou_env, stdout=subprocess.DEVNULL, stderr=log)
            delay = round(tm.offset * 44100)    # bar 1 may come before the backing starts: trim instead
            shift = f'adelay={delay}S:all=1' if delay >= 0 else f'atrim=start_sample={-delay},asetpts=PTS-STARTPTS'
            for p in parts:
                run('ffmpeg', '-v', 'error', '-y', '-i', w(f'song_{p}.wav'), '-af', shift,
                    '-ar', '44100', '-ac', '2', w(f'{p}-voice.wav'))

        # 3b. per part: (mbrola voice), pitch check, (piano doubling)
        def render(p):
            t = trans.get(p.lower(), 0) if a.engine == 'mbrola' else 0
            timing = timing_args + ['--part', p, '--transpose', t]
            if a.engine == 'mbrola':
                v = voice_of[p]
                py('sing.py', w('score.mid'), w(f'{p}.pho'), '--voice', 'mb-' + v, *timing, env=mb_env)
                run(mbrola, os.path.join(CACHE, 'share', 'mbrola', v, v), w(f'{p}.pho'), w(f'{p}-16k.wav'),
                    env=mb_env)
                run('ffmpeg', '-v', 'error', '-y', '-i', w(f'{p}-16k.wav'), '-af',
                    'aresample=44100:resampler=soxr,aecho=0.8:0.5:60|110:0.18|0.10', '-ac', '2', w(f'{p}-voice.wav'))
            chk = py('check.py', w(f'{p}-voice.wav'), w('score.mid'), *timing, capture_output=True, text=True).stdout
            div, notes = midifile.part_notes(w('score.mid'), p)
            notes = [[s, e, n + t, l] for s, e, n, l in notes]
            if p in piano:
                midifile.write_piano(w(f'{p}-piano.mid'), div, notes, tm)
                run('fluidsynth', '-ni', '-q', '-g', '0.8', '-r', '44100', '-F', w(f'{p}-piano.wav'),
                    a.soundfont, w(f'{p}-piano.mid'))
            return f'{p}: {chk.strip()}'

        for r in ex.map(render, parts):
            print(r, file=sys.stderr)
        if bk:
            bk.result()

    # 4. mix and encode
    others = len(parts) > 1 and not a.no_others
    pct = '' if a.speed == 1.0 else f', {round(a.speed * 100)}% speed'
    meta = ['-metadata', f'comment={credit(set(v.partition(":")[0] for v in voice_of.values()))}'] \
        if a.engine == 'openutau' else []

    def encode(src, label, title, subdir=''):
        os.makedirs(os.path.join(out_dir, subdir), exist_ok=True)
        dst = os.path.join(out_dir, subdir, f'{name}_{label}{suffix}.mp3')
        run('ffmpeg', '-v', 'error', '-y', '-i', w(src), '-codec:a', 'libmp3lame', '-q:a', '2',
            '-metadata', f'title={song} - {title}{pct}', *meta, dst)
        return dst

    # file name tags -> words for the mp3 title
    words = lambda tags: ', '.join({'piano': 'piano', 'all': 'other parts', 'minus': 'backing'}[t]
                                   for t in tags.split('+')[1:])

    def mix(p, with_piano):
        tag = '+piano' if with_piano else ''
        outs = [('', 'solo')] + ([('+all', 'solo-others')] if others else [])
        if a.backing:
            outs += [(k + '+minus', o.replace('solo', 'practice')) for k, o in outs]
        args = ['--voice', w(f'{p}-voice.wav'), '--voice-db', a.voice_db]
        if a.backing:
            args += ['--backing', w('backing.wav')]
        if with_piano:
            args += ['--piano', w(f'{p}-piano.wav'), '--piano-db', a.piano_db]
        if others:
            args += ['--others', *[w(f'{q}-voice.wav') for q in parts if q != p], '--others-db', a.others_db]
        for k, o in outs:
            args += [f'--out-{o}', w(f'{p}{tag}{k}.wav')]
        py('mix.py', *args)
        return [encode(f'{p}{tag}{k}.wav', f'{p.lower()}{tag}{k}', f'{p} (voice{words(tag + k) and ", "}{words(tag + k)})',
                       subdir=p) for k, _ in outs]

    jobs = [] if a.satb_only else [lambda p=p, pi=pi: mix(p, pi) for p in parts for pi in (False, True)
                                   if pi <= (p in piano)]
    if len(parts) > 1 and not a.no_satb:
        def satb():
            label = ''.join(dict.fromkeys(p[0].upper() for p in parts))  # Soprano_1, Soprano_2, Alto... -> SATB
            label = label.translate(str.maketrans('САТБ', 'SATB'))  # Сопрано, Альт, Тенор, Бас -> SATB
            args = ['--voices', *[w(f'{p}-voice.wav') for p in parts], '--out-voices', w('choir.wav'),
                    '--voice-db', a.voice_db]
            if a.backing:
                args += ['--backing', w('backing.wav'), '--out-practice', w('choir+minus.wav')]
            py('mix_choir.py', *args)
            return [encode(f'choir{k}.wav', f'{label}{k}', f'{label} (all parts{words(k) and ", "}{words(k)})')
                    for k in [''] + (['+minus'] if a.backing else [])]
        jobs.append(satb)
    with ThreadPoolExecutor(a.jobs) as ex:
        for res in ex.map(lambda j: j(), jobs):
            print('\n'.join(res))


if __name__ == '__main__':
    main()
