#!/usr/bin/env python3
"""Mix the stems (44.1 kHz WAVs) into practice tracks for one part.

Levels are set by "active RMS" (RMS of the non-silent 100 ms frames), so the
dB numbers mean the same thing for any song:
  --voice-db      : sung part relative to the backing      (practice track)
  --piano-db      : piano doubling (--piano, optional) relative to the backing (practice track)
  --solo-piano-db : piano relative to voice                (voice-only track)
  --others-db     : each other part's voice relative to this part's voice
Each result is peak-normalized to -1 dBFS.

Writes only the mixes asked for: --out-solo (voice), --out-solo-others (voice
and the other parts) and, with --backing, --out-practice and
--out-practice-others (the same over the backing).
"""
import argparse, wave
import numpy as np

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--voice', required=True); ap.add_argument('--piano', help='piano doubling stem (optional)')
ap.add_argument('--backing', help='backing track (optional: a cappella has none)')
ap.add_argument('--others', nargs='*', default=[], help="other parts' voice stems")
ap.add_argument('--out-practice'); ap.add_argument('--out-solo')
ap.add_argument('--out-practice-others'); ap.add_argument('--out-solo-others')
ap.add_argument('--voice-db', type=float, default=7.0)
ap.add_argument('--piano-db', type=float, default=-4.0)
ap.add_argument('--solo-piano-db', type=float, default=-8.0)
ap.add_argument('--others-db', type=float, default=-10.0)
a = ap.parse_args()
if (a.out_practice or a.out_practice_others) and not a.backing:
    ap.error('--out-practice and --out-practice-others need --backing')
if (a.out_solo_others or a.out_practice_others) and not a.others:
    ap.error('--out-*-others need --others')


def rd(p):
    w = wave.open(p)
    x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float) / 32768
    assert w.getframerate() == 44100, p
    x = x.reshape(-1, w.getnchannels())
    return x if x.shape[1] == 2 else np.repeat(x, 2, axis=1)


def wr(p, x):
    x = x * 10 ** (-1 / 20) / np.abs(x).max()
    w = wave.open(p, 'wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100)
    w.writeframes((x * 32767).astype(np.int16).tobytes())


def arms(x):
    f = x.mean(1)[: len(x) // 4410 * 4410].reshape(-1, 4410)
    r = np.sqrt((f ** 2).mean(1))
    return np.sqrt((r[r > r.max() * 0.05] ** 2).mean())


g = lambda db: 10 ** (db / 20)
paths = [a.voice] + ([a.piano] if a.piano else []) + ([a.backing] if a.backing else []) + a.others
stems = [rd(p) for p in paths]
n = max(map(len, stems))
V, *O = (np.pad(x, ((0, n - len(x)), (0, 0))) for x in stems)
P = O.pop(0) if a.piano else None
B = O.pop(0) if a.backing else None

solo = V if P is None else V + P * arms(V) / arms(P) * g(a.solo_piano_db)   # piano scaled against the raw voice
os_ = sum(o * arms(V) / arms(o) for o in O) * g(a.others_db) if O else 0   # each other part below this voice
if a.out_solo:
    wr(a.out_solo, solo)
if a.out_solo_others:
    wr(a.out_solo_others, solo + os_)
if B is not None:
    Vb = V * arms(B) / arms(V) * g(a.voice_db)             # voice, scaled against the backing
    practice = B + Vb if P is None else B + Vb + P * arms(B) / arms(P) * g(a.piano_db)
    if a.out_practice:
        wr(a.out_practice, practice)
    if a.out_practice_others:
        wr(a.out_practice_others, practice + (sum(o * arms(Vb) / arms(o) for o in O) * g(a.others_db) if O else 0))
