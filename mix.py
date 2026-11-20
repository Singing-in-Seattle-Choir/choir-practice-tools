"""Mix the stems (44.1 kHz WAVs) into practice tracks for one part.

Levels are set by "active RMS" (RMS of the non-silent 100 ms frames), so the
dB numbers mean the same thing for any song:
  --voice-db      : sung part relative to the backing      (practice track)
  --piano-db      : piano doubling (--piano, optional) relative to the backing (practice track)
  --solo-piano-db : piano relative to voice                (voice-only track)
  --others-db     : each other part's voice relative to this part's voice
Each result is peak-normalized to -1 dBFS.

Always writes --out-practice and --out-solo; with --others also writes
--out-practice-others and --out-solo-others (same mixes plus the other parts).
"""
import argparse, wave
import numpy as np

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--voice', required=True); ap.add_argument('--piano', help='piano doubling stem (optional)')
ap.add_argument('--backing', required=True)
ap.add_argument('--others', nargs='*', default=[], help="other parts' voice stems")
ap.add_argument('--out-practice', required=True); ap.add_argument('--out-solo', required=True)
ap.add_argument('--out-practice-others'); ap.add_argument('--out-solo-others')
ap.add_argument('--voice-db', type=float, default=7.0)
ap.add_argument('--piano-db', type=float, default=-4.0)
ap.add_argument('--solo-piano-db', type=float, default=-8.0)
ap.add_argument('--others-db', type=float, default=-10.0)
a = ap.parse_args()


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
stems = [rd(p) for p in [a.voice, a.backing] + ([a.piano] if a.piano else []) + a.others]
n = max(map(len, stems))
V, B, *O = (np.pad(x, ((0, n - len(x)), (0, 0))) for x in stems)

Vb = V * arms(B) / arms(V) * g(a.voice_db)                 # voice, scaled against the backing
practice, solo = B + Vb, V
if a.piano:
    P = O.pop(0)
    practice = practice + P * arms(B) / arms(P) * g(a.piano_db)
    solo = solo + P * arms(V) / arms(P) * g(a.solo_piano_db)   # piano, scaled against the raw voice
wr(a.out_practice, practice)
wr(a.out_solo, solo)
if O:
    if not (a.out_practice_others and a.out_solo_others):
        raise SystemExit('--others needs --out-practice-others and --out-solo-others')
    # each other part at others_db below this part's voice, in both mixes
    ob = sum(o * arms(Vb) / arms(o) for o in O) * g(a.others_db)
    os_ = sum(o * arms(V) / arms(o) for o in O) * g(a.others_db)
    wr(a.out_practice_others, practice + ob)
    wr(a.out_solo_others, solo + os_)
