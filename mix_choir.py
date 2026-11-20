"""Mix all parts' voices together, with and without the backing.

Every voice is brought to the same active RMS, so no part dominates. In the
practice mix each voice sits at --voice-db minus 6 dB relative to the
backing, so four voices together come out about as loud against the backing
as a single part does in the per-part practice tracks.
Both results are peak-normalized to -1 dBFS.
"""
import argparse, wave
import numpy as np

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--backing', required=True)
ap.add_argument('--voices', nargs='+', required=True)
ap.add_argument('--out-practice', required=True); ap.add_argument('--out-voices', required=True)
ap.add_argument('--voice-db', type=float, default=7.0)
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


stems = [rd(p) for p in [a.backing] + a.voices]
n = max(map(len, stems))
B, *V = (np.pad(x, ((0, n - len(x)), (0, 0))) for x in stems)
choir = sum(v / arms(v) for v in V)                    # equal loudness per part
wr(a.out_voices, choir)
if np.abs(B).max() < 1e-3:                             # silent backing (a cappella): nothing to level against
    wr(a.out_practice, choir)
else:
    wr(a.out_practice, B + choir * arms(B) * 10 ** ((a.voice_db - 6) / 20))
