"""Turn one part of a MuseScore-exported MIDI (notes + lyric meta events) into
an MBROLA .pho file that sings the lyrics on a fixed tempo grid.

Per syllable: espeak-ng gives the word's phonemes; they are split into
syllables at the vowels; onset consonants are placed just before the beat (so
the vowel lands on it), the vowel holds through the note(s), coda consonants
take the tail of the last note. Melismas are pitch changes inside the vowel.
Long notes get a gentle delayed vibrato. Long diphthongs hold their first
vowel and glide at the end ("naaa-it", not "na-iiiit").
"""
import argparse, math, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midifile
from timemap import TimeMap

VOWELS = {'i', 'I', 'E', '{', 'A', 'O', 'U', 'u', 'V', '@', 'r=', 'EI', 'AI', 'OI', '@U', 'aU', '3`', '@`'}
DIPH = {'AI': 'A', 'EI': 'E', '@U': 'O', 'aU': '{', 'OI': 'O'}
SUNG = {'@': 'V'}   # schwa is sung open: "tuh-night", "gun-nuh"; MBROLA's @ also croaks up high
VOICED = VOWELS | {'m', 'n', 'N', 'l', 'r', 'w', 'j', 'v', 'z', 'D', 'Z', 'b', 'd', 'g', 'dZ'}


VIB = 'vibrato'      # marks pitch points that may be thinned out
MAX_LINE = 1000      # MBROLA reads .pho lines into a 1024-byte buffer


def pho_line(p, d, start, pts):
    """Format one .pho line; thin vibrato points until it fits MAX_LINE."""
    for step in range(1, 100):
        vi = 0; line = f'{p} {d}'
        for q in pts:
            if len(q) > 2:
                vi += 1
                if vi % step:
                    continue
            pc = min(100.0, max(0.0, (q[0] - start) / (d / 1000.0) * 100))
            line += f' {pc:.1f} {q[1]:.1f}'
        if len(line) <= MAX_LINE:
            return line
    sys.exit(f'cannot fit {p} {d}ms into a .pho line: {len(pts)} pitch points')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('midi'); ap.add_argument('pho')
    ap.add_argument('--part', default='Bass', help='track name or index (default: Bass)')
    ap.add_argument('--bpm', type=float)
    ap.add_argument('--offset', type=float, default=0.0, help='time of bar 1 in seconds')
    ap.add_argument('--tempo-map', help='tempo map file (overrides --bpm/--offset)')
    ap.add_argument('--speed', type=float, default=1.0)
    ap.add_argument('--voice', default='mb-us2', help='espeak-ng voice for phonemes')
    ap.add_argument('--transpose', type=int, default=0, help='semitones (e.g. +12/-12 for a voice out of range)')
    a = ap.parse_args()

    div, notes, gliss = midifile.part_notes(a.midi, a.part, gliss=True)
    tm = TimeMap(a.bpm, a.offset, a.tempo_map, a.speed)
    T = lambda tick: tm.tick_sec(tick, div)
    glide = {T(t): T(t) - T(t - g) for t, g in gliss.items()}    # note start (s) -> glissando length (s)
    hz = lambda p: 440.0 * 2 ** ((p + a.transpose - 69) / 12)

    # --- group notes into syllables and words ---------------------------
    sylls = []
    for t0, t1, p, lyr in notes:
        n = (T(t0), T(t1), hz(p))
        if lyr is None:
            if not sylls:
                sys.exit('melisma before any lyric')
            sylls[-1]['notes'].append(n)
            continue
        sylls.append(dict(text=lyr.strip(), notes=[n], word_end=lyr.endswith(' ')))
    words, cur = [], []
    for s in sylls:
        cur.append(s)
        if s['word_end']:
            words.append(cur); cur = []
    if cur:
        words.append(cur)

    cache = {}

    def phonemes(word):
        w = word.lower().strip(',.!?;:"')
        w = re.sub(r"in'$", 'in', w).lstrip("'")
        if w not in cache:
            out = subprocess.run(['espeak-ng', '-v', a.voice, '-q', '--pho', w],
                                 capture_output=True, text=True, check=True).stdout
            cache[w] = [(f[0], int(f[1]) / 1000.0) for f in map(str.split, out.splitlines())
                        if f and f[0] != '_']
        return cache[w]

    # --- split word phonemes into onset / vowel / coda per syllable -------
    for w in words:
        text = ''.join(s['text'] for s in w)
        ph = phonemes(text)
        vi = [i for i, (p, _) in enumerate(ph) if p in VOWELS]
        if not vi:
            sys.exit(f'no vowel in "{text}": {ph}')
        if len(vi) != len(w):
            print(f'warn: "{text}": {len(vi)} vowels for {len(w)} syllables: {ph}', file=sys.stderr)
            vi = vi[:len(w)]
            while len(vi) < len(w):
                vi.append(vi[-1])
        for k, s in enumerate(w):
            onset = ph[:vi[0]] if k == 0 else s.pop('_onset')
            if k + 1 < len(w):
                mid = ph[vi[k] + 1:vi[k + 1]] if vi[k + 1] > vi[k] else []
                coda = mid[:-1]                 # last consonant starts the next syllable
                w[k + 1]['_onset'] = mid[-1:]
            else:
                coda = ph[vi[k] + 1:]
            s['onset'], s['vowel'], s['coda'] = onset, SUNG.get(ph[vi[k]][0], ph[vi[k]][0]), coda

    def capped(seq):
        return [(p, min(d, 0.12 if p in ('s', 'f', 'T', 'S', 'z') else 0.11)) for p, d in seq]

    # --- timing ------------------------------------------------------------
    for s in sylls:
        s['onset'] = capped(s['onset']); s['coda'] = capped(s['coda'])
        s['T0'] = s['notes'][0][0]; s['T1'] = s['notes'][-1][1]
    for i, s in enumerate(sylls):
        want = sum(d for _, d in s['onset'])
        if want == 0:
            s['pre'] = 0.0; continue
        if i == 0:
            avail = want
        else:
            prev = sylls[i - 1]
            gap = max(0.0, s['T0'] - prev['T1'])
            avail = gap + 0.45 * (prev['notes'][-1][1] - prev['notes'][-1][0])
        k = min(1.0, avail / want)
        s['onset'] = [(p, d * k) for p, d in s['onset']]
        s['pre'] = want * k
    for i, s in enumerate(sylls):
        end = s['T1']
        if i + 1 < len(sylls):
            end = min(end, sylls[i + 1]['T0'] - sylls[i + 1]['pre'])
        cd = sum(d for _, d in s['coda'])
        lim = min(0.5 * (end - s['T0']), 0.4 * max(0.0, end - s['notes'][-1][0]))
        if cd > lim:
            k = lim / cd
            s['coda'] = [(p, d * k) for p, d in s['coda']]; cd *= k
        s['vend'] = end - cd

    # --- emit segments -------------------------------------------------------
    segs = []

    def add(p, t0, t1, pts=()):
        if t1 - t0 > 1e-4:
            segs.append((p, t0, t1, list(pts)))

    def vowel_pitch(s, t0, t1):
        pts = []
        for j, (n0, n1, f) in enumerate(s['notes']):
            a0, a1 = max(n0, t0), min(n1, t1)
            if a1 <= a0:
                continue
            pts.append((a0 + 0.025, f) if j and n0 > t0 else (a0, f))
            if a1 - a0 > 0.45:
                t = a0 + 0.3
                while t < a1 - 0.05:
                    ramp = min(1.0, (t - a0 - 0.3) / 0.3)
                    pts.append((t, f * (1 + 0.012 * ramp * math.sin(2 * math.pi * 5.3 * (t - a0))), VIB))
                    t += 0.035
            pts.append((a1 - (0.025 if j + 1 < len(s['notes']) else 0), f))
        # glissando into a note: one slide from the previous pitch instead of a 25 ms step
        for j in range(1, len(s['notes'])):
            n0, _, f = s['notes'][j]
            g = glide.get(n0)
            if g and t0 < n0 - g:
                pts = [q for q in pts if not (n0 - g < q[0] <= n0 + 0.025)]
                pts += [(n0 - g, s['notes'][j - 1][2]), (n0, f)]
        return sorted(pts, key=lambda q: q[0])

    clock = 0.0
    for s in sylls:
        f0, flast = s['notes'][0][2], s['notes'][-1][2]
        t = s['T0'] - s['pre']
        if t > clock:
            add('_', clock, t)
        for p, d in s['onset']:
            add(p, t, t + d, [(t, f0), (t + d, f0)] if p in VOICED else []); t += d
        v0, v1 = t, s['vend']
        pts = vowel_pitch(s, v0, v1)
        if s['vowel'] in DIPH and v1 - v0 > 0.3:
            g = min(0.15, 0.3 * (v1 - v0))
            add(DIPH[s['vowel']], v0, v1 - g, [q for q in pts if q[0] <= v1 - g])
            add(s['vowel'], v1 - g, v1, [(v1 - g, flast), (v1, flast)])
        else:
            add(s['vowel'], v0, v1, pts)
        t = v1
        for p, d in s['coda']:
            add(p, t, t + d, [(t, flast), (t + d, flast)] if p in VOICED else []); t += d
        clock = t
    add('_', clock, clock + 0.5)

    with open(a.pho, 'w') as fo:
        t_ms = 0
        for p, t0, t1, pts in segs:
            e_ms = round(t1 * 1000)       # absolute rounding: no drift over 4 minutes
            d = e_ms - t_ms
            if d <= 0:
                continue
            if p == '_':
                for _ in range(d // 1000):
                    fo.write('_ 1000\n')
                if d % 1000:
                    fo.write(f'_ {d % 1000}\n')
            else:
                fo.write(pho_line(p, d, t_ms / 1000.0, pts) + '\n')
            t_ms = e_ms
    print(f'{len(sylls)} syllables, {len(words)} words, voice ends at {t_ms / 1000:.2f}s', file=sys.stderr)


if __name__ == '__main__':
    main()
