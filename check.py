#!/usr/bin/env python3
"""Check a rendered vocal against the score: F0 (YIN) at the middle of every
note longer than 0.2 s, compared to the written pitch class (octave ignored)."""
import argparse, os, sys, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midifile
from timemap import TimeMap

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument('wav'); ap.add_argument('midi')
ap.add_argument('--part', default='Bass')
ap.add_argument('--bpm', type=float)
ap.add_argument('--offset', type=float, default=0.0)
ap.add_argument('--tempo-map', help='tempo map file (overrides --bpm/--offset)')
ap.add_argument('--speed', type=float, default=1.0)
ap.add_argument('--transpose', type=int, default=0)
a = ap.parse_args()

w = wave.open(a.wav); sr = w.getframerate()
x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float)
if w.getnchannels() > 1:
    x = x.reshape(-1, w.getnchannels()).mean(1)
def yin(x, sr, fmin=60, fmax=1000, thresh=0.15):
    """F0 by YIN (de Cheveigné & Kawahara 2002): the first dip of the cumulative
    mean normalized difference below `thresh`, refined parabolically. Unlike
    raw autocorrelation it does not jump to an octave on strong harmonics."""
    n = len(x) // 2
    lo, hi = int(sr / fmax), min(int(sr / fmin), n)
    d = np.array([np.sum((x[:n] - x[t:t + n]) ** 2) for t in range(hi + 1)])
    cmnd = np.ones_like(d)
    cmnd[1:] = d[1:] * np.arange(1, hi + 1) / np.maximum(np.cumsum(d[1:]), 1e-12)
    below = np.nonzero(cmnd[lo:hi] < thresh)[0]
    if len(below):
        t = lo + below[0]
        while t + 1 < hi and cmnd[t + 1] < cmnd[t]:
            t += 1
    else:
        t = lo + int(np.argmin(cmnd[lo:hi]))
    if 0 < t < hi:
        a_, b_, c_ = cmnd[t - 1], cmnd[t], cmnd[t + 1]
        den = a_ - 2 * b_ + c_
        t = t + (0.5 * (a_ - c_) / den if den else 0)
    return sr / t


div, notes = midifile.part_notes(a.midi, a.part)
tm = TimeMap(a.bpm, a.offset, a.tempo_map, a.speed)
good, bad, octave = [], 0, 0
for t0, t1, p, lyr in notes:
    s, e = tm.tick_sec(t0, div), tm.tick_sec(t1, div)
    if e - s < 0.2:
        continue
    m = (s + e) / 2
    if (m + .04) * sr > len(x):
        continue
    seg = x[int((m - .04) * sr):int((m + .04) * sr)]
    seg = seg - seg.mean()
    f, want = yin(seg, sr), 440 * 2 ** ((p + a.transpose - 69) / 12)
    cents = 1200 * np.log2(f / want)
    # Octaves are not judged: with a 2nd harmonic louder than the fundamental
    # (DiffSinger/TIGER, ~15 dB) any tracker can land an octave off, while the
    # synthesizers here cannot sing a wrong octave (the vocoder follows the
    # given F0). What matters for a practice track is the pitch class.
    octs = round(cents / 1200)
    cents -= 1200 * octs
    if abs(cents) > 60:
        bad += 1
        print(f'off: bar {t0 / div / 4 + 1:.2f} {lyr!r} heard {f:.1f} Hz, want {want:.1f} Hz ({cents:+.0f} cents)')
    else:
        good.append(abs(cents))
        octave += bool(octs)
print(f'checked {len(good) + bad} notes, {bad} off by >60 cents, median error {np.median(good):.1f} cents'
      f'{f", {octave} measured an octave off (tracker ambiguity)" if octave else ""}')
