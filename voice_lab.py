#!/usr/bin/env python3
"""Try one part with several voices: render the first N seconds of the part
with each voice (one OpenUtau project, a track per voice) and mix each with
the backing, to compare by ear.

It reuses the work dir of a `make_practice.py --keep` run (score.mid and the
backing as mixed there, transposed and at speed 1.0) and the song's
practice.conf (timing, language, respell, pronounce).

  voice_lab.py Songs/Юпитер ~/.cache/choir-practice/tmp/practice-XXXX --part Soprano \\
      --voice "llane_lady=Llane_Crow/configs:02: lady" \\
      --voice "katyusha=Katyusha/configs:01: standard" --seconds 120 --out lab/

Output: <out>/<part>_<label>_full.mp3 (with backing) and _voice.mp3.
"""
import argparse, copy, json, math, os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'lib'))
import ou_spec, ru
from make_practice import CACHE, CONF, load_conf, run, py, credit
from timemap import TimeMap


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('song', help=f'song directory (with {CONF})')
    ap.add_argument('work', help='work dir of a make_practice.py --keep run')
    ap.add_argument('--part', required=True)
    ap.add_argument('--voice', action='append', required=True, metavar='LABEL=SINGER:COLOR')
    ap.add_argument('--seconds', type=float, default=120)
    ap.add_argument('--out', required=True)
    ap.add_argument('--voice-db', type=float, default=7.0)
    a = ap.parse_args()

    c = load_conf(os.path.join(a.song, CONF))
    tm = TimeMap(c['bpm'], c['offset'], c.get('tempo_map'), 1.0)
    w = lambda f: os.path.join(a.work, f)
    lab = os.path.join(a.out, 'work'); os.makedirs(lab, exist_ok=True)

    # the first quarter after the cut, as a 4/4 bar number for ou_spec
    q = 0
    while tm.sec(q) < a.seconds:
        q += 1
    pron = dict(ou_spec.parse_pronounce(x) for x in c.get('pronounce', []))
    russian = c.get('language') == 'ru'
    notes = ou_spec.part_notes(w('score.mid'), a.part, max_bar=math.ceil(q / 4) + 1,
                               pronounce={} if russian else pron)
    tracks = []
    for v in a.voice:
        label, _, sv = v.partition('=')
        if not re.fullmatch(r'[\w-]+', label):
            sys.exit(f'label must be a plain word: {label!r}')
        singer, _, color = sv.partition(':')
        tracks.append(dict(name=label, singer=singer, color=color or None,
                           phonemizer=ou_spec.ENGLISH, notes=copy.deepcopy(notes)))
    ou = os.path.join(CACHE, 'openutau')
    env = dict(os.environ, XDG_DATA_HOME=os.path.join(ou, 'data'), XDG_CACHE_HOME=os.path.join(ou, 'cache'))
    render = os.path.join(ou, 'render', 'openutau-render')
    if russian:
        respell = {k.strip().lower(): v.strip() for k, v in (x.split('=', 1) for x in c.get('respell', []))}
        ru.apply(tracks, os.path.join(env['XDG_DATA_HOME'], 'OpenUtau', 'Singers'), render, env, respell, pron)
    spec = dict(name='lab', bpm=round(60 / (tm.sec(1) - tm.sec(0)), 4), tracks=tracks)
    if not tm.is_constant:
        spec['tempos'] = tm.tempos(max(n[0] + n[1] for n in notes) / 480)
    with open(os.path.join(lab, 'spec.json'), 'w', encoding='utf-8') as f:
        json.dump(spec, f, ensure_ascii=False)
    with open(os.path.join(lab, 'openutau.log'), 'w') as log:
        run(render, 'render', os.path.join(lab, 'spec.json'), lab, env=env, stdout=subprocess.DEVNULL, stderr=log)

    delay = round(tm.offset * 44100)
    for t in tracks:
        L = lambda f: os.path.join(lab, f'{t["name"]}-{f}')
        run('ffmpeg', '-v', 'error', '-y', '-i', os.path.join(lab, f'lab_{t["name"]}.wav'),
            '-af', f'adelay={delay}S:all=1', '-ar', '44100', '-ac', '2', L('voice.wav'))
        py('mix.py', '--voice', L('voice.wav'), '--backing', w('backing.wav'), '--voice-db', a.voice_db,
           '--out-practice', L('practice.wav'), '--out-solo', L('solo.wav'))
        for kind, suffix in (('practice', 'full'), ('solo', 'voice')):
            dst = os.path.join(a.out, f'{a.part.lower()}_{t["name"]}_{suffix}.mp3')
            run('ffmpeg', '-v', 'error', '-y', '-i', L(f'{kind}.wav'), '-t', f'{a.seconds}',
                '-af', f'afade=t=out:st={a.seconds - 3}:d=3', '-codec:a', 'libmp3lame', '-q:a', '2',
                '-metadata', f'title={a.part} - {t["name"]} ({suffix})',
                '-metadata', f'comment={credit({t["singer"]})}', dst)
            print(dst)



if __name__ == '__main__':
    main()
